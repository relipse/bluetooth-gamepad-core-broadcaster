"""Protocol and input mapping checks. No Bluetooth, controller or root needed.

    python3 switch/test_switch.py
"""

import unittest

from procon import (BUTTONS, L_CENTRE, L_MAX, L_MIN, ProController, pack12, unpack12)


def command(code, data=b""):
    return (b"\xa2\x01\x00" + bytes(8) + bytes([code]) + data).ljust(50, b"\0")


class Protocol(unittest.TestCase):
    def setUp(self):
        self.pad = ProController("5C:F3:70:00:00:01")

    def test_device_info(self):
        r = self.pad.handle(command(2))
        self.assertEqual((len(r), r[:2], r[14:16]), (50, b"\xa1\x21", b"\x82\x02"))
        self.assertEqual(r[18], 3)
        self.assertEqual(r[20:26].hex(), "5cf370000001")

    def test_flash(self):
        r = self.pad.handle(command(0x10, b"\x3d\x60\0\0\x19"))
        self.assertEqual(r[14:21], b"\x90\x10\x3d\x60\0\0\x19")
        self.assertEqual(r[21:30], L_MAX + L_CENTRE + L_MIN)
        self.assertEqual(r[39:46].hex(), "ff8282820f0f0f")   # spacer, then colours
        self.assertEqual(self.pad.read_flash(0x6000, 16), b"\xff" * 16)
        self.assertEqual(self.pad.read_flash(0x8010, 4), b"\xff" * 4)

    def test_ready_and_unknown(self):
        self.assertFalse(self.pad.ready)
        self.pad.handle(command(0x48, b"\1"))
        self.pad.handle(command(0x30, b"\x03"))
        self.assertTrue(self.pad.ready)
        self.assertEqual(self.pad.player, 2)
        self.assertEqual(self.pad.handle(command(0x41, b"\3\0\1\1"))[14:16], b"\x80\x41")
        self.assertIsNone(self.pad.handle(command(0x99)))
        self.assertIsNone(self.pad.handle(b"\xa2\x10\0"))

    def test_simple_mode(self):
        self.pad.simple = True
        self.assertEqual(self.pad.input_report(), b"\xa1\x3f\0\0\x08" + b"\0\x80" * 4)
        self.pad.set_input({"A", "HOME", "UP", "LEFT"}, (1, 1), (0, 0))
        self.assertEqual(self.pad.input_report()[2:9], b"\x02\x10\x07\xff\xff\0\0")
        self.pad.handle(command(3, b"\x30"))            # it speaks the protocol after all
        self.assertEqual(self.pad.input_report()[1], 0x30)

    def test_input(self):
        self.pad.handle(command(2))
        for name, (index, bit) in BUTTONS.items():
            self.pad.set_input({name}, (0, 0), (0, 0))
            r = self.pad.input_report()
            self.assertEqual([r[4], r[5], r[6]],
                             [bit if i == index else 0 for i in (4, 5, 6)], name)
        cx, cy = unpack12(L_CENTRE)
        self.assertEqual(unpack12(r[7:10]), (cx, cy))
        self.pad.set_input((), (1, -1), (0, 0))
        x, y = unpack12(self.pad.input_report()[7:10])
        self.assertEqual((x, y), (cx + unpack12(L_MAX)[0], cy - unpack12(L_MIN)[1]))
        self.assertEqual(unpack12(pack12(0xABC, 0x123)), (0xABC, 0x123))


class Inputs(unittest.TestCase):
    def test_keyboard(self):
        from evdev import ecodes as e
        from inputs import KEYS, LEFT_STICK, RIGHT_STICK, keyboard_state
        self.assertEqual(set(KEYS.values()), set(BUTTONS), "every button reachable")
        self.assertFalse(KEYS.keys() & (LEFT_STICK.keys() | RIGHT_STICK.keys()))
        pressed, left, right = keyboard_state({e.KEY_L, e.KEY_W, e.KEY_LEFT})
        self.assertEqual((pressed, left, right), ({"A"}, (0, 1), (-1, 0)))

    def test_slots(self):
        from evdev import ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Inputs as Shared
        shared = Shared(log=lambda text: None, slots=2)
        shared.captured = shared.want_capture = True

        def key(code, value):
            shared._key(NS(type=e.EV_KEY, code=code, value=value))

        key(e.KEY_L, 1)
        self.assertEqual([shared.state(i)[0] for i in (0, 1)], [{"A"}, set()])
        key(e.KEY_L, 0)
        for code, value in ((e.KEY_LEFTCTRL, 1), (e.KEY_4, 1), (e.KEY_4, 0)):
            key(code, value)
        self.assertEqual(shared.keyboard_slot, 0, "there is no controller 4")
        for code, value in ((e.KEY_2, 1), (e.KEY_2, 0), (e.KEY_LEFTCTRL, 0), (e.KEY_L, 1)):
            key(code, value)
        self.assertEqual([shared.state(i)[0] for i in (0, 1)], [set(), {"A"}])

    def test_gamepad(self):
        from evdev import AbsInfo, ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Gamepad

        def pad(name, vendor):
            stick, trig = AbsInfo(0, -32768, 32767, 0, 0, 0), AbsInfo(0, 0, 255, 0, 0, 0)
            axes = [(a, stick) for a in (e.ABS_X, e.ABS_Y, e.ABS_RX, e.ABS_RY)]
            axes += [(e.ABS_Z, trig), (e.ABS_RZ, trig), (e.ABS_HAT0X, AbsInfo(0, -1, 1, 0, 0, 0))]
            return Gamepad(NS(name=name, info=NS(vendor=vendor), active_keys=lambda: [],
                              capabilities=lambda: {e.EV_ABS: axes}))

        def event(p, kind, code, value):
            p.feed(NS(type=kind, code=code, value=value))

        ps, xbox = pad("DualSense", 0x054C), pad("Xbox 360", 0x045E)
        self.assertEqual(ps.state(), (set(), (0, 0), (0, 0)))
        event(ps, e.EV_KEY, e.BTN_WEST, 1)
        event(xbox, e.EV_KEY, e.BTN_NORTH, 1)          # the X label, at the left
        self.assertEqual((ps.state()[0], xbox.state()[0]), ({"Y"}, {"Y"}))
        event(ps, e.EV_ABS, e.ABS_RZ, 255)
        event(ps, e.EV_ABS, e.ABS_HAT0X, -1)
        event(ps, e.EV_ABS, e.ABS_Y, -32768)
        pressed, left, _ = ps.state()
        self.assertEqual((pressed, left), ({"Y", "ZR", "LEFT"}, (0, 1)))


if __name__ == "__main__":
    unittest.main()
