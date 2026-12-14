#!/usr/bin/env python3
"""The part of the app that needs root. Started by app.py, not by hand.

Speaks one JSON object per line: commands on stdin, events on stdout. It exits,
restoring normal Bluetooth, as soon as stdin closes, so it cannot outlive the
window that started it.

Commands: broadcast {slot, on} | route {slot, device} | receive {radio}
          pair | hub_off | capture {on} | learn {device} | mappings {mappings}
Events:   state {...} | log {text} | learned {device, source}
"""

from __future__ import annotations

import json
import os
import queue
import signal
import sys
import threading
import time

import bluez
from engine import Engine
from inputs import Inputs

_write_lock = threading.Lock()


def emit(event: str, **data) -> None:
    with _write_lock:
        sys.stdout.write(json.dumps({"event": event, **data}) + "\n")
        sys.stdout.flush()


def log(text: str) -> None:
    emit("log", text=f"{time.strftime('%H:%M:%S')} {text}")


class Helper:
    def __init__(self):
        self.inputs = Inputs(log=log, on_learned=lambda device, source: emit(
            "learned", device=device, source=source))
        self.engine = Engine(self.inputs, log, verbose=False)
        self.radios = bluez.radios()
        # With two or more radios, keep a built-in one for wireless gamepads.
        built_in = [r for r in self.radios if not r["dongle"]]
        self.receive = built_in[-1]["address"] if built_in and len(self.radios) > 1 else None
        self.inputs.set_slots(len(self.senders()))
        self.hub = False
        self.busy = ""                  # what the worker is doing, for the user
        self.pairing = False
        self.error = ""
        self.jobs: queue.Queue = queue.Queue()
        self.next_radio_check = 0.0
        self.closing = False

    def senders(self) -> list[dict]:
        return [r for r in self.radios if r["address"] != self.receive]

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
        self.radios = bluez.radios()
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

    def pair(self) -> None:
        self.hub_on()
        if not self.pairing:
            self.pairing = True
            threading.Thread(target=self.search, daemon=True).start()

    def search(self) -> None:
        """On its own thread, so broadcasting can start meanwhile."""
        try:
            if not self.engine.pair():
                self.error = ("No new controller found. Put it in pairing mode, keep it close, "
                              "and try again.")
        except Exception as exc:
            self.error = f"Could not search for controllers: {exc}"
            log(self.error)
        finally:
            self.pairing = False

    def set_receiver(self, address: str | None) -> None:
        self.hub_off()                  # roles are fixed while the hub runs
        self.receive = address
        self.inputs.set_slots(len(self.senders()))

    # -- commands ------------------------------------------------------------

    def command(self, message: dict) -> None:
        kind = message.get("cmd")
        if kind == "broadcast":
            slot, on = int(message["slot"]), bool(message["on"])
            self.jobs.put(("Starting" if on else "Stopping",
                           lambda: self.broadcast(slot, on)))
        elif kind == "pair":
            self.jobs.put(("Getting ready to pair", self.pair))
        elif kind == "hub_off":
            self.engine.stopping.set()  # cuts a running search for gamepads short
            self.jobs.put(("Restoring Bluetooth", self.hub_off))
        elif kind == "receive":
            address = message.get("radio")
            self.jobs.put(("Changing radios", lambda: self.set_receiver(address)))
        elif kind == "route":
            self.inputs.route(int(message["slot"]), message.get("device"))
        elif kind == "capture":
            self.inputs.want_capture = bool(message["on"])
        elif kind == "learn":
            self.inputs.learn(message.get("device"))
        elif kind == "mappings":
            self.inputs.set_mappings(message.get("mappings") or {})

    def read_commands(self) -> None:
        for line in sys.stdin:
            try:
                self.command(json.loads(line))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                log(f"ignored a bad command: {exc}")
        self.closing = True

    def state(self) -> dict:
        servers = list(self.engine.servers) if self.hub else []
        outputs = []
        for slot, radio in enumerate(self.senders()):
            server = servers[slot] if slot < len(servers) else None
            pressed, left, right = self.inputs.state(slot)
            outputs.append({
                "radio": radio["label"], "on": bool(server and server.enabled),
                "state": server.state if server else "off",
                "host": server.host if server else "",
                "pressed": sorted(pressed),
                "left": [round(v, 1) for v in left], "right": [round(v, 1) for v in right],
            })
        return {"hub": self.hub, "busy": self.busy, "pairing": self.pairing, "error": self.error,
                "radios": self.radios, "receive": self.receive, "outputs": outputs,
                "devices": self.inputs.devices(), "captured": self.inputs.captured}

    def run(self) -> None:
        worker = threading.Thread(target=self.work, daemon=True)
        worker.start()
        threading.Thread(target=self.read_commands, daemon=True).start()
        shown, next_state = None, 0.0
        try:
            while not self.closing:
                self.inputs.poll(0.02)
                self.inputs.quit = False        # Ctrl+C means nothing to a window
                now = time.monotonic()
                if not self.hub and not self.busy and now >= self.next_radio_check:
                    self.next_radio_check = now + 3
                    radios = bluez.radios()
                    if radios != self.radios:
                        self.radios = radios
                        self.inputs.set_slots(len(self.senders()))
                if now >= next_state:
                    next_state = now + 0.1
                    state = self.state()
                    if state != shown:
                        shown = state
                        emit("state", **state)
        except (KeyboardInterrupt, BrokenPipeError):
            pass
        finally:
            self.inputs.close()
            self.engine.stopping.set()
            self.jobs.put(("", None))
            worker.join(40)
            self.engine.stop()


if __name__ == "__main__":
    if os.geteuid() != 0:
        sys.exit("helper.py is started by app.py")
    # Closing the terminal must not skip the cleanup; stdin closing ends us.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    # Ctrl+C in the terminal reaches the app, which then closes our stdin.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    Helper().run()
