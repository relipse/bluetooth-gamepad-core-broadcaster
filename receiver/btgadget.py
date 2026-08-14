"""Present this Linux machine to other devices as a real Bluetooth gamepad.

This is the piece no other platform can provide. macOS, Windows and iOS all
refuse to let software act as a Bluetooth HID peripheral; BlueZ allows it, so a
Linux box can be the thing that pairs with a Mac, a PC, a phone or a TV and is
accepted as an ordinary controller — no receiver software on the other end.

    sudo python3 receiver.py --as-bluetooth

Feed it from anywhere: the iOS app, the desktop broadcaster, or controllers
plugged into this same machine. Whatever arrives on the wire comes out as HID.

HOW IT WORKS
    Bluetooth HID runs over two L2CAP channels — PSM 17 for control, PSM 19 for
    interrupt (where input reports flow). A device advertises what it is through
    an SDP record containing a HID report descriptor. Register the record, listen
    on both channels, and a host cannot tell this from a plastic controller.

SETUP — required, and it will not work without these
    1. BlueZ grabs those PSMs for its own input plugin, so it must be disabled:

           sudo systemctl edit bluetooth.service
           # add:
           [Service]
           ExecStart=
           ExecStart=/usr/libexec/bluetooth/bluetoothd -P input
           # (path may be /usr/lib/bluetooth/bluetoothd on Debian/Ubuntu)
           sudo systemctl daemon-reload && sudo systemctl restart bluetooth

    2. The adapter must present itself as a peripheral, or hosts will not offer
       to pair with it as a controller. This is done at runtime below.

    3. Run as root. Raw L2CAP sockets and adapter reconfiguration need it.

WHY A SEPARATE ADAPTER HELPS
    One radio can pair controllers *and* impersonate one, but the two roles
    fight. If you have a USB dongle, dedicate it here with --bt-adapter hci1 and
    leave the built-in radio free for the controllers.

UNTESTED
    Written against the BlueZ D-Bus and L2CAP APIs but never run — there is no
    Linux machine in the loop here. Expect to debug it.
"""

from __future__ import annotations

import socket
import struct
import subprocess
import threading
import time

# HID over L2CAP. Fixed by the Bluetooth HID specification.
PSM_CONTROL = 17
PSM_INTERRUPT = 19

# Transaction header for a DATA message carrying an INPUT report.
HIDP_DATA_INPUT = 0xA1
REPORT_ID = 1

# Same layout as the macOS vpad helper, so both ends of the project describe an
# identical device: 4 axes, 2 triggers, a hat, 15 buttons.
REPORT_DESCRIPTOR = bytes([
    0x05, 0x01,        # Usage Page (Generic Desktop)
    0x09, 0x05,        # Usage (Game Pad)
    0xA1, 0x01,        # Collection (Application)
    0x85, REPORT_ID,   #   Report ID
    0x09, 0x01,        #   Usage (Pointer)
    0xA1, 0x00,        #   Collection (Physical)
    0x09, 0x30,        #     Usage (X)
    0x09, 0x31,        #     Usage (Y)
    0x09, 0x33,        #     Usage (Rx)
    0x09, 0x34,        #     Usage (Ry)
    0x16, 0x01, 0x80,  #     Logical Minimum (-32767)
    0x26, 0xFF, 0x7F,  #     Logical Maximum (32767)
    0x75, 0x10,        #     Report Size (16)
    0x95, 0x04,        #     Report Count (4)
    0x81, 0x02,        #     Input (Data,Var,Abs)
    0xC0,              #   End Collection
    0x09, 0x32,        #   Usage (Z)  - left trigger
    0x09, 0x35,        #   Usage (Rz) - right trigger
    0x15, 0x00,
    0x26, 0xFF, 0x00,
    0x75, 0x08,
    0x95, 0x02,
    0x81, 0x02,
    0x05, 0x01,
    0x09, 0x39,        #   Usage (Hat switch)
    0x15, 0x00, 0x25, 0x07,
    0x35, 0x00, 0x46, 0x3B, 0x01,
    0x65, 0x14,
    0x75, 0x04, 0x95, 0x01,
    0x81, 0x42,        #   Input (Data,Var,Abs,Null State)
    0x65, 0x00,
    0x75, 0x04, 0x95, 0x01,
    0x81, 0x03,        #   Input (Const) - pad hat to a byte
    0x05, 0x09,        #   Usage Page (Button)
    0x19, 0x01, 0x29, 0x0F,
    0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x0F,
    0x81, 0x02,        #   15 buttons
    0x75, 0x01, 0x95, 0x01,
    0x81, 0x03,        #   Input (Const) - pad to two bytes
    0xC0,
])

