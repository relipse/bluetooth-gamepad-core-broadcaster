"""Make one Bluetooth adapter look like a Pro Controller, and put it back after."""

from __future__ import annotations

import re
import socket
import subprocess
import threading
import time
from pathlib import Path

import dbus
import dbus.bus
import dbus.mainloop
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

BLUEZ = "org.bluez"
PROPERTIES = "org.freedesktop.DBus.Properties"
AGENT_PATH = "/btgc/agent"
GAMEPAD_CLASS = "0x002508"
CONTROL, INTERRUPT = 17, 19             # L2CAP channels fixed by the HID spec
DONGLES = {("0a5c", "21e8")}            # Kinivo BTD-400
# In /run, so that even a crash cannot outlive a reboot.
# Computers choose their driver by this id: Nintendo, Pro Controller.
CONFIG = Path("/run/btgc-bluetooth.conf")
CONFIG_TEXT = "[General]\nDeviceID = bluetooth:057E:2009:0001\n"
OVERRIDE = Path("/run/systemd/system/bluetooth.service.d/btgc-switch.conf")


def run(*args: str) -> str:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def radios() -> list[dict]:
    """Every Bluetooth radio, removable ones first, whatever their number today."""
    found = []
    for path in Path("/sys/class/bluetooth").glob("hci*"):
        if ":" in path.name:            # a connection, not a radio
            continue
        try:
            address = re.search(r"BD Address: (\S+)", run("hciconfig", path.name)).group(1)
        except (RuntimeError, AttributeError):
            continue
        usb = (path / "device").resolve().parent

        def read(name: str) -> str:
            try:
                return (usb / name).read_text().strip()
            except OSError:
                return ""

        dongle = (read("removable") == "removable"
                  or (read("idVendor"), read("idProduct")) in DONGLES)
        label = "USB dongle" if dongle else "Built-in Bluetooth"
        found.append({"name": path.name, "address": address, "dongle": dongle,
                      "label": f"{label} {read('product')}".strip()})
    return sorted(found, key=lambda radio: (not radio["dongle"], radio["name"]))


def _restart_bluetooth(while_stopped=lambda: None) -> None:
    run("systemctl", "daemon-reload")
    run("systemctl", "stop", "bluetooth")
    while_stopped()
    # Repeated runs would otherwise trip systemd's restart limit.
    subprocess.run(["systemctl", "reset-failed", "bluetooth"], capture_output=True)
    run("systemctl", "restart", "bluetooth")


def connect(mainloop=dbus.mainloop.NULL_MAIN_LOOP):
    return dbus.bus.BusConnection(dbus.bus.BusConnection.TYPE_SYSTEM, mainloop=mainloop)


def listen(address: str) -> list[socket.socket]:
    """Claim the two HID channels (control, interrupt) on one radio."""
    listeners = []
    for psm in (CONTROL, INTERRUPT):
        sock = l2cap()
        listeners.append(sock)
        for attempt in range(10):
            try:
                sock.bind((address, psm))
                break
            except OSError:
                # Any program asking for Bluetooth starts the service again, and
                # it may have got here first.
                if attempt == 9:
                    raise RuntimeError("another program is using the Bluetooth radio")
                run("systemctl", "stop", "bluetooth")
        sock.listen(1)
    return listeners


def l2cap() -> socket.socket:
    return socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)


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


