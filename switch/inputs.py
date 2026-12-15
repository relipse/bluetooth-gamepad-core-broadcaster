"""Read this laptop's keyboards, mice and gamepads through evdev, and remap them.

Gamepads are always live. Keyboards and mice are only sent to the console while
captured (F12). Esc three times always gives them back. Capturing takes the ones
that play a controller away from the desktop, so that steering does not also type
into whatever window is focused.

Each can be routed to a controller of its own. Those that are not go together
under the id "keyboard".

A physical control is named by a string, its "source": "key:304" is a key or
button, "abs:16-" an axis pushed negative, "touch:left" a click on the left half of a
PlayStation touchpad. A mapping is {target: [sources]},
where a target is a Pro Controller button or, for the keyboard, a stick
direction. "MOUSE_STICK" says which stick the mouse, or the touchpad, moves. Mappings belong to a profile: a gamepad model's USB
id, so every PS4 controller shares one, or for keys the controller they play
("keyboard", "keyboard:2"), so two players can share one keyboard.
"""

from __future__ import annotations

import math
import os
import select
import threading
import time
from collections import deque

import evdev
from evdev import ecodes as e

from procon import BUTTONS

KEYBOARD = "keyboard"
TOGGLE_KEY = e.KEY_F12
LAYOUT_KEY = e.KEY_F11
ESCAPE_TIMES, ESCAPE_WITHIN = 3, 1.5    # presses of Esc, and seconds, to get the keys back
RELEASE_LIMIT = 0.5                     # seconds a held key may delay giving them back
CTRL = {e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL}
SLOT_KEYS = {e.KEY_1 + i: i for i in range(9)}
RESERVED_KEYS = CTRL | {TOGGLE_KEY, LAYOUT_KEY}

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
    "L": _keys(e.KEY_Q), "R": _keys(e.KEY_E), 
    "ZL": _keys(e.KEY_1, e.BTN_RIGHT), "ZR": _keys(e.KEY_3, e.BTN_LEFT),
    "UP": _keys(e.KEY_T), "DOWN": _keys(e.KEY_G),
    "LEFT": _keys(e.KEY_F), "RIGHT": _keys(e.KEY_H),
    "PLUS": _keys(e.KEY_ENTER), "MINUS": _keys(e.KEY_BACKSPACE),
    "HOME": _keys(e.KEY_ESC, e.KEY_HOME), "CAPTURE": _keys(e.KEY_P),
    "LS": _keys(e.KEY_X), "RS": _keys(e.KEY_M, e.BTN_MIDDLE),
    "LSTICK_UP": _keys(e.KEY_W), "LSTICK_DOWN": _keys(e.KEY_S),
    "LSTICK_LEFT": _keys(e.KEY_A), "LSTICK_RIGHT": _keys(e.KEY_D),
    "RSTICK_UP": _keys(e.KEY_UP), "RSTICK_DOWN": _keys(e.KEY_DOWN),
    "RSTICK_LEFT": _keys(e.KEY_LEFT), "RSTICK_RIGHT": _keys(e.KEY_RIGHT),
}

ARROWS = {"LEFT": e.KEY_LEFT, "RIGHT": e.KEY_RIGHT, "UP": e.KEY_UP, "DOWN": e.KEY_DOWN}
WASD = {"LEFT": e.KEY_A, "RIGHT": e.KEY_D, "UP": e.KEY_W, "DOWN": e.KEY_S}
SYSTEM_KEYS = {"PLUS": _keys(e.KEY_ENTER), "MINUS": _keys(e.KEY_BACKSPACE),
               "HOME": _keys(e.KEY_ESC), "CAPTURE": _keys(e.KEY_P)}
