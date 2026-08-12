"""Wire format and the transport-independent half of a receiver.

Wi-Fi and Bluetooth deliver the same 20 bytes, so decoding, stale-packet
rejection, liveness and stats all live here. A transport's only job is to hand
whole frames to `PacketSink.feed`. See ../PROTOCOL.md.
"""

from __future__ import annotations

import struct
import time

MAGIC = 0x4250
VERSION = 1
PACKET = struct.Struct("<HBBIHhhhhBB")

# Custom GATT service. Not HID: iOS refuses to advertise the HID-over-GATT
# service (0x1812), so the phone can never be a standard Bluetooth gamepad.
# Our own receiver connects as a central and speaks this instead.
BLE_SERVICE_UUID = "6e5b0001-9c3a-4b7e-9e2f-1d8a4c6b0e11"
BLE_INPUT_CHAR_UUID = "6e5b0002-9c3a-4b7e-9e2f-1d8a4c6b0e11"
BLE_NAME_PREFIX = "BTGC"


def is_newer(seq: int, last: int) -> bool:
    """True if seq is ahead of last, tolerating u32 wraparound."""
    return 0 < ((seq - last) & 0xFFFFFFFF) <= 0x80000000


class PacketSink:
    """Turns a stream of frames into virtual gamepad state."""

    def __init__(self, pad, timeout: float = 0.25, verbose: bool = False):
        self.pad = pad
        self.timeout = timeout
        self.verbose = verbose
        self.packets = 0
        self.dropped = 0
        self.connected = False
        self._last_seq = 0
        self._have_seq = False
        self._last_at = 0.0

    def feed(self, data: bytes, source: str = "phone") -> bool:
        """Apply one frame. Returns False if it was malformed or stale."""
        if len(data) != PACKET.size:
            self.dropped += 1
            return False

        magic, version, _flags, seq, buttons, lx, ly, rx, ry, lt, rt = PACKET.unpack(data)
        if magic != MAGIC or version != VERSION:
            self.dropped += 1
            return False

        # The first frame of a session sets the baseline; a broadcaster restart
        # resets seq to 0, so accept anything when we have no baseline.
        if self._have_seq and not is_newer(seq, self._last_seq):
            self.dropped += 1
            return False
        self._last_seq = seq
        self._have_seq = True

        if not self.connected:
            print(f"phone connected via {source}")
            self.connected = True

        self._last_at = time.monotonic()
        self.packets += 1
        self.pad.apply(buttons, lx, ly, rx, ry, lt, rt)

        if self.verbose and self.packets % 200 == 0:
            print(
                f"pkts={self.packets} dropped={self.dropped} "
                f"L=({lx:6d},{ly:6d}) R=({rx:6d},{ry:6d}) "
                f"T=({lt:3d},{rt:3d}) btn={buttons:015b}"
            )
        return True

    def check_liveness(self) -> None:
        """Zero the pad after silence, so a dropped link cannot leave a stick
        jammed or a trigger held down."""
        if not self.connected:
            return
        if time.monotonic() - self._last_at > self.timeout:
            print("phone went quiet; zeroing pad")
            self.pad.neutral()
            self.connected = False
            # Fresh baseline so a reconnect with a low seq is accepted.
            self._have_seq = False
