"""Notice controllers on a cable that give no input, and try to start them.

Works from USB itself, so that a controller Linux has no driver running for is
still seen. One that only charges does not appear on USB, and cannot be.
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from dongle import read

SYS = Path("/sys")
XBOX = {("ff", "5d", "01"), ("ff", "47", "d0")}     # interfaces of the Xbox 360 and One kind
MAKERS = {"057e", "2dc8"}               # Nintendo and 8BitDo make only controllers
NAMES = re.compile(r"game ?pad|joystick|joypad|game controller|^wireless controller|dualsense", re.I)
DRIVERS = {"054c": ("hid_playstation", "hid_sony"), "057e": ("hid_nintendo",)}
PATIENCE = 4.0                          # seconds a controller may take to start by itself
# While this is 1, Linux gives every HID device its plain driver.
PLAIN = "module/hid/parameters/ignore_special_drivers"


def modprobe(name: str) -> None:
    subprocess.run(["modprobe", "-q", name], capture_output=True)


def write(path: Path, text: str) -> None:
    try:
        path.write_text(text)
    except OSError:
        pass                            # refused, or gone; the tab stays


class Wired:
    def __init__(self, log, sys: Path = SYS, load=modprobe):
        self.log, self.sys, self.load = log, sys, load
        self.seen: dict[str, float] = {}    # each plugging in -> when
        self.tried: set[str] = set()
        self.first = True

    def _parts(self, usb: Path) -> list[Path]:
        return sorted(usb.glob(f"{usb.name}:*"))

    def _hids(self, usb: Path) -> list[Path]:
        return [hid.parent for part in self._parts(usb) for hid in part.glob("*/report_descriptor")]

    def _is_xbox(self, part: Path) -> bool:
        return tuple(read(part / f"bInterface{end}")
                     for end in ("Class", "SubClass", "Protocol")) in XBOX

    def _is_controller(self, usb: Path) -> bool:
        if read(usb / "idVendor") in MAKERS or NAMES.search(read(usb / "product")):
            return True
        for hid in self._hids(usb):
            try:
                if (hid / "report_descriptor").read_bytes()[:4] in (
                        b"\x05\x01\x09\x05", b"\x05\x01\x09\x04"):      # gamepad, joystick
                    return True
            except OSError:
                pass
        return any(self._is_xbox(part) for part in self._parts(usb))

    def check(self, pads: dict[str, tuple[str, bool]], others: set[str]) -> list[dict]:
        """Controllers on a cable without input.

        `pads` has the working gamepads: device path -> USB id, on Bluetooth.
        `others` are the device paths of keyboards and mice.
        """
        now, dead, present = time.monotonic(), [], set()
        nodes = [(path.name, path.resolve()) for path in (self.sys / "class/input").glob("event*")]
        for usb in sorted((self.sys / "bus/usb/devices").glob("*")):
            vendor, product = read(usb / "idVendor"), read(usb / "idProduct")
            if not vendor or read(usb / "bDeviceClass") == "09":        # a hub
                continue
            plug = f"{usb.name}/{read(usb / 'devnum')}"
            present.add(plug)
            name = read(usb / "product") or "USB controller"
            profile = f"{vendor}:{product}"
            controller = self._is_controller(usb)
            if plug not in self.seen:
                self.seen[plug] = now
                if controller or not self.first:
                    self.log(f"on USB: {name} ({profile})")
            if not controller:
                continue
            real = usb.resolve()
            own = {f"/dev/input/{node}" for node, path in nodes if real in path.parents}
            if own & (pads.keys() | others) or now - self.seen[plug] < PATIENCE:
                continue
            refused = [hid for hid in self._hids(usb) if not (hid / "driver").exists()]
            # Linux turns a PlayStation controller's cable away while the same one is on
            # Bluetooth, where it plays. But it may be another of the same model.
            twin = vendor == "054c" and bool(refused) and any(
                wireless and at.startswith(profile) for at, wireless in pads.values())
            if plug not in self.tried:
                self.tried.add(plug)
                self.log(f"{name} gives no input" + (
                    "; it may be one that plays over Bluetooth" if twin else
                    "; trying to start it"))
                if not twin:
                    self._start(usb, vendor, product, refused)
            dead.append({"id": f"usb/{usb.name}", "name": name, "model": name,
                         "profile": profile, "problem": usb.name, "twin": twin})
        for plug in self.seen.keys() - present:
            del self.seen[plug]
            self.tried.discard(plug)
        self.first = False
        return dead

    def _start(self, usb: Path, vendor: str, product: str, refused: list[Path]) -> None:
        for driver in DRIVERS.get(vendor, ()):
            self.load(driver)
        bus = self.sys / "bus/usb"
        for part in self._parts(usb):
            if (part / "driver").exists():
                continue
            if self._is_xbox(part):
                self.load("xpad")
                if not (part / "driver").exists():
                    # Newer than this Linux. The driver can still work out its kind.
                    write(bus / "drivers/xpad/new_id", f"{vendor} {product}")
            else:
                write(bus / "drivers_probe", part.name)
        for hid in refused:
            if not (hid / "driver").exists():
                write(self.sys / "bus/hid/drivers_probe", hid.name)
        self._plain([hid for hid in self._hids(usb) if not (hid / "driver").exists()])

    def _plain(self, stuck: list[Path]) -> None:
        """Last resort: the plain HID driver. Clones of PlayStation and Nintendo
        controllers often fail the checks of their proper driver, and then give
        nothing at all; the plain one reads their buttons all the same."""
        switch = self.sys / PLAIN
        if not stuck or not switch.exists():
            return
        try:
            before = switch.read_text().strip()
        except OSError:
            return
        write(switch, "1")
        try:
            for hid in stuck:
                write(self.sys / "bus/hid/drivers_probe", hid.name)
        finally:
            write(switch, before or "0")
        if any((hid / "driver").exists() for hid in stuck):
            self.log("started it with Linux's plain controller driver")

    def start_plain(self, name: str) -> None:
        """At the user's word: start a controller with the plain driver."""
        if re.fullmatch(r"\d+-[\d.]+", name):
            usb = self.sys / "bus/usb/devices" / name
            self._plain([hid for hid in self._hids(usb) if not (hid / "driver").exists()])

    def replug(self, name: str) -> None:
        """As if the cable were pulled out and put back."""
        if not re.fullmatch(r"\d+-[\d.]+", name):
            return
        switch = self.sys / "bus/usb/devices" / name / "authorized"
        if switch.exists():
            self.log("starting a USB controller again")
            write(switch, "0")
            time.sleep(1)
            write(switch, "1")
            self.seen = {plug: at for plug, at in self.seen.items()
                         if not plug.startswith(f"{name}/")}
            self.tried = {plug for plug in self.tried if not plug.startswith(f"{name}/")}
