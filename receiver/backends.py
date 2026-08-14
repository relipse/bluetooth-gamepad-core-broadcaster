"""Virtual gamepad backends, one per host platform.

The wire protocol is platform-neutral; this is the only layer that is not.
Injecting a system-wide virtual gamepad is an OS-privileged act, and each OS
draws that line somewhere different — see PLATFORMS.md for what is and is not
possible where.
"""

from __future__ import annotations

import platform
from abc import ABC, abstractmethod

# Wire bit index -> logical button name. Backends map these to their own codes.
BUTTONS = [
    "south", "east", "west", "north",
    "lb", "rb",
    "select", "start",
    "ls", "rs",
    "dpad_up", "dpad_down", "dpad_left", "dpad_right",
    "guide",
]


class PadBackend(ABC):
    """A virtual gamepad the OS presents to games as a real device."""

    name = "abstract"

    @abstractmethod
    def apply(self, buttons: int, lx: int, ly: int, rx: int, ry: int,
              lt: int, rt: int) -> None:
        """Push a full input frame. Called once per received packet."""

    @abstractmethod
    def neutral(self) -> None:
        """Zero every axis and release every button."""

    def close(self) -> None:
        self.neutral()


class WindowsBackend(PadBackend):
    """ViGEmBus via vgamepad. Presents an Xbox 360 pad.

    Xbox 360 rather than DS4 because XInput is accepted universally by Windows
    games, while DirectInput support is patchy.
    """

    name = "Windows / ViGEmBus (virtual Xbox 360 pad)"

    def __init__(self) -> None:
        import vgamepad as vg

        self._vg = vg
        self._pad = vg.VX360Gamepad()
        self._map = {
            "south": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
            "east": vg.XUSB_BUTTON.XUSB_GAMEPAD_B,
            "west": vg.XUSB_BUTTON.XUSB_GAMEPAD_X,
            "north": vg.XUSB_BUTTON.XUSB_GAMEPAD_Y,
            "lb": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
            "rb": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
            "select": vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
            "start": vg.XUSB_BUTTON.XUSB_GAMEPAD_START,
            "ls": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB,
            "rs": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB,
            "dpad_up": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
            "dpad_down": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
            "dpad_left": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
            "dpad_right": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
            "guide": vg.XUSB_BUTTON.XUSB_GAMEPAD_GUIDE,
        }

    def apply(self, buttons, lx, ly, rx, ry, lt, rt) -> None:
        for bit, key in enumerate(BUTTONS):
            xusb = self._map[key]
            if buttons & (1 << bit):
                self._pad.press_button(button=xusb)
            else:
                self._pad.release_button(button=xusb)
        # XInput agrees with the wire format that +Y is up, so no flip here.
        self._pad.left_joystick(x_value=lx, y_value=ly)
        self._pad.right_joystick(x_value=rx, y_value=ry)
        self._pad.left_trigger(value=lt)
        self._pad.right_trigger(value=rt)
        self._pad.update()

    def neutral(self) -> None:
        self._pad.reset()
        self._pad.update()