class Bluetooth:
    """The Bluetooth service, shared by every radio, set up for impersonation."""

    def __init__(self):
        self.lock = threading.RLock()   # controllers run in separate threads

    def open(self, addresses: list[str], receiving: bool = False) -> dict[str, list]:
        """Restart the service and return listening sockets for each address.

        With `receiving`, BlueZ keeps the plugins that accept wireless gamepads.
        They take the HID channels of every radio they can get, so ours are
        claimed first, while the service is stopped.
        """
        # All other plugins go: they advertise the laptop's audio services,
        # which a controller does not have.
        plugins = "--plugin=input,hog" if receiving else "--noplugin=*"
        command = re.search(r"^ExecStart=(.+)$", run("systemctl", "cat", "bluetooth"), re.M)
        daemon = command.group(1).split()[0] if command else "/usr/libexec/bluetooth/bluetoothd"
        OVERRIDE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(CONFIG_TEXT)
        OVERRIDE.write_text(
            f"[Service]\nExecStart=\nExecStart={daemon} {plugins} -f {CONFIG}\n")
        sockets: dict[str, list] = {}
        _restart_bluetooth(lambda: sockets.update((a, listen(a)) for a in addresses))

        # Pairing blocks until our own agent has approved it, so the agent needs
        # a connection nobody waits on.
        dbus.mainloop.glib.threads_init()
        self.bus = connect()
        agent_bus = connect(dbus.mainloop.glib.DBusGMainLoop())
        self._agent = _Agent(agent_bus, AGENT_PATH)
        self._loop = GLib.MainLoop()
        threading.Thread(target=self._loop.run, daemon=True).start()
        root = self.bus.get_object(BLUEZ, "/org/bluez")
        self._agents = dbus.Interface(agent_bus.get_object(BLUEZ, "/org/bluez"),
                                      "org.bluez.AgentManager1")
        self._agents.RegisterAgent(AGENT_PATH, "NoInputNoOutput")
        # One service record covers every radio.
        dbus.Interface(root, "org.bluez.ProfileManager1").RegisterProfile(
            "/btgc/switch", "00001000-0000-1000-8000-00805f9b34fb", {
                "ServiceRecord": (Path(__file__).parent / "sdp.xml").read_text(),
                "Role": "server",
                "RequireAuthentication": False,
                "RequireAuthorization": False,
            })
        return sockets

    def claim_agent(self) -> None:
        self._agents.RequestDefaultAgent(AGENT_PATH)

    def objects(self) -> dict:
        return dbus.Interface(self.bus.get_object(BLUEZ, "/"),
                              "org.freedesktop.DBus.ObjectManager").GetManagedObjects()

    def close(self) -> None:
        if hasattr(self, "_agent"):
            self._agent.remove_from_connection()
        if hasattr(self, "_loop"):
            self._loop.quit()
        if hasattr(self, "bus"):
            self.bus.close()
        OVERRIDE.unlink(missing_ok=True)
        CONFIG.unlink(missing_ok=True)
        _restart_bluetooth()


class Adapter:
    """One radio, which is one controller."""

    def __init__(self, bluetooth: Bluetooth, name: str):
        self.bluetooth = bluetooth
        self.bus = bluetooth.bus
        self.name = name
        self.path = f"/org/bluez/{name}"
        self._advertising = False

    def open(self) -> None:
        for _ in range(150):            # built-in radios reload firmware first
            try:
                self.address = str(self._get("Address"))
                self._set("PairableTimeout", dbus.UInt32(0))
                self._set("DiscoverableTimeout", dbus.UInt32(0))
                return
            except dbus.DBusException:
                time.sleep(0.1)
        raise RuntimeError(f"{self.name} did not come back after restarting Bluetooth")

    def _relocate(self) -> None:
        """A radio that was switched off can return under another number."""
        for path, interfaces in self.bluetooth.objects().items():
            if str(interfaces.get("org.bluez.Adapter1", {}).get("Address")) == self.address:
                self.path, self.name = str(path), str(path).rsplit("/", 1)[1]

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

    def host_name(self, address: str) -> str:
        path = f"{self.path}/dev_{address.replace(':', '_')}"
        with self.bluetooth.lock:
            try:
                return str(self._props(path).Get("org.bluez.Device1", "Alias"))
            except dbus.DBusException:
                return address

    def hide(self) -> None:
        self._advertising = False
        with self.bluetooth.lock:
            try:
                self._set("Discoverable", False)
            except dbus.DBusException:
                pass                    # only cosmetic once connected

    def keep_visible(self) -> bool:
        with self.bluetooth.lock:
            return self._keep_visible()

    def _keep_visible(self) -> bool:
        """Called repeatedly while waiting, because other software interferes:

        - Desktop applets (seen with Blueman) react to the Bluetooth service
          restarting by switching every radio off, some seconds later, and may
          claim the role of pairing agent.
        - BlueZ rewrites the device class when discoverability changes, and
          consoles do not list a device whose class is not a gamepad.

        Returns False if the radio is still off and needs another attempt.
        """
        try:
            self._relocate()
            if not self._get("Powered"):
                subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
                self._set("Powered", True)
            self._set("Alias", "Pro Controller")
            self._set("Pairable", True)
            self.bluetooth.claim_agent()
            if self._advertising and not self._get("Discoverable"):
                self._set("Discoverable", True)
                time.sleep(0.2)
            if GAMEPAD_CLASS not in run("hciconfig", self.name, "class"):
                run("hciconfig", self.name, "class", GAMEPAD_CLASS)
            return True
        except (RuntimeError, dbus.DBusException):
            # The radio may be gone from BlueZ altogether until it is unblocked.
            subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
            return False

    def consoles(self) -> list[str]:
        """Addresses of consoles we hold a pairing key for."""
        found = []
        with self.bluetooth.lock:
            objects = self.bluetooth.objects()
        for path, interfaces in objects.items():
            device = interfaces.get("org.bluez.Device1")
            if (device and path.startswith(self.path + "/") and device.get("Bonded")
                    and "nintendo" in str(device.get("Alias", "")).lower()):
                found.append(str(device["Address"]))
        return found

    def forget(self, address: str) -> None:
        path = f"{self.path}/dev_{address.replace(':', '_')}"
        with self.bluetooth.lock:
            try:
                dbus.Interface(self.bus.get_object(BLUEZ, self.path),
                               "org.bluez.Adapter1").RemoveDevice(dbus.ObjectPath(path))
            except dbus.DBusException:
                pass                    # already gone

    def close(self) -> None:
        try:
            self._set("Discoverable", False)
            self._set("Alias", "")      # back to the computer's own name
        except dbus.DBusException:
            pass


