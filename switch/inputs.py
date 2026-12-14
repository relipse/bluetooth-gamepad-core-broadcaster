"""Read this laptop's keyboards and gamepads through evdev, and remap them.

Gamepads are always live. The keyboard is only sent to the console while
captured (F12), and capturing takes it away from the desktop so that steering
does not also type into whatever window is focused.

A physical control is named by a string, its "source": "key:304" is a key or
button, "abs:16-" an axis pushed negative. A mapping is {target: [sources]},
where a target is a Pro Controller button or, for the keyboard, a stick
direction. Mappings belong to a profile: "keyboard", or a gamepad model's USB
id, so every PS4 controller shares one.
"""

from __future__ import annotations

import select
import threading
import time

import evdev
from evdev import ecodes as e

from procon import BUTTONS

KEYBOARD = "keyboard"
TOGGLE_KEY = e.KEY_F12
CTRL = {e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL}
SLOT_KEYS = {e.KEY_1 + i: i for i in range(9)}
RESERVED_KEYS = CTRL | {TOGGLE_KEY}

STICK_TARGETS = {
    "LSTICK_UP": (0, 0, 1), "LSTICK_DOWN": (0, 0, -1),
    "LSTICK_LEFT": (0, -1, 0), "LSTICK_RIGHT": (0, 1, 0),
    "RSTICK_UP": (1, 0, 1), "RSTICK_DOWN": (1, 0, -1),
    "RSTICK_LEFT": (1, -1, 0), "RSTICK_RIGHT": (1, 1, 0),
}


def _keys(*codes) -> list[str]:
    return [f"key:{code}" for code in codes]


KEYBOARD_MAPPING = {
    "A": _keys(e.KEY_L), "B": _keys(e.KEY_K, e.KEY_SPACE),
    "X": _keys(e.KEY_I), "Y": _keys(e.KEY_J),
    "L": _keys(e.KEY_Q), "R": _keys(e.KEY_E), "ZL": _keys(e.KEY_1), "ZR": _keys(e.KEY_3),
    "UP": _keys(e.KEY_T), "DOWN": _keys(e.KEY_G),
    "LEFT": _keys(e.KEY_F), "RIGHT": _keys(e.KEY_H),
    "PLUS": _keys(e.KEY_ENTER), "MINUS": _keys(e.KEY_BACKSPACE),
    "HOME": _keys(e.KEY_ESC, e.KEY_HOME), "CAPTURE": _keys(e.KEY_P),
    "LS": _keys(e.KEY_X), "RS": _keys(e.KEY_M),
    "LSTICK_UP": _keys(e.KEY_W), "LSTICK_DOWN": _keys(e.KEY_S),
    "LSTICK_LEFT": _keys(e.KEY_A), "LSTICK_RIGHT": _keys(e.KEY_D),
    "RSTICK_UP": _keys(e.KEY_UP), "RSTICK_DOWN": _keys(e.KEY_DOWN),
    "RSTICK_LEFT": _keys(e.KEY_LEFT), "RSTICK_RIGHT": _keys(e.KEY_RIGHT),
}

KEY_HELP = """\
  F12 or Ctrl+\\  start / stop sending the keyboard (Ctrl+C quits either way)
  Ctrl+1 ... 9   choose which controller the keyboard plays
  W A S D        left stick          arrow keys   right stick
  L  K  I  J     A  B  X  Y          Space        B
  Q  E           L  R                1  3         ZL  ZR
  T F G H        d-pad               X  M         press left / right stick
  Enter          +                   Backspace    -
  Esc            HOME                P            Capture"""

