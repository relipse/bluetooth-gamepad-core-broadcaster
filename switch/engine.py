"""The hub itself: gamepads in through `Inputs`, controllers out over Bluetooth.

Every sending radio is one Pro Controller. One radio may receive wireless gamepads,
and can send at the same time. To support another kind of device later, give `Server`
a protocol class with the same methods as `procon.ProController` and advertise
its name, class and service record from bluez.py.
"""

from __future__ import annotations

import re
import select
import socket
import threading
import time
import traceback
from collections import Counter

import bluez
import hidp
from bluez import CONTROL, INTERRUPT, l2cap
from procon import ProController

TICK = 1 / 120
IDLE = 1 / 15                           # drivers time out if a pad goes quiet
STALL = 0.1                             # seconds of delay that a player notices
QUIET_HOST = 3.0                        # seconds before assuming it is a computer
# Body colours shown on the console, to tell our controllers apart.
COLOURS = (b"\x82\x82\x82", b"\x1e\x6f\xd9", b"\xd9\x3a\x2b", b"\x2f\x9e\x44")
SETUP_LIMIT = 8.0                       # seconds before input stops being held back


class Server:
    """One controller: one radio, talking to one console at a time."""

    def __init__(self, adapter, listeners, inputs, slot: int, log, verbose: bool,
                 stopping: threading.Event):
        self.slot = slot
        self._log = log
        self.stopping = stopping
        self.state = "off"              # off, waiting, setup, ready
        self.enabled = False
        self.host = ""
        self.stalls = 0                 # times the console had to wait for our news
        self.adapter = adapter
        self.inputs = inputs
        self.detail = self.log if verbose else (lambda text: None)
        self.failures: Counter[str] = Counter()
        self.listeners = listeners
        self.lock = threading.Lock()
        self.arrived = None             # a console's channels, until picked up

    def log(self, text: str) -> None:
        self._log(f"[{self.slot + 1}] {text}")

    def run_logged(self) -> None:
        try:
            self.run()
        except Exception:
            if not self.stopping.is_set():    # otherwise just our sockets closing
                self.log("stopped by an error\n" + traceback.format_exc())

    # -- incoming connections ------------------------------------------------

    def accept(self) -> None:
        """Runs beside run(), so a gamepad can come back during a game."""
        half_open: dict[str, dict[int, socket.socket]] = {}
        while not self.stopping.is_set():
            try:
                ready = select.select(self.listeners, [], [], 0.1)[0]
                for listener in ready:
                    channel, (address, *_) = listener.accept()
                    psm = CONTROL if listener is self.listeners[0] else INTERRUPT
                    self.detail(f"channel {psm} opened by {address}")
                    channels = half_open.setdefault(address, {})
                    if psm in channels:
                        channels[psm].close()
                    channels[psm] = channel
                    if len(channels) == 2:
                        del half_open[address]
                        self.connected(channels[CONTROL], channels[INTERRUPT], address)
            except (OSError, ValueError) as exc:
                if not self.stopping.is_set():
                    self.log(f"connection failed: {exc}")
                    self.stopping.wait(0.5)

    def connected(self, control, interrupt, address: str) -> None:
        pad = self.adapter.gamepad(address)
        if pad:
            self.attach(control, interrupt, address, pad)
        elif self.enabled:
            self.keep((control, interrupt, address))
        else:
            # A paired computer reconnects by itself. Turn it away, or it would
            # believe it had a working controller.
            control.close()
            interrupt.close()

    def keep(self, channels) -> None:
        with self.lock:
            old, self.arrived = self.arrived, channels
        if old:
            old[0].close()
            old[1].close()

    def attach(self, control, interrupt, address: str, pad: dict) -> None:
        name = str(pad.get("Alias", address))
        try:
            descriptor = hidp.stored_descriptor(self.adapter.address, address)
            if not descriptor:
                raise OSError("no stored description of it; pair it again")
            ids = re.match(r"\w+:v(\w{4})p(\w{4})d(\w{4})", str(pad.get("Modalias", "")))
            hidp.attach(control, interrupt, descriptor, name,
                        *(int(n, 16) for n in (ids.groups() if ids else "000")))
            self._log(f"{name} reconnected")
        except OSError as exc:
            self._log(f"{name} could not reconnect: {exc}")
        finally:
            control.close()             # the kernel has its own hold on them
            interrupt.close()

    # -- the controller ------------------------------------------------------

    def run(self) -> None:
        while not self.stopping.is_set():
            if not self.enabled:
                self.state = "off"
                self.adapter.hide()
                while not self.enabled:
                    if self.stopping.wait(0.1):
                        return
            channels = self.wait_for_console()
            if channels is None:
                continue
            control, interrupt, address = channels
            self.state, self.host = "setup", self.adapter.host_name(address)
            self.log(f"connected: {self.host} ({address})")
            try:
                was_ready = self.session(control, interrupt)
            finally:
                control.close()
                interrupt.close()
                self.state, self.host = "waiting", ""
            if was_ready or not self.enabled:
                self.failures.pop(address, None)
            else:
                self.failures[address] += 1
                self.log("console left before setup finished")
                if self.failures[address] >= 2:
                    # Typical of a key only one side still has.
                    self.log("clearing the stored pairing so it can start fresh")
                    self.adapter.forget(address)
                    self.failures[address] = 0

    def wait_for_console(self):
        self.state = "waiting"
        self.adapter.advertise()
        known = self.adapter.consoles()
        self.log("waiting. On the console: Controllers > Change Grip/Order")
        if known:
            self.log("already paired with a console: press any controller button to reconnect")
        next_check = next_try = 0.0
        was_visible = None
        while self.enabled and not self.stopping.is_set():
            now = time.monotonic()
            if now >= next_check:
                visible = self.adapter.keep_visible()
                if visible != was_visible:
                    self.log("visible to consoles" if visible else "radio is off; turning it back on")
                    was_visible = visible
                next_check = now + 2
            time.sleep(0.02)
            with self.lock:
                channels, self.arrived = self.arrived, None
            if channels:
                return channels
            # Like a real controller, only call the console when a button is
            # pressed: calling it wakes it up.
            if known and now >= next_try and self.inputs.state(self.slot)[0]:
                channels = self.reconnect(known)
                if channels:
                    return channels
                next_try = time.monotonic() + 3
        return None

    def reconnect(self, addresses: list[str]):
        for address in addresses:
            self.log(f"calling {address}")
            control, interrupt = l2cap(), l2cap()
            try:
                for sock, psm in ((control, CONTROL), (interrupt, INTERRUPT)):
                    sock.settimeout(6)
                    sock.bind((self.adapter.address, 0))
                    sock.connect((address, psm))
                return control, interrupt, address
            except OSError as exc:
                self.log(f"no answer ({exc})")
                control.close()
                interrupt.close()
        return None

    def session(self, control, interrupt) -> bool:
        """Talk to a connected console until it leaves. True if it got as far
        as accepting us as a controller."""
        pad = ProController(self.adapter.address, COLOURS[self.slot % len(COLOURS)], log=self.detail)
        interrupt.setblocking(False)
        control.setblocking(False)
        heard = announced = False
        connected = time.monotonic()
        last_state = None
        last_sent = 0.0
        blocked = None                  # since when the radio takes no more
        try:
            interrupt.send(pad.input_report())
            while self.enabled and not self.stopping.is_set():
                started = time.monotonic()
                state = self.inputs.state(self.slot)
                pad.set_input(*state)

                replied = False
                try:
                    data = interrupt.recv(512)
                    if not data:
                        break
                    heard = True
                    reply = pad.handle(data)
                    if reply:
                        interrupt.send(reply)
                        replied = True
                except BlockingIOError:
                    pass

                if not pad.simple and not pad.asked and started - connected > QUIET_HOST:
                    pad.simple = announced = True
                    self.state = "ready"
                    self.log("READY: it asks for nothing, so treating it as a computer")
                    self.adapter.hide()

                if pad.ready and not announced:
                    announced = True
                    self.state = "ready"
                    self.log(f"READY: the console accepted us as player {pad.player}")
                    self.adapter.hide()

                # Flooding the console during setup makes it drop us, so reports
                # are sparse then, and whenever nothing is happening.
                settled = pad.ready or pad.simple or started - connected > SETUP_LIMIT
                if not settled and not heard:
                    interval = 1.0
                elif not settled:
                    interval = IDLE
                elif pad.active or state != last_state:
                    interval = 0.0
                else:
                    interval = IDLE
                if not replied and started - last_sent >= interval:
                    try:
                        interrupt.send(pad.input_report())
                        last_sent, last_state = started, state
                        if blocked and started - blocked > STALL:
                            self.stalls += 1
                        blocked = None
                    except BlockingIOError:
                        blocked = blocked or started    # send newer state next tick
                time.sleep(max(0.0, TICK - (time.monotonic() - started)))
        except OSError as exc:
            self.detail(f"link closed: {exc}")
        self.log("console disconnected")
        return announced

    def close(self) -> None:
        for sock in self.listeners:
            sock.close()