# Starting points for kinds of game; the first is the default.
KEYBOARD_LAYOUTS = {
    "Automatic": KEYBOARD_MAPPING,
    "Shooter (mouse aims)": SYSTEM_KEYS | {
        **{f"LSTICK_{way}": _keys(key) for way, key in WASD.items()},
        **{f"RSTICK_{way}": _keys(key) for way, key in ARROWS.items()},
        "ZR": _keys(e.BTN_LEFT), "ZL": _keys(e.BTN_RIGHT), "RS": _keys(e.BTN_MIDDLE, e.KEY_C),
        "B": _keys(e.KEY_SPACE), "A": _keys(e.KEY_E), "X": _keys(e.KEY_F), "Y": _keys(e.KEY_R),
        "L": _keys(e.KEY_Q, e.BTN_SIDE), "R": _keys(e.KEY_G, e.BTN_EXTRA),
        "LS": _keys(e.KEY_LEFTSHIFT),
        "UP": _keys(e.KEY_1), "RIGHT": _keys(e.KEY_2),
        "DOWN": _keys(e.KEY_3), "LEFT": _keys(e.KEY_4),
        "MOUSE_STICK": ["right"],
    },
    "Racing (W drives, A D steer)": SYSTEM_KEYS | {
        "A": _keys(e.KEY_W, e.KEY_UP), "B": _keys(e.KEY_S, e.KEY_DOWN),
        "LSTICK_LEFT": _keys(e.KEY_A, e.KEY_LEFT), "LSTICK_RIGHT": _keys(e.KEY_D, e.KEY_RIGHT),
        "LSTICK_UP": _keys(e.KEY_I), "LSTICK_DOWN": _keys(e.KEY_K),
        "ZR": _keys(e.KEY_SPACE), "ZL": _keys(e.KEY_LEFTSHIFT, e.KEY_E),
        "X": _keys(e.KEY_Q), "Y": _keys(e.KEY_R), "L": _keys(e.KEY_1), "R": _keys(e.KEY_2),
        "MOUSE_STICK": ["none"],
    },
    "Platformer (arrows and Z X A S)": SYSTEM_KEYS | {
        **{f"LSTICK_{way}": _keys(key) for way, key in ARROWS.items()},
        "B": _keys(e.KEY_Z, e.KEY_SPACE), "A": _keys(e.KEY_X),
        "Y": _keys(e.KEY_A), "X": _keys(e.KEY_S),
        "L": _keys(e.KEY_Q), "R": _keys(e.KEY_W), "ZL": _keys(e.KEY_1), "ZR": _keys(e.KEY_2),
        "UP": _keys(e.KEY_T), "DOWN": _keys(e.KEY_G),
        "LEFT": _keys(e.KEY_F), "RIGHT": _keys(e.KEY_H),
        "MOUSE_STICK": ["none"],
    },
    # These two share no keys, so two players can use one keyboard.
    "Two players: left half": {
        **{f"LSTICK_{way}": _keys(key) for way, key in WASD.items()},
        "B": _keys(e.KEY_G), "A": _keys(e.KEY_H), "Y": _keys(e.KEY_F), "X": _keys(e.KEY_T),
        "L": _keys(e.KEY_Q), "R": _keys(e.KEY_E), "ZL": _keys(e.KEY_1), "ZR": _keys(e.KEY_SPACE),
        "PLUS": _keys(e.KEY_TAB), "MINUS": _keys(e.KEY_GRAVE), "HOME": _keys(e.KEY_ESC),
        "MOUSE_STICK": ["none"],
    },
    "Two players: right half": {
        **{f"LSTICK_{way}": _keys(key) for way, key in ARROWS.items()},
        "B": _keys(e.KEY_K), "A": _keys(e.KEY_L), "Y": _keys(e.KEY_J), "X": _keys(e.KEY_I),
        "L": _keys(e.KEY_U), "R": _keys(e.KEY_O), "ZL": _keys(e.KEY_7),
        "ZR": _keys(e.KEY_RIGHTSHIFT), "PLUS": _keys(e.KEY_ENTER),
        "MINUS": _keys(e.KEY_BACKSPACE), "HOME": _keys(e.KEY_HOME),
        "MOUSE_STICK": ["none"],
    },
}
MOUSE_STICKS = ("right", "left", "none")

KEY_HELP = """\
  F12 or Ctrl+\\  start / stop sending keyboard and mouse (Ctrl+C quits either way)
  Esc Esc Esc    always gives the keyboard and mouse back
  Ctrl+1 ... 9   choose which controller the keyboard plays
  W A S D        left stick          arrow keys   right stick, as does the mouse
  L  K  I  J     A  B  X  Y          Space        B
  Q  E           L  R                1  3         ZL  ZR
  T F G H        d-pad               X  M         press left / right stick
  Enter          +                   Backspace    -
  Esc            HOME                P            Capture"""

# By position: the bottom button is B, as on a Pro Controller. Nintendo Switch Mode
# then swaps these for other makes, so that A is A.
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
TOUCH = ("touch:left", "touch:right")   # clicking either half of a touchpad
SONY, NINTENDO = 0x054C, 0x057E
SONY_NAMES = {
    "key:304": "Cross", "key:305": "Circle", "key:307": "Triangle", "key:308": "Square",
    "key:310": "L1", "key:311": "R1", "key:312": "L2", "key:313": "R2",
    "key:314": "Share", "key:315": "Options", "key:316": "PS",
    "key:317": "L3", "key:318": "R3", "abs:2+": "L2", "abs:5+": "R2",
}
MOUSE_NAMES = {
    f"key:{e.BTN_LEFT}": "Left click", f"key:{e.BTN_RIGHT}": "Right click",
    f"key:{e.BTN_MIDDLE}": "Middle click", f"key:{e.BTN_SIDE}": "Mouse back",
    f"key:{e.BTN_EXTRA}": "Mouse forward", f"key:{e.BTN_FORWARD}": "Mouse button 6",
    f"key:{e.BTN_BACK}": "Mouse button 7", f"key:{e.BTN_TASK}": "Mouse button 8",
    f"rel:{e.REL_WHEEL}+": "Wheel up", f"rel:{e.REL_WHEEL}-": "Wheel down",
}
MODELS = {
    "054c:05c4": "PS4 controller", "054c:09cc": "PS4 controller",
    "054c:0ba0": "PS4 controller", "054c:0ce6": "PS5 controller",
    "054c:0df2": "PS5 Edge controller", "054c:0268": "PS3 controller",
    "057e:2009": "Switch Pro Controller", "057e:2006": "Joy-Con (L)",
    "057e:2007": "Joy-Con (R)", "057e:200e": "Joy-Con grip",
    "057e:2069": "Switch 2 Pro Controller",
}
# A PlayStation controller run by Linux's plain HID driver, as a clone the proper
# driver turns away is: its buttons in the order the controller itself numbers them.
PLAIN = ":plain"
PLAIN_SONY_NAMES = {
    "key:304": "Square", "key:305": "Cross", "key:306": "Circle", "key:307": "Triangle",
    "key:308": "L1", "key:309": "R1", "key:310": "L2", "key:311": "R2",
    "key:312": "Share", "key:313": "Options", "key:314": "L3", "key:315": "R3",
    "key:316": "PS", "key:317": "Touchpad click", "abs:3+": "L2", "abs:4+": "R2",
}
PLAIN_SONY_MAPPING = {     # by position, as GAMEPAD_MAPPING
    "B": _keys(e.BTN_EAST), "A": _keys(e.BTN_C), "X": _keys(e.BTN_NORTH), "Y": _keys(e.BTN_SOUTH),
    "L": _keys(e.BTN_WEST), "R": _keys(e.BTN_Z),
    "ZL": _keys(e.BTN_TL) + [f"abs:{e.ABS_RX}+"], "ZR": _keys(e.BTN_TR) + [f"abs:{e.ABS_RY}+"],
    "MINUS": _keys(e.BTN_TL2), "PLUS": _keys(e.BTN_TR2), "HOME": _keys(e.BTN_MODE),
    "LS": _keys(e.BTN_SELECT), "RS": _keys(e.BTN_START), "CAPTURE": _keys(e.BTN_THUMBL),
    **{way: GAMEPAD_MAPPING[way] for way in ("UP", "DOWN", "LEFT", "RIGHT")},
}
COMMON_NAMES = {
    "abs:16-": "D-pad left", "abs:16+": "D-pad right",
    "abs:17-": "D-pad up", "abs:17+": "D-pad down",
    "abs:2+": "Left trigger", "abs:5+": "Right trigger",
    "abs:10+": "Left trigger", "abs:9+": "Right trigger",
}


