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

import dongle as usb_dongle

BLUEZ = "org.bluez"
PROPERTIES = "org.freedesktop.DBus.Properties"
AGENT_PATH = "/btgc/agent"
GAMEPAD_CLASS = "0x002508"
CONTROL, INTERRUPT = 17, 19             # L2CAP channels fixed by the HID spec
# In /run, so that even a crash cannot outlive a reboot.
# Computers choose their driver by this id: Nintendo, Pro Controller.
CONFIG = Path("/run/btgc-bluetooth.conf")
# A console or gamepad that forgot us pairs again as if new. BlueZ refuses that
# by default when it still has the old key.
CONFIG_TEXT = ("[General]\nDeviceID = bluetooth:057E:2009:0001\n"
               "JustWorksRepairing = always\n"
               # Listen more often, so that a controller waking up gets through.
               "FastConnectable = true\n")
OVERRIDE = Path("/run/systemd/system/bluetooth.service.d/btgc-switch.conf")


def run(*args: str) -> str:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def unblocked() -> bool:
    return "Soft blocked: yes" not in run("rfkill", "list", "bluetooth")


def all_radios(expected: set[str] = frozenset(), seconds: float = 10) -> list[dict]:
    """Switch Bluetooth on and list the radios once they have all appeared.

    A built-in radio vanishes while switched off and takes seconds to return.
    """
    found, settled = [], 0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not unblocked():
            subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
            settled = 0
        latest = radios()
        settled = settled + 1 if latest == found else 0
        found = latest
        if settled >= (1 if expected else 3) and expected <= {r["address"] for r in found}:
            break
        time.sleep(0.5)
    return found


def radios() -> list[dict]:
    """Every Bluetooth radio, removable ones first, whatever their number today."""
    found = []
    for path in sorted(Path("/sys/class/bluetooth").glob("hci*")):
        if ":" in path.name:            # a connection, not a radio
            continue
        try:
            address = re.search(r"BD Address: (\S+)", run("hciconfig", path.name)).group(1)
        except (RuntimeError, AttributeError):
            continue
        if address in {radio["address"] for radio in found}:
            continue                    # cheap dongles can share one; see dongle.describe
        usb = (path / "device").resolve().parent
        dongle = usb_dongle.is_dongle(usb)
        label = "USB dongle" if dongle else "Built-in Bluetooth"
        found.append({"name": path.name, "address": address, "dongle": dongle,
                      "plug": usb_dongle.plug(usb) if dongle else "",
                      "label": f"{label} {usb_dongle.read(usb / 'product')}".strip()})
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
        sock.listen(8)                  # after a restart they all come back at once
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

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        return "0000"                   # what old mice, with no way to type, expect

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

    def settle(self, adapters: list["Adapter"], stopping) -> None:
        """Wait until the radios stay on.

        A second after the service starts, Blueman checks whether every radio is
        on, and if one is still warming up it switches them all off, which takes
        a few seconds more. A gamepad pairing at that moment is lost.
        """
        blueman = subprocess.run(["pgrep", "-f", "blueman-applet"], capture_output=True)
        calm = 7 if blueman.returncode == 0 else 1
        deadline = time.monotonic() + 30
        steady_since = time.monotonic()
        while time.monotonic() < min(deadline, steady_since + calm):
            # A list, not a generator: every radio needs switching on.
            if not all([adapter.power_on() for adapter in adapters]):
                steady_since = time.monotonic()
            if stopping.wait(0.25):
                return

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
        # Blueman answers this restart by switching Bluetooth off some seconds
        # later, after we have exited. Undo that.
        subprocess.run(["systemd-run", "--quiet", "--collect", "sh", "-c",
                        "for i in 1 2 3 4 5 6 7; do rfkill unblock bluetooth; sleep 3; done"],
                       capture_output=True)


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

    def power_on(self) -> bool:
        """Whether it was on already; if not, start switching it on."""
        with self.bluetooth.lock:
            try:
                self._relocate()
                if self._get("Powered"):
                    return True
                subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
                self._set("Powered", True)
            except dbus.DBusException:
                subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True)
            return False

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

    def gamepad(self, address: str) -> dict | None:
        """A gamepad, mouse or keyboard paired with this radio. None for a console."""
        with self.bluetooth.lock:
            device = self.bluetooth.objects().get(
                f"{self.path}/dev_{address.replace(':', '_')}", {}).get("org.bluez.Device1")
        return device if device and device.get("Bonded") and (
            is_gamepad(device) or is_mouse(device) or is_keyboard(device)) else None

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