class Engine:
    """Starts and stops broadcasting. Can be restarted with other radios."""

    def __init__(self, inputs, log, verbose: bool = False):
        self.inputs = inputs
        self.log = log
        self.verbose = verbose
        self.bluetooth = None
        self.servers: list[Server] = []
        self.threads: list[threading.Thread] = []
        self.receiver = None
        self.stopping = threading.Event()

    def start(self, senders: list[dict], receiver: dict | None = None,
              enabled: bool = True) -> None:
        """Take over Bluetooth. Both arguments are entries of bluez.radios().
        The receiver may be one of the senders as well.

        With enabled=False nothing is broadcast until a server is enabled.
        """
        self.stopping = threading.Event()
        self.bluetooth = bluez.Bluetooth()
        try:
            sockets = self.bluetooth.open([r["address"] for r in senders], receiver is not None)
            for radio in senders:
                adapter = bluez.Adapter(self.bluetooth, radio["name"])
                adapter.open()
                self.servers.append(Server(adapter, sockets[radio["address"]], self.inputs,
                                           len(self.servers), self.log, self.verbose,
                                           self.stopping))
                self.servers[-1].enabled = enabled
                self.log(f"controller {len(self.servers)} is {radio['label']} ({radio['name']})")
            if receiver:
                twin = next((s for s in self.servers
                             if s.adapter.address == receiver["address"]), None)
                self.receiver = bluez.Receiver(
                    self.bluetooth, receiver["name"], twin is not None,
                    lambda: twin is not None and twin.state in ("setup", "ready"),
                    lambda: any(s.state in ("setup", "ready") for s in self.servers))
                self.receiver.open()
                self.log(f"wireless gamepads connect to {receiver['label']} ({receiver['name']})")
            self.bluetooth.settle([s.adapter for s in self.servers]
                                  + ([self.receiver] if self.receiver else []), self.stopping)
            if receiver:
                ours = {radio["address"] for radio in senders}
                self._run(lambda: self.receiver.run(ours, self.log, self.stopping))
            self.inputs.set_slots(len(self.servers))
            for server in self.servers:
                self._run(server.run_logged)
                self._run(server.accept)
        except BaseException:
            self.stop()
            raise

    def _run(self, target) -> None:
        thread = threading.Thread(target=target, daemon=True)
        self.threads.append(thread)
        thread.start()

    @property
    def alive(self) -> bool:
        return any(thread.is_alive() for thread in self.threads)

    def stop(self) -> None:
        self.stopping.set()
        for server in self.servers:
            server.close()
        for thread in self.threads:
            thread.join(30)             # pairing may be in progress
        for adapter in [s.adapter for s in self.servers] + [self.receiver]:
            if adapter:
                adapter.close()
        if self.bluetooth:
            self.log("restoring normal Bluetooth")
            self.bluetooth.close()
        self.servers, self.threads = [], []
        self.bluetooth = self.receiver = None