def swap_letters(mapping: dict) -> dict[str, list[str]]:
    """A with B and X with Y. Nintendo prints them the other way round."""
    other = {"A": "B", "B": "A", "X": "Y", "Y": "X"}
    return {target: list(mapping.get(other.get(target, target), ())) for target in mapping}


def source_label(source: str, profile: str) -> str:
    """What is printed on the control, as far as that can be known."""
    if source in TOUCH:
        return f"Touchpad {source.partition(':')[2]}"
    if profile.startswith(f"{SONY:04x}:"):
        names = PLAIN_SONY_NAMES if profile.endswith(PLAIN) else SONY_NAMES
        if source in names:
            return names[source]
    if source in MOUSE_NAMES:
        return MOUSE_NAMES[source]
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
            if (target in BUTTONS or target in STICK_TARGETS or target == "MOUSE_STICK") and isinstance(sources, list)}


def targets_for(sources, mapping) -> set[str]:
    return {target for target, wanted in mapping.items() if not sources.isdisjoint(wanted)}


def mouse_stick(mapping: dict) -> str:
    chosen = (mapping.get("MOUSE_STICK") or MOUSE_STICKS)[0]
    return chosen if chosen in MOUSE_STICKS else MOUSE_STICKS[0]


class Mouse:
    """Turns movement into a stick position.

    A stick sets how fast the view turns, so it follows the speed of the mouse
    over the last moments and centres when the mouse stops.
    """

    WINDOW = 0.05                       # seconds; longer is smoother but lags
    FULL = 1500                         # counts per second that push the stick fully
    # Consoles ignore the first part of a stick's travel. Start beyond that, or
    # slow aiming would do nothing.
    START = 0.15

    def __init__(self):
        self.moves: deque[tuple[float, int, int]] = deque()

    def move(self, dx: int, dy: int, now: float) -> None:
        self.moves.append((now, dx, dy))
        while self.moves and self.moves[0][0] < now - self.WINDOW:
            self.moves.popleft()

    def stick(self, now: float, speed: float = 1.0) -> tuple[float, float]:
        recent = [(dx, dy) for t, dx, dy in self.moves if t >= now - self.WINDOW]
        x, y = sum(dx for dx, _ in recent), -sum(dy for _, dy in recent)
        distance = math.hypot(x, y)
        if not distance:
            return 0.0, 0.0
        push = self.START + (1 - self.START) * distance * speed / self.WINDOW / self.FULL
        push = min(push, 1.0)
        return x / distance * push, y / distance * push


def is_mouse(keys: set[int], axes: list[int]) -> bool:
    return e.BTN_LEFT in keys and {e.REL_X, e.REL_Y} <= set(axes)


def desk_kind(name: str, bustype: int, keys: set[int], axes: list[int]) -> str | None:
    """"keyboard", "mouse" or None. Some wireless mice also claim to have every key."""
    types = {e.KEY_A, e.KEY_Z, e.KEY_SPACE} <= keys
    if not is_mouse(keys, axes):
        return "keyboard" if types else None
    name = name.lower()
    if types and ("keyboard" in name or not ("mouse" in name or bustype == e.BUS_BLUETOOTH)):
        return "keyboard"
    return "mouse"


def key_profile(slot: int) -> str:
    """Where the key mapping of a controller is kept."""
    return KEYBOARD if slot == 0 else f"{KEYBOARD}:{slot + 1}"


