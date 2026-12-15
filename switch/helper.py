#!/usr/bin/env python3
"""The part of the app that needs root. Started by app.py, not by hand.

Speaks one JSON object per line: commands on stdin, events on stdout. It exits,
restoring normal Bluetooth, as soon as stdin closes, so it cannot outlive the
window that started it.

With `auto` on, which it is at first, it looks for wireless gamepads by itself
and broadcasts every controller that has a gamepad.

Commands: broadcast {slot, on} | route {slot, device, mouse} | receive {radio} | share {on}
          search | auto {on} | hub_off | use_radios | replug {usb} | plain {usb} | capture {on} | learn {device} | mappings {mappings}
          mouse {speed}
Events:   state {...} | log {text} | learned {device, source} | next_layout {slot}
"""

from __future__ import annotations

import json
import os
import queue
import signal
import sys
import threading
import time
import traceback

import bluez
import dongle
import hidp
import lights
import wired
from engine import Engine
from inputs import Inputs

_events: queue.Queue = queue.Queue(1000)


def emit(event: str, **data) -> None:
    """Never waits, so a window that hangs cannot hold up the keyboard."""
    try:
        _events.put_nowait(json.dumps({"event": event, **data}) + "\n")
    except queue.Full:
        pass


def write_events() -> None:
    try:
        while (line := _events.get()) is not None:
            sys.stdout.write(line)
            sys.stdout.flush()
    except OSError:
        pass                            # the window is gone; stdin closing ends us


def log(text: str) -> None:
    emit("log", text=f"{time.strftime('%H:%M:%S')} {text}")


