"""Keyboard and mouse synthesis for macOS, via CoreGraphics event taps.

This exists because macOS refuses to let unapproved software publish a virtual
HID gamepad: IOHIDUserDeviceCreateWithProperties requires the restricted
entitlement com.apple.developer.hid.virtual.device, and AMFI kills any process
that claims it without a matching provisioning profile. See PLATFORMS.md.

CGEvent needs only Accessibility permission, which the user grants locally, so
this works today on any Mac. The cost is honest and unavoidable: CGEvent has no
concept of an absolute axis, so the left stick becomes WASD and the sticks'
analog range is lost. The right stick keeps its analog feel by driving relative
mouse movement, which is what most Mac games want anyway.
"""

from __future__ import annotations

import ctypes
import ctypes.util

_KEY = {
    "w": 13, "a": 0, "s": 1, "d": 2,
    "q": 12, "e": 14, "r": 15, "f": 3, "c": 8,
    "space": 49, "shift": 56, "tab": 48, "escape": 53,
    "1": 18, "2": 19, "3": 20, "4": 21,
}

# Wire bit -> key name. Sticks, triggers and the d-pad are handled separately.
DEFAULT_BUTTON_KEYS = {
    0: "space",    # south
    1: "c",        # east
    2: "r",        # west
    3: "e",        # north
    4: "q",        # left shoulder
    5: "f",        # right shoulder
    6: "tab",      # select
    7: "escape",   # start
    8: "shift",    # left stick click
    9: "c",        # right stick click
}

# The d-pad drives movement alongside the left stick, rather than sitting on
# number keys. A SNES-style pad has no sticks at all, so without this it cannot
# move; a pad with sticks rarely uses both at once, so nothing is lost.
DPAD_MOVEMENT = {10: "w", 11: "s", 12: "a", 13: "d"}

_HID_TAP = 0          # kCGHIDEventTap
_MOUSE_MOVED = 5      # kCGEventMouseMoved
_LEFT_DOWN, _LEFT_UP = 1, 2
_RIGHT_DOWN, _RIGHT_UP = 3, 4
_BUTTON_LEFT, _BUTTON_RIGHT = 0, 1


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class QuartzEvents:
    """Thin ctypes binding over the handful of CGEvent calls needed here."""

    def __init__(self) -> None:
        path = ctypes.util.find_library("ApplicationServices")
        if not path:
            raise RuntimeError("could not locate ApplicationServices")
        cg = ctypes.CDLL(path)

        cg.CGEventCreate.restype = ctypes.c_void_p
        cg.CGEventCreate.argtypes = [ctypes.c_void_p]
        cg.CGEventGetLocation.restype = _CGPoint
        cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        cg.CGEventCreateKeyboardEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool
        ]
        cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        cg.CGEventCreateMouseEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, _CGPoint, ctypes.c_uint32
        ]
        cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        cg.CFRelease.argtypes = [ctypes.c_void_p]

        self._cg = cg

    def cursor(self) -> _CGPoint:
        event = self._cg.CGEventCreate(None)
        point = self._cg.CGEventGetLocation(event)
        self._cg.CFRelease(event)
        return point

    def key(self, keycode: int, down: bool) -> None:
        event = self._cg.CGEventCreateKeyboardEvent(None, keycode, down)
        self._cg.CGEventPost(_HID_TAP, event)
        self._cg.CFRelease(event)

    def mouse(self, kind: int, point: _CGPoint, button: int = 0) -> None:
        event = self._cg.CGEventCreateMouseEvent(None, kind, point, button)
        self._cg.CGEventPost(_HID_TAP, event)
        self._cg.CFRelease(event)

    def move_by(self, dx: float, dy: float) -> None:
        here = self.cursor()
        self.mouse(_MOUSE_MOVED, _CGPoint(here.x + dx, here.y + dy))


class KeyboardMouseMapper:
    """Turns gamepad frames into key presses and mouse movement.

    Only transitions are posted: holding a button emits one key-down, not one
    per packet, which matters because packets arrive at up to 250 Hz.
    """

    def __init__(self, sensitivity: float = 22.0, deadzone: int = 8000) -> None:
        self.q = QuartzEvents()
        self.sensitivity = sensitivity
        self.deadzone = deadzone
        self._down: set[str] = set()
        self._mouse_down: set[int] = set()

    def _set_key(self, name: str, pressed: bool) -> None:
        if pressed and name not in self._down:
            self._down.add(name)
            self.q.key(_KEY[name], True)
        elif not pressed and name in self._down:
            self._down.discard(name)
            self.q.key(_KEY[name], False)

    def _set_mouse(self, button: int, pressed: bool) -> None:
        if pressed and button not in self._mouse_down:
            self._mouse_down.add(button)
            kind = _LEFT_DOWN if button == _BUTTON_LEFT else _RIGHT_DOWN
            self.q.mouse(kind, self.q.cursor(), button)
        elif not pressed and button in self._mouse_down:
            self._mouse_down.discard(button)
            kind = _LEFT_UP if button == _BUTTON_LEFT else _RIGHT_UP
            self.q.mouse(kind, self.q.cursor(), button)

    def apply(self, buttons: int, lx: int, ly: int, rx: int, ry: int,
              lt: int, rt: int) -> None:
        # Left stick or d-pad -> WASD. Digital, because CGEvent has no analog
        # axis. Either source can assert a direction, so a stickless pad works.
        up = ly > self.deadzone or bool(buttons & (1 << 10))
        down = ly < -self.deadzone or bool(buttons & (1 << 11))
        left = lx < -self.deadzone or bool(buttons & (1 << 12))
        right = lx > self.deadzone or bool(buttons & (1 << 13))

        self._set_key("w", up)
        self._set_key("s", down)
        self._set_key("a", left)
        self._set_key("d", right)

        # Right stick -> relative mouse. This one keeps its analog range:
        # the cube curve gives fine aim near centre and fast turns at the edge.
        dx = self._curve(rx)
        dy = self._curve(ry)
        if dx or dy:
            # Screen Y grows downward; the wire format has +Y up.
            self.q.move_by(dx, -dy)

        for bit, name in DEFAULT_BUTTON_KEYS.items():
            self._set_key(name, bool(buttons & (1 << bit)))

        self._set_mouse(_BUTTON_RIGHT, lt > 40)
        self._set_mouse(_BUTTON_LEFT, rt > 40)

    def _curve(self, value: int) -> float:
        if abs(value) < self.deadzone:
            return 0.0
        span = 32767 - self.deadzone
        normalised = (abs(value) - self.deadzone) / span
        magnitude = (normalised ** 3) * self.sensitivity
        return magnitude if value > 0 else -magnitude

    def release_all(self) -> None:
        for name in list(self._down):
            self._set_key(name, False)
        for button in list(self._mouse_down):
            self._set_mouse(button, False)