class Desk:
    """One physical keyboard or mouse, which may show up as several devices."""

    def __init__(self, device_id: str, kind: str, name: str):
        self.id, self.kind, self.name = device_id, kind, name
        self.nodes: dict[str, evdev.InputDevice] = {}
        self.grabbed = False            # taken away from the desktop
        self.release_by: float | None = None    # when to stop waiting for held keys
        self.held: set[int] = set()
        self.wheel: dict[str, float] = {}   # notch -> when its short press ends
        self.mouse = Mouse()

    @staticmethod
    def identify(device: evdev.InputDevice, kind: str) -> tuple[str, str]:
        """An id that survives unplugging, and a name."""
        # The parts of one USB device differ only in what follows "/input".
        where = device.uniq or device.phys.split("/input")[0] or device.path
        built_in = device.info.bustype == e.BUS_I8042
        return f"{kind}/{where.lower()}", f"Built-in {kind}" if built_in else device.name

    def grab(self, want: bool) -> bool:
        # Grabbing while a key is down would hide its release from the desktop,
        # which would then repeat that key forever. The reverse is milder, so a key
        # that seems stuck must not keep the keyboard from its owner.
        now = time.monotonic()
        if not want and self.release_by is None:
            self.release_by = now + RELEASE_LIMIT
        if (want or now < self.release_by) and self._keys_down():
            return False
        for node in self.nodes.values():
            try:
                node.grab() if want else node.ungrab()
            except OSError:
                pass                    # unplugged, or not ours; still do the others
        self.grabbed, self.release_by = want, None
        self.clear()
        return True

    def _keys_down(self) -> bool:
        for node in self.nodes.values():
            try:
                if node.active_keys():
                    return True
            except OSError:
                pass                    # unplugged; _read() drops it
        return False

    def clear(self) -> None:
        self.held.clear()
        self.wheel.clear()
        self.mouse.moves.clear()

    def moved(self, event) -> None:
        now = time.monotonic()
        if event.code == e.REL_X:
            self.mouse.move(event.value, 0, now)
        elif event.code == e.REL_Y:
            self.mouse.move(0, event.value, now)
        elif event.code == e.REL_WHEEL and event.value:
            self.wheel[f"rel:{e.REL_WHEEL}{'+' if event.value > 0 else '-'}"] = now + 0.08

    def sources(self) -> set[str]:
        now = time.monotonic()
        return {f"key:{k}" for k in self.held} | {
            notch for notch, until in self.wheel.items() if now < until}


def keyboard_state(held: set[str], mapping=KEYBOARD_MAPPING):
    targets = targets_for(held, mapping)
    sticks = [[0, 0], [0, 0]]
    for name in targets & STICK_TARGETS.keys():
        stick, x, y = STICK_TARGETS[name]
        sticks[stick][0] += x
        sticks[stick][1] += y
    left, right = (tuple(v * (0.7071 if x and y else 1.0) for v in (x, y)) for x, y in sticks)
    return targets & BUTTONS.keys(), left, right


def is_touchpad(vendor: int, keys: set[int], axes: list) -> bool:
    """The touchpad of a PlayStation controller, which Linux lists as a device of its own."""
    return vendor == SONY and {e.BTN_LEFT, e.BTN_TOUCH} <= keys and e.ABS_X in dict(axes)


def driver_of(path: str, sys: str = "/sys") -> str:
    """The kernel driver behind an input device, such as "hid-playstation"."""
    driver = f"{sys}/class/input/{os.path.basename(path)}/device/device/driver"
    return os.path.basename(os.path.realpath(driver)) if path and os.path.exists(driver) else ""


def is_gamepad(keys: set[int], axes: list) -> bool:
    if e.BTN_SOUTH in keys:
        return True
    # A left Joy-Con has only a d-pad; a generic pad has numbered buttons, as do
    # some mice and tablets, which lack the stick.
    return (bool({e.BTN_DPAD_UP, *range(e.BTN_TRIGGER, e.BTN_DIGI)} & keys)
            and not {e.ABS_X, e.ABS_HAT0X}.isdisjoint(dict(axes)))