REPORT = struct.Struct("<BhhhhBBBH")   # id, X, Y, Rx, Ry, Z, Rz, hat, buttons

# Wire bit -> HID button number. The d-pad is absent: it travels as a hat.
HID_BUTTON = {0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: 7, 7: 8, 8: 9, 9: 10, 14: 11}

# (up, right, down, left) -> hat value. 0x0F is centred.
HAT = {
    (1, 0, 0, 0): 0, (1, 1, 0, 0): 1, (0, 1, 0, 0): 2, (0, 1, 1, 0): 3,
    (0, 0, 1, 0): 4, (0, 0, 1, 1): 5, (0, 0, 0, 1): 6, (1, 0, 0, 1): 7,
}


def _sdp_record(name: str) -> str:
    """Minimal HID service record. The descriptor is embedded verbatim; hosts
    read it to learn what buttons and axes this device claims to have."""
    descriptor_hex = REPORT_DESCRIPTOR.hex()
    return f"""<?xml version="1.0" encoding="UTF-8" ?>
<record>
  <attribute id="0x0001">
    <sequence><uuid value="0x1124" /></sequence>
  </attribute>
  <attribute id="0x0004">
    <sequence>
      <sequence><uuid value="0x0100" /><uint16 value="0x0011" /></sequence>
      <sequence><uuid value="0x0011" /></sequence>
    </sequence>
  </attribute>
  <attribute id="0x0005">
    <sequence><uuid value="0x1002" /></sequence>
  </attribute>
  <attribute id="0x0006">
    <sequence><uint16 value="0x656e" /><uint16 value="0x006a" /><uint16 value="0x0100" /></sequence>
  </attribute>
  <attribute id="0x0009">
    <sequence>
      <sequence><uuid value="0x1124" /><uint16 value="0x0100" /></sequence>
    </sequence>
  </attribute>
  <attribute id="0x000d">
    <sequence>
      <sequence>
        <sequence><uuid value="0x0100" /><uint16 value="0x0013" /></sequence>
        <sequence><uuid value="0x0011" /></sequence>
      </sequence>
    </sequence>
  </attribute>
  <attribute id="0x0100"><text value="{name}" /></attribute>
  <attribute id="0x0101"><text value="Bluetooth Gamepad Core Broadcaster" /></attribute>
  <attribute id="0x0102"><text value="BTGC" /></attribute>
  <attribute id="0x0200"><uint16 value="0x0100" /></attribute>
  <attribute id="0x0201"><uint16 value="0x0111" /></attribute>
  <attribute id="0x0202"><uint8 value="0x40" /></attribute>
  <attribute id="0x0203"><uint8 value="0x00" /></attribute>
  <attribute id="0x0204"><boolean value="false" /></attribute>
  <attribute id="0x0205"><boolean value="true" /></attribute>
  <attribute id="0x0206">
    <sequence>
      <sequence>
        <uint8 value="0x22" />
        <text encoding="hex" value="{descriptor_hex}" />
      </sequence>
    </sequence>
  </attribute>
  <attribute id="0x0207">
    <sequence>
      <sequence><uint16 value="0x0409" /><uint16 value="0x0100" /></sequence>
    </sequence>
  </attribute>
  <attribute id="0x020b"><uint16 value="0x0100" /></attribute>
  <attribute id="0x020c"><uint16 value="0x0c80" /></attribute>
  <attribute id="0x020d"><boolean value="true" /></attribute>
  <attribute id="0x020e"><boolean value="false" /></attribute>
</record>
"""


