#!/usr/bin/env python3
"""Prove the macOS virtual gamepad actually works on this machine.

    sudo python3 receiver/macos/selftest.py

Creates the virtual pad, asks the OS whether it can see it, sweeps the sticks
so anything listening observes real movement, then tears it down. Needs no
network, no phone and no controller — it tests only the macOS half.
"""

import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backends  # noqa: E402


def main() -> int:
    if os.geteuid() != 0:
        print("must run as root:  sudo python3 receiver/macos/selftest.py", file=sys.stderr)
        return 2

    try:
        pad = backends.detect()
    except Exception as exc:
        print(f"FAIL: could not create the virtual pad\n\n{exc}", file=sys.stderr)
        return 1

    print(f"ok   backend: {pad.name}")

    try:
        pad.neutral()
        time.sleep(0.3)

        listing = subprocess.run(
            ["hidutil", "list"], capture_output=True, text=True
        ).stdout
        visible = "Bluetooth Gamepad Core Broadcaster" in listing

        if visible:
            print("ok   macOS sees the device (hidutil list)")
        else:
            print("FAIL the device was created but macOS does not list it", file=sys.stderr)

        # A full sweep: both sticks around a circle, triggers ramped, each
        # button pressed in turn. Open a gamepad tester to watch it move.
        print("···  sweeping sticks, triggers and buttons for 3s")
        steps = 60
        for i in range(steps):
            angle = (i / steps) * 6.28318
            import math

            x = int(math.cos(angle) * 32000)
            y = int(math.sin(angle) * 32000)
            ramp = int(abs(math.sin(angle)) * 255)
            pad.apply(1 << (i % 15), x, y, -x, -y, ramp, 255 - ramp)
            time.sleep(0.05)

        pad.neutral()
        print("ok   sweep completed without error")
        return 0 if visible else 1
    finally:
        pad.close()
        print("···  virtual pad removed")


if __name__ == "__main__":
    sys.exit(main())
