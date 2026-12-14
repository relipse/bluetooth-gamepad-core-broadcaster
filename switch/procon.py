"""Nintendo Switch Pro Controller protocol, with no Bluetooth or input code.

Bytes from the console go into `ProController.handle`; bytes for the console
come out. Keeping it free of sockets is what lets it be tested anywhere.

Handshake behaviour and calibration values follow NXBT and its fork NUXBT (MIT,
Copyright (c) 2019 Reece Walsh, 2019-2025 Hannah Brown), see LICENSE-NXBT.
"""

from __future__ import annotations

import time

REPORT_SIZE = 50                # 0xA1 header + 49-byte input report

# name -> (report byte, bit)
BUTTONS = {
    "Y": (4, 0x01), "X": (4, 0x02), "B": (4, 0x04), "A": (4, 0x08),
    "R": (4, 0x40), "ZR": (4, 0x80),
    "MINUS": (5, 0x01), "PLUS": (5, 0x02), "RS": (5, 0x04), "LS": (5, 0x08),
    "HOME": (5, 0x10), "CAPTURE": (5, 0x20),
    "DOWN": (6, 0x01), "UP": (6, 0x02), "RIGHT": (6, 0x04), "LEFT": (6, 0x08),
    "L": (6, 0x40), "ZL": (6, 0x80),
}


# Simple report (0x3F): name -> bit in its 16-bit button field.
SIMPLE_BUTTONS = {name: 1 << i for i, name in enumerate((
    "B", "A", "Y", "X", "L", "R", "ZL", "ZR",
    "MINUS", "PLUS", "LS", "RS", "HOME", "CAPTURE"))}
# (right - left, down - up) -> hat direction, clockwise from up. 8 is centred.
HAT = {(0, -1): 0, (1, -1): 1, (1, 0): 2, (1, 1): 3,
       (0, 1): 4, (-1, 1): 5, (-1, 0): 6, (-1, -1): 7}


def pack12(x: int, y: int) -> bytes:
    """Two 12-bit values in three bytes, the format of every stick field."""
    return bytes([x & 0xFF, (x >> 8) | ((y & 0x0F) << 4), y >> 4])


def unpack12(b: bytes) -> tuple[int, int]:
    return b[0] | ((b[1] & 0x0F) << 8), (b[1] >> 4) | (b[2] << 4)


# Factory stick calibration. Note the differing order of the two sticks.
L_MAX, L_CENTRE, L_MIN = (bytes.fromhex(h) for h in ("baf562", "6fc877", "ed955b"))
R_CENTRE, R_MIN, R_MAX = (bytes.fromhex(h) for h in ("16d87d", "f2b55f", "86655e"))


def encode_stick(x: float, y: float, centre: bytes, low: bytes, high: bytes) -> bytes:
    """-1..1 on each axis (+y up) -> raw stick bytes matching the calibration."""
    raw = []
    for value, c, lo, hi in zip((x, y), unpack12(centre), unpack12(low), unpack12(high)):
        value = max(-1.0, min(1.0, value))
        raw.append(max(0, min(0xFFF, round(c + value * (hi if value > 0 else lo)))))
    return pack12(*raw)


def _flash(body: bytes, buttons: bytes) -> dict[int, bytes]:
    """The parts of the controller's SPI flash a console reads. The rest is 0xFF."""
    stick_params = bytes.fromhex("0f30619630f3d41454411554c7799c333663")
    return {
        0x6012: b"\x03\xa0",            # device type: Pro Controller
        0x601B: b"\x01",                # colours below are valid
        0x6020: bytes.fromhex("d3ffd5ff5501004000400040"
                              "1900ddffdcff3b343b343b34"),
        0x603D: L_MAX + L_CENTRE + L_MIN + R_CENTRE + R_MIN + R_MAX,
        0x6050: body + buttons,
        0x6080: bytes.fromhex("50fd0000c60f") + stick_params,
        0x6098: stick_params,
    }


# A controller lying still. Sent only once the console turns the sensor on.
_IMU_REST = bytes.fromhex(
    "75fdfdff09102100d5ffe0ff72fdf9ff0a102200d5ffe0ff76fdfcff09102300d5ffe0ff"
)

# Subcommand -> (ack byte, reply data) for those needing no logic.
_SIMPLE_REPLIES = {
    0x03: (0x80, b""),                  # set input report mode
    0x04: (0x83, b""),                  # trigger buttons elapsed time
    0x08: (0x80, b""),                  # shipment low-power state
    0x21: (0xA0, bytes.fromhex("0100ff0008001b01") + bytes(25) + b"\xc8"),
    0x22: (0x80, b""),                  # NFC/IR state
    0x30: (0x80, b""),                  # player lights
    0x38: (0x80, b""),                  # home button light
    0x40: (0x80, b""),                  # motion sensor on/off
    0x41: (0x80, b""),                  # motion sensitivity; macOS repeats it until answered
    0x48: (0x82, b""),                  # vibration on/off
}


