"""Find USB Bluetooth dongles, and say in plain words how each is doing.

Looks at USB itself, not just at Bluetooth, so that a dongle that is plugged in
but did not start can be told from no dongle at all.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

DONGLES = {("0a5c", "21e8")}            # Kinivo BTD-400
BLUETOOTH = ("e0", "01", "01")          # USB class, subclass and protocol
USB = Path("/sys/bus/usb/devices")


def read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def is_dongle(usb: Path) -> bool:
    """Whether a USB device is one you can pull out, not part of the computer."""
    return (read(usb / "removable") == "removable"
            or (read(usb / "idVendor"), read(usb / "idProduct")) in DONGLES)


def plug(usb: Path) -> str:
    """Changes each time a device is plugged in."""
    return f"{read(usb / 'busnum')}-{read(usb / 'devnum')}"


def _is_bluetooth(usb: Path) -> bool:
    if (read(usb / "idVendor"), read(usb / "idProduct")) in DONGLES:
        return True
    places = [(usb, "bDevice")] + [(part, "bInterface") for part in usb.glob("*:*")]
    return any(tuple(read(path / f"{start}{end}") for end in ("Class", "SubClass", "Protocol"))
               == BLUETOOTH for path, start in places)


def _radio(name: str) -> str:
    try:
        return subprocess.run(["hciconfig", name], capture_output=True, text=True,
                              timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def find(usb: Path = USB, radio=_radio) -> list[dict]:
    """Each dongle's address and status: dead, off, on, or visible.

    "visible" is the radio's own word that it is announcing itself over the air.
    """
    found = []
    for path in sorted(usb.glob("*")):
        if ":" in path.name or not is_dongle(path):
            continue
        radios = sorted(path.glob("*/bluetooth/hci*"))
        if not radios and not _is_bluetooth(path):
            continue
        text = radio(radios[0].name) if radios else ""
        address = re.search(r"BD Address: (\S+)", text)
        flags = text.split()
        if not address or address.group(1) == "00:00:00:00:00:00":
            status = "dead"
        elif "UP" not in flags:
            status = "off"
        else:
            status = "visible" if "ISCAN" in flags else "on"
        found.append({"address": address.group(1) if address else "", "status": status})
    return found


def describe(dongles: list[dict], outputs: list[dict]) -> list[tuple[str, str]]:
    """(level, sentence) for each dongle. Levels: missing, bad, wait, good."""
    if not dongles:
        return [("missing", "No USB Bluetooth dongle found. Plug in one like this.")]
    lines = []
    for i, dongle in enumerate(dongles):
        name = f"USB dongle {i + 1}" if len(dongles) > 1 else "USB dongle"
        output = next((o for o in outputs if o["address"] == dongle["address"]), None)
        state = output["state"] if output else "off"
        if dongle["address"] and dongle["address"] in {d["address"] for d in dongles[:i]}:
            line = ("bad", "has the same address as another one, so only one of them can play. "
                           "Use a different make.")
        elif dongle["status"] == "dead":
            line = ("bad", "is plugged in but not working. Unplug it, then try another USB port.")
        elif dongle["status"] == "off":
            line = ("wait", "is plugged in, but its radio is off.")
        elif state == "ready":
            line = ("good", f"is working and connected to {output['host']}.")
        elif state == "setup":
            line = ("wait", f"is working. Connecting to {output['host']}…")
        elif state == "waiting" and dongle["status"] == "visible":
            line = ("good", "is working and sending its signal.")
        elif state == "waiting":
            line = ("wait", "is working, but not sending its signal yet.")
        else:
            line = ("wait", "is working. It sends its signal once you broadcast.")
        lines.append((line[0], f"{name} {line[1]}"))
    return lines