def is_gamepad(device: dict) -> bool:
    """Whether a BlueZ device is a joystick or gamepad, going by its class."""
    # Adapters that plug into a console announce themselves as gamepads, but
    # they are looking for controllers just as we are.
    if "adapter" in str(device.get("Name", "")).lower():
        return False
    device_class = int(device.get("Class", 0))
    return ((device_class >> 8) & 0x1F == 5 and (device_class >> 2) & 0xF in (1, 2)
            or device.get("Icon") == "input-gaming" or device.get("Appearance") == 0x03C4)


def is_mouse(device: dict) -> bool:
    device_class = int(device.get("Class", 0))
    return ((device_class >> 8) & 0x1F == 5 and (device_class >> 6) & 3 == 2
            or device.get("Icon") == "input-mouse" or device.get("Appearance") == 0x03C2)


def is_keyboard(device: dict) -> bool:
    device_class = int(device.get("Class", 0))
    return ((device_class >> 8) & 0x1F == 5 and bool((device_class >> 6) & 1)
            or device.get("Icon") == "input-keyboard" or device.get("Appearance") == 0x03C1)


def paired_gamepads(address: str, store: Path = Path("/var/lib/bluetooth")) -> int:
    """How many gamepads know this radio. Each comes back only to the one it was paired with."""
    count = 0
    for info in (store / address).glob("*/info"):
        try:
            text = info.read_text()
        except OSError:
            continue
        device_class = re.search(r"^Class=(0x[0-9a-fA-F]+)", text, re.M)
        name = re.search(r"^Name=(.*)", text, re.M)
        if "[LinkKey]" in text and device_class and is_gamepad(
                {"Class": int(device_class.group(1), 16), "Name": name.group(1) if name else ""}):
            count += "nintendo switch" not in (name.group(1).lower() if name else "")
    return count


def should_search(now: float, connected: bool, asleep: bool, playing: bool, in_game: bool) -> bool:
    """Whether to look for new gamepads at this moment.

    A radio that is searching hardly hears one that wants to come back. So while any
    might, or is connected, it only looks for a few seconds now and then.
    """
    if playing or connected and in_game:
        return False
    return now % 30 < 8 if connected or asleep else True


