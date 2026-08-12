"""Bluetooth Gamepad Core Broadcaster receiver.

Gamepad frames from the iOS broadcaster -> a virtual gamepad on this host.

    Windows:  pip install vgamepad zeroconf
    Linux:    pip install evdev zeroconf
    macOS:    pip install zeroconf
    python receiver.py                 # Wi-Fi (default, lowest latency)
    python receiver.py --bluetooth     # BLE, no shared network needed

Run one of these on every machine you want to control. Over Wi-Fi the phone
discovers them all and broadcasts to each one holding a slot. See ../PROTOCOL.md
for the wire format and ../PLATFORMS.md for which hosts can run this.
"""

import argparse
import socket
import sys
import time

import backends
from packets import PACKET, VERSION, PacketSink

SERVICE_TYPE = "_btgamepadcore._udp.local."
# Bonjour caps service types at 15 characters (RFC 6763), so the full product
# name cannot be used. Must match serviceType in Transport.swift exactly.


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


class UdpReceiver:
    """Wi-Fi transport. Binds a UDP port and announces it over Bonjour."""

    def __init__(self, port: int, sink: PacketSink):
        self.sink = sink
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", port))
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]

    def advertise(self):
        from zeroconf import ServiceInfo, Zeroconf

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

    def run(self) -> None:
        zc, info = self.advertise()
        print(f"{self.sink.pad.name} ready; waiting for phone "
              f"(timeout {self.sink.timeout}s)")
        try:
            while True:
                try:
                    data, addr = self.sock.recvfrom(64)
                except socket.timeout:
                    self.sink.check_liveness()
                    continue
                self.sink.feed(data, source=addr[0])
        except KeyboardInterrupt:
            print("\nshutting down")
        finally:
            self.sink.pad.close()
            zc.unregister_service(info)
            zc.close()
            self.sock.close()


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="receiver",
        description="Bluetooth Gamepad Core Broadcaster receiver",
    )
    ap.add_argument(
        "--bluetooth",
        action="store_true",
        help="connect over BLE instead of Wi-Fi; no shared network needed, "
        "but latency rises from roughly 3-10ms to 15-30ms",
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

    sink = PacketSink(pad, timeout=args.timeout, verbose=args.verbose)

    if args.bluetooth:
        import ble

        print(f"{pad.name} ready; Bluetooth transport")
        return ble.run(sink)

    UdpReceiver(args.port, sink).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
