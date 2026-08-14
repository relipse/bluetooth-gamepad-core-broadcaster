"""Wire format and the transport-independent half of a receiver.

Wi-Fi and Bluetooth deliver the same 20 bytes, so decoding, stale-packet
rejection, liveness and stats all live here. A transport's only job is to hand
whole frames to `PadRouter.feed`. See ../PROTOCOL.md.

Protocol v2 adds a controller index in the high nibble of the flags byte, so a
broadcaster with several pads attached can drive several virtual pads on each
receiver. The packet stays 20 bytes; v1 frames are still accepted and treated
as pad 0, which is what the iOS app sends.
"""

from __future__ import annotations

import struct
import time

MAGIC = 0x4250
VERSION = 2
ACCEPTED_VERSIONS = (1, 2)
PACKET = struct.Struct("<HBBIHhhhhBB")

FLAG_KEEPALIVE = 0x01
PAD_INDEX_SHIFT = 4          # flags bits 4-7
MAX_PADS = 16                # what four bits can express

# Custom GATT service. Not HID: iOS refuses to advertise the HID-over-GATT
# service (0x1812), so the phone can never be a standard Bluetooth gamepad.
BLE_SERVICE_UUID = "6e5b0001-9c3a-4b7e-9e2f-1d8a4c6b0e11"
BLE_INPUT_CHAR_UUID = "6e5b0002-9c3a-4b7e-9e2f-1d8a4c6b0e11"
BLE_NAME_PREFIX = "BTGC"

# Wire bit -> name, using DualShock labels since that is the pad in use.
BUTTON_NAMES = [
    "Cross", "Circle", "Square", "Triangle",
    "L1", "R1",
    "Share", "Options",
    "L3", "R3",
    "Up", "Down", "Left", "Right",
    "PS",
]


def describe(buttons: int) -> str:
    pressed = [n for i, n in enumerate(BUTTON_NAMES) if buttons & (1 << i)]
    return " + ".join(pressed) if pressed else "(none)"


def pack(pad: int, seq: int, buttons: int, lx: int, ly: int, rx: int, ry: int,
         lt: int, rt: int, keepalive: bool = False) -> bytes:
    flags = (FLAG_KEEPALIVE if keepalive else 0) | ((pad & 0x0F) << PAD_INDEX_SHIFT)
    return PACKET.pack(
        MAGIC, VERSION, flags, seq & 0xFFFFFFFF, buttons & 0xFFFF,
        max(-32767, min(32767, lx)), max(-32767, min(32767, ly)),
        max(-32767, min(32767, rx)), max(-32767, min(32767, ry)),
        max(0, min(255, lt)), max(0, min(255, rt)),
    )


def is_newer(seq: int, last: int) -> bool:
    """True if seq is ahead of last, tolerating u32 wraparound."""
    return 0 < ((seq - last) & 0xFFFFFFFF) <= 0x80000000


class _PadState:
    """Per-controller state. Sequence numbers and liveness are tracked per pad
    because each one is an independent stream that can stall on its own."""

    def __init__(self, backend):
        self.backend = backend
        self.last_seq = 0
        self.have_seq = False
        self.last_at = 0.0
        self.connected = False
        self.packets = 0
        self.last_buttons: int | None = None


class PadRouter:
    """Turns a stream of frames into one virtual gamepad per controller index."""

    def __init__(self, make_backend, timeout: float = 0.25, verbose: bool = False,
                 max_pads: int = 4):
        self.make_backend = make_backend
        self.timeout = timeout
        self.verbose = verbose
        self.max_pads = max_pads
        self.dropped = 0
        self.pads: dict[int, _PadState] = {}

    @property
    def packets(self) -> int:
        return sum(p.packets for p in self.pads.values())

    def _pad(self, index: int) -> _PadState | None:
        if index in self.pads:
            return self.pads[index]
        if len(self.pads) >= self.max_pads:
            return None
        # Created on first sight rather than up front: a receiver should not
        # publish four idle virtual gamepads to the OS when only one is in use.
        backend = self.make_backend(index)
        if backend is None:
            return None
        self.pads[index] = _PadState(backend)
        print(f"pad {index}: {backend.name}")
        return self.pads[index]

    def feed(self, data: bytes, source: str = "phone") -> bool:
        if len(data) != PACKET.size:
            self.dropped += 1
            return False

        magic, version, flags, seq, buttons, lx, ly, rx, ry, lt, rt = PACKET.unpack(data)
        if magic != MAGIC or version not in ACCEPTED_VERSIONS:
            self.dropped += 1
            return False

        # v1 has no index field; those frames are always pad 0.
        index = 0 if version == 1 else (flags >> PAD_INDEX_SHIFT) & 0x0F

        state = self._pad(index)
        if state is None:
            self.dropped += 1
            return False

        if state.have_seq and not is_newer(seq, state.last_seq):
            self.dropped += 1
            return False
        state.last_seq = seq
        state.have_seq = True

        if not state.connected:
            print(f"pad {index} connected via {source}")
            state.connected = True

        state.last_at = time.monotonic()
        state.packets += 1
        state.backend.apply(buttons, lx, ly, rx, ry, lt, rt)

        if self.verbose and buttons != state.last_buttons:
            state.last_buttons = buttons
            print(f"  pad {index} buttons: {describe(buttons)}")

        if self.verbose and state.packets % 200 == 0:
            print(
                f"pad {index} pkts={state.packets} dropped={self.dropped} "
                f"L=({lx:6d},{ly:6d}) R=({rx:6d},{ry:6d}) "
                f"T=({lt:3d},{rt:3d}) btn={buttons:015b}"
            )
        return True

    def check_liveness(self) -> None:
        """Zero any pad that has gone quiet, so a dropped link cannot leave a
        stick jammed or a trigger held down."""
        now = time.monotonic()
        for index, state in self.pads.items():
            if not state.connected:
                continue
            if now - state.last_at > self.timeout:
                print(f"pad {index} went quiet; zeroing")
                state.backend.neutral()
                state.connected = False
                state.have_seq = False

    def close(self) -> None:
        for state in self.pads.values():
            state.backend.close()