class LinuxBackend(PadBackend):
    """/dev/uinput via python-evdev. No driver install, but needs write access
    to /dev/uinput (a udev rule, or run as root).

    Also covers Steam Deck and any Linux handheld.
    """

    name = "Linux / uinput (virtual Xbox 360 pad)"

    def __init__(self) -> None:
        from evdev import AbsInfo, UInput
        from evdev import ecodes as e

        self._e = e
        stick = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
        trig = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
        hat = AbsInfo(value=0, min=-1, max=1, fuzz=0, flat=0, resolution=0)

        self._map = {
            "south": e.BTN_SOUTH, "east": e.BTN_EAST,
            "west": e.BTN_WEST, "north": e.BTN_NORTH,
            "lb": e.BTN_TL, "rb": e.BTN_TR,
            "select": e.BTN_SELECT, "start": e.BTN_START,
            "ls": e.BTN_THUMBL, "rs": e.BTN_THUMBR,
            "guide": e.BTN_MODE,
        }
        caps = {
            e.EV_KEY: list(self._map.values()),
            e.EV_ABS: [
                (e.ABS_X, stick), (e.ABS_Y, stick),
                (e.ABS_RX, stick), (e.ABS_RY, stick),
                (e.ABS_Z, trig), (e.ABS_RZ, trig),
                (e.ABS_HAT0X, hat), (e.ABS_HAT0Y, hat),
            ],
        }
        # Xbox 360 vendor/product so udev, SDL and Steam apply their existing
        # mappings instead of treating this as an unknown device.
        self._ui = UInput(
            caps,
            name="Bluetooth Gamepad Core Broadcaster",
            vendor=0x045E,
            product=0x028E,
            version=0x0110,
        )

    def apply(self, buttons, lx, ly, rx, ry, lt, rt) -> None:
        e = self._e
        for bit, key in enumerate(BUTTONS):
            code = self._map.get(key)
            if code is not None:
                self._ui.write(e.EV_KEY, code, 1 if buttons & (1 << bit) else 0)

        # The kernel's joystick convention is +Y *down*, the opposite of both
        # the wire format and XInput. This flip is required, not cosmetic.
        self._ui.write(e.EV_ABS, e.ABS_X, lx)
        self._ui.write(e.EV_ABS, e.ABS_Y, -ly)
        self._ui.write(e.EV_ABS, e.ABS_RX, rx)
        self._ui.write(e.EV_ABS, e.ABS_RY, -ry)
        self._ui.write(e.EV_ABS, e.ABS_Z, lt)
        self._ui.write(e.EV_ABS, e.ABS_RZ, rt)

        # Dpad is a hat, not four buttons. Both pressed cancels to centre.
        hat_x = bool(buttons & (1 << 13)) - bool(buttons & (1 << 12))
        hat_y = bool(buttons & (1 << 11)) - bool(buttons & (1 << 10))
        self._ui.write(e.EV_ABS, e.ABS_HAT0X, hat_x)
        self._ui.write(e.EV_ABS, e.ABS_HAT0Y, hat_y)

        self._ui.syn()

    def neutral(self) -> None:
        self.apply(0, 0, 0, 0, 0, 0, 0)

    def close(self) -> None:
        self.neutral()
        self._ui.close()