class Helper:
    def __init__(self):
        self.inputs = Inputs(log=log, on_learned=lambda device, source: emit(
            "learned", device=device, source=source),
            on_next_layout=lambda slot: emit("next_layout", slot=slot))
        self.engine = Engine(self.inputs, log, verbose=False)
        self.radios = bluez.all_radios()
        self.dongles = dongle.find()
        self.share = True               # the receiving radio broadcasts as well
        self.receive: str | None = None
        self.receive_chosen = False     # by the user, so leave it alone
        self.choose_receiver()
        self.inputs.set_slots(len(self.senders()))
        self.hub = False
        self.busy = ""                  # what the worker is doing, for the user
        self.error = ""
        self.auto = True
        self.stopped: set[int] = set()  # controllers the user switched off
        self.jobs: queue.Queue = queue.Queue()
        self.next_radio_check = 0.0
        self.refused = hidp.Refused()
        self.wired = wired.Wired(log)
        self.dead: list[dict] = []      # controllers on a cable that give no input
        self.unused = 0                 # radios plugged in during a game, not in use yet
        self.lights = lights.Lights()
        self.closing = False

    def show_lights(self) -> None:
        """Yellowish green once here, green once its player is on the Switch."""
        servers = list(self.engine.servers) if self.hub else []
        self.lights.update({node: any(slot < len(servers) and servers[slot].state == "ready"
                                      for slot in slots)
                            for node, slots in self.inputs.playstation().items()})

    def choose_receiver(self) -> None:
        """Receive wireless gamepads on the radio most of them were paired with, else
        on a built-in one.

        A radio that cannot be shared is only spared when there are others.
        """
        if not self.receive_chosen:
            best = max(reversed(self.radios), default=None, key=lambda r: (
                bluez.paired_gamepads(r["address"]), not r["dongle"]))
            self.receive = best["address"] if len(self.radios) > (0 if self.share else 1) else None

    def senders(self) -> list[dict]:
        return [r for r in self.radios if self.share or r["address"] != self.receive]

    def receiver(self) -> dict | None:
        return next((r for r in self.radios if r["address"] == self.receive), None)

    # -- slow work, one job at a time on its own thread ----------------------

    def work(self) -> None:
        while True:
            label, job = self.jobs.get()
            if job is None:
                return
            self.busy, self.error = label, ""
            try:
                job()
            except Exception as exc:    # shown to the user; the app carries on
                self.error = str(exc) or type(exc).__name__
                log(f"{label} failed: {self.error}")
            self.busy = ""

    def hub_on(self) -> None:
        if self.hub:
            return
        self.radios = bluez.all_radios({r["address"] for r in self.radios})
        if not self.senders():
            raise RuntimeError("No Bluetooth radio is free to broadcast. Plug in a USB "
                               "Bluetooth dongle, or stop using one for wireless gamepads.")
        self.engine.start(self.senders(), self.receiver(), enabled=False)
        self.hub = True

    def hub_off(self) -> None:
        if self.hub:
            self.hub = False
            self.engine.stop()

    def broadcast(self, slot: int, on: bool) -> None:
        if on:
            self.hub_on()
        if self.hub and slot < len(self.engine.servers):
            self.engine.servers[slot].enabled = on

    def search(self) -> None:
        self.hub_on()
        if self.engine.receiver:
            self.engine.receiver.search()

    def automate(self) -> None:
        """Do what the user would otherwise click."""
        if not self.auto or self.busy or not self.jobs.empty():
            return
        with_pad = {slot for device in self.inputs.devices() if device["kind"] == "pad"
                    for slot in device["slots"]}
        if not self.hub:
            if not self.error and self.senders() and (self.receiver() or with_pad):
                self.jobs.put(("Starting", self.hub_on))
            return
        for server in self.engine.servers:
            if server.slot in with_pad - self.stopped:
                server.enabled = True

    def check_radios(self) -> None:
        """Take in a dongle plugged in since the start, or plugged in again."""
        for _ in self.refused.retry():
            log("a controller switched between cable and Bluetooth")
        self.dead = self.wired.check(*self.inputs.working())
        self.dongles = dongle.find()
        radios = bluez.radios()
        plugs = {r["address"]: r["plug"] for r in self.radios}
        fresh = [r for r in radios if plugs.get(r["address"]) != r["plug"]]
        playing = self.hub and any(s.state in ("setup", "ready") for s in self.engine.servers)
        # Taking in a radio restarts Bluetooth, so during a game the user decides when.
        self.unused = len(fresh) if playing else 0
        if not self.hub:
            if radios != self.radios and bluez.unblocked():
                self.radios = radios
                self.error = ""
                self.choose_receiver()
                self.inputs.set_slots(len(self.senders()))
        elif fresh and not playing:
            log("new Bluetooth radio found")
            self.jobs.put(("Adding the new radio", self.use_radios))

    def use_radios(self) -> None:
        """Start again with every radio there is now."""
        self.unused = 0
        present = {r["address"] for r in bluez.radios()}
        self.hub_off()
        self.radios = bluez.all_radios(present)
        self.choose_receiver()
        self.inputs.set_slots(len(self.senders()))
        self.hub_on()

    def set_receiver(self, address: str | None) -> None:
        self.hub_off()                  # roles are fixed while the hub runs
        self.receive, self.receive_chosen = address, True
        self.inputs.set_slots(len(self.senders()))

    def set_share(self, on: bool) -> None:
        self.hub_off()
        self.share = on
        self.choose_receiver()
        self.inputs.set_slots(len(self.senders()))

    # -- commands ------------------------------------------------------------

    def command(self, message: dict) -> None:
        kind = message.get("cmd")
        if kind == "broadcast":
            slot, on = int(message["slot"]), bool(message["on"])
            (self.stopped.discard if on else self.stopped.add)(slot)
            self.jobs.put(("Starting" if on else "Stopping",
                           lambda: self.broadcast(slot, on)))
        elif kind == "search":
            self.jobs.put(("Getting ready", self.search))
        elif kind == "replug":
            self.jobs.put(("Reconnecting the controller",
                           lambda: self.wired.replug(str(message["usb"]))))
        elif kind == "plain":
            self.jobs.put(("Starting the controller",
                           lambda: self.wired.start_plain(str(message["usb"]))))
        elif kind == "use_radios":
            self.jobs.put(("Adding the new dongle", self.use_radios))
        elif kind == "auto":
            self.auto, self.error = bool(message["on"]), ""
            self.stopped.clear()
        elif kind == "hub_off":
            self.auto = False           # or it would start straight away again
            self.jobs.put(("Restoring Bluetooth", self.hub_off))
        elif kind == "receive":
            address = message.get("radio")
            self.jobs.put(("Changing radios", lambda: self.set_receiver(address)))
        elif kind == "share":
            on = bool(message["on"])
            self.jobs.put(("Changing radios", lambda: self.set_share(on)))
        elif kind == "route":
            self.inputs.route(int(message["slot"]), message.get("device"), message.get("mouse"))
        elif kind == "capture":
            self.inputs.want_capture = bool(message["on"])
        elif kind == "learn":
            self.inputs.learn(message.get("device"))
        elif kind == "mouse":
            self.inputs.mouse_speed = min(10.0, max(0.1, float(message["speed"])))
        elif kind == "mappings":
            self.inputs.set_mappings(message.get("mappings") or {})

    def read_commands(self) -> None:
        for line in sys.stdin:
            try:
                self.command(json.loads(line))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                log(f"ignored a bad command: {exc}")
        self.closing = True

    def read_inputs(self) -> None:
        """On a thread of its own: while this waits, nobody can type."""
        while not self.closing:
            try:
                self.inputs.poll(0.02)
                self.inputs.quit = False        # Ctrl+C means nothing to a window
            except Exception:
                self.inputs.reset()
                log("gave the keyboard and mouse back after an error\n" + traceback.format_exc())
                time.sleep(0.5)

    def state(self) -> dict:
        servers = list(self.engine.servers) if self.hub else []
        receiver = self.engine.receiver if self.hub else None
        outputs = []
        for slot, radio in enumerate(self.senders()):
            server = servers[slot] if slot < len(servers) else None
            pressed, left, right = self.inputs.state(slot)
            outputs.append({
                "radio": radio["label"], "address": radio["address"], "on": bool(server and server.enabled),
                "state": server.state if server else "off",
                "host": server.host if server else "",
                "stalls": server.stalls if server else 0,
                "pressed": sorted(pressed), "keys": self.inputs.keys_on(slot),
                "left": [round(v, 1) for v in left], "right": [round(v, 1) for v in right],
            })
        return {"hub": self.hub, "busy": self.busy, "auto": self.auto, "error": self.error,
                "searching": bool(receiver and receiver.looking),
                "nearby": sorted(receiver.found.copy().values(), key=lambda d: d["name"])
                if receiver else [],
                "radios": self.radios, "dongles": self.dongles, "receive": self.receive, "share": self.share,
                "outputs": outputs, "unused": self.unused, "dead": self.dead,
                "devices": self.inputs.devices(), "captured": self.inputs.captured}

    def run(self) -> None:
        worker = threading.Thread(target=self.work, daemon=True)
        worker.start()
        writer = threading.Thread(target=write_events, daemon=True)
        writer.start()
        reader = threading.Thread(target=self.read_inputs, daemon=True)
        reader.start()
        threading.Thread(target=self.read_commands, daemon=True).start()
        shown, next_state = None, 0.0
        try:
            while not self.closing:
                time.sleep(0.02)
                now = time.monotonic()
                if not self.busy and now >= self.next_radio_check:
                    self.next_radio_check = now + 3
                    self.check_radios()
                self.automate()
                if now >= next_state:
                    self.show_lights()
                    next_state = now + 0.1
                    state = self.state()
                    if state != shown:
                        shown = state
                        emit("state", **state)
        except KeyboardInterrupt:
            pass
        finally:
            self.closing = True
            reader.join(2)
            self.lights.let_go()
            self.inputs.close()
            self.engine.stopping.set()
            self.jobs.put(("", None))
            worker.join(40)
            self.engine.stop()
            try:
                _events.put_nowait(None)
                writer.join(2)
            except queue.Full:
                pass


def main() -> int:
    if os.geteuid() != 0:
        sys.exit("helper.py is started by app.py")
    # Closing the terminal must not skip the cleanup; stdin closing ends us.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    # Ctrl+C in the terminal reaches the app, which then closes our stdin.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    Helper().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
