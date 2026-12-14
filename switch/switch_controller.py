#!/usr/bin/env python3
"""Controller hub, command line version. The app is app.py.

    sudo python3 switch/switch_controller.py

Each Bluetooth radio presents itself as one Pro Controller, so a Switch or
Switch 2 needs nothing installed. Linux only. See ../SWITCH.md.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time


def log(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Use this laptop as Switch Pro Controllers")
    ap.add_argument("--adapter", action="append", metavar="HCI",
                    help="radio to send from, repeat for more (default: all, dongles first)")
    ap.add_argument("--receive", metavar="HCI",
                    help="radio to keep for wireless gamepads instead of sending")
    ap.add_argument("--pair", action="store_true",
                    help="with --receive: pair gamepads that are in pairing mode")
    ap.add_argument("--capture", action="store_true",
                    help="send the keyboard to the console from the start")
    ap.add_argument("-v", "--verbose", action="store_true", help="show the console's requests")
    args = ap.parse_args()
    if os.geteuid() != 0:
        print("needs root:  sudo python3 switch/switch_controller.py", file=sys.stderr)
        return 1
    try:
        import bluez
        from engine import Engine
        from inputs import KEY_HELP, Inputs
    except ImportError as exc:
        print(f"{exc}\nsudo apt install python3-evdev python3-dbus python3-gi", file=sys.stderr)
        return 2

    radios = {radio["name"]: radio for radio in bluez.radios()}
    names = args.adapter or [name for name in radios if name != args.receive]
    unknown = {*names, args.receive or ""} - {*radios, ""}
    if unknown or not names or args.receive in names:
        ap.error(f"pick from the radios present ({', '.join(radios) or 'none'}), each used once")

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    inputs = Inputs(args.capture, log)
    engine = Engine(inputs, log, args.verbose)
    try:
        engine.start([radios[name] for name in names], radios.get(args.receive))
        print(KEY_HELP, flush=True)
        if args.pair:
            engine._run(engine.pair)
        while not inputs.quit and engine.alive:
            inputs.poll(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        inputs.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