class MacOSBackend(PadBackend):
    """IOHIDUserDevice via the `vpad` helper. Presents a real HID gamepad.

    macOS has no in-process route to this: creating a virtual HID device is
    gated behind euid 0 (or a restricted Apple entitlement). The helper is a
    separate root process so the privileged surface stays about 40 lines of C,
    and it dies with the parent rather than outliving it.
    """

    name = "macOS / IOHIDUserDevice (virtual HID gamepad)"

    # Requires the restricted entitlement com.apple.developer.hid.virtual.device
    # on a real provisioning profile. Root is NOT a substitute: AMFI kills any
    # ad-hoc signed binary that claims it. Until Apple grants it, detect() picks
    # MacOSKeyboardMouseBackend instead. See PLATFORMS.md.

    # Bit index in the wire mask -> HID button number. The dpad is deliberately
    # absent: it travels as a hat switch, which is what HID gamepads use.
    _HID_BUTTON = {
        0: 1, 1: 2, 2: 3, 3: 4,      # south, east, west, north
        4: 5, 5: 6,                  # lb, rb
        6: 7, 7: 8,                  # select, start
        8: 9, 9: 10,                 # ls, rs
        14: 11,                      # guide
    }

    # (up, right, down, left) -> HID hat value. 0x0F is the null/centred state.
    _HAT = {
        (1, 0, 0, 0): 0, (1, 1, 0, 0): 1, (0, 1, 0, 0): 2, (0, 1, 1, 0): 3,
        (0, 0, 1, 0): 4, (0, 0, 1, 1): 5, (0, 0, 0, 1): 6, (1, 0, 0, 1): 7,
    }

    def __init__(self) -> None:
        import os
        import struct
        import subprocess

        self._struct = struct.Struct("<BhhhhBBBH")
        helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "macos", "vpad")

        if not os.path.exists(helper):
            raise UnsupportedPlatform(
                f"helper not built. Run:\n"
                f"  clang -O2 -o {helper} {helper}.c "
                f"-framework IOKit -framework CoreFoundation"
            )

        self._proc = subprocess.Popen(
            [helper],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

        # Wait for the helper's READY handshake so a permission failure is
        # reported now, not as silent nothing-happens later.
        line = self._proc.stdout.readline().strip()
        if line != b"READY":
            err = self._proc.stderr.read().decode(errors="replace").strip()
            self._proc.kill()
            raise UnsupportedPlatform(
                (err or "vpad exited without becoming ready.")
                + "\n\nRun the receiver with sudo:  sudo python3 receiver.py"
            )

    def apply(self, buttons, lx, ly, rx, ry, lt, rt) -> None:
        hid_buttons = 0
        for bit, number in self._HID_BUTTON.items():
            if buttons & (1 << bit):
                hid_buttons |= 1 << (number - 1)

        direction = (
            bool(buttons & (1 << 10)), bool(buttons & (1 << 13)),
            bool(buttons & (1 << 11)), bool(buttons & (1 << 12)),
        )
        hat = self._HAT.get(tuple(int(d) for d in direction), 0x0F)

        # HID gamepads use +Y *down*, the opposite of both the wire format and
        # XInput. This flip is required, not cosmetic. -32768 has no positive
        # counterpart in int16, so clamp before negating.
        report = self._struct.pack(
            1,
            max(-32767, lx), -max(-32767, ly),
            max(-32767, rx), -max(-32767, ry),
            lt, rt,
            hat,  # upper nibble is declared constant padding in the descriptor
            hid_buttons,
        )
        try:
            self._proc.stdin.write(report)
        except BrokenPipeError:
            raise RuntimeError("vpad helper exited; virtual pad is gone.") from None

    def neutral(self) -> None:
        self.apply(0, 0, 0, 0, 0, 0, 0)

    def close(self) -> None:
        try:
            self.neutral()
            self._proc.stdin.close()
        except (BrokenPipeError, ValueError):
            pass
        self._proc.terminate()
        self._proc.wait(timeout=2)


class MacOSKeyboardMouseBackend(PadBackend):
    """CoreGraphics event synthesis. The macOS path that works today.

    Needs Accessibility permission (System Settings -> Privacy & Security ->
    Accessibility) rather than an Apple-granted entitlement, so it is grantable
    locally. Trade-off: the left stick becomes WASD and loses its analog range.
    The right stick stays analog by driving relative mouse movement.
    """

    name = "macOS / CGEvent (keyboard + mouse, no analog left stick)"

    def __init__(self) -> None:
        import macos_input

        self._mapper = macos_input.KeyboardMouseMapper()

    def apply(self, buttons, lx, ly, rx, ry, lt, rt) -> None:
        self._mapper.apply(buttons, lx, ly, rx, ry, lt, rt)

    def neutral(self) -> None:
        self._mapper.release_all()


class BluetoothGamepadBackend(PadBackend):
    """Re-emit input as a real Bluetooth gamepad. Linux only.

    The output side of the project rather than the input side: instead of
    creating a virtual pad for *this* machine, it makes this machine appear as a
    controller to some *other* device — a Mac, a PC, a phone, a TV — with no
    software installed there.

    One Bluetooth radio can only be one controller, so each pad index needs its
    own adapter (hci0, hci1, …).
    """

    name = "Linux / Bluetooth HID (appears as a real gamepad)"

    def __init__(self, adapter: str = "hci0", label: str = "BTGC Gamepad"):
        import btgadget

        self._gadget = btgadget.BluetoothGamepad(adapter=adapter, name=label)
        self._gadget.start()
        self.name = f"Bluetooth HID gamepad on {adapter}"

    def apply(self, buttons, lx, ly, rx, ry, lt, rt) -> None:
        self._gadget.send(buttons, lx, ly, rx, ry, lt, rt)

    def neutral(self) -> None:
        self._gadget.send(0, 0, 0, 0, 0, 0, 0)

    def close(self) -> None:
        self.neutral()
        self._gadget.stop()


class NullBackend(PadBackend):
    """Decodes and reports, but injects nothing.

    For testing the network path without a macOS receiver typing into whatever
    window happens to be focused, or a Windows one moving a real cursor.
    """

    name = "dry run (no input injected)"

    def __init__(self) -> None:
        self.frames = 0
        self.last = None

    def apply(self, buttons, lx, ly, rx, ry, lt, rt) -> None:
        self.frames += 1
        self.last = (buttons, lx, ly, rx, ry, lt, rt)

    def neutral(self) -> None:
        self.last = (0, 0, 0, 0, 0, 0, 0)


class UnsupportedPlatform(RuntimeError):
    pass


_ANDROID_HELP = """Android cannot host this receiver without root.

Creating a virtual gamepad means writing to /dev/uinput, which is not reachable
by a normal app. Accessibility services can inject taps and keys but not
absolute axes, so they cannot express a thumbstick.

On a rooted device the Linux backend works as-is. See PLATFORMS.md."""


def bluetooth_factory(adapters: list[str]):
    """`make(index) -> BluetoothGamepadBackend`, one adapter per controller.

    A radio has one Bluetooth address and a host identifies controllers by
    address, so two emulated pads cannot share one adapter. Extra controllers
    are refused rather than silently merged into one.
    """
    if platform.system() != "Linux":
        raise UnsupportedPlatform(
            "Acting as a Bluetooth gamepad needs Linux. macOS and Windows have no\n"
            "API for the HID peripheral role — the same restriction that stops the\n"
            "iPhone doing it. See PLATFORMS.md."
        )

    def make(index: int):
        if index >= len(adapters):
            print(
                f"pad {index}: no Bluetooth adapter left for it. One radio can only "
                f"be one controller; pass --bt-adapter once per pad "
                f"(currently: {', '.join(adapters)})."
            )
            return None
        return BluetoothGamepadBackend(adapters[index], f"BTGC Gamepad {index + 1}")

    return make


def factory(dry_run: bool = False):
    """Return `make(index) -> PadBackend`, one virtual pad per controller.

    Windows and Linux create a genuinely separate pad per index. macOS cannot:
    CGEvent synthesises keyboard and mouse for the whole machine, and a second
    controller typing into the same window is worse than useless — so only pad 0
    injects there.
    """
    system = platform.system()

    if dry_run:
        return lambda index: NullBackend()

    if system == "Darwin":
        primary = detect()

        def make_darwin(index: int):
            if index == 0:
                return primary
            print(f"pad {index}: ignored — macOS drives keyboard and mouse, "
                  "which only one controller can meaningfully share")
            return NullBackend()

        return make_darwin

    # Each call builds a new device, so index N becomes virtual gamepad N.
    return lambda index: detect()


def detect(dry_run: bool = False) -> PadBackend:
    """Pick a backend for this host, or explain precisely why there isn't one."""
    if dry_run:
        return NullBackend()

    system = platform.system()

    if system == "Windows":
        return WindowsBackend()
    if system == "Linux":
        # Android reports as Linux; distinguish so the error is accurate.
        if "ANDROID_STORAGE" in __import__("os").environ:
            raise UnsupportedPlatform(_ANDROID_HELP)
        return LinuxBackend()
    if system == "Darwin":
        # Prefer a true HID gamepad, but it only works if Apple has granted the
        # restricted virtual-HID entitlement. Fall back rather than fail.
        try:
            return MacOSBackend()
        except (UnsupportedPlatform, OSError):
            return MacOSKeyboardMouseBackend()

    raise UnsupportedPlatform(f"No virtual gamepad backend for {system!r}.")