class ProController:
    def __init__(self, address: str, body: bytes = b"\x82\x82\x82",
                 buttons: bytes = b"\x0f\x0f\x0f", log=lambda text: None):
        self.address = bytes.fromhex(address.replace(":", ""))
        self.flash = _flash(body, buttons)
        self.log = log
        self.pressed: set[str] = set()
        self.left = (0.0, 0.0)
        self.right = (0.0, 0.0)
        self.identified = False         # console has asked what we are
        self.asked = False              # host has sent any subcommand at all
        self.simple = False             # host is a computer, see simple_report
        self.imu = False
        self.vibration = False
        self.player: int | None = None
        self._start = time.monotonic()

    @property
    def ready(self) -> bool:
        """The console has finished setting us up and assigned a player slot."""
        return self.vibration and self.player is not None

    @property
    def active(self) -> bool:
        return bool(self.pressed) or self.left != (0.0, 0.0) or self.right != (0.0, 0.0)

    def set_input(self, pressed, left, right) -> None:
        self.pressed, self.left, self.right = set(pressed), left, right

    def _base(self, report_id: int) -> bytearray:
        r = bytearray(REPORT_SIZE)
        r[0], r[1] = 0xA1, report_id
        r[2] = int((time.monotonic() - self._start) * 200) & 0xFF   # ~5ms ticks
        if self.identified:
            r[3] = 0x90                 # full battery, Pro Controller
            for name in self.pressed:
                index, bit = BUTTONS[name]
                r[index] |= bit
            r[7:10] = encode_stick(*self.left, L_CENTRE, L_MIN, L_MAX)
            r[10:13] = encode_stick(*self.right, R_CENTRE, R_MIN, R_MAX)
            r[13] = 0xB0
        return r

    def simple_report(self) -> bytes:
        """Plain gamepad report, as described by the SDP record's descriptor.

        Consoles ask for the full report. Computers with no Pro Controller
        driver never ask for anything, and this is the only one they can read.
        """
        held = self.pressed
        buttons = sum(SIMPLE_BUTTONS.get(name, 0) for name in held)
        hat = HAT.get((("RIGHT" in held) - ("LEFT" in held),
                       ("DOWN" in held) - ("UP" in held)), 8)
        axes = (self.left[0], -self.left[1], self.right[0], -self.right[1])
        raw = b"".join(round((max(-1.0, min(1.0, a)) + 1) * 32767.5).to_bytes(2, "little")
                       for a in axes)
        return b"\xa1\x3f" + buttons.to_bytes(2, "little") + bytes([hat]) + raw

    def input_report(self) -> bytes:
        if self.simple and not self.asked:
            return self.simple_report()
        r = self._base(0x30)
        if self.imu:
            r[14:50] = _IMU_REST
        return bytes(r)

    def read_flash(self, address: int, length: int) -> bytes:
        out = bytearray(b"\xff" * length)
        for start, data in self.flash.items():
            for i, value in enumerate(data):
                if 0 <= start + i - address < length:
                    out[start + i - address] = value
        return bytes(out)

    def handle(self, data: bytes) -> bytes | None:
        """Answer one packet from the console, or None if it needs no answer."""
        # 0xA2 0x01: output report with a subcommand. 0x10 is rumble only.
        if len(data) < 12 or data[0] != 0xA2 or data[1] != 0x01:
            return None
        command, args = data[11], data[12:]
        self.asked = True

        if command == 0x02:
            self.identified = True
            ack = 0x82
            # firmware 3.139, Pro Controller, our address, colours in flash
            reply = b"\x03\x8b\x03\x02" + self.address + b"\x01\x01"
        elif command == 0x10 and len(args) >= 5:
            address, length = int.from_bytes(args[:4], "little"), min(args[4], 0x1D)
            ack = 0x90
            reply = args[:4] + bytes([length]) + self.read_flash(address, length)
        elif command in _SIMPLE_REPLIES:
            ack, reply = _SIMPLE_REPLIES[command]
            first = args[0] if args else 0
            if command == 0x40:
                self.imu = bool(first)
            elif command == 0x48:
                self.vibration = True
            elif command == 0x30:
                lights = (first & 0x0F) or (first >> 4)
                if lights:
                    self.player = {1: 1, 3: 2, 7: 3, 15: 4}.get(lights, 1)
        else:
            # NXBT found that refusing unknown subcommands makes the console
            # repeat them forever, while staying silent does not.
            self.log(f"ignored unknown subcommand 0x{command:02x}")
            return None

        self.log(f"subcommand 0x{command:02x} {args[:5].hex()}")
        r = self._base(0x21)
        r[14], r[15] = ack, command
        r[16:16 + len(reply)] = reply
        return bytes(r)
