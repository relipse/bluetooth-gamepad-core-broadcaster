"""Read this laptop's keyboards and gamepads through evdev.

Gamepads are always live. The keyboard is only sent to the console while
captured (F12), and capturing takes it away from the desktop so that steering
does not also type into whatever window is focused.
"""

from __future__ import annotations

import select
import threading
import time

import evdev
from evdev import ecodes as e

TOGGLE_KEY = e.KEY_F12
CTRL = {e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL}

SLOT_KEYS = {e.KEY_1: 0, e.KEY_2: 1, e.KEY_3: 2, e.KEY_4: 3}

KEYS = {
    e.KEY_L: "A", e.KEY_K: "B", e.KEY_SPACE: "B", e.KEY_I: "X", e.KEY_J: "Y",
    e.KEY_Q: "L", e.KEY_E: "R", e.KEY_1: "ZL", e.KEY_3: "ZR",
    e.KEY_T: "UP", e.KEY_G: "DOWN", e.KEY_F: "LEFT", e.KEY_H: "RIGHT",
    e.KEY_ENTER: "PLUS", e.KEY_BACKSPACE: "MINUS",
    e.KEY_ESC: "HOME", e.KEY_HOME: "HOME", e.KEY_P: "CAPTURE",
    e.KEY_X: "LS", e.KEY_M: "RS",
}
LEFT_STICK = {e.KEY_W: (0, 1), e.KEY_S: (0, -1), e.KEY_A: (-1, 0), e.KEY_D: (1, 0)}
RIGHT_STICK = {e.KEY_UP: (0, 1), e.KEY_DOWN: (0, -1),
               e.KEY_LEFT: (-1, 0), e.KEY_RIGHT: (1, 0)}

KEY_HELP = """\
  F12 or Ctrl+\\  start / stop sending the keyboard (Ctrl+C quits either way)
  Ctrl+1 ... 4   choose which controller the keyboard plays
  W A S D        left stick          arrow keys   right stick
  L  K  I  J     A  B  X  Y          Space        B
  Q  E           L  R                1  3         ZL  ZR
  T F G H        d-pad               X  M         press left / right stick
  Enter          +                   Backspace    -
  Esc            HOME                P            Capture"""

# By position, not label: the bottom button is always B, as on a Pro Controller.
PAD_BUTTONS = {
    e.BTN_SOUTH: "B", e.BTN_EAST: "A", e.BTN_NORTH: "X", e.BTN_WEST: "Y",
    e.BTN_TL: "L", e.BTN_TR: "R", e.BTN_TL2: "ZL", e.BTN_TR2: "ZR",
    e.BTN_SELECT: "MINUS", e.BTN_START: "PLUS", e.BTN_MODE: "HOME",
    e.BTN_THUMBL: "LS", e.BTN_THUMBR: "RS", e.BTN_Z: "CAPTURE",
    e.BTN_DPAD_UP: "UP", e.BTN_DPAD_DOWN: "DOWN",
    e.BTN_DPAD_LEFT: "LEFT", e.BTN_DPAD_RIGHT: "RIGHT",
}
DEADZONE = 0.08


def _stick_from_keys(held: set[int], mapping: dict) -> tuple[float, float]:
    x = sum(v[0] for k, v in mapping.items() if k in held)
    y = sum(v[1] for k, v in mapping.items() if k in held)
    scale = 0.7071 if x and y else 1.0
    return float(x * scale), float(y * scale)


def keyboard_state(held: set[int]):
    return ({KEYS[k] for k in held if k in KEYS},
            _stick_from_keys(held, LEFT_STICK), _stick_from_keys(held, RIGHT_STICK))


class Gamepad:
    def __init__(self, device: evdev.InputDevice):
        self.device = device
        self.slot = 0
        caps = device.capabilities()
        self.info = dict(caps.get(e.EV_ABS, []))
        self.keys = set(device.active_keys())
        self.axes = {code: info.value for code, info in self.info.items()}
        self.buttons = dict(PAD_BUTTONS)
        if device.info.vendor == 0x045E or "box" in device.name.lower():
            # The Xbox drivers report X and Y by label, which lands them on
            # each other's positions.
            self.buttons[e.BTN_NORTH], self.buttons[e.BTN_WEST] = "Y", "X"
        # Pads with no RX/RY use Z/RZ as the right stick, not as triggers.
        if e.ABS_RX in self.info:
            self.right_axes, self.triggers = (e.ABS_RX, e.ABS_RY), {e.ABS_Z: "ZL", e.ABS_RZ: "ZR"}
        else:
            self.right_axes, self.triggers = (e.ABS_Z, e.ABS_RZ), {}
        self.triggers |= {e.ABS_BRAKE: "ZL", e.ABS_GAS: "ZR"}

    def _axis(self, code: int) -> float:
        info = self.info.get(code)
        if info is None or info.max <= info.min:
            return 0.0
        value = 2 * (self.axes[code] - info.min) / (info.max - info.min) - 1
        return 0.0 if abs(value) < DEADZONE else value

    def feed(self, event) -> None:
        if event.type == e.EV_KEY:
            (self.keys.add if event.value else self.keys.discard)(event.code)
        elif event.type == e.EV_ABS:
            self.axes[event.code] = event.value

    def state(self):
        pressed = {self.buttons[k] for k in self.keys if k in self.buttons}
        for code, name in self.triggers.items():
            info = self.info.get(code)
            if info and self.axes[code] > info.min + (info.max - info.min) * 0.3:
                pressed.add(name)
        hat_x, hat_y = self.axes.get(e.ABS_HAT0X, 0), self.axes.get(e.ABS_HAT0Y, 0)
        if hat_x:
            pressed.add("RIGHT" if hat_x > 0 else "LEFT")
        if hat_y:
            pressed.add("DOWN" if hat_y > 0 else "UP")
        # evdev is +Y down, the console +Y up.
        return (pressed, (self._axis(e.ABS_X), -self._axis(e.ABS_Y) + 0.0),
                (self._axis(self.right_axes[0]), -self._axis(self.right_axes[1]) + 0.0))


