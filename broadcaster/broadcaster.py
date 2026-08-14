"""Desktop broadcaster: read every controller on this machine, send them all out.

The counterpart to the iOS app, for the controllers a phone cannot reach —
anything wired over USB, plus Bluetooth pads iOS does not support. Each
controller gets its own index in the packet, so one receiver can present several
virtual gamepads.

    pip install pygame zeroconf
    python broadcaster.py                 # discover receivers, send to all
    python broadcaster.py --list          # show controllers and receivers, exit

SDL (via pygame) is doing the hard part: it normalises Xbox, PlayStation,
Switch and generic HID pads to one button layout, wired or wireless, on Windows,
macOS and Linux alike. Reimplementing that per-platform would be the whole
project.
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "receiver"))

from packets import MAX_PADS, describe, pack  # noqa: E402

SERVICE_TYPE = "_btgamepadcore._udp.local."

# SDL's GameController layout -> our wire bits. SDL already maps each physical
# pad onto this standard set, so this table is the only mapping we own.
SDL_BUTTON_TO_BIT = {
    0: 0,    # A / Cross          -> south
    1: 1,    # B / Circle         -> east
    2: 2,    # X / Square         -> west
    3: 3,    # Y / Triangle       -> north
    4: 6,    # Back / Share       -> select
    5: 14,   # Guide / PS         -> guide
    6: 7,    # Start / Options    -> start
    7: 8,    # Left stick click   -> L3
    8: 9,    # Right stick click  -> R3
    9: 4,    # Left shoulder      -> L1
    10: 5,   # Right shoulder     -> R1
    11: 10,  # D-pad up
    12: 11,  # D-pad down
    13: 12,  # D-pad left
    14: 13,  # D-pad right
}


def axis_to_wire(value: float) -> int:
    """SDL reports -1.0..1.0. The wire wants -32767..32767 with +Y up."""
    return int(max(-1.0, min(1.0, value)) * 32767)


def trigger_to_wire(value: float) -> int:
    """SDL reports triggers as -1.0 (released) .. 1.0 (pulled)."""
    return int(max(0.0, (value + 1.0) / 2.0) * 255)


class Discovery:
    """Finds receivers over Bonjour, exactly as the iOS app does."""

    def __init__(self):
        self.targets: dict[str, tuple[str, int]] = {}
        self._zc = None
        self._browser = None

    def start(self):
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

        outer = self

        class Listener(ServiceListener):
            def add_service(self, zc, type_, name):
                info = zc.get_service_info(type_, name)
                if not info or not info.addresses:
                    return
                host = socket.inet_ntoa(info.addresses[0])
                outer.targets[name] = (host, info.port)
                label = name.removesuffix("." + SERVICE_TYPE)
                print(f"receiver found: {label} -> {host}:{info.port}")

            def update_service(self, zc, type_, name):
                pass

            def remove_service(self, zc, type_, name):
                if outer.targets.pop(name, None):
                    print(f"receiver gone: {name}")

        self._zc = Zeroconf()
        self._browser = ServiceBrowser(self._zc, SERVICE_TYPE, Listener())

    def stop(self):
        if self._zc:
            self._zc.close()


class Controllers:
    """Open controllers, keyed by a stable index that becomes the wire pad id."""

    def __init__(self, max_pads: int):
        import pygame

        self.pygame = pygame
        self.max_pads = min(max_pads, MAX_PADS)
        self.pads: dict[int, object] = {}
        self.names: dict[int, str] = {}

        pygame.init()
        pygame.joystick.init()
        self.rescan()

    def rescan(self) -> None:
        pygame = self.pygame
        pygame.joystick.quit()
        pygame.joystick.init()

        self.pads.clear()
        self.names.clear()
        for i in range(min(pygame.joystick.get_count(), self.max_pads)):
            pad = pygame.joystick.Joystick(i)
            pad.init()
            self.pads[i] = pad
            self.names[i] = pad.get_name()

    def read(self, index: int) -> tuple[int, int, int, int, int, int, int]:
        pad = self.pads[index]

        buttons = 0
        for sdl_button, bit in SDL_BUTTON_TO_BIT.items():
            if sdl_button < pad.get_numbuttons() and pad.get_button(sdl_button):
                buttons |= 1 << bit

        # Not every pad reports the d-pad as buttons; many use a hat instead.
        for hat_index in range(pad.get_numhats()):
            hx, hy = pad.get_hat(hat_index)
            if hy > 0: buttons |= 1 << 10
            if hy < 0: buttons |= 1 << 11
            if hx < 0: buttons |= 1 << 12
            if hx > 0: buttons |= 1 << 13

        def axis(n: int) -> float:
            return pad.get_axis(n) if n < pad.get_numaxes() else 0.0

        # SDL's Y axes grow downward; the wire format has +Y up.
        lx = axis_to_wire(axis(0))
        ly = -axis_to_wire(axis(1))
        rx = axis_to_wire(axis(2))
        ry = -axis_to_wire(axis(3))
        lt = trigger_to_wire(axis(4))
        rt = trigger_to_wire(axis(5))

        return buttons, lx, ly, rx, ry, lt, rt


def main() -> int:
    ap = argparse.ArgumentParser(description="Broadcast this machine's controllers")
    ap.add_argument("--list", action="store_true", help="show what is attached, then exit")
    ap.add_argument("--rate", type=float, default=60.0, help="frames per second (default 60)")
    ap.add_argument("--max-pads", type=int, default=4, help="controllers to send (default 4)")
    ap.add_argument("--host", help="send to this address directly, skipping discovery")
    ap.add_argument("--port", type=int, default=27900, help="port for --host")
    ap.add_argument("-v", "--verbose", action="store_true", help="print button changes")
    args = ap.parse_args()

    try:
        controllers = Controllers(args.max_pads)
    except ImportError:
        print("needs pygame:  pip install pygame zeroconf", file=sys.stderr)
        return 2

    if not controllers.pads:
        print("no controllers found. Plug one in or pair it, then try again.",
              file=sys.stderr)
        return 1

    print(f"{len(controllers.pads)} controller(s):")
    for index, name in controllers.names.items():
        print(f"  pad {index}: {name}")

    discovery = None
    if args.host:
        targets = {"manual": (args.host, args.port)}
    else:
        discovery = Discovery()
        discovery.start()
        print("\nlooking for receivers…")
        time.sleep(3.0)
        targets = discovery.targets

    if args.list:
        if discovery:
            discovery.stop()
        return 0

    if not targets:
        print("no receivers found. Start one on the machine you want to control.",
              file=sys.stderr)
        if discovery:
            discovery.stop()
        return 1

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    seq = 0
    last: dict[int, int] = {}
    interval = 1.0 / args.rate
    pygame = controllers.pygame

    print(f"\nbroadcasting to {len(targets)} receiver(s) at {args.rate:g}Hz. Ctrl-C to stop.")
    try:
        while True:
            pygame.event.pump()

            # Hot-plug: a controller appearing or vanishing mid-session is normal
            # when there is a pile of them on the desk.
            for event in pygame.event.get():
                if event.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED):
                    controllers.rescan()
                    print(f"controllers changed: {len(controllers.pads)} attached")

            seq = (seq + 1) & 0xFFFFFFFF
            for index in list(controllers.pads):
                try:
                    state = controllers.read(index)
                except Exception:
                    continue  # pad vanished between pump and read

                payload = pack(index, seq, *state)
                for host, port in (targets if args.host else discovery.targets).values():
                    sock.sendto(payload, (host, port))

                if args.verbose and state[0] != last.get(index):
                    last[index] = state[0]
                    print(f"  pad {index}: {describe(state[0])}")

            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        # Leave every receiver centred rather than holding the last frame.
        for index in controllers.pads:
            neutral = pack(index, (seq + 1) & 0xFFFFFFFF, 0, 0, 0, 0, 0, 0, 0)
            for host, port in (targets if args.host else discovery.targets).values():
                sock.sendto(neutral, (host, port))
        sock.close()
        if discovery:
            discovery.stop()

    return 0


if __name__ == "__main__":
    sys.exit(main())
