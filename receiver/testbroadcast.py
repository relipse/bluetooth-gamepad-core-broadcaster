"""Fake broadcaster: pretends to be the phone, for testing receivers.

Discovers anything advertising _btgamepadcore._udp and sends it a synthetic
controller — sticks circling, triggers ramping, buttons cycling. Useful for:

  * proving Monitor mode on an iPhone or iPad works, with no controller and no
    second phone involved
  * exercising a Windows or Linux receiver before the real thing is set up

    ../.venv/bin/python testbroadcast.py --list
    ../.venv/bin/python testbroadcast.py --only iPhone

Careful: with no --only it sends to *every* discovered receiver, including a
macOS one, which will move your mouse pointer.
"""

import argparse
import math
import socket
import struct
import sys
import time

from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

SERVICE_TYPE = "_btgamepadcore._udp.local."
MAGIC = 0x4250
VERSION = 1
PACKET = struct.Struct("<HBBIHhhhhBB")


class Finder(ServiceListener):
    def __init__(self) -> None:
        self.targets: dict[str, tuple[str, int]] = {}

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name)
        if not info or not info.addresses:
            return
        host = socket.inet_ntoa(info.addresses[0])
        self.targets[name] = (host, info.port)
        print(f"found  {name.removesuffix('.' + SERVICE_TYPE)}  ->  {host}:{info.port}")

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        pass

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.targets.pop(name, None)
        print(f"lost   {name}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Send a synthetic gamepad to receivers")
    ap.add_argument("--only", help="substring; send only to matching receiver names")
    ap.add_argument("--list", action="store_true", help="discover, print, exit")
    ap.add_argument("--seconds", type=float, default=30.0, help="how long to send")
    ap.add_argument("--rate", type=float, default=60.0, help="packets per second")
    args = ap.parse_args()

    zc = Zeroconf()
    finder = Finder()
    ServiceBrowser(zc, SERVICE_TYPE, finder)

    print(f"browsing for {SERVICE_TYPE} …")
    time.sleep(3.0)

    targets = {
        name: addr
        for name, addr in finder.targets.items()
        if not args.only or args.only.lower() in name.lower()
    }

    if not targets:
        print("no receivers found. Is one running, and on the same Wi-Fi?", file=sys.stderr)
        zc.close()
        return 1

    if args.list:
        zc.close()
        return 0

    print(f"\nsending to {len(targets)} receiver(s) for {args.seconds:g}s — ctrl-C to stop")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    seq = 0
    started = time.monotonic()
    interval = 1.0 / args.rate

    try:
        while time.monotonic() - started < args.seconds:
            t = time.monotonic() - started
            angle = t * 2.0

            lx = int(math.cos(angle) * 30000)
            ly = int(math.sin(angle) * 30000)
            rx = int(math.cos(-angle * 1.7) * 24000)
            ry = int(math.sin(-angle * 1.7) * 24000)
            lt = int(abs(math.sin(t)) * 255)
            rt = 255 - lt
            buttons = 1 << (int(t * 2) % 15)

            seq = (seq + 1) & 0xFFFFFFFF
            payload = PACKET.pack(
                MAGIC, VERSION, 0, seq, buttons, lx, ly, rx, ry, lt, rt
            )
            for host, port in targets.values():
                sock.sendto(payload, (host, port))

            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        # Leave every receiver centred rather than holding the last frame.
        neutral = PACKET.pack(MAGIC, VERSION, 0, (seq + 1) & 0xFFFFFFFF, 0, 0, 0, 0, 0, 0, 0)
        for host, port in targets.values():
            sock.sendto(neutral, (host, port))
        sock.close()
        zc.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