class Gamepad:
    def __init__(self, device: evdev.InputDevice, driver: str | None = None):
        self.device = device
        usb_id = f"{device.info.vendor:04x}:{device.info.product:04x}"
        if driver is None:
            driver = driver_of(device.path)
        plain = device.info.vendor == SONY and driver == "hid-generic"
        # Its buttons differ, so its mapping is kept apart.
        self.profile = usb_id + (PLAIN if plain else "")
        self.name = MODELS.get(usb_id, device.name or "Controller")
        # The same pad keeps this when it sleeps and comes back.
        self.id = f"{self.profile}/{(device.uniq or '').lower() or device.phys or device.path}"
        self.info = dict(device.capabilities().get(e.EV_ABS, []))
        self.keys = set(device.active_keys())
        self.axes = {code: info.value for code, info in self.info.items()}
        # Pads with no RX/RY use Z/RZ as the right stick, not as triggers.
        if plain:
            self.right_axes = (e.ABS_Z, e.ABS_RZ)
            self.triggers = [a for a in (e.ABS_RX, e.ABS_RY) if a in self.info]
        elif e.ABS_RX in self.info:
            self.right_axes = (e.ABS_RX, e.ABS_RY)
            self.triggers = [a for a in (e.ABS_Z, e.ABS_RZ) if a in self.info]
        else:
            self.right_axes, self.triggers = (e.ABS_Z, e.ABS_RZ), []
        self.triggers += [a for a in (e.ABS_BRAKE, e.ABS_GAS) if a in self.info]
        # A PS4 pad reports L2 twice, as a button and as an axis. Counting both
        # would leave half of it behind when the trigger is remapped.
        self.hidden_keys = ({e.BTN_TL, e.BTN_TR} if plain else {e.BTN_TL2, e.BTN_TR2}
                            ) if self.triggers else set()
        keys = set(device.capabilities().get(e.EV_KEY, []))
        numbered = e.BTN_TRIGGER in keys and e.BTN_SOUTH not in keys
        self.available = sorted(
            {f"key:{k}" for k in keys - self.hidden_keys}
            | {f"abs:{a}+" for a in self.triggers}
            | {f"abs:{a}{sign}" for a in (e.ABS_HAT0X, e.ABS_HAT0Y) if a in self.info
               for sign in "+-"})
        self.default_mapping = {k: list(v) for k, v in (
            PLAIN_SONY_MAPPING if plain else NUMBERED_MAPPING if numbered else GAMEPAD_MAPPING
        ).items()}
        if device.info.vendor == 0x045E or "box" in device.name.lower():
            # The Xbox drivers report X and Y by label, which lands them on
            # each other's positions.
            m = self.default_mapping
            m["X"], m["Y"] = m["Y"], m["X"]
        if device.info.vendor != NINTENDO:
            self.default_mapping = swap_letters(self.default_mapping)
        self.mapping = self.default_mapping
        self.touch: evdev.InputDevice | None = None
        self.touch_grabbed = False      # taken from the desktop, where it moves the pointer
        self.let_go_of_touch()
        if device.info.vendor == SONY and not plain:
            # The one button a PlayStation controller otherwise lacks.
            self.default_mapping["CAPTURE"] = self.default_mapping["CAPTURE"] + list(TOUCH)

    # -- touchpad ------------------------------------------------------------

    def let_go_of_touch(self) -> None:
        self.clicked: str | None = None
        self.finger: dict[int, int | None] = {e.ABS_X: None, e.ABS_Y: None}
        self.slide = Mouse()

    def add_touch(self, device: evdev.InputDevice) -> None:
        self.touch, self.touch_grabbed = device, False
        self.let_go_of_touch()
        info = dict(device.capabilities().get(e.EV_ABS, []))[e.ABS_X]
        self.touch_middle, self.touch_x = (info.min + info.max) / 2, info.value
        self.available = sorted({*self.available, *TOUCH})

    def drop_touch(self) -> None:
        if self.touch:
            self.touch.close()          # this also releases a grab
        self.touch = None
        self.let_go_of_touch()
        self.available = [source for source in self.available if source not in TOUCH]

    def grab_touch(self, want: bool) -> None:
        if self.touch and want != self.touch_grabbed:
            try:
                self.touch.grab() if want else self.touch.ungrab()
                self.touch_grabbed = want
            except OSError:
                pass                    # unplugged, or someone else has it
            self.let_go_of_touch()

    def feed_touch(self, event) -> None:
        if event.type == e.EV_KEY and event.code == e.BTN_LEFT:
            # Kept until let go, wherever the finger slides meanwhile.
            self.clicked = (TOUCH[self.touch_x > self.touch_middle] if event.value else None)
        elif event.type == e.EV_KEY and event.code == e.BTN_TOUCH:
            self.finger = {e.ABS_X: None, e.ABS_Y: None}
        elif event.type == e.EV_ABS and event.code in self.finger:
            if event.code == e.ABS_X:
                self.touch_x = event.value
            before, self.finger[event.code] = self.finger[event.code], event.value
            if before is not None:
                moved = event.value - before
                self.slide.move(*((moved, 0) if event.code == e.ABS_X else (0, moved)),
                                time.monotonic())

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
        if self.clicked:
            held.add(self.clicked)
        for code in self.triggers:
            info = self.info[code]
            if self.axes[code] > info.min + (info.max - info.min) * 0.3:
                held.add(f"abs:{code}+")
        for code in (e.ABS_HAT0X, e.ABS_HAT0Y):
            if self.axes.get(code):
                held.add(f"abs:{code}{'+' if self.axes[code] > 0 else '-'}")
        return held

    def state(self, speed: float = 1.0):
        # evdev is +Y down, the console +Y up.
        sticks = {"left": (self._axis(e.ABS_X), -self._axis(e.ABS_Y) + 0.0),
                  "right": (self._axis(self.right_axes[0]), -self._axis(self.right_axes[1]) + 0.0)}
        slides = (self.mapping.get("MOUSE_STICK") or ["none"])[0]
        if sticks.get(slides) == (0.0, 0.0):    # the stick itself comes first
            sticks[slides] = self.slide.stick(time.monotonic(), speed)
        return (targets_for(self.sources(), self.mapping) & BUTTONS.keys(),
                sticks["left"], sticks["right"])