# By position, not label: the bottom button is always B, as on a Pro Controller.
GAMEPAD_MAPPING = {
    "B": _keys(e.BTN_SOUTH), "A": _keys(e.BTN_EAST),
    "X": _keys(e.BTN_NORTH), "Y": _keys(e.BTN_WEST),
    "L": _keys(e.BTN_TL), "R": _keys(e.BTN_TR),
    "ZL": _keys(e.BTN_TL2) + [f"abs:{e.ABS_Z}+", f"abs:{e.ABS_BRAKE}+"],
    "ZR": _keys(e.BTN_TR2) + [f"abs:{e.ABS_RZ}+", f"abs:{e.ABS_GAS}+"],
    "MINUS": _keys(e.BTN_SELECT), "PLUS": _keys(e.BTN_START), "HOME": _keys(e.BTN_MODE),
    "LS": _keys(e.BTN_THUMBL), "RS": _keys(e.BTN_THUMBR), "CAPTURE": _keys(e.BTN_Z),
    "UP": _keys(e.BTN_DPAD_UP) + [f"abs:{e.ABS_HAT0Y}-"],
    "DOWN": _keys(e.BTN_DPAD_DOWN) + [f"abs:{e.ABS_HAT0Y}+"],
    "LEFT": _keys(e.BTN_DPAD_LEFT) + [f"abs:{e.ABS_HAT0X}-"],
    "RIGHT": _keys(e.BTN_DPAD_RIGHT) + [f"abs:{e.ABS_HAT0X}+"],
}
# Older and generic USB pads number their buttons instead of naming them. This is
# the commonest order (Logitech and most clones); others need remapping.
NUMBERED_MAPPING = {
    target: _keys(e.BTN_TRIGGER + i) for i, target in enumerate(
        ("Y", "B", "A", "X", "L", "R", "ZL", "ZR", "MINUS", "PLUS", "LS", "RS", "HOME"))
} | {target: GAMEPAD_MAPPING[target] for target in ("UP", "DOWN", "LEFT", "RIGHT")}
DEADZONE = 0.08
SONY = 0x054C
SONY_NAMES = {
    "key:304": "Cross", "key:305": "Circle", "key:307": "Triangle", "key:308": "Square",
    "key:310": "L1", "key:311": "R1", "key:312": "L2", "key:313": "R2",
    "key:314": "Share", "key:315": "Options", "key:316": "PS",
    "key:317": "L3", "key:318": "R3", "abs:2+": "L2", "abs:5+": "R2",
}
MODELS = {
    "054c:05c4": "PS4 controller", "054c:09cc": "PS4 controller",
    "054c:0ba0": "PS4 controller", "054c:0ce6": "PS5 controller",
    "054c:0df2": "PS5 Edge controller", "054c:0268": "PS3 controller",
    "057e:2009": "Switch Pro Controller", "057e:2006": "Joy-Con (L)",
    "057e:2007": "Joy-Con (R)", "057e:200e": "Joy-Con grip",
    "057e:2069": "Switch 2 Pro Controller",
}
COMMON_NAMES = {
    "abs:16-": "D-pad left", "abs:16+": "D-pad right",
    "abs:17-": "D-pad up", "abs:17+": "D-pad down",
    "abs:2+": "Left trigger", "abs:5+": "Right trigger",
    "abs:10+": "Left trigger", "abs:9+": "Right trigger",
}


def source_label(source: str, profile: str) -> str:
    """What is printed on the control, as far as that can be known."""
    if profile.startswith(f"{SONY:04x}:") and source in SONY_NAMES:
        return SONY_NAMES[source]
    if source in COMMON_NAMES:
        return COMMON_NAMES[source]
    kind, _, code = source.partition(":")
    if kind != "key" or not code.isdigit():
        return source
    names = e.keys.get(int(code), f"button {code}")
    if isinstance(names, (tuple, list)):
        names = names[-1]
    return names.removeprefix("KEY_").removeprefix("BTN_").replace("_", " ").capitalize()


def clean_mapping(mapping) -> dict[str, list[str]]:
    """Keep only what makes sense; mappings come from files people edit."""
    if not isinstance(mapping, dict):
        return {}
    return {target: [s for s in sources if isinstance(s, str)]
            for target, sources in mapping.items()
            if (target in BUTTONS or target in STICK_TARGETS) and isinstance(sources, list)}


