"""Verify the Windows and Linux button/axis mappings without those platforms.

Both backends are thin translation layers over a device API, so stubbing that
API exercises the part that actually carries risk: which wire bit becomes which
button, and which axes get inverted. Run this on any machine.

    ../.venv/bin/python test_mapping.py
"""

import sys
import types

import backends

FAILURES = []


def check(label: str, got, want) -> None:
    if got == want:
        print(f"ok   {label}")
    else:
        print(f"FAIL {label}\n       got  {got}\n       want {want}")
        FAILURES.append(label)


def bit(name: str) -> int:
    return backends.BUTTONS.index(name)


# --------------------------------------------------------------------------
# Windows / ViGEm
# --------------------------------------------------------------------------

def stub_vgamepad() -> types.ModuleType:
    module = types.ModuleType("vgamepad")

    class XUSB_BUTTON:
        pass

    for i, key in enumerate([
        "XUSB_GAMEPAD_A", "XUSB_GAMEPAD_B", "XUSB_GAMEPAD_X", "XUSB_GAMEPAD_Y",
        "XUSB_GAMEPAD_LEFT_SHOULDER", "XUSB_GAMEPAD_RIGHT_SHOULDER",
        "XUSB_GAMEPAD_BACK", "XUSB_GAMEPAD_START",
        "XUSB_GAMEPAD_LEFT_THUMB", "XUSB_GAMEPAD_RIGHT_THUMB",
        "XUSB_GAMEPAD_DPAD_UP", "XUSB_GAMEPAD_DPAD_DOWN",
        "XUSB_GAMEPAD_DPAD_LEFT", "XUSB_GAMEPAD_DPAD_RIGHT",
        "XUSB_GAMEPAD_GUIDE",
    ]):
        setattr(XUSB_BUTTON, key, key)

    class VX360Gamepad:
        def __init__(self):
            self.pressed = set()
            self.axes = {}

        def press_button(self, button):
            self.pressed.add(button)

        def release_button(self, button):
            self.pressed.discard(button)

        def left_joystick(self, x_value, y_value):
            self.axes["l"] = (x_value, y_value)

        def right_joystick(self, x_value, y_value):
            self.axes["r"] = (x_value, y_value)

        def left_trigger(self, value):
            self.axes["lt"] = value

        def right_trigger(self, value):
            self.axes["rt"] = value

        def update(self):
            pass

        def reset(self):
            self.pressed.clear()

    module.XUSB_BUTTON = XUSB_BUTTON
    module.VX360Gamepad = VX360Gamepad
    return module


def test_windows() -> None:
    print("\n--- Windows / ViGEm ---")
    sys.modules["vgamepad"] = stub_vgamepad()
    pad = backends.WindowsBackend()

    pad.apply(1 << bit("south"), 0, 0, 0, 0, 0, 0)
    check("south -> A", pad._pad.pressed, {"XUSB_GAMEPAD_A"})

    pad.apply(1 << bit("guide"), 0, 0, 0, 0, 0, 0)
    check("guide -> GUIDE", pad._pad.pressed, {"XUSB_GAMEPAD_GUIDE"})

    pad.apply((1 << bit("dpad_up")) | (1 << bit("rb")), 0, 0, 0, 0, 0, 0)
    check("dpad_up + rb", pad._pad.pressed,
          {"XUSB_GAMEPAD_DPAD_UP", "XUSB_GAMEPAD_RIGHT_SHOULDER"})

    pad.apply(0, 1000, 2000, 3000, 4000, 111, 222)
    check("left stick passes through unflipped", pad._pad.axes["l"], (1000, 2000))
    check("right stick passes through unflipped", pad._pad.axes["r"], (3000, 4000))
    check("triggers", (pad._pad.axes["lt"], pad._pad.axes["rt"]), (111, 222))

    pad.apply(0, 0, 0, 0, 0, 0, 0)
    check("all released", pad._pad.pressed, set())


# --------------------------------------------------------------------------
# Linux / uinput
# --------------------------------------------------------------------------

def stub_evdev() -> None:
    evdev = types.ModuleType("evdev")
    ecodes = types.ModuleType("evdev.ecodes")

    names = [
        "EV_KEY", "EV_ABS", "BTN_SOUTH", "BTN_EAST", "BTN_WEST", "BTN_NORTH",
        "BTN_TL", "BTN_TR", "BTN_SELECT", "BTN_START", "BTN_THUMBL",
        "BTN_THUMBR", "BTN_MODE", "ABS_X", "ABS_Y", "ABS_RX", "ABS_RY",
        "ABS_Z", "ABS_RZ", "ABS_HAT0X", "ABS_HAT0Y",
    ]
    for name in names:
        setattr(ecodes, name, name)

    class AbsInfo:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class UInput:
        def __init__(self, caps, name, vendor, product, version):
            self.writes = []

        def write(self, kind, code, value):
            self.writes.append((kind, code, value))

        def syn(self):
            pass

        def close(self):
            pass

    evdev.AbsInfo = AbsInfo
    evdev.UInput = UInput
    evdev.ecodes = ecodes
    sys.modules["evdev"] = evdev
    sys.modules["evdev.ecodes"] = ecodes


def test_linux() -> None:
    print("\n--- Linux / uinput ---")
    stub_evdev()
    pad = backends.LinuxBackend()

    pad.apply(0, 1000, 2000, 3000, 4000, 50, 60)
    writes = dict(((c, v) for _, c, v in pad._ui.writes))
    check("ABS_X passes through", writes["ABS_X"], 1000)
    check("ABS_Y is INVERTED (kernel is +Y down)", writes["ABS_Y"], -2000)
    check("ABS_RY is INVERTED", writes["ABS_RY"], -4000)
    check("triggers", (writes["ABS_Z"], writes["ABS_RZ"]), (50, 60))

    pad._ui.writes.clear()
    pad.apply((1 << bit("dpad_left")) | (1 << bit("dpad_up")), 0, 0, 0, 0, 0, 0)
    writes = dict(((c, v) for _, c, v in pad._ui.writes))
    check("dpad left -> HAT0X = -1", writes["ABS_HAT0X"], -1)
    check("dpad up -> HAT0Y = -1", writes["ABS_HAT0Y"], -1)

    pad._ui.writes.clear()
    pad.apply((1 << bit("dpad_left")) | (1 << bit("dpad_right")), 0, 0, 0, 0, 0, 0)
    writes = dict(((c, v) for _, c, v in pad._ui.writes))
    check("opposing dpad cancels to centre", writes["ABS_HAT0X"], 0)

    pad._ui.writes.clear()
    pad.apply(1 << bit("start"), 0, 0, 0, 0, 0, 0)
    pressed = [c for k, c, v in pad._ui.writes if k == "EV_KEY" and v == 1]
    check("start -> BTN_START", pressed, ["BTN_START"])


def main() -> int:
    test_windows()
    test_linux()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} failure(s): {', '.join(FAILURES)}")
        return 1
    print("all mapping checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