class BluetoothGamepad:
    """A Bluetooth HID gamepad other devices can pair with."""

    def __init__(self, adapter: str = "hci0", name: str = "BTGC Gamepad"):
        self.adapter = adapter
        self.name = name
        self._interrupt: socket.socket | None = None
        self._control: socket.socket | None = None
        self._listeners: list[socket.socket] = []
        self._thread: threading.Thread | None = None
        self._running = False

    # -- adapter setup ------------------------------------------------------

    def _configure_adapter(self) -> None:
        """Announce this radio as a gamepad, not a computer.

        The class-of-device is what makes a host offer to pair with it as a
        controller. Left as 'Computer', phones and consoles will either ignore
        it or try to pair it as a keyboard.
        """
        # 0x002508 = peripheral / gamepad, limited discoverable.
        for args in (
            ["hciconfig", self.adapter, "up"],
            ["hciconfig", self.adapter, "class", "0x002508"],
            ["hciconfig", self.adapter, "name", self.name],
            ["hciconfig", self.adapter, "piscan"],   # discoverable + connectable
        ):
            subprocess.run(args, check=False, capture_output=True)

    def _register_profile(self) -> None:
        """Publish the SDP record so hosts know what this device is."""
        try:
            import dbus
        except ImportError as exc:
            raise RuntimeError(
                "needs the D-Bus bindings:  sudo apt install python3-dbus"
            ) from exc

        bus = dbus.SystemBus()
        manager = dbus.Interface(
            bus.get_object("org.bluez", "/org/bluez"), "org.bluez.ProfileManager1"
        )
        opts = {
            "ServiceRecord": _sdp_record(self.name),
            "Role": "server",
            "RequireAuthentication": False,
            "RequireAuthorization": False,
            "AutoConnect": True,
        }
        # 0x1124 is HumanInterfaceDeviceService.
        manager.RegisterProfile("/org/bluez/btgc", "00001124-0000-1000-8000-00805f9b34fb", opts)

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        self._configure_adapter()
        self._register_profile()

        for psm in (PSM_CONTROL, PSM_INTERRUPT):
            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("", psm))
            except OSError as exc:
                raise RuntimeError(
                    f"cannot bind L2CAP PSM {psm}: {exc}\n"
                    "BlueZ's input plugin is almost certainly holding it — start "
                    "bluetoothd with '-P input'. See the notes at the top of this file."
                ) from exc
            sock.listen(1)
            self._listeners.append(sock)

        self._running = True
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        print(f"advertising as '{self.name}' on {self.adapter} — pair from the other device")

    def _accept_loop(self) -> None:
        control_listener, interrupt_listener = self._listeners
        while self._running:
            try:
                control, addr = control_listener.accept()
                interrupt, _ = interrupt_listener.accept()
            except OSError:
                return
            self._control, self._interrupt = control, interrupt
            print(f"host connected: {addr[0]}")

    def stop(self) -> None:
        self._running = False
        for sock in (self._interrupt, self._control, *self._listeners):
            if sock:
                try:
                    sock.close()
                except OSError:
                    pass

    @property
    def connected(self) -> bool:
        return self._interrupt is not None

    # -- input --------------------------------------------------------------

    def send(self, buttons: int, lx: int, ly: int, rx: int, ry: int,
             lt: int, rt: int) -> None:
        if self._interrupt is None:
            return

        hid_buttons = 0
        for bit, number in HID_BUTTON.items():
            if buttons & (1 << bit):
                hid_buttons |= 1 << (number - 1)

        direction = (
            int(bool(buttons & (1 << 10))), int(bool(buttons & (1 << 13))),
            int(bool(buttons & (1 << 11))), int(bool(buttons & (1 << 12))),
        )
        hat = HAT.get(direction, 0x0F)

        # HID gamepads use +Y down, the opposite of the wire format. -32768 has
        # no positive counterpart in int16, so clamp before negating.
        payload = REPORT.pack(
            REPORT_ID,
            max(-32767, lx), -max(-32767, ly),
            max(-32767, rx), -max(-32767, ry),
            lt, rt, hat, hid_buttons,
        )
        try:
            self._interrupt.send(bytes([HIDP_DATA_INPUT]) + payload)
        except OSError:
            print("host disconnected")
            self._interrupt = None
