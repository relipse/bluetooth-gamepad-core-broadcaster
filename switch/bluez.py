"""Make one Bluetooth adapter look like a Pro Controller, and put it back after."""

from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

BLUEZ = "org.bluez"
PROPERTIES = "org.freedesktop.DBus.Properties"
AGENT_PATH = "/btgc/agent"
GAMEPAD_CLASS = "0x002508"
DONGLES = {("0a5c", "21e8")}            # Kinivo BTD-400
# In /run, so that even a crash cannot outlive a reboot.
OVERRIDE = Path("/run/systemd/system/bluetooth.service.d/btgc-switch.conf")


def run(*args: str) -> str:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def find_adapter() -> str:
    """The dongle if it is plugged in, whatever number it got this boot."""
    adapters = sorted(p for p in Path("/sys/class/bluetooth").glob("hci*") if ":" not in p.name)
    for path in adapters:
        usb = (path / "device").resolve().parent
        try:
            ids = tuple((usb / f).read_text().strip() for f in ("idVendor", "idProduct"))
        except OSError:
            continue
        if ids in DONGLES:
            return path.name
    if not adapters:
        raise RuntimeError("no Bluetooth adapter found")
    return adapters[0].name


def _restart_bluetooth() -> None:
    run("systemctl", "daemon-reload")
    # Repeated runs would otherwise trip systemd's restart limit.
    subprocess.run(["systemctl", "reset-failed", "bluetooth"], capture_output=True)
    run("systemctl", "restart", "bluetooth")


class _Agent(dbus.service.Object):
    """Approves pairing. A controller has no screen to confirm a code on."""

    @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
    def Release(self): pass

    @dbus.service.method("org.bluez.Agent1", in_signature="os", out_signature="")
    def AuthorizeService(self, device, uuid): pass

    @dbus.service.method("org.bluez.Agent1", in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey): pass

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="")
    def RequestAuthorization(self, device): pass

    @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
    def Cancel(self): pass


class Adapter:
    def __init__(self, name: str):
        self.name = name
        self.path = f"/org/bluez/{name}"
        self._advertising = False

    def open(self) -> None:
        # BlueZ's own plugins hold the two HID channels and advertise the
        # laptop's audio services, neither of which a controller has.
        command = re.search(r"^ExecStart=(.+)$", run("systemctl", "cat", "bluetooth"), re.M)
        daemon = command.group(1).split()[0] if command else "/usr/libexec/bluetooth/bluetoothd"
        OVERRIDE.parent.mkdir(parents=True, exist_ok=True)
        OVERRIDE.write_text(f"[Service]\nExecStart=\nExecStart={daemon} --noplugin=*\n")
        _restart_bluetooth()

        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        dbus.mainloop.glib.threads_init()
        self.bus = dbus.SystemBus()
        self._wait_for_adapter()
        self.address = str(self._get("Address"))

        self._agent = _Agent(self.bus, AGENT_PATH)
        threading.Thread(target=GLib.MainLoop().run, daemon=True).start()
        root = self.bus.get_object(BLUEZ, "/org/bluez")
        self._agents = dbus.Interface(root, "org.bluez.AgentManager1")
        self._agents.RegisterAgent(AGENT_PATH, "NoInputNoOutput")

        self._set("PairableTimeout", dbus.UInt32(0))
        self._set("DiscoverableTimeout", dbus.UInt32(0))
        dbus.Interface(root, "org.bluez.ProfileManager1").RegisterProfile(
            "/btgc/switch", "00001000-0000-1000-8000-00805f9b34fb", {
                "ServiceRecord": (Path(__file__).parent / "sdp.xml").read_text(),
                "Role": "server",
                "RequireAuthentication": False,
                "RequireAuthorization": False,
            })

    def _wait_for_adapter(self) -> None:
        for _ in range(50):
            try:
                self._get("Address")
                return
            except dbus.DBusException:
                time.sleep(0.1)
        raise RuntimeError(f"{self.name} did not come back after restarting Bluetooth")

    def _props(self, path: str):
        return dbus.Interface(self.bus.get_object(BLUEZ, path), PROPERTIES)

    def _get(self, name: str):
        return self._props(self.path).Get("org.bluez.Adapter1", name)

    def _set(self, name: str, value) -> None:
        if isinstance(value, bool):
            value = dbus.Boolean(value)
        self._props(self.path).Set("org.bluez.Adapter1", name, value)

    def advertise(self) -> None:
        self._advertising = True
        self.keep_visible()

    def hide(self) -> None:
        self._advertising = False
        self._set("Discoverable", False)

    def keep_visible(self) -> bool:
        """Called repeatedly while waiting, because other software interferes:

        - Desktop applets (seen with Blueman) react to the Bluetooth service
          restarting by switching every radio off, some seconds later, and may
          claim the role of pairing agent.
        - BlueZ rewrites the device class when discoverability changes, and
          consoles do not list a device whose class is not a gamepad.

        Returns False if the radio is still off and needs another attempt.
        """
        try:
            if not self._get("Powered"):
                subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
                self._set("Powered", True)
            self._set("Alias", "Pro Controller")
            self._set("Pairable", True)
            self._agents.RequestDefaultAgent(AGENT_PATH)
            if self._advertising and not self._get("Discoverable"):
                self._set("Discoverable", True)
                time.sleep(0.2)
            if GAMEPAD_CLASS not in run("hciconfig", self.name, "class"):
                run("hciconfig", self.name, "class", GAMEPAD_CLASS)
            return True
        except (RuntimeError, dbus.DBusException):
            return False

    def consoles(self) -> list[str]:
        """Addresses of consoles we hold a pairing key for."""
        manager = dbus.Interface(self.bus.get_object(BLUEZ, "/"),
                                 "org.freedesktop.DBus.ObjectManager")
        found = []
        for path, interfaces in manager.GetManagedObjects().items():
            device = interfaces.get("org.bluez.Device1")
            if (device and path.startswith(self.path + "/") and device.get("Bonded")
                    and "nintendo" in str(device.get("Alias", "")).lower()):
                found.append(str(device["Address"]))
        return found

    def forget(self, address: str) -> None:
        path = f"{self.path}/dev_{address.replace(':', '_')}"
        try:
            dbus.Interface(self.bus.get_object(BLUEZ, self.path),
                           "org.bluez.Adapter1").RemoveDevice(dbus.ObjectPath(path))
        except dbus.DBusException:
            pass                        # already gone

    def close(self) -> None:
        try:
            self._set("Discoverable", False)
            self._set("Alias", "")      # back to the computer's own name
        except (AttributeError, dbus.DBusException):
            pass
        OVERRIDE.unlink(missing_ok=True)
        _restart_bluetooth()