class Inputs:
    """Shares keyboards and gamepads out between `slots` controllers.

    One thread calls poll(); each controller's thread calls state(slot).
    """

    def __init__(self, capture: bool = False, log=print, slots: int = 1):
        self.slots = slots
        self.keyboard_slot = 0
        self.lock = threading.Lock()
        self.log = log
        self.keyboards: dict[str, evdev.InputDevice] = {}
        self.pads: dict[str, Gamepad] = {}
        self.held: set[int] = set()
        self.captured = False
        self.want_capture = capture
        self.quit = False
        self._ignored: set[str] = set()
        self._next_scan = 0.0

    def _scan(self) -> None:
        self._next_scan = time.monotonic() + 2
        paths = set(evdev.list_devices())
        self._ignored &= paths
        for path in paths - self._ignored - self.keyboards.keys() - self.pads.keys():
            try:
                device = evdev.InputDevice(path)
                keys = set(device.capabilities().get(e.EV_KEY, []))
                if e.BTN_SOUTH in keys:
                    pad = Gamepad(device)
                    used = [p.slot for p in self.pads.values()]
                    pad.slot = min(range(self.slots), key=used.count)
                    self.pads[path] = pad
                    self.log(f"gamepad: {device.name} -> controller {pad.slot + 1}")
                elif {e.KEY_A, e.KEY_Z, e.KEY_SPACE} <= keys:
                    if self.captured:
                        device.grab()
                    self.keyboards[path] = device
                    self.log(f"keyboard: {device.name}")
                else:
                    device.close()
                    self._ignored.add(path)
            except OSError:
                continue                # vanished or not ready; next scan

    def _apply_capture(self) -> None:
        if self.want_capture == self.captured:
            return
        # Grabbing while a key is down would hide its release from the desktop,
        # which would then repeat that key forever. The reverse is also true.
        try:
            if any(k.active_keys() for k in self.keyboards.values()):
                return
            for keyboard in self.keyboards.values():
                keyboard.grab() if self.want_capture else keyboard.ungrab()
        except OSError:
            pass                        # unplugged; poll() drops it
        self.captured = self.want_capture
        self.held.clear()
        self.log(f"keyboard -> CONTROLLER {self.keyboard_slot + 1} (F12 to release)"
                 if self.captured
                 else "keyboard -> desktop (F12 to send it to the console)")

    def _key(self, event) -> None:
        if event.type != e.EV_KEY or event.value == 2:
            return
        (self.held.add if event.value else self.held.discard)(event.code)
        # Ctrl+\\ as well, since laptops often put a media function on F12.
        if event.value and (event.code == TOGGLE_KEY or
                            event.code == e.KEY_BACKSLASH and self.held & CTRL):
            self.want_capture = not self.captured
        slot = SLOT_KEYS.get(event.code, self.slots)
        if self.captured and event.value and self.held & CTRL and slot < self.slots:
            self.keyboard_slot = slot
            self.held.clear()           # these keys also have controller meanings
            self.held.add(e.KEY_LEFTCTRL)
            self.log(f"keyboard -> CONTROLLER {slot + 1}")
        if (self.captured and event.code == e.KEY_C and event.value
                and self.held & CTRL):
            self.quit = True

    def poll(self, timeout: float = 0.0) -> None:
        if time.monotonic() >= self._next_scan:
            with self.lock:
                self._scan()
        devices = {d.fd: (path, d) for path, d in self.keyboards.items()}
        devices |= {p.device.fd: (path, p) for path, p in self.pads.items()}
        if not devices:
            time.sleep(timeout)
        ready = select.select(list(devices), [], [], timeout)[0] if devices else []
        with self.lock:
            self._read(devices, ready)

    def _read(self, devices: dict, ready: list[int]) -> None:
        for fd in ready:
            path, source = devices[fd]
            try:
                if isinstance(source, Gamepad):
                    for event in source.device.read():
                        source.feed(event)
                else:
                    for event in source.read():
                        self._key(event)
            except OSError:
                self.log("input device unplugged")
                self.pads.pop(path, None)
                if self.keyboards.pop(path, None):
                    self.held.clear()   # its key releases will never arrive
        self._apply_capture()

    def state(self, slot: int = 0):
        with self.lock:
            return self._state(slot)

    def _state(self, slot: int):
        playing = self.captured and self.keyboard_slot == slot
        pressed, left, right = keyboard_state(self.held if playing else set())
        for pad in self.pads.values():
            if pad.slot != slot:
                continue
            buttons, pad_left, pad_right = pad.state()
            pressed = pressed | buttons
            left = pad_left if pad_left != (0.0, 0.0) else left
            right = pad_right if pad_right != (0.0, 0.0) else right
        return pressed, left, right

    def close(self) -> None:
        for device in [*self.keyboards.values(), *(p.device for p in self.pads.values())]:
            try:
                device.close()          # closing also releases a grab
            except OSError:
                pass