class Receiver(Adapter):
    """A radio that wireless gamepads connect to, as on any computer."""

    def open(self) -> None:
        super().open()
        self._set("Alias", "")

    def _keep_visible(self) -> bool:
        try:
            self._relocate()
            if not self._get("Powered"):
                subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
                self._set("Powered", True)
            self._set("Pairable", True)
            return True
        except dbus.DBusException:
            subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
            return False

    def _gamepads(self, ignore: set[str]):
        with self.bluetooth.lock:
            objects = self.bluetooth.objects()
        for path, interfaces in objects.items():
            device = interfaces.get("org.bluez.Device1")
            if not device or not path.startswith(self.path + "/"):
                continue
            if str(device["Address"]) in ignore or "RSSI" not in device:
                continue                # ours, or remembered but not here now
            device_class = int(device.get("Class", 0))
            is_pad = ((device_class >> 8) & 0x1F == 5 and (device_class >> 2) & 0xF in (1, 2))
            if is_pad or device.get("Icon") == "input-gaming" or device.get("Appearance") == 0x03C4:
                yield str(path), device

    def pair(self, ignore: set[str], log, stopping, seconds: float = 45) -> int:
        """Pair every gamepad in pairing mode nearby. Returns how many."""
        bus = connect()                 # pairing blocks for up to 30 seconds
        adapter = dbus.Interface(bus.get_object(BLUEZ, self.path), "org.bluez.Adapter1")
        paired, failed = set(), set()
        deadline = time.monotonic() + seconds
        adapter.StartDiscovery()
        try:
            while time.monotonic() < deadline and not stopping.is_set():
                for path, device in self._gamepads(ignore):
                    name = str(device.get("Alias", device["Address"]))
                    if device.get("Connected") or path in paired or path in failed:
                        continue
                    try:
                        if device.get("Paired"):
                            # In pairing mode, so it has forgotten us.
                            adapter.RemoveDevice(dbus.ObjectPath(path))
                            continue
                        log(f"pairing {name}")
                        remote = dbus.Interface(bus.get_object(BLUEZ, path),
                                                "org.bluez.Device1")
                        remote.Pair(timeout=30)
                        self._props(path).Set("org.bluez.Device1", "Trusted", dbus.Boolean(True))
                        remote.Connect(timeout=30)
                        paired.add(path)
                        # Long enough for a second one held at the same time.
                        deadline = min(deadline, time.monotonic() + 8)
                        log(f"paired {name}")
                    except dbus.DBusException as exc:
                        log(f"could not pair {name}: {exc.get_dbus_message()}")
                        failed.add(path)
                stopping.wait(1)
        finally:
            try:
                adapter.StopDiscovery()
            except dbus.DBusException:
                pass
            bus.close()
        return len(paired)
