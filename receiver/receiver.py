"""Bluetooth Gamepad Core Broadcaster receiver.

UDP gamepad packets from the iOS broadcaster -> a virtual gamepad on this host.

    Windows:  pip install vgamepad zeroconf
    Linux:    pip install evdev zeroconf
    python receiver.py

Run one of these on every machine you want to control; the phone discovers them
all and broadcasts to each one holding a slot. See ../PROTOCOL.md for the wire
format and ../PLATFORMS.md for which hosts can run this.
"""

import argparse
import socket
import struct
import sys
import time

from zeroconf import ServiceInfo, Zeroconf

import backends

MAGIC = 0x4250
VERSION = 1
PACKET = struct.Struct("<HBBIHhhhhBB")
# Bonjour caps service types at 15 characters (RFC 6763), so the full product
# name cannot be used. Must match serviceType in Transport.swift exactly.
SERVICE_TYPE = "_btgamepadcore._udp.local."


def primary_ipv4() -> str:
    """Address of the interface that would carry traffic to the LAN.

    Connecting a UDP socket sends nothing; it just asks the routing table which
    local address it would use, which beats gethostbyname on multi-homed boxes.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))  # TEST-NET-1, guaranteed unroutable
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def is_newer(seq: int, last: int) -> bool:
    """True if seq is ahead of last, tolerating u32 wraparound."""
    return 0 < ((seq - last) & 0xFFFFFFFF) <= 0x80000000


class Receiver:
    def __init__(self, port: int, timeout: float, verbose: bool, pad: backends.PadBackend):
        self.timeout = timeout
        self.verbose = verbose
        self.pad = pad
        self.last_seq = 0
        self.have_seq = False
        self.connected = False
        self.last_packet_at = 0.0
        self.packets = 0
        self.dropped = 0

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", port))
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]

    def advertise(self) -> tuple[Zeroconf, ServiceInfo]:
        ip = primary_ipv4()
        info = ServiceInfo(
            SERVICE_TYPE,
            f"{socket.gethostname()}.{SERVICE_TYPE}",
            addresses=[socket.inet_aton(ip)],
            port=self.port,
            properties={"version": str(VERSION), "pad": "x360"},
            server=f"{socket.gethostname()}.local.",
        )
        zc = Zeroconf()
        zc.register_service(info)
        print(f"advertising {SERVICE_TYPE} at {ip}:{self.port}")
        return zc, info

    def neutral(self) -> None:
        self.pad.neutral()

    def run(self) -> None:
        zc, info = self.advertise()
        print(f"{self.pad.name} ready; waiting for phone (timeout {self.timeout}s)")
        try:
            while True:
                try:
                    data, addr = self.sock.recvfrom(64)
                except socket.timeout:
                    self.check_liveness()
                    continue

                if len(data) != PACKET.size:
                    self.dropped += 1
                    continue

                magic, version, _flags, seq, buttons, lx, ly, rx, ry, lt, rt = PACKET.unpack(data)
                if magic != MAGIC or version != VERSION:
                    self.dropped += 1
                    continue

                # First packet of a session sets the baseline; a phone restart
                # resets seq to 0, so accept any seq when we have no baseline.
                if self.have_seq and not is_newer(seq, self.last_seq):
                    self.dropped += 1
                    continue
                self.last_seq = seq
                self.have_seq = True

                if not self.connected:
                    print(f"phone connected from {addr[0]}")
                    self.connected = True
                self.last_packet_at = time.monotonic()
                self.packets += 1

                self.pad.apply(buttons, lx, ly, rx, ry, lt, rt)

                if self.verbose and self.packets % 200 == 0:
                    print(
                        f"pkts={self.packets} dropped={self.dropped} "
                        f"L=({lx:6d},{ly:6d}) R=({rx:6d},{ry:6d}) "
                        f"T=({lt:3d},{rt:3d}) btn={buttons:015b}"
                    )
        except KeyboardInterrupt:
            print("\nshutting down")
        finally:
            self.pad.close()
            zc.unregister_service(info)
            zc.close()
            self.sock.close()

    def check_liveness(self) -> None:
        if not self.connected:
            return
        if time.monotonic() - self.last_packet_at > self.timeout:
            print("phone went quiet; zeroing pad")
            self.neutral()
            self.connected = False
            # Force a fresh baseline so a reconnect with a low seq is accepted.
            self.have_seq = False


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="receiver",
        description="Bluetooth Gamepad Core Broadcaster: UDP -> virtual Xbox 360 pad",
    )
    ap.add_argument("--port", type=int, default=27900, help="UDP port (default 27900)")
    ap.add_argument(
        "--timeout",
        type=float,
        default=0.25,
        help="seconds without a packet before the pad is zeroed (default 0.25)",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="print periodic state")
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="decode and report but inject nothing; for testing the network path",
    )
    args = ap.parse_args()

    try:
        pad = backends.detect(dry_run=args.dry_run)
    except backends.UnsupportedPlatform as exc:
        print(exc, file=sys.stderr)
        return 2
    except ImportError as exc:
        print(
            f"missing dependency: {exc}\n"
            "Windows: pip install vgamepad zeroconf\n"
            "Linux:   pip install evdev zeroconf",
            file=sys.stderr,
        )
        return 2
    except PermissionError:
        print(
            "cannot open /dev/uinput. Either run as root, or add a udev rule:\n"
            '  echo \'KERNEL=="uinput", MODE="0660", GROUP="input"\' '
            "| sudo tee /etc/udev/rules.d/99-uinput.rules\n"
            "  sudo usermod -aG input $USER   # then log out and back in",
            file=sys.stderr,
        )
        return 2

    Receiver(args.port, args.timeout, args.verbose, pad).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