class Receiver(Adapter):
    """A radio that wireless gamepads and mice connect to, as on any computer.

    It can be `shared` with an Adapter that broadcasts on the same radio, which
    then decides what it looks like. `playing` says whether that is in a game,
    when searching would disturb it.
    """

    def open(self) -> None:
        super().open()
        if not self.shared:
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

    def __init__(self, bluetooth: Bluetooth, name: str, shared: bool = False,
                 playing=lambda: False, in_game=lambda: False):
        super().__init__(bluetooth, name)
        self.shared, self.playing, self.in_game = shared, playing, in_game
        self.found: dict[str, dict] = {}        # address -> name, status; for display
        self.searching = False          # at this moment
        self.looking = False            # now or again shortly; for display
        self._search_until = 0.0
        self._attempts: dict[str, int] = {}
        self._last_connected: dict[str, float] = {}
        self._refused: dict[str, int] = {}      # paired mice that would not connect

    def search(self, seconds: float = 60) -> None:
        """Look for more, even though a gamepad is already connected."""
        self._attempts.clear()
        self._search_until = time.monotonic() + seconds

    def run(self, ignore: set[str], log, stopping) -> None:
        """Find, pair and reconnect gamepads and mice until told to stop.

        Searching slows down gamepads already connected to this radio, so it
        mostly pauses once there is one, unless search() asks for more. Until a game
        starts it still looks for a few seconds now and then, for the next player's.
        """
        shared, self.bus = self.bus, connect()  # pairing blocks for many seconds
        try:
            self._run(ignore, log, stopping)
        finally:
            own, self.bus = self.bus, shared
            own.close()

    def _run(self, ignore: set[str], log, stopping) -> None:
        while not stopping.wait(1):
            if not self.keep_visible():
                self.searching = self.looking = False
                continue
            try:
                devices = self._wanted(ignore)
                # A mouse does not count: the gamepad may still be to come.
                connected = [d for _, d in devices if d.get("Connected") and d.get("Bonded")
                             and not is_mouse(d)]
                for address in self.found.keys() - {str(d["Address"]) for _, d in devices}:
                    if self.found[address]["status"] != "failed":
                        del self.found[address]
                for path, device in devices:
                    self._handle(path, device, log)
                asleep = any(d.get("Bonded") and not d.get("Connected") for _, d in devices)
                now, asked = time.monotonic(), time.monotonic() < self._search_until
                state = bool(connected), asleep, self.playing(), self.in_game()
                self.looking = asked or not connected and should_search(0, *state)
                self._discover(asked or should_search(now, *state))
            except dbus.DBusException as exc:
                log(f"wireless: {exc.get_dbus_message()}")
        try:
            self._discover(False)
        except dbus.DBusException:
            pass

    def _discover(self, on: bool) -> None:
        active = self.searching and bool(self._get("Discovering"))
        if on != active:
            adapter = dbus.Interface(self.bus.get_object(BLUEZ, self.path), "org.bluez.Adapter1")
            adapter.StartDiscovery() if on else adapter.StopDiscovery()
        self.searching = on

    def _wanted(self, ignore: set[str]) -> list[tuple[str, dict]]:
        with self.bluetooth.lock:
            objects = self.bluetooth.objects()
        found = []
        for path, interfaces in objects.items():
            device = interfaces.get("org.bluez.Device1")
            if (not device or not path.startswith(self.path + "/")
                    or str(device["Address"]) in ignore):
                continue
            if is_gamepad(device) or is_mouse(device):
                found.append((str(path), device))
        return found

    def _handle(self, path: str, device: dict, log) -> None:
        address, name = str(device["Address"]), str(device.get("Alias", device["Address"]))
        here = "RSSI" in device         # answering our search, so in pairing mode
        connected, bonded = bool(device.get("Connected")), bool(device.get("Bonded"))

        def show(status: str) -> None:
            self.found[address] = {"address": address, "name": name, "status": status,
                                   "kind": "mouse" if is_mouse(device) else "pad"}

        if bonded and connected:
            self._last_connected[address] = time.monotonic()
            self._attempts.pop(address, None)
            self._refused.pop(address, None)
            if not device.get("Trusted"):
                self._props(path).Set("org.bluez.Device1", "Trusted", dbus.Boolean(True))
            return show("connected")
        if bonded:
            if here and time.monotonic() - self._last_connected.get(address, 0) > 10:
                # Awake but not connected. If it will not connect, it has
                # forgotten us and needs pairing again.
                show("pairing")
                self._last_connected[address] = time.monotonic()
                self._discover(False)
                try:
                    dbus.Interface(self.bus.get_object(BLUEZ, path),
                                   "org.bluez.Device1").Connect(timeout=15)
                except dbus.DBusException:
                    if is_mouse(device):
                        # Many also announce themselves when merely waking up, and
                        # connect by themselves. Do not forget one too soon.
                        self._refused[address] = self._refused.get(address, 0) + 1
                        if self._refused[address] < 3:
                            return
                        del self._refused[address]
                    if self._get("Powered"):
                        log(f"{name} no longer knows this computer; pairing it again")
                        self.forget(address)
                return
            return show("asleep")
        if not here and not connected:
            self.found.pop(address, None)       # only remembered, not present
            return
        if self._attempts.get(address, 0) >= 4:
            return show("failed")

        # It may already be connected without a key, having remembered us from
        # before. Linux refuses input from it until pairing gives it one.
        self._attempts[address] = self._attempts.get(address, 0) + 1
        show("pairing")
        log(f"pairing {name} ({address}), attempt {self._attempts[address]}")
        self._discover(False)           # a radio busy searching drops new links
        remote = dbus.Interface(self.bus.get_object(BLUEZ, path), "org.bluez.Device1")
        try:
            remote.Pair(timeout=25)
        except dbus.DBusException as exc:
            log(f"pairing {name}: {exc.get_dbus_message()}")
        try:
            if not self._props(path).Get("org.bluez.Device1", "Bonded"):
                log(f"no key was saved for {name}; starting over")
                if not self._get("Powered"):
                    self._attempts.pop(address)         # the radio's fault, not its
                return self.forget(address)
            log(f"paired {name}")
            self._last_connected[address] = time.monotonic()
            self._props(path).Set("org.bluez.Device1", "Trusted", dbus.Boolean(True))
            remote.Connect(timeout=20)
        except dbus.DBusException as exc:
            if exc.get_dbus_name() == "org.freedesktop.DBus.Error.UnknownMethod":
                return log(f"{name} went away")     # BlueZ dropped the device
            # Usually it has connected by itself meanwhile. If not, it can be
            # woken with its own button, now that it is paired.
            log(f"connecting {name}: {exc.get_dbus_message()}")
