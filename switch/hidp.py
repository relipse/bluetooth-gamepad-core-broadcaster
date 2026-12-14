"""Hand a gamepad that connected to one of our sockets to the kernel.

A radio that broadcasts a controller has its HID channels taken by us, so BlueZ
never sees a gamepad coming back to the same radio. The kernel can drive one
given its two open channels and the HID descriptor, which BlueZ stored when the
gamepad was paired.
"""

from __future__ import annotations

import configparser
import ctypes
import fcntl
import socket
import struct
from pathlib import Path

HIDPCONNADD = 0x400448C8
BTPROTO_HIDP = 6
SOL_BLUETOOTH, BT_SECURITY, SECURITY_MEDIUM = 274, 4, 2


def sdp_elements(data: bytes) -> list:
    """Decode SDP data elements: numbers as int, sequences as list, the rest as bytes."""
    found, i = [], 0
    while i < len(data):
        kind, size = data[i] >> 3, data[i] & 7
        i += 1
        if kind == 0:
            length = 0
        elif size < 5:
            length = 1 << size
        else:
            width = 1 << (size - 5)
            length = int.from_bytes(data[i:i + width], "big")
            i += width
        body = data[i:i + length]
        if len(body) < length:
            raise ValueError("truncated SDP record")
        i += length
        found.append(sdp_elements(body) if kind in (6, 7)
                     else int.from_bytes(body, "big") if kind in (1, 3) else body)
    return found


def hid_descriptor(record: bytes) -> bytes | None:
    """The report descriptor in a HID service record, if it is one."""
    items = sdp_elements(record)[0]
    attributes = dict(zip(items[::2], items[1::2]))
    for entry in attributes.get(0x0206, []):
        if entry[0] == 0x22:
            return entry[1]
    return None


def stored_descriptor(adapter: str, device: str) -> bytes | None:
    cache = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cache.read_string(Path("/var/lib/bluetooth", adapter, "cache", device).read_text())
        records = cache["ServiceRecords"].values()
    except (OSError, KeyError, configparser.Error):
        return None
    for record in records:
        try:
            descriptor = hid_descriptor(bytes.fromhex(record))
        except (ValueError, IndexError, TypeError):
            continue
        if descriptor:
            return descriptor
    return None


class Refused:
    """Gives a PlayStation controller a second chance on its other connection.

    Linux refuses the cable while the same controller is on Bluetooth, and the other
    way round, and does not try again when the first connection ends. The controller
    is then plugged in but dead.
    """

    def __init__(self, hid: Path = Path("/sys/bus/hid")):
        self.hid = hid
        self.before: set[str] = set()

    def retry(self) -> list[str]:
        """Call now and then. Acts only when a device has come or gone."""
        devices = {path.name: path for path in (self.hid / "devices").glob("*:054C:*")}
        if devices.keys() == self.before:
            return []
        self.before = set(devices)
        woken = []
        for name, path in devices.items():
            if not (path / "driver").exists():
                try:
                    (self.hid / "drivers_probe").write_text(name)
                except OSError:
                    continue
                if (path / "driver").exists():
                    woken.append(name)
        return woken


def attach(control: socket.socket, interrupt: socket.socket, descriptor: bytes, name: str,
           vendor: int, product: int, version: int) -> None:
    """Make the kernel drive a connected gamepad. It keeps its own hold on the sockets."""
    # As BlueZ does: no input over a link that the stored key does not protect.
    control.setsockopt(SOL_BLUETOOTH, BT_SECURITY, struct.pack("BB", SECURITY_MEDIUM, 0))
    data = ctypes.create_string_buffer(descriptor, len(descriptor))
    request = struct.pack("iiHHPBBHHHII128s", control.fileno(), interrupt.fileno(), 0x0111,
                          len(descriptor), ctypes.addressof(data), 0, 0x08,
                          vendor, product, version, 0, 0, name.encode()[:127])
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, BTPROTO_HIDP) as hidp:
        fcntl.ioctl(hidp, HIDPCONNADD, request)
