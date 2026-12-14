#!/usr/bin/env python3
"""Stand in for a Switch, from a second Bluetooth adapter.

    sudo python3 switch/fake_console.py <dongle address> --adapter-address <other address>

Connects over the air and runs the setup conversation a console runs, then
prints any input it receives. Proves the radio path and protocol; it cannot
prove that a real console is satisfied.
"""

import argparse
import socket
import sys
import time

from procon import BUTTONS
from switch_controller import CONTROL, INTERRUPT, l2cap

SETUP = [
    ("device info", 0x02, b""),
    ("low power off", 0x08, b"\x00"),
    ("serial", 0x10, b"\x00\x60\x00\x00\x10"),
    ("colours", 0x10, b"\x50\x60\x00\x00\x0d"),
    ("input mode 0x30", 0x03, b"\x30"),
    ("trigger times", 0x04, b"\x00"),
    ("stick parameters", 0x10, b"\x80\x60\x00\x00\x18"),
    ("stick parameters 2", 0x10, b"\x98\x60\x00\x00\x12"),
    ("user calibration", 0x10, b"\x10\x80\x00\x00\x18"),
    ("factory calibration", 0x10, b"\x3d\x60\x00\x00\x19"),
    ("motion calibration", 0x10, b"\x20\x60\x00\x00\x18"),
    ("motion on", 0x40, b"\x01"),
    ("vibration on", 0x48, b"\x01"),
    ("player 1 light", 0x30, b"\x01"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("address")
    ap.add_argument("--adapter-address", required=True, help="address of the second adapter")
    ap.add_argument("--computer", action="store_true",
                    help="ask for nothing, as a computer does, and print what arrives")
    ap.add_argument("--seconds", type=float, default=3)
    args = ap.parse_args()

    socks = []
    for psm in (CONTROL, INTERRUPT):
        sock = l2cap()
        sock.settimeout(10)
        sock.bind((args.adapter_address, 0))
        sock.connect((args.address, psm))
        socks.append(sock)
    link = socks[1]
    print("connected")

    if args.computer:
        seen, end = set(), time.monotonic() + args.seconds
        while time.monotonic() < end:
            report = link.recv(512)
            if report not in seen and report[1] == 0x3F:
                seen.add(report)
                print("simple report:", report.hex())
        return 0 if seen else 1

    for number, (name, command, data) in enumerate(SETUP):
        packet = (bytes([0xA2, 0x01, number & 0xF]) + bytes.fromhex("0001404000014040")
                  + bytes([command]) + data).ljust(50, b"\0")
        link.send(packet)
        deadline = time.monotonic() + 3
        while True:
            report = link.recv(512)
            if report[1] == 0x21 and report[15] == command:
                break
            if time.monotonic() > deadline:
                print(f"FAIL {name}: no reply")
                return 1
        ok = report[14] & 0x80 and len(report) == 50
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {report[14:40].hex()}")
        if not ok:
            return 1

    count, seen = 0, set()
    end = time.monotonic() + args.seconds
    link.settimeout(1.5)
    while time.monotonic() < end:
        try:
            report = link.recv(512)
        except socket.timeout:
            print("FAIL: controller went silent")
            return 1
        count += 1
        state = report[4:13]
        if state not in seen:
            seen.add(state)
            pressed = [n for n, (i, bit) in BUTTONS.items() if report[i] & bit]
            print("input:", pressed, report[7:13].hex())
    print(f"{count} input reports")
    return 0


if __name__ == "__main__":
    sys.exit(main())
