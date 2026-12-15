"""What Linux sees of controllers and dongles, for a message asking for help.

Leaves out serial numbers and Bluetooth addresses.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from version import VERSION

ADDRESS = re.compile(r"\b[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}\b")
MODULES = ("hid_playstation", "hid_sony", "hid_nintendo", "xpad", "hid_generic", "btusb", "uhid")


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _driver(path: Path) -> str:
    link = path / "driver"
    return os.path.basename(os.path.realpath(link)) if link.exists() else "NO DRIVER"


def system(root: Path = Path("/")) -> list[str]:
    release = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', _read(root / "etc/os-release"), re.M))
    loaded = {line.split()[0] for line in _read(root / "proc/modules").splitlines() if line}
    return [f"Controller Hub {VERSION}",
            f"{release.get('PRETTY_NAME', 'Linux')}, kernel {os.uname().release}",
            "drivers loaded: " + (", ".join(m for m in MODULES if m in loaded) or "none of "
                                  + ", ".join(MODULES))]


def inputs(root: Path = Path("/")) -> list[str]:
    lines = []
    for block in _read(root / "proc/bus/input/devices").split("\n\n"):
        name = re.search(r'^N: Name="(.*)"', block, re.M)
        ids = re.search(r"^I: Bus=(\w+) Vendor=(\w+) Product=(\w+)", block, re.M)
        handlers = re.search(r"^H: Handlers=(.*)", block, re.M)
        if name and ids:
            bus = {"0003": "USB", "0005": "Bluetooth", "0006": "virtual", "0011": "built-in"}.get(
                ids[1], ids[1])
            lines.append(f"  {name[1]} ({ids[2]}:{ids[3]}, {bus}) "
                         f"{handlers[1].strip() if handlers else ''}")
    return ["Input devices:", *(lines or ["  none readable"])]


def usb(root: Path = Path("/")) -> list[str]:
    lines = []
    for device in sorted((root / "sys/bus/usb/devices").glob("*")):
        vendor = _read(device / "idVendor")
        if not vendor or _read(device / "bDeviceClass") == "09":     # a hub
            continue
        lines.append(f"  {device.name}: {_read(device / 'product') or '?'} "
                     f"({vendor}:{_read(device / 'idProduct')})")
        for part in sorted(device.glob(f"{device.name}:*")):
            kind = "/".join(_read(part / f"bInterface{end}")
                            for end in ("Class", "SubClass", "Protocol"))
            lines.append(f"    {part.name} {kind}: {_driver(part)}")
            for hid in sorted(part.glob("*/report_descriptor")):
                lines.append(f"      HID {hid.parent.name}: {_driver(hid.parent)}")
    return ["USB devices:", *(lines or ["  none readable"])]


def build(log: str, root: Path = Path("/")) -> str:
    recent = log.strip().splitlines()[-150:]
    text = "\n".join([*system(root), "", *inputs(root), "", *usb(root), "",
                      "What has happened so far:", *recent])
    return ADDRESS.sub("xx:xx:xx:xx:xx:xx", text)