def targets_for(sources, mapping) -> set[str]:
    return {target for target, wanted in mapping.items() if not sources.isdisjoint(wanted)}


def keyboard_state(held: set[int], mapping=KEYBOARD_MAPPING):
    targets = targets_for({f"key:{code}" for code in held}, mapping)
    sticks = [[0, 0], [0, 0]]
    for name in targets & STICK_TARGETS.keys():
        stick, x, y = STICK_TARGETS[name]
        sticks[stick][0] += x
        sticks[stick][1] += y
    left, right = (tuple(v * (0.7071 if x and y else 1.0) for v in (x, y)) for x, y in sticks)
    return targets & BUTTONS.keys(), left, right


def is_gamepad(keys: set[int], axes: list) -> bool:
    if e.BTN_SOUTH in keys:
        return True
    # A left Joy-Con has only a d-pad; a generic pad has numbered buttons, as do
    # some mice and tablets, which lack the stick.
    return bool({e.BTN_DPAD_UP, e.BTN_TRIGGER} & keys) and e.ABS_X in dict(axes)


class Gamepad:
    def __init__(self, device: evdev.InputDevice):
        self.device = device
        self.profile = f"{device.info.vendor:04x}:{device.info.product:04x}"
        self.name = MODELS.get(self.profile, device.name)
        # The same pad keeps this when it sleeps and comes back.
        self.id = f"{self.profile}/{device.uniq or device.phys or device.path}"
        self.info = dict(device.capabilities().get(e.EV_ABS, []))
        self.keys = set(device.active_keys())
        self.axes = {code: info.value for code, info in self.info.items()}
        # Pads with no RX/RY use Z/RZ as the right stick, not as triggers.
        if e.ABS_RX in self.info:
            self.right_axes = (e.ABS_RX, e.ABS_RY)
            self.triggers = [a for a in (e.ABS_Z, e.ABS_RZ) if a in self.info]
        else:
            self.right_axes, self.triggers = (e.ABS_Z, e.ABS_RZ), []
        self.triggers += [a for a in (e.ABS_BRAKE, e.ABS_GAS) if a in self.info]
        # A PS4 pad reports L2 twice, as a button and as an axis. Counting both
        # would leave half of it behind when the trigger is remapped.
        self.hidden_keys = {e.BTN_TL2, e.BTN_TR2} if self.triggers else set()
        keys = set(device.capabilities().get(e.EV_KEY, []))
        numbered = e.BTN_TRIGGER in keys and e.BTN_SOUTH not in keys
        self.available = sorted(
            {f"key:{k}" for k in keys - self.hidden_keys}
            | {f"abs:{a}+" for a in self.triggers}
            | {f"abs:{a}{sign}" for a in (e.ABS_HAT0X, e.ABS_HAT0Y) if a in self.info
               for sign in "+-"})
        self.default_mapping = {
            k: list(v) for k, v in (NUMBERED_MAPPING if numbered else GAMEPAD_MAPPING).items()}
        if device.info.vendor == 0x045E or "box" in device.name.lower():
            # The Xbox drivers report X and Y by label, which lands them on
            # each other's positions.
            m = self.default_mapping
            m["X"], m["Y"] = m["Y"], m["X"]
        self.mapping = self.default_mapping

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

    def sources(self) -> set[str]:
        """Every control held down right now, other than the sticks."""
        held = {f"key:{k}" for k in self.keys - self.hidden_keys}
        for code in self.triggers:
            info = self.info[code]
            if self.axes[code] > info.min + (info.max - info.min) * 0.3:
                held.add(f"abs:{code}+")
        for code in (e.ABS_HAT0X, e.ABS_HAT0Y):
            if self.axes.get(code):
                held.add(f"abs:{code}{'+' if self.axes[code] > 0 else '-'}")
        return held

    def state(self):
        # evdev is +Y down, the console +Y up.
        return (targets_for(self.sources(), self.mapping) & BUTTONS.keys(),
                (self._axis(e.ABS_X), -self._axis(e.ABS_Y) + 0.0),
                (self._axis(self.right_axes[0]), -self._axis(self.right_axes[1]) + 0.0))


