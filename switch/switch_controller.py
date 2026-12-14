#!/usr/bin/env python3
"""Play a Nintendo Switch with this laptop's keyboard or gamepad.

    sudo python3 switch/switch_controller.py

Each Bluetooth radio presents itself as one Pro Controller, up to four, so the
console needs nothing installed. Linux only. See ../SWITCH.md.
"""

from __future__ import annotations

import argparse
import os
import select
import signal
import socket
import sys
import threading
import time
import traceback
from collections import Counter

from procon import ProController

CONTROL, INTERRUPT = 17, 19             # L2CAP channels fixed by the HID spec
MAX_CONTROLLERS = 4
TICK = 1 / 120
QUIET_HOST = 3.0                        # seconds before assuming it is a computer
# Body colours shown on the console, to tell our controllers apart.
COLOURS = (b"\x82\x82\x82", b"\x1e\x6f\xd9", b"\xd9\x3a\x2b", b"\x2f\x9e\x44")
SETUP_LIMIT = 8.0                       # seconds before input stops being held back


def log(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


def l2cap() -> socket.socket:
    return socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)


class Server:
    """One controller: one radio, talking to one console at a time."""

    def __init__(self, adapter, inputs, verbose: bool, slot: int):
        self.slot = slot
        self.adapter = adapter
        self.inputs = inputs
        self.detail = self.log if verbose else (lambda text: None)
        self.failures: Counter[str] = Counter()
        self.listeners = []
        for psm in (CONTROL, INTERRUPT):
            sock = l2cap()
            sock.bind((adapter.address, psm))
            sock.listen(1)
            self.listeners.append(sock)

    def log(self, text: str) -> None:
        log(f"[{self.slot + 1}] {text}")

    def run_logged(self) -> None:
        try:
            self.run()
        except Exception:
            if not self.inputs.quit:    # otherwise just our sockets closing
                self.log("stopped by an error\n" + traceback.format_exc())

    def run(self) -> None:
        while not self.inputs.quit:
            channels = self.wait_for_console()
            if channels is None:
                return
            control, interrupt, address = channels
            self.log(f"console connected: {address}")
            try:
                was_ready = self.session(control, interrupt)
            finally:
                control.close()
                interrupt.close()
            if was_ready:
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
        self.adapter.advertise()
        known = self.adapter.consoles()
        self.log("waiting. On the console: Controllers > Change Grip/Order")
        if known:
            self.log("already paired with a console: press any controller button to reconnect")
        half_open: dict[int, tuple[socket.socket, str]] = {}
        next_check = next_try = 0.0
        was_visible = None
        while not self.inputs.quit:
            now = time.monotonic()
            if now >= next_check:
                visible = self.adapter.keep_visible()
                if visible != was_visible:
                    self.log("visible to consoles" if visible else "radio is off; turning it back on")
                    was_visible = visible
                next_check = now + 2
            ready = select.select(self.listeners, [], [], 0.02)[0]
            for listener in ready:
                channel, (address, *_) = listener.accept()
                psm = CONTROL if listener is self.listeners[0] else INTERRUPT
                self.detail(f"channel {psm} opened by {address}")
                if psm in half_open:
                    half_open[psm][0].close()
                half_open[psm] = (channel, address)
            if len(half_open) == 2:
                return half_open[CONTROL][0], half_open[INTERRUPT][0], half_open[INTERRUPT][1]
            # Like a real controller, only call the console when a button is
            # pressed: calling it wakes it up.
            if known and not half_open and now >= next_try and self.inputs.state(self.slot)[0]:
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
        pad = ProController(self.adapter.address, COLOURS[self.slot], log=self.detail)
        interrupt.setblocking(False)
        control.setblocking(False)
        heard = announced = False
        connected = time.monotonic()
        last_state = None
        last_sent = 0.0
        try:
            interrupt.send(pad.input_report())
            while not self.inputs.quit:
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
                    self.log("READY: it asks for nothing, so treating it as a computer")
                    self.adapter.hide()

                if pad.ready and not announced:
                    announced = True
                    self.log(f"READY: the console accepted us as player {pad.player}")
                    self.adapter.hide()

                # Flooding the console during setup makes it drop us, so idle
                # reports are sparse then, and whenever nothing is happening.
                settled = pad.ready or pad.simple or started - connected > SETUP_LIMIT
                if not settled and not heard:
                    interval = 1.0
                elif not settled:
                    interval = 1 / 15
                elif pad.active or state != last_state:
                    interval = 0.0
                else:
                    interval = 1.0
                if not replied and started - last_sent >= interval:
                    try:
                        interrupt.send(pad.input_report())
                        last_sent, last_state = started, state
                    except BlockingIOError:
                        pass            # radio is behind; send newer state next tick
                time.sleep(max(0.0, TICK - (time.monotonic() - started)))
        except OSError as exc:
            self.detail(f"link closed: {exc}")
        self.log("console disconnected")
        return announced

    def close(self) -> None:
        for sock in self.listeners:
            sock.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="Use this laptop as Switch Pro Controllers")
    ap.add_argument("--adapter", action="append", metavar="HCI",
                    help="radio to use, repeat for more (default: all, dongles first)")
    ap.add_argument("--controllers", type=int, choices=range(1, MAX_CONTROLLERS + 1),
                    default=MAX_CONTROLLERS,
                    help="most controllers to present; each needs its own radio")
    ap.add_argument("--capture", action="store_true",
                    help="send the keyboard to the console from the start")
    ap.add_argument("-v", "--verbose", action="store_true", help="show the console's requests")
    args = ap.parse_args()
    if os.geteuid() != 0:
        print("needs root:  sudo python3 switch/switch_controller.py", file=sys.stderr)
        return 1
    try:
        import bluez
        import inputs as inputs_module
    except ImportError as exc:
        print(f"{exc}\nsudo apt install python3-evdev python3-dbus python3-gi", file=sys.stderr)
        return 2

    names = (args.adapter or bluez.find_adapters())[:args.controllers]
    if not names:
        print("no Bluetooth adapter found", file=sys.stderr)
        return 2

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    inputs = inputs_module.Inputs(args.capture, log, len(names))
    bluetooth = bluez.Bluetooth()
    servers: list[Server] = []
    try:
        bluetooth.open()
        for name in names:
            adapter = bluez.Adapter(bluetooth, name)
            try:
                adapter.open()
                servers.append(Server(adapter, inputs, args.verbose, len(servers)))
            except (RuntimeError, OSError) as exc:
                log(f"cannot use {name}: {exc}")
                continue
            log(f"controller {len(servers)} is {name} ({adapter.address})")
        inputs.slots = max(1, len(servers))
        print(inputs_module.KEY_HELP, flush=True)
        threads = [threading.Thread(target=server.run_logged, daemon=True) for server in servers]
        for thread in threads:
            thread.start()
        while not inputs.quit and any(t.is_alive() for t in threads):
            inputs.poll(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        inputs.quit = True
        for server in servers:
            server.close()
        inputs.close()
        log("restoring normal Bluetooth")
        for server in servers:
            server.adapter.close()
        bluetooth.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