class Inputs:
    """Shares keyboards, mice and gamepads out between `slots` controllers.

    One thread calls poll(); any other may call the rest.
    """

    def __init__(self, capture: bool = False, log=print, slots: int = 1,
                 on_learned=lambda device, source: None, on_next_layout=lambda slot: None):
        self.log = log
        self.on_learned = on_learned
        self.on_next_layout = on_next_layout
        self.slots = slots
        self.lock = threading.RLock()
        self.desks: dict[str, Desk] = {}
        self.pads: dict[str, Gamepad] = {}
        self.mappings: dict[str, dict] = {}
        self.mouse_speed = 1.0
        self.routes: dict[str, set[int]] = {KEYBOARD: {0}}   # device -> controllers
        self.placed: set[str] = set()   # gamepads that have been given a place
        self.want_capture = capture
        self.captured = False           # keyboards and mice are going to controllers
        self.learning: str | None = None
        self._before_learning: set[str] = set()
        self._escapes: deque[float] = deque(maxlen=ESCAPE_TIMES)
        self.quit = False
        self._ignored: dict[str, int] = {}  # path -> when made, as paths are used again
        self._next_scan = 0.0

    # -- configuration ------------------------------------------------------

    def set_slots(self, count: int) -> None:
        with self.lock:
            self.slots = max(1, count)
            for device, slots in self.routes.items():
                kept = {slot for slot in slots if slot < self.slots}
                if slots and not kept and device != KEYBOARD and device not in self.desks:
                    # Its radio went away, perhaps only while Bluetooth restarts.
                    self.placed.discard(device)
                self.routes[device] = kept

    def route(self, slot: int, device: str | None, mouse: str | None = None) -> None:
        """Make one device, or none, play a controller. A device may play several.

        A keyboard can be given a mouse to go with it.
        """
        with self.lock:
            for slots in self.routes.values():
                slots.discard(slot)
            if device == KEYBOARD or device in self.desks:
                # Keys only stood by for the gamepads there; now they are placed.
                self.routes[KEYBOARD] -= {
                    s for pad in self.pads.values() for s in self.routes.get(pad.id, ())}
            for chosen in (device, mouse):
                if chosen is not None:
                    self.routes.setdefault(chosen, set()).add(slot)
                    self.placed.add(chosen)
            for desk in self.desks.values():
                desk.clear()

    def _place_new_pads(self) -> None:
        """Give each gamepad nobody has placed the first controller without one."""
        for pad in self.pads.values():
            if pad.id in self.placed:
                continue
            # A keyboard or mouse the user put somewhere keeps its controller.
            present = [self.routes.get(p.id, set()) for p in self.pads.values()]
            present += [self.routes.get(desk.id, set()) for desk in self.desks.values()]
            if KEYBOARD in self.placed:
                present.append(self.routes[KEYBOARD])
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
        """Report the next control pressed on a device instead of sending it.

        For keyboards and mice, any keyboard will do. Mouse buttons are left to the
        window, which knows whether a click was meant for one of its own buttons.
        """
        with self.lock:
            self.learning = device
            pad = self._pad(device)
            self._before_learning = pad.sources() if pad else set()

    @property
    def _learning_key(self) -> bool:
        return self.learning == KEYBOARD or self.learning in self.desks

    def keyboard_mapping(self, slot: int = 0) -> dict:
        return (self.mappings.get(key_profile(slot)) or self.mappings.get(KEYBOARD)
                or KEYBOARD_MAPPING)

    def playing(self, desk: Desk) -> set[int]:
        """The controllers a keyboard or mouse plays."""
        return self.routes.get(desk.id) or self.routes[KEYBOARD]

    def _desks_on(self, slot: int) -> list[Desk]:
        return [desk for desk in self.desks.values()
                if self.captured and desk.grabbed and slot in self.playing(desk)]

    def keys_on(self, slot: int) -> dict:
        """What the keys do on a controller, and which are down."""
        with self.lock:
            # Never what is typed into other windows.
            held = set().union(*(desk.sources() for desk in self._desks_on(slot)))
            return {"profile": key_profile(slot), "mapping": self.keyboard_mapping(slot),
                    "held": sorted(held)}

    def devices(self) -> list[dict]:
        with self.lock:
            found = []
            for pad in self.pads.values():
                found.append({"id": pad.id, "kind": "pad", "name": pad.name,
                              "profile": pad.profile,
                              "slots": sorted(self.routes.get(pad.id, ())), "mapping": pad.mapping,
                              "default": pad.default_mapping,
                              "sources": pad.available, "touch": pad.touch is not None,
                              "wireless": pad.device.info.bustype == e.BUS_BLUETOOTH,
                              "held": sorted(pad.sources()),
                              "sticks": [[round(v, 1) for v in stick]
                                         for stick in pad.state()[1:]]})
            kinds = [desk.kind for desk in self.desks.values()]
            if kinds:
                found.append({"id": KEYBOARD, "kind": "keys",
                              "name": " and ".join(k.capitalize() if i == 0 else k for i, k in
                                                   enumerate(sorted(set(kinds)))),
                              "slots": sorted(self.routes[KEYBOARD])})
            # So that one can play alone and leave the others to the desktop.
            if len(kinds) > 1:
                found += [{"id": desk.id, "kind": desk.kind, "name": desk.name,
                           "slots": sorted(self.routes.get(desk.id, ()))}
                          for desk in sorted(self.desks.values(), key=lambda d: (d.kind, d.name))]
            return found

    # -- reading ------------------------------------------------------------

    @staticmethod
    def _made(path: str) -> int:
        try:
            return os.stat(path).st_ctime_ns
        except OSError:
            return 0

    def working(self) -> tuple[dict[str, tuple[str, bool]], set[str]]:
        """For wired.py: gamepads by path with their USB id and whether they are on
        Bluetooth, and the paths of keyboards and mice."""
        with self.lock:
            return ({path: (pad.profile, pad.device.info.bustype == e.BUS_BLUETOOTH)
                     for path, pad in self.pads.items()},
                    {path for desk in self.desks.values() for path in desk.nodes})

    def playstation(self) -> dict[str, set[int]]:
        """For lights.py: PlayStation controllers by device node, and the controllers they play."""
        with self.lock:
            return {path: set(self.routes.get(pad.id, ())) for path, pad in self.pads.items()
                    if pad.device.info.vendor == SONY}

    def _scan(self) -> None:
        self._next_scan = time.monotonic() + 2
        paths = set(evdev.list_devices())
        self._ignored = {path: made for path, made in self._ignored.items()
                         if path in paths and made == self._made(path)}
        known = self.pads.keys() | {path for desk in self.desks.values() for path in desk.nodes}
        known |= {pad.touch.path for pad in self.pads.values() if pad.touch}
        touchpads = []
        for path in sorted(paths - self._ignored.keys() - known):
            try:
                device = evdev.InputDevice(path)
                capabilities = device.capabilities()
                keys = set(capabilities.get(e.EV_KEY, []))
                if is_gamepad(keys, capabilities.get(e.EV_ABS, [])):
                    pad = Gamepad(device)
                    if any(other.id == pad.id for other in self.pads.values()):
                        # Cheap ones of one make all carry the same serial number.
                        pad.id += f"/{device.phys or path}"
                    pad.mapping = self.mappings.get(pad.profile) or pad.default_mapping
                    self.pads[path] = pad
                    self.log(f"gamepad: {pad.name} "
                             f"({'Bluetooth' if device.info.bustype == e.BUS_BLUETOOTH else 'USB'})")
                elif is_touchpad(device.info.vendor, keys, capabilities.get(e.EV_ABS, [])):
                    touchpads.append(device)
                elif kind := desk_kind(device.name, device.info.bustype, keys,
                                       capabilities.get(e.EV_REL, [])):
                    self._add_desk(device, kind)
                else:
                    if keys and capabilities.get(e.EV_ABS):
                        self.log(f"not used, as it does not look like a controller: {device.name} "
                                 f"({device.info.vendor:04x}:{device.info.product:04x}, "
                                 f"{len(keys)} buttons)")
                    device.close()
                    self._ignored[path] = self._made(path)
            except OSError:
                continue                # vanished or not ready; next scan
            except Exception as exc:    # one odd device must not hide all the others
                self.log(f"skipped {path}: {type(exc).__name__}: {exc}")
                self._ignored[path] = self._made(path)
        for device in touchpads:
            pad = next((p for p in self.pads.values() if device.uniq and not p.touch
                        and p.device.uniq == device.uniq), None)
            if pad:
                try:
                    pad.add_touch(device)
                except OSError:
                    pad.drop_touch()
            else:
                device.close()          # its controller may follow; next scan
        self._place_new_pads()
        for pad in self.pads.values():
            pad.grab_touch(bool(self.routes.get(pad.id)))

    def _add_desk(self, device: evdev.InputDevice, kind: str) -> None:
        device_id, name = Desk.identify(device, kind)
        desk = self.desks.get(device_id)
        if desk is None:
            desk = self.desks[device_id] = Desk(device_id, kind, name)
            self.log(f"{kind}: {name}")
        if desk.grabbed:
            device.grab()
        desk.nodes[device.path] = device

    def _apply_capture(self) -> None:
        waiting = False
        for desk in self.desks.values():
            # While a key is being learned the mouse stays free, to press "Skip".
            want = bool(self.want_capture and self.playing(desk)
                        or self._learning_key and desk.kind == "keyboard")
            if want == desk.grabbed:
                desk.release_by = None
            elif not desk.grab(want):
                waiting = True
        if waiting:
            return
        if self.want_capture and not any(self.playing(desk) for desk in self.desks.values()):
            self.want_capture = False
            self.log("no keyboard or mouse has been given a controller to play")
        if self.want_capture != self.captured:
            self.captured = self.want_capture
            if self.captured:
                slots = set().union(*map(self.playing, self.desks.values()))
                self.log("keyboard and mouse -> CONTROLLER "
                         f"{' and '.join(str(s + 1) for s in sorted(slots))} "
                         "(F12 or Esc Esc Esc to release)")
            else:
                self.log("keyboard and mouse -> desktop (F12 to send them to the console)")

    def _learned(self, source: str) -> None:
        device, self.learning = self.learning, None
        for desk in self.desks.values():
            desk.clear()
        self.on_learned(device, source)

    def _escaped(self) -> bool:
        """Count a press of Esc. True if it completes the way out."""
        now = time.monotonic()
        self._escapes.append(now)
        if len(self._escapes) < ESCAPE_TIMES or now - self._escapes[0] > ESCAPE_WITHIN:
            return False
        self._escapes.clear()
        return True

    def _key(self, event, desk: Desk) -> None:
        if event.type == e.EV_REL and self.captured:
            desk.moved(event)
        if event.type != e.EV_KEY or event.value == 2:
            return
        # On any keyboard: the one at hand may not be taken, only a mouse.
        if (event.code == e.KEY_ESC and event.value
                and (self.captured or any(d.grabbed for d in self.desks.values()))
                and self._escaped()):
            self.want_capture = False
            for each in self.desks.values():
                each.release_by = 0.0   # at once, whatever else is held
                each.clear()
            return
        if self._learning_key:
            # A mouse is not taken now, so the window gets its clicks. One built into
            # a keyboard is taken along with it, and can only be heard here.
            if desk.grabbed and event.value and event.code not in RESERVED_KEYS:
                self._learned(f"key:{event.code}")
            return
        (desk.held.add if event.value else desk.held.discard)(event.code)
        if not event.value:
            return
        ctrl = bool(desk.held & CTRL)
        # Ctrl+backslash as well, since laptops often put a media function on F12.
        if event.code == TOGGLE_KEY or event.code == e.KEY_BACKSLASH and ctrl:
            self.want_capture = not self.captured
        slots = self.playing(desk)
        if not (self.captured and desk.grabbed and slots):
            return
        # Ctrl+Tab for the same reason.
        if event.code == LAYOUT_KEY or event.code == e.KEY_TAB and ctrl:
            desk.held.discard(event.code)
            self.on_next_layout(min(slots))
        slot = SLOT_KEYS.get(event.code, self.slots)
        if ctrl and slot < self.slots:
            own = desk.id if self.routes.get(desk.id) else KEYBOARD
            self.routes[own] = {slot}
            desk.clear()                # these keys also have controller meanings
            desk.held.add(e.KEY_LEFTCTRL)
            self.log(f"{desk.name} -> CONTROLLER {slot + 1}")
        if ctrl and event.code == e.KEY_C:
            self.quit = True

    def poll(self, timeout: float = 0.0) -> None:
        with self.lock:
            if time.monotonic() >= self._next_scan:
                self._scan()
            devices = {node.fd: (path, node, desk) for desk in self.desks.values()
                       for path, node in desk.nodes.items()}
            devices |= {p.device.fd: (path, p.device, p) for path, p in self.pads.items()}
            devices |= {p.touch.fd: (path, p.touch, p) for path, p in self.pads.items() if p.touch}
        if not devices:
            time.sleep(timeout)
        ready = select.select(list(devices), [], [], timeout)[0] if devices else []
        with self.lock:
            self._read(devices, ready)

    def _read(self, devices: dict, ready: list[int]) -> None:
        for fd in ready:
            path, node, owner = devices[fd]
            try:
                if isinstance(owner, Gamepad):
                    feed = owner.feed_touch if node is owner.touch else owner.feed
                    for event in node.read():
                        feed(event)
                    if self.learning == owner.id:
                        held = owner.sources()
                        fresh = held - self._before_learning
                        self._before_learning &= held
                        if fresh:
                            self._learned(min(fresh))
                else:
                    for event in node.read():
                        self._key(event, owner)
            except OSError:
                if isinstance(owner, Gamepad) and node is owner.touch:
                    owner.drop_touch()
                    continue
                self.log(f"{owner.name} unplugged")
                if isinstance(owner, Gamepad):
                    owner.drop_touch()
                    self.pads.pop(path, None)
                else:
                    owner.nodes.pop(path, None)
                    owner.clear()       # its key releases will never arrive
                    if not owner.nodes:
                        self.desks.pop(owner.id, None)
        self._apply_capture()

    def state(self, slot: int = 0):
        with self.lock:
            pressed, left, right = set(), (0.0, 0.0), (0.0, 0.0)
            desks = [] if self.learning else self._desks_on(slot)
            if desks:
                mapping = self.keyboard_mapping(slot)
                pressed, left, right = keyboard_state(
                    set().union(*(desk.sources() for desk in desks)), mapping)
                now = time.monotonic()
                for desk in desks:
                    aim = desk.mouse.stick(now, self.mouse_speed)
                    if aim != (0.0, 0.0):
                        stick = mouse_stick(mapping)
                        left, right = (aim if stick == "left" else left,
                                       aim if stick == "right" else right)
            for pad in self.pads.values():
                if slot not in self.routes.get(pad.id, ()) or self.learning == pad.id:
                    continue
                buttons, pad_left, pad_right = pad.state(self.mouse_speed)
                pressed = pressed | buttons
                left = pad_left if pad_left != (0.0, 0.0) else left
                right = pad_right if pad_right != (0.0, 0.0) else right
            return pressed, left, right

    def reset(self) -> None:
        """Let go of everything after an error. The next poll() finds it again."""
        with self.lock:
            self.close()
            self.desks.clear()
            self.pads.clear()
            self.want_capture = self.captured = False
            self.learning = None
            self._next_scan = 0.0

    def close(self) -> None:
        nodes = [node for desk in self.desks.values() for node in desk.nodes.values()]
        nodes += [p.touch for p in self.pads.values() if p.touch]
        for device in [*nodes, *(p.device for p in self.pads.values())]:
            try:
                device.close()          # closing also releases a grab
            except OSError:
                pass