class Inputs:
    """Shares keyboards and gamepads out between `slots` controllers.

    One thread calls poll(); any other may call the rest.
    """

    def __init__(self, capture: bool = False, log=print, slots: int = 1,
                 on_learned=lambda device, source: None):
        self.log = log
        self.on_learned = on_learned
        self.slots = slots
        self.lock = threading.RLock()
        self.keyboards: dict[str, evdev.InputDevice] = {}
        self.pads: dict[str, Gamepad] = {}
        self.mappings: dict[str, dict] = {}
        self.held: set[int] = set()
        self.routes: dict[str, set[int]] = {KEYBOARD: {0}}   # device -> controllers
        self.placed: set[str] = set()   # gamepads that have been given a place
        self.want_capture = capture
        self.grabbed = False            # taken away from the desktop
        self.captured = False           # and being sent to a controller
        self.learning: str | None = None
        self._before_learning: set[str] = set()
        self.quit = False
        self._ignored: set[str] = set()
        self._next_scan = 0.0

    # -- configuration ------------------------------------------------------

    def set_slots(self, count: int) -> None:
        with self.lock:
            self.slots = max(1, count)
            for device, slots in self.routes.items():
                self.routes[device] = {slot for slot in slots if slot < self.slots}

    def route(self, slot: int, device: str | None) -> None:
        """Make one device, or none, play a controller. A device may play several."""
        with self.lock:
            for slots in self.routes.values():
                slots.discard(slot)
            if device is not None:
                self.routes.setdefault(device, set()).add(slot)
                self.placed.add(device)
            self.held.clear()

    def _place_new_pads(self) -> None:
        """Give each gamepad nobody has placed the first controller without one."""
        for pad in self.pads.values():
            if pad.id in self.placed:
                continue
            present = [self.routes.get(p.id, set()) for p in self.pads.values()]
            free = [s for s in range(self.slots) if not any(s in slots for slots in present)]
            if free:
                keyboard = set(self.routes[KEYBOARD])
                self.route(free[0], pad.id)
                self.routes[KEYBOARD] = keyboard    # F12 can still join in
                self.log(f"{pad.name} plays controller {free[0] + 1}")

    def set_mappings(self, mappings: dict) -> None:
        with self.lock:
            self.mappings = {str(k): clean_mapping(v) for k, v in mappings.items()}
            for pad in self.pads.values():
                pad.mapping = self.mappings.get(pad.profile) or pad.default_mapping

    def _pad(self, device: str | None) -> Gamepad | None:
        return next((pad for pad in self.pads.values() if pad.id == device), None)

    def learn(self, device: str | None) -> None:
        """Report the next control pressed on a device instead of sending it."""
        with self.lock:
            self.learning = device
            pad = self._pad(device)
            self._before_learning = pad.sources() if pad else set()

    def keyboard_mapping(self) -> dict:
        return self.mappings.get(KEYBOARD) or KEYBOARD_MAPPING

    def devices(self) -> list[dict]:
        with self.lock:
            found = []
            if self.keyboards:
                found.append({"id": KEYBOARD, "name": "Keyboard", "profile": KEYBOARD,
                              "slots": sorted(self.routes[KEYBOARD]), "mapping": self.keyboard_mapping(),
                              "default": KEYBOARD_MAPPING,
                              # Never what is typed into other windows.
                              "held": sorted(f"key:{k}" for k in self.held)
                              if self.captured else []})
            for pad in self.pads.values():
                found.append({"id": pad.id, "name": pad.name, "profile": pad.profile,
                              "slots": sorted(self.routes.get(pad.id, ())), "mapping": pad.mapping,
                              "default": pad.default_mapping,
                              "sources": pad.available,
                              "held": sorted(pad.sources()),
                              "sticks": [[round(v, 1) for v in stick]
                                         for stick in pad.state()[1:]]})
            return found

    # -- reading ------------------------------------------------------------

    def _scan(self) -> None:
        self._next_scan = time.monotonic() + 2
        paths = set(evdev.list_devices())
        self._ignored &= paths
        for path in sorted(paths - self._ignored - self.keyboards.keys() - self.pads.keys()):
            try:
                device = evdev.InputDevice(path)
                keys = set(device.capabilities().get(e.EV_KEY, []))
                if is_gamepad(keys, device.capabilities().get(e.EV_ABS, [])):
                    pad = Gamepad(device)
                    pad.mapping = self.mappings.get(pad.profile) or pad.default_mapping
                    self.pads[path] = pad
                    self.log(f"gamepad: {pad.name}")
                elif {e.KEY_A, e.KEY_Z, e.KEY_SPACE} <= keys:
                    if self.grabbed:
                        device.grab()
                    self.keyboards[path] = device
                    self.log(f"keyboard: {device.name}")
                else:
                    device.close()
                    self._ignored.add(path)
            except OSError:
                continue                # vanished or not ready; next scan
        self._place_new_pads()

    def _apply_capture(self) -> None:
        want = self.want_capture or self.learning == KEYBOARD
        if want != self.grabbed:
            # Grabbing while a key is down would hide its release from the
            # desktop, which would then repeat that key forever. The reverse is
            # also true.
            try:
                if any(k.active_keys() for k in self.keyboards.values()):
                    return
                for keyboard in self.keyboards.values():
                    keyboard.grab() if want else keyboard.ungrab()
            except OSError:
                pass                    # unplugged; _read() drops it
            self.grabbed = want
            self.held.clear()
        captured = self.grabbed and self.want_capture
        if captured != self.captured:
            self.captured = captured
            self.log(f"keyboard -> CONTROLLER {self._keyboard_targets()} (F12 to release)"
                     if captured else "keyboard -> desktop (F12 to send it to the console)")

    def _keyboard_targets(self) -> str:
        return " and ".join(str(s + 1) for s in sorted(self.routes[KEYBOARD])) or "(none chosen)"

    def _learned(self, device: str, source: str) -> None:
        self.learning = None
        self.held.clear()
        self.on_learned(device, source)

    def _key(self, event) -> None:
        if event.type != e.EV_KEY or event.value == 2:
            return
        if self.learning == KEYBOARD and self.grabbed:
            if event.value and event.code not in RESERVED_KEYS:
                self._learned(KEYBOARD, f"key:{event.code}")
            return
        (self.held.add if event.value else self.held.discard)(event.code)
        # Ctrl+backslash as well, since laptops often put a media function on F12.
        if event.value and (event.code == TOGGLE_KEY or
                            event.code == e.KEY_BACKSLASH and self.held & CTRL):
            self.want_capture = not self.captured
        slot = SLOT_KEYS.get(event.code, self.slots)
        if self.captured and event.value and self.held & CTRL and slot < self.slots:
            self.routes[KEYBOARD] = {slot}
            self.held.clear()           # these keys also have controller meanings
            self.held.add(e.KEY_LEFTCTRL)
            self.log(f"keyboard -> CONTROLLER {slot + 1}")
        if (self.captured and event.code == e.KEY_C and event.value
                and self.held & CTRL):
            self.quit = True

    def poll(self, timeout: float = 0.0) -> None:
        with self.lock:
            if time.monotonic() >= self._next_scan:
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
                    if self.learning == source.id:
                        held = source.sources()
                        fresh = held - self._before_learning
                        self._before_learning &= held
                        if fresh:
                            self._learned(source.id, min(fresh))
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
            playing = self.captured and slot in self.routes[KEYBOARD] and not self.learning
            pressed, left, right = keyboard_state(self.held if playing else set(),
                                                  self.keyboard_mapping())
            for pad in self.pads.values():
                if slot not in self.routes.get(pad.id, ()) or self.learning == pad.id:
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
