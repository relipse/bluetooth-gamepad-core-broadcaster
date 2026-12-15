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


class Finding(unittest.TestCase):
    def test_descriptor(self):
        import hidp
        descriptor = bytes(range(200))
        entry = b"\x08\x22\x25" + bytes([len(descriptor)]) + descriptor
        lists = b"\x35" + bytes([len(entry)]) + entry
        body = b"\x09\x00\x01\x35\x03\x19\x11\x24\x09\x02\x06\x35" + bytes([len(lists)]) + lists
        self.assertEqual(hidp.hid_descriptor(b"\x36" + len(body).to_bytes(2, "big") + body),
                         descriptor)
        self.assertIsNone(hidp.hid_descriptor(b"\x35\x05\x09\x00\x01\x08\x01"))

    def test_is_gamepad(self):
        from bluez import is_gamepad
        for name, device_class, expected in (
                ("Wireless Controller", 0x002508, True), ("Pro Controller", 0x002508, True),
                ("8BitDo USB Adapter 2", 0x002508, False), ("Laptop", 0x38010C, False)):
            self.assertEqual(is_gamepad({"Name": name, "Class": device_class}), expected, name)


    def test_is_mouse(self):
        from bluez import is_gamepad, is_keyboard, is_mouse
        for device, expected in (
                ({"Class": 0x002580}, (False, True, False)),
                ({"Class": 0x002540}, (False, False, True)),
                ({"Class": 0x002508}, (True, False, False)),
                ({"Appearance": 0x03C2}, (False, True, False)),     # Bluetooth LE
                ({"Icon": "input-mouse"}, (False, True, False)),
                ({"Class": 0x38010C}, (False, False, False))):
            self.assertEqual((is_gamepad(device), is_mouse(device), is_keyboard(device)),
                             expected, device)


class ComingBack(unittest.TestCase):
    def test_paired_gamepads(self):
        import tempfile
        from pathlib import Path
        from bluez import paired_gamepads
        with tempfile.TemporaryDirectory() as folder:
            for name, text in (
                    ("a", "[General]\nName=Wireless Controller\nClass=0x002508\n[LinkKey]\nKey=1"),
                    ("b", "[General]\nName=Wireless Controller\nClass=0x002508\n"),
                    ("c", "[General]\nName=Mouse\nClass=0x002580\n[LinkKey]\nKey=1")):
                path = Path(folder, "radio", name)
                path.mkdir(parents=True)
                (path / "info").write_text(text)
            self.assertEqual(paired_gamepads("radio", Path(folder)), 1)
            self.assertEqual(paired_gamepads("other", Path(folder)), 0)

    def test_search_leaves_room(self):
        from bluez import should_search

        def share(*state):
            return sum(should_search(t, *state) for t in range(30)) / 30
        self.assertEqual(share(False, False, False, False), 1, "nothing paired yet")
        self.assertLess(share(False, True, False, False), 0.3, "one may come back")
        self.assertLess(share(True, False, False, False), 0.3)
        self.assertEqual(share(True, True, False, True), 0, "in a game")
        self.assertEqual(share(False, True, True, True), 0)


class Playing(unittest.TestCase):
    def test_players(self):
        from playtest import PlayTest

        def state(*pads, ready=(True, True), stalls=(0, 0)):
            return {"outputs": [{"state": "ready" if r else "waiting", "stalls": s}
                                for r, s in zip(ready, stalls)],
                    "devices": [{"id": i, "kind": "pad", "name": i, "wireless": i == "b",
                                 "slots": [] if slot is None else [slot], "held": held}
                                for i, slot, held in pads]}
        a, b, c = ("a", 0, ["key:1"]), ("b", 1, []), ("c", None, [])
        test = PlayTest()
        test.feed(state(a, b, c), 0)
        self.assertEqual(test.limit, 2)
        self.assertIn("radios for only 2", test.verdict(0))
        test = PlayTest()
        test.feed(state(a, b, ready=(True, False), stalls=(5, 0)), 0)
        self.assertIn("1 of 2", test.verdict(0))
        test.feed(state(a, b, stalls=(5, 0)), 10)
        self.assertIn("press a button", test.verdict(10))
        test.feed(state(a, ("b", 1, ["key:1"]), stalls=(5, 0)), 20)
        self.assertIn("together so far (1:05)", test.verdict(75))
        self.assertIn("without a problem", test.verdict(10 + 600))
        self.assertEqual(test.players["a"]["stalls"], 0, "only since the test began")
        test.feed(state(a, ready=(True, False)), 80)
        self.assertIn("b disconnected", test.verdict(80))
        test.feed(state(a, b), 90)
        self.assertEqual((test.players["a"]["drops"], test.players["b"]["drops"]), (0, 1))
        self.assertIn("by cable", test.verdict(90))
        test.feed(state(a, b, ready=(False, True)), 100)
        self.assertEqual(test.players["a"]["drops"], 1, "the Switch let go of it")


class Update(unittest.TestCase):
    def test_versions_agree(self):
        from pathlib import Path
        from version import VERSION
        install = Path(__file__).parent.parent / "install.sh"
        self.assertIn(f"version={VERSION}\n", install.read_text())

    def test_newest(self):
        import update

        def release(version, *names, tag="controller-hub-v", **more):
            return {"tag_name": tag + version, "assets": [
                {"name": n, "digest": "sha256:ab", "browser_download_url": n} for n in names], **more}
        deb = "kinsman-controller-hub_{}_all.deb".format
        releases = [release("1.9.0", deb("1.9.0")),
                    release("1.10.0", deb("1.10.0")),
                    release("1.8.0", deb("1.8.0"), update.SINGLE_FILE),
                    release("2.0.0", deb("2.0.0"), prerelease=True),
                    release("9.0.0", "receiver.zip", tag="v")]
        self.assertEqual(update.newest(releases, "package")["version"], "1.10.0")
        self.assertEqual(update.newest(releases, "file")["version"], "1.8.0")
        self.assertIsNone(update.newest([], "package"))

    def test_download(self):
        import hashlib
        import tempfile
        from pathlib import Path
        import update
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "new.deb")
            source.write_bytes(b"new version" * 9999)
            good = {"name": "new.deb", "url": source.as_uri(),
                    "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
            out = Path(folder, "out")
            out.mkdir()
            path = update.download(good, out)
            self.assertEqual(path.read_bytes(), source.read_bytes())
            path.unlink()
            with self.assertRaises(ValueError):
                update.download({**good, "sha256": "0"}, out)
            self.assertEqual(list(out.iterdir()), [], "nothing damaged is left behind")


class Wired(unittest.TestCase):
    def test_dead_controller(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import wired
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def usb(name, vendor, product, text, interface=("03", "00", "00")):
                part = root / "bus/usb/devices" / name / f"{name}:1.0"
                part.mkdir(parents=True)
                for file, value in (("idVendor", vendor), ("idProduct", product), ("devnum", "5"),
                                    ("product", text), ("authorized", "1")):
                    (part.parent / file).write_text(value)
                for file, value in zip(("Class", "SubClass", "Protocol"), interface):
                    (part / f"bInterface{file}").write_text(value)
                return part
            usb("1-1", "046d", "c52b", "USB Receiver")
            pad = usb("1-2", "0e6f", "0001", "Afterglow", ("ff", "5d", "01"))
            sony = usb("1-3", "054c", "09cc", "Wireless Controller") / "0003:054C:09CC.0001"
            sony.mkdir()
            (sony / "report_descriptor").write_bytes(b"\x05\x01\x09\x05")
            (root / "bus/usb/drivers/xpad").mkdir(parents=True)
            (root / "bus/hid").mkdir(parents=True)
            (root / "class/input").mkdir(parents=True)
            lines, loaded = [], []
            check = wired.Wired(lines.append, root, loaded.append)
            with mock.patch("wired.time") as clock:
                clock.monotonic.return_value = 100.0
                self.assertEqual(check.check({}, set()), [], "given time to start")
                clock.monotonic.return_value = 105.0
                self.assertEqual([d["problem"] for d in check.check({}, set())], ["1-2", "1-3"])
                self.assertEqual((root / "bus/usb/drivers/xpad/new_id").read_text(), "0e6f 0001")
                self.assertEqual((root / "bus/hid/drivers_probe").read_text(), sony.name)
                self.assertIn("hid_playstation", loaded)
                loaded.clear()
                (pad / "input/event7").mkdir(parents=True)
                (root / "class/input/event7").symlink_to(pad / "input/event7")
                working = {"/dev/input/event7": ("0e6f:0001", False)}
                self.assertEqual([d["problem"] for d in check.check(working, set())], ["1-3"])
                self.assertEqual(loaded, [], "tried only once")
                working["/dev/input/event8"] = ("054c:09cc", True)
                self.assertEqual([d["twin"] for d in check.check(working, set())], [True],
                                 "perhaps it plays by Bluetooth, perhaps it is another")
                check.replug("../../x")
                check.replug("1-3")
                self.assertEqual((sony.parents[1] / "authorized").read_text(), "1")
                self.assertEqual([d["problem"] for d in check.check({}, set())], ["1-2"],
                                 "the other is given time again")


    def test_plain_driver(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import wired
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            part = root / "bus/usb/devices/1-4/1-4:1.0"
            hid = part / "0003:054C:05C4.0002"
            hid.mkdir(parents=True)
            for file, value in (("idVendor", "054c"), ("idProduct", "05c4"), ("devnum", "3"),
                                ("product", "Wireless Controller")):
                (part.parent / file).write_text(value)
            (hid / "report_descriptor").write_bytes(b"\x05\x01\x09\x05")
            (root / "bus/hid").mkdir(parents=True)
            (root / "class/input").mkdir(parents=True)
            switch = root / wired.PLAIN
            switch.parent.mkdir(parents=True)
            switch.write_text("0\n")
            probed = []

            def write(path, text):      # what the kernel would do
                probed.append((path.name, text, switch.read_text().strip()))
                if path.name == "drivers_probe" and switch.read_text().strip() == "1":
                    (hid / "driver").mkdir()
                if path == switch:
                    switch.write_text(text)
            lines = []
            check = wired.Wired(lines.append, root, lambda name: None)
            with mock.patch("wired.time") as clock, mock.patch("wired.write", write):
                clock.monotonic.return_value = 100.0
                check.check({}, set())
                clock.monotonic.return_value = 105.0
                check.check({}, set())
            self.assertIn(("drivers_probe", hid.name, "1"), probed)
            self.assertEqual(switch.read_text(), "0", "put back for everything else")
            self.assertTrue((hid / "driver").exists())
            self.assertIn("plain", lines[-1])


class Inputs(unittest.TestCase):
    def test_plain_playstation(self):
        from evdev import AbsInfo, ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Gamepad, source_label
        stick, trig = AbsInfo(128, 0, 255, 0, 0, 0), AbsInfo(0, 0, 255, 0, 0, 0)
        axes = [(a, stick) for a in (e.ABS_X, e.ABS_Y, e.ABS_Z, e.ABS_RZ)]
        axes += [(e.ABS_RX, trig), (e.ABS_RY, trig), (e.ABS_HAT0X, AbsInfo(0, -1, 1, 0, 0, 0))]
        keys = list(range(e.BTN_SOUTH, e.BTN_SOUTH + 14))
        pad = Gamepad(NS(name="Wireless Controller", uniq="", phys="usb-2", path="",
                         info=NS(vendor=0x054C, product=0x05C4), active_keys=lambda: [e.BTN_EAST],
                         capabilities=lambda: {e.EV_ABS: axes, e.EV_KEY: keys}), "hid-generic")
        self.assertEqual(pad.profile, "054c:05c4:plain")
        self.assertEqual(pad.state()[0], {"A"}, "Cross is A, as on a proper one")
        pad.feed(NS(type=e.EV_ABS, code=e.ABS_RZ, value=0))
        pad.feed(NS(type=e.EV_ABS, code=e.ABS_RY, value=255))
        pad.feed(NS(type=e.EV_KEY, code=e.BTN_TR, value=1))
        self.assertEqual(pad.state()[0], {"A", "ZR"})
        self.assertEqual(pad.state()[2], (0, 1), "Z and RZ are the right stick")
        self.assertEqual(source_label("key:305", pad.profile), "Cross")
        self.assertEqual(pad.name, "PS4 controller")

    def test_odd_device(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        import inputs
        from evdev import AbsInfo, ecodes as e

        def broken():
            raise ValueError("strange")
        good = NS(path="b", name="Pad", uniq="", phys="usb-b", close=lambda: None,
                  info=NS(vendor=1, product=2, bustype=3), active_keys=lambda: [],
                  capabilities=lambda: {e.EV_KEY: [e.BTN_SOUTH],
                                        e.EV_ABS: [(e.ABS_X, AbsInfo(0, -9, 9, 0, 0, 0))]})
        there = {"a": NS(path="a", capabilities=broken, close=lambda: None), "b": good}
        lines = []
        shared = inputs.Inputs(log=lines.append, slots=2)
        with (mock.patch.object(inputs.evdev, "list_devices", lambda: list(there), create=True),
              mock.patch.object(inputs.evdev, "InputDevice", there.get),
              mock.patch.object(inputs.Inputs, "_made", staticmethod(lambda path: 1))):
            shared._scan()
        self.assertEqual(list(shared.pads), ["b"], "the odd one does not hide the rest")
        self.assertTrue(any("skipped a" in line for line in lines))

    def test_found_again(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        import inputs
        from evdev import AbsInfo, ecodes as e
        axis = AbsInfo(0, -9, 9, 0, 0, 0)

        def device(path, keys):
            return NS(path=path, name="Pad", uniq="0001", phys=f"usb-{path}", close=lambda: None,
                      info=NS(vendor=0x0079, product=6, bustype=3), active_keys=lambda: [],
                      capabilities=lambda: {e.EV_KEY: keys, e.EV_ABS: [(e.ABS_X, axis)]})
        there = {"a": device("a", []), "b": device("b", [e.BTN_TRIGGER + 1])}
        made = {"a": 1, "b": 1, "c": 1}
        shared = inputs.Inputs(log=lambda text: None, slots=3)
        with (mock.patch.object(inputs.evdev, "list_devices", lambda: list(there), create=True),
              mock.patch.object(inputs.evdev, "InputDevice", there.get),
              mock.patch.object(inputs.Inputs, "_made", made.get)):
            shared._scan()
            self.assertEqual(list(shared.pads), ["b"])
            there["a"], made["a"] = device("a", [e.BTN_SOUTH]), 2     # the number is used again
            there["c"] = device("c", [e.BTN_SOUTH])
            shared._scan()
        self.assertEqual(set(shared.pads), {"a", "b", "c"})
        slots = [shared.routes[pad.id] for pad in shared.pads.values()]
        self.assertEqual(sorted(slots, key=min), [{0}, {1}, {2}], "same serial, own players")

    def test_touchpad(self):
        from evdev import AbsInfo, ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Gamepad, Inputs as Shared, is_touchpad
        axis = lambda high: AbsInfo(0, 0, high, 0, 0, 0)

        def device(path, keys, axes):
            return NS(path=path, uniq="aa:bb", phys="", name="Wireless Controller",
                      info=NS(vendor=0x054C, product=0x09CC, bustype=5),
                      active_keys=lambda: [], grab=lambda: grabs.append(True),
                      ungrab=lambda: grabs.append(False), close=lambda: None,
                      capabilities=lambda: {e.EV_KEY: keys, e.EV_ABS: axes})
        grabs = []
        sticks = [(a, AbsInfo(128, 0, 255, 0, 0, 0)) for a in (e.ABS_X, e.ABS_Y, e.ABS_RX, e.ABS_RY)]
        pad = Gamepad(device("p", [e.BTN_SOUTH], sticks))
        surface = [(e.ABS_X, axis(1919)), (e.ABS_Y, axis(941))]
        self.assertTrue(is_touchpad(0x054C, {e.BTN_LEFT, e.BTN_TOUCH}, surface))
        self.assertFalse(is_touchpad(0x1234, {e.BTN_LEFT, e.BTN_TOUCH}, surface), "a laptop's own")
        pad.add_touch(device("t", [e.BTN_LEFT, e.BTN_TOUCH], surface))
        pad.grab_touch(True)
        pad.grab_touch(True)
        self.assertEqual(grabs, [True])

        def send(*events):
            for kind, code, value in events:
                pad.feed_touch(NS(type=kind, code=code, value=value))
        send((e.EV_KEY, e.BTN_TOUCH, 1), (e.EV_ABS, e.ABS_X, 1500), (e.EV_KEY, e.BTN_LEFT, 1))
        self.assertEqual(pad.sources(), {"touch:right"})
        self.assertEqual(pad.state()[0], {"CAPTURE"})
        send((e.EV_ABS, e.ABS_X, 100))
        self.assertEqual(pad.sources(), {"touch:right"}, "held while sliding")
        self.assertEqual(pad.state()[2], (0, 0), "sliding does nothing until chosen")
        pad.mapping = {**pad.mapping, "MOUSE_STICK": ["right"], "A": ["touch:left", "key:304"]}
        self.assertLess(pad.state()[2][0], -0.9)
        send((e.EV_KEY, e.BTN_LEFT, 0), (e.EV_KEY, e.BTN_LEFT, 1))
        self.assertIn("A", pad.state()[0], "one of several buttons for A")
        shared = Shared(log=lambda text: None)
        shared.pads["p"] = pad
        self.assertTrue(shared.devices()[0]["touch"])
        pad.drop_touch()
        self.assertNotIn("touch:left", pad.available)
        self.assertEqual(pad.sources(), set())

    def test_cable_after_bluetooth(self):
        import tempfile
        from pathlib import Path
        from hidp import Refused
        with tempfile.TemporaryDirectory() as folder:
            hid = Path(folder)
            wireless, cable = (hid / "devices" / name for name in (
                "0005:054C:09CC.0001", "0003:054C:09CC.0002"))
            (wireless / "driver").mkdir(parents=True)
            refused = Refused(hid)
            self.assertEqual(refused.retry(), [])
            cable.mkdir()
            refused.retry()
            asked = hid / "drivers_probe"
            asked.unlink()
            refused.retry()
            self.assertFalse(asked.exists(), "nothing changed, so nothing is tried")
            (wireless / "driver").rmdir()
            wireless.rmdir()
            refused.retry()
            self.assertEqual(asked.read_text(), cable.name)

    def test_more_pads_than_radios(self):
        from types import SimpleNamespace as NS
        from inputs import Inputs as Shared
        shared = Shared(log=lambda text: None, slots=2)
        for i in "abcd":
            shared.pads[i] = NS(id=i, name=i)
        slots = lambda: [sorted(shared.routes.get(i, ())) for i in "abcd"]
        shared._place_new_pads()
        self.assertEqual(slots(), [[0], [1], [], []])
        shared.set_slots(4)                 # two more dongles
        shared._place_new_pads()
        self.assertEqual(slots(), [[0], [1], [2], [3]])
        shared.set_slots(1)                 # radios vanish while Bluetooth restarts
        shared._place_new_pads()
        shared.set_slots(4)
        shared._place_new_pads()
        self.assertEqual(slots(), [[0], [1], [2], [3]], "all play again")

    def test_remapped_mouse(self):
        from evdev import ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Desk, Inputs as Shared, KEYBOARD_MAPPING, MOUSE_NAMES
        learned = []
        shared = Shared(log=lambda text: None, on_learned=lambda *what: learned.append(what))
        keyboard = shared.desks["k"] = Desk("k", "keyboard", "k")
        mouse = shared.desks["m"] = Desk("m", "mouse", "m")
        click = lambda code, desk: shared._key(NS(type=e.EV_KEY, code=code, value=1), desk)

        shared.learn("keyboard")
        shared._apply_capture()
        click(e.BTN_LEFT, mouse)
        self.assertEqual(learned, [], "a free mouse is the window's")
        click(e.BTN_LEFT, keyboard)         # a touchpad built into it
        self.assertEqual(learned, [("keyboard", f"key:{e.BTN_LEFT}")])

        shared.set_mappings({"keyboard": KEYBOARD_MAPPING | {
            "A": [f"key:{e.BTN_LEFT}"], "ZR": ["rel:8+"], "X": [f"key:{e.BTN_SIDE}"]}})
        shared.want_capture = True
        shared._apply_capture()
        for code in (e.BTN_LEFT, e.BTN_SIDE):
            click(code, mouse)
        self.assertEqual(shared.state()[0], {"A", "X"})
        shared._key(NS(type=e.EV_REL, code=e.REL_WHEEL, value=1), mouse)
        self.assertEqual(shared.state()[0], {"A", "X", "ZR"})

    def test_extra_mouse(self):
        from evdev import ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Desk, Inputs as Shared, desk_kind
        typing, click, move = {e.KEY_A, e.KEY_Z, e.KEY_SPACE}, {e.BTN_LEFT}, [e.REL_X, e.REL_Y]
        for args, kind in (
                (("MX Master 3", e.BUS_BLUETOOTH, typing | click, move), "mouse"),
                (("Keyboard K400", e.BUS_USB, typing | click, move), "keyboard"),
                (("AT keyboard", e.BUS_I8042, typing, []), "keyboard"),
                (("USB Mouse", e.BUS_USB, click, move), "mouse"),
                (("Touchpad", e.BUS_USB, click, []), None)):
            self.assertEqual(desk_kind(*args), kind, args[0])

        shared = Shared(log=lambda text: None)
        keyboard, own, extra = (shared.desks.setdefault(i, Desk(i, kind, i)) for i, kind in (
            ("k", "keyboard"), ("m", "mouse"), ("bt", "mouse")))
        self.assertIn("bt", [d["id"] for d in shared.devices()])
        shared.route(0, "bt")
        shared.want_capture = True
        shared._apply_capture()
        self.assertEqual((keyboard.grabbed, own.grabbed, extra.grabbed), (False, False, True))
        for desk in (own, extra):
            shared._key(NS(type=e.EV_KEY, code=e.BTN_LEFT if desk is extra else e.BTN_RIGHT,
                           value=1), desk)
        self.assertEqual(shared.state()[0], {"ZR"}, "only the extra mouse plays")
        for _ in range(3):
            shared._key(NS(type=e.EV_KEY, code=e.KEY_ESC, value=1), keyboard)
        shared._apply_capture()
        self.assertFalse(shared.captured or extra.grabbed, "Esc on the free keyboard")

    def test_keyboard(self):
        from evdev import ecodes as e
        from inputs import KEYBOARD_MAPPING, STICK_TARGETS, keyboard_state
        self.assertEqual(set(KEYBOARD_MAPPING), {*BUTTONS, *STICK_TARGETS}, "all reachable")
        used = [key for keys in KEYBOARD_MAPPING.values() for key in keys]
        self.assertEqual(len(used), len(set(used)), "no key does two things")
        pressed, left, right = keyboard_state(
            {f"key:{k}" for k in (e.KEY_L, e.KEY_W, e.KEY_LEFT)})
        self.assertEqual((pressed, left, right), ({"A"}, (0, 1), (-1, 0)))

    def test_layouts(self):
        from inputs import KEYBOARD_LAYOUTS, clean_mapping, mouse_stick
        halves = [{key for keys in layout.values() for key in keys if ":" in key}
                  for name, layout in KEYBOARD_LAYOUTS.items() if "half" in name]
        self.assertFalse(halves[0] & halves[1], "two players share no keys")
        for name, layout in KEYBOARD_LAYOUTS.items():
            self.assertEqual(clean_mapping(layout), layout, name)
            used = [key for target, keys in layout.items() for key in keys]
            self.assertEqual(len(used), len(set(used)), f"{name}: no key does two things")
            self.assertLessEqual({"A", "B", "X", "Y", "L", "R", "ZL", "ZR", "PLUS", "MINUS",
                                  "HOME", "LSTICK_LEFT"}, set(layout), name)
        self.assertEqual([mouse_stick(m) for m in ({}, {"MOUSE_STICK": ["left"]},
                                                   {"MOUSE_STICK": ["bad"]})],
                         ["right", "left", "right"])

    def test_mouse(self):
        from evdev import ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Desk, Inputs as Shared, Mouse, is_mouse
        self.assertTrue(is_mouse({e.BTN_LEFT}, [e.REL_X, e.REL_Y]))
        self.assertFalse(is_mouse({e.BTN_LEFT}, []))        # a touchpad
        mouse = Mouse()
        mouse.move(1, 0, 10.0)
        x, y = mouse.stick(10.0)
        self.assertTrue(0.15 < x < 0.2 and not y, "slow movement gets past the dead zone")
        mouse.move(0, -1000, 10.01)
        x, y = mouse.stick(10.01)
        self.assertTrue(y > 0.99 and x * x + y * y < 1.0001, "up, and no further than full")
        self.assertEqual(mouse.stick(10.1), (0.0, 0.0), "centres when it stops")

        shared = Shared(log=lambda text: None)
        desk = shared.desks["m"] = Desk("m", "mouse", "Mouse")

        def event(kind, code, value):
            shared._key(NS(type=kind, code=code, value=value), desk)

        event(e.EV_REL, e.REL_X, 50)
        self.assertEqual(shared.state()[2], (0, 0), "belongs to the desktop")
        shared.captured = shared.want_capture = desk.grabbed = True
        for kind, code, value in ((e.EV_REL, e.REL_X, 50), (e.EV_KEY, e.BTN_LEFT, 1)):
            event(kind, code, value)
        pressed, left, right = shared.state()
        self.assertEqual((pressed, left), ({"ZR"}, (0, 0)))
        self.assertGreater(right[0], 0.5)
        shared.set_mappings({"keyboard": {"A": ["rel:8+"], "MOUSE_STICK": ["left"]}})
        event(e.EV_REL, e.REL_WHEEL, 1)
        pressed, left, right = shared.state()
        self.assertEqual((pressed, right), ({"A"}, (0, 0)))
        self.assertGreater(left[0], 0.5)
        asked = []
        shared.on_next_layout = asked.append
        event(e.EV_KEY, e.KEY_F11, 1)
        self.assertEqual(asked, [0])

    def test_slots(self):
        from evdev import ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Desk, Inputs as Shared
        shared = Shared(log=lambda text: None, slots=2)
        desk = shared.desks["k"] = Desk("k", "keyboard", "Keyboard")
        shared.captured = shared.want_capture = desk.grabbed = True

        def key(code, value):
            shared._key(NS(type=e.EV_KEY, code=code, value=value), desk)

        key(e.KEY_L, 1)
        self.assertEqual([shared.state(i)[0] for i in (0, 1)], [{"A"}, set()])
        key(e.KEY_L, 0)
        for code, value in ((e.KEY_LEFTCTRL, 1), (e.KEY_4, 1), (e.KEY_4, 0)):
            key(code, value)
        self.assertEqual(shared.routes["keyboard"], {0}, "there is no controller 4")
        for code, value in ((e.KEY_2, 1), (e.KEY_2, 0), (e.KEY_LEFTCTRL, 0), (e.KEY_L, 1)):
            key(code, value)
        self.assertEqual([shared.state(i)[0] for i in (0, 1)], [set(), {"A"}])

    def test_escape(self):
        from evdev import ecodes as e
        from types import SimpleNamespace as NS
        from unittest import mock
        import inputs
        shared = inputs.Inputs(log=lambda text: None)

        class Node:
            def __init__(self, broken=False):
                self.broken, self.mine = broken, False

            def active_keys(self):
                return [e.KEY_W] if self.mine else []    # seems stuck once taken

            def grab(self):
                self.mine = True

            def ungrab(self):
                if self.broken:
                    raise OSError("unplugged")
                self.mine = False

        desk = shared.desks["k"] = inputs.Desk("k", "keyboard", "Keyboard")
        mouse = shared.desks["m"] = inputs.Desk("m", "mouse", "Mouse")
        desk.nodes = {"a": Node(broken=True), "b": Node()}
        mouse.nodes = {"c": Node()}

        with mock.patch.object(inputs.time, "monotonic") as clock:
            def press(code, at):
                clock.return_value = at
                for value in (1, 0):
                    shared._key(NS(type=e.EV_KEY, code=code, value=value), desk)
                shared._apply_capture()

            def capture():
                shared.want_capture = True
                shared._apply_capture()
                self.assertTrue(shared.captured and desk.grabbed and mouse.grabbed)

            clock.return_value = 10.0
            capture()
            for at in (10.0, 11.0, 12.0):
                press(e.KEY_ESC, at)
            self.assertTrue(shared.captured, "too slow to be on purpose")
            press(e.KEY_ESC, 12.2)
            self.assertFalse(shared.captured or desk.grabbed or mouse.grabbed)
            self.assertFalse(desk.nodes["b"].mine or mouse.nodes["c"].mine,
                             "a broken part does not keep the rest")

            desk.nodes["a"].mine = False
            capture()
            press(e.KEY_F12, 20.0)
            self.assertTrue(desk.grabbed, "waits a moment for held keys")
            clock.return_value = 20.6
            shared._apply_capture()
            self.assertFalse(shared.captured or desk.grabbed, "but not for ever")

    def test_several_keyboards(self):
        from evdev import ecodes as e
        from types import SimpleNamespace as NS
        from inputs import KEYBOARD, KEYBOARD_LAYOUTS, Desk, Inputs as Shared
        shared = Shared(log=lambda text: None, slots=2)
        one, two, mouse = (shared.desks.setdefault(i, Desk(i, kind, i)) for i, kind in (
            ("one", "keyboard"), ("two", "keyboard"), ("mouse", "mouse")))

        def playing(*held):
            for desk in shared.desks.values():
                desk.clear()
            for desk, code in held:
                shared._key(NS(type=e.EV_KEY, code=code, value=1), desk)
            return [shared.state(i)[0] for i in (0, 1)]

        shared.want_capture = True
        shared._apply_capture()
        self.assertTrue(shared.captured and one.grabbed and mouse.grabbed)
        self.assertEqual(playing((one, e.KEY_L), (two, e.KEY_I)), [{"A", "X"}, set()])
        shared.route(1, "two", "mouse")             # a controller of their own
        self.assertEqual(playing((one, e.KEY_L), (two, e.KEY_I), (mouse, e.BTN_LEFT)),
                         [{"A"}, {"X", "ZR"}])
        shared.route(0, None)                       # the first goes back to typing
        shared._apply_capture()
        self.assertEqual((one.grabbed, two.grabbed), (False, True))
        self.assertEqual(playing((one, e.KEY_L)), [set(), set()])
        # One keyboard, two players.
        shared.route(0, KEYBOARD)
        shared.route(1, KEYBOARD)
        shared._apply_capture()
        shared.set_mappings({"keyboard": KEYBOARD_LAYOUTS["Two players: left half"],
                             "keyboard:2": KEYBOARD_LAYOUTS["Two players: right half"]})
        self.assertEqual(playing((one, e.KEY_H), (one, e.KEY_K)), [{"A"}, {"B"}])
        shared.route(0, None)
        shared.route(1, None)
        shared._apply_capture()
        self.assertFalse(shared.captured or one.grabbed, "nothing left to play")

    def test_routes(self):
        from inputs import KEYBOARD, Inputs as Shared
        shared = Shared(log=lambda text: None, slots=2)

        class Pad:
            def __init__(self, name):
                self.id = self.name = name

            def state(self, speed=1.0):
                return {"A"}, (0.0, 0.0), (0.0, 0.0)

        def playing():
            return [shared.state(i)[0] for i in (0, 1)]

        for i, name in enumerate(("first", "second", "third")):
            shared.pads[f"/{i}"] = Pad(name)
            shared._place_new_pads()
        self.assertEqual(shared.routes,
                         {KEYBOARD: {0}, "first": {0}, "second": {1}}, "third has no radio")
        shared.route(1, "first")                        # one pad to both
        self.assertEqual((shared.routes["first"], shared.routes["second"]), ({0, 1}, set()))
        shared.route(0, None)
        self.assertEqual(playing(), [set(), {"A"}])
        first = shared.pads.pop("/0")                   # sleeps, returns elsewhere
        self.assertEqual(playing(), [set(), set()])
        shared.pads["/9"] = first
        self.assertEqual(playing(), [set(), {"A"}])

    def test_gamepad(self):
        from evdev import AbsInfo, ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Gamepad

        def pad(name, vendor):
            stick, trig = AbsInfo(0, -32768, 32767, 0, 0, 0), AbsInfo(0, 0, 255, 0, 0, 0)
            axes = [(a, stick) for a in (e.ABS_X, e.ABS_Y, e.ABS_RX, e.ABS_RY)]
            axes += [(e.ABS_Z, trig), (e.ABS_RZ, trig), (e.ABS_HAT0X, AbsInfo(0, -1, 1, 0, 0, 0))]
            return Gamepad(NS(name=name, uniq=name, phys="", path="", info=NS(vendor=vendor, product=1), active_keys=lambda: [],
                              capabilities=lambda: {e.EV_ABS: axes}))

        def event(p, kind, code, value):
            p.feed(NS(type=kind, code=code, value=value))

        ps, xbox = pad("DualSense", 0x054C), pad("Xbox 360", 0x045E)
        self.assertEqual(ps.state(), (set(), (0, 0), (0, 0)))
        event(ps, e.EV_KEY, e.BTN_WEST, 1)
        event(xbox, e.EV_KEY, e.BTN_NORTH, 1)          # the X label, at the left
        self.assertEqual((ps.state()[0], xbox.state()[0]), ({"X"}, {"X"}),
                         "Nintendo Switch Mode: Square and Xbox X are X")
        event(xbox, e.EV_KEY, e.BTN_NORTH, 0)
        nintendo = pad("Pro Controller", 0x057E)
        for p in (ps, xbox, nintendo):
            event(p, e.EV_KEY, e.BTN_WEST, 0)
            event(p, e.EV_KEY, e.BTN_SOUTH, 1)
        self.assertEqual([p.state()[0] for p in (ps, xbox, nintendo)], [{"A"}, {"A"}, {"B"}])
        event(ps, e.EV_KEY, e.BTN_SOUTH, 0)
        event(ps, e.EV_KEY, e.BTN_WEST, 1)
        event(ps, e.EV_ABS, e.ABS_RZ, 255)
        event(ps, e.EV_ABS, e.ABS_HAT0X, -1)
        event(ps, e.EV_ABS, e.ABS_Y, -32768)
        pressed, left, _ = ps.state()
        self.assertEqual((pressed, left), ({"X", "ZR", "LEFT"}, (0, 1)))

        # Remap R2 from ZR to A. The pad also sends R2 as a button, which must
        # not keep the old meaning alive.
        event(ps, e.EV_KEY, e.BTN_TR2, 1)
        ps.mapping = {"A": ["abs:5+"], "ZR": ["key:313"]}
        self.assertEqual(ps.state()[0], {"A"})

    def test_generic_pad(self):
        from evdev import AbsInfo, ecodes as e
        from types import SimpleNamespace as NS
        from inputs import Gamepad, is_gamepad
        keys = list(range(e.BTN_TRIGGER, e.BTN_TRIGGER + 12))
        axes = [(a, AbsInfo(128, 0, 255, 0, 0, 0))
                for a in (e.ABS_X, e.ABS_Y, e.ABS_Z, e.ABS_RZ)]
        self.assertTrue(is_gamepad(set(keys), axes))
        self.assertFalse(is_gamepad({e.BTN_LEFT, e.KEY_A}, axes))
        pad = Gamepad(NS(name="USB Gamepad", uniq="", phys="usb-1", path="", info=NS(vendor=0x79, product=6),
                         active_keys=lambda: [e.BTN_TRIGGER + 1],
                         capabilities=lambda: {e.EV_ABS: axes, e.EV_KEY: keys}))
        self.assertEqual(pad.state(), ({"A"}, (0, 0), (0, 0)))
        pad.feed(NS(type=e.EV_ABS, code=e.ABS_RZ, value=0))
        self.assertEqual(pad.state()[2], (0, 1))            # second stick, not a trigger

    def test_mapping_files(self):
        from inputs import Desk, Inputs as Shared, clean_mapping, source_label
        self.assertEqual(clean_mapping({"A": ["key:30", 5], "NOPE": ["key:1"], "B": "x"}),
                         {"A": ["key:30"]})
        shared = Shared(log=lambda text: None)
        shared.set_mappings({"keyboard": {"A": ["key:30"]}})
        desk = shared.desks["k"] = Desk("k", "keyboard", "Keyboard")
        shared.captured = desk.grabbed = True
        desk.held = {30}
        self.assertEqual(shared.state()[0], {"A"})
        self.assertEqual(source_label("key:304", "054c:09cc"), "Cross")
        self.assertEqual(source_label("key:30", "keyboard"), "A")


class Lights(unittest.TestCase):
    def test_light_bar(self):
        import tempfile
        from pathlib import Path
        import lights
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def pad(event, names):
                hid = root / f"devices/{event}/hid"
                (hid / "input").mkdir(parents=True)
                (root / "class/input").mkdir(parents=True, exist_ok=True)
                (root / f"class/input/{event}").mkdir()
                (root / f"class/input/{event}/device").symlink_to(hid / "input")
                (hid / "input/device").symlink_to(hid)
                for name, files in names.items():
                    (hid / "leds" / name).mkdir(parents=True)
                    for file, value in files.items():
                        (hid / "leds" / name / file).write_text(value)
                return hid / "leds"
            new = pad("event5", {"0005:054C:09CC.0001:rgb:indicator": {
                "max_brightness": "255", "multi_index": "red green blue",
                "multi_intensity": "0 0 64", "brightness": "255"},
                "0005:054C:09CC.0001:white:player-1": {"max_brightness": "1", "brightness": "0"}})
            old = pad("event6", {f"0003:054C:05C4.0002:{c}": {"max_brightness": "255",
                                                               "brightness": "0"}
                                 for c in ("red", "green", "blue", "global")})
            shown = lights.Lights(root)
            shown.update({"/dev/input/event5": False, "/dev/input/event6": True})
            bar = new / "0005:054C:09CC.0001:rgb:indicator"
            self.assertEqual((bar / "multi_intensity").read_text(), "180 255 0")
            self.assertEqual((new / "0005:054C:09CC.0001:white:player-1/brightness").read_text(), "0")
            self.assertEqual([(old / f"0003:054C:05C4.0002:{c}/brightness").read_text()
                              for c in ("red", "green", "blue")], ["0", "255", "0"])
            shown.update({"/dev/input/event5": True})
            self.assertEqual((bar / "multi_intensity").read_text(), "0 255 0")
            self.assertEqual(list(shown.shown), ["/dev/input/event5"])
            shown.update({"/dev/input/event9": False})        # no light to set: no error
            shown.let_go()


class Report(unittest.TestCase):
    def test_report(self):
        import tempfile
        from pathlib import Path
        import report
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "proc/bus/input").mkdir(parents=True)
            (root / "proc/bus/input/devices").write_text(
                'I: Bus=0003 Vendor=054c Product=05c4 Version=8111\n'
                'N: Name="Wireless Controller"\nU: Uniq=aa:bb:cc:dd:ee:ff\n'
                'H: Handlers=event5 js0\n\n')
            part = root / "sys/bus/usb/devices/1-2/1-2:1.0"
            (part / "0003:054C:05C4.0001").mkdir(parents=True)
            (part / "0003:054C:05C4.0001/report_descriptor").write_bytes(b"")
            (part.parent / "idVendor").write_text("054c")
            (part.parent / "idProduct").write_text("05c4")
            text = report.build("12:00 found 11:22:33:44:55:66\n", root)
        self.assertIn("Wireless Controller (054c:05c4, USB) event5 js0", text)
        self.assertIn("HID 0003:054C:05C4.0001: NO DRIVER", text)
        self.assertNotIn("aa:bb", text)
        self.assertNotIn("11:22", text)


class Dongle(unittest.TestCase):
    UP = "hci0: Type: Primary  Bus: USB\n\tBD Address: 5C:F3:70:00:00:01  ACL MTU: 1\n\tUP RUNNING PSCAN"

    def test_find(self):
        import tempfile
        from pathlib import Path
        from dongle import find
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as root:
            usb = Path(root)

            def device(name, **values):
                (usb / name).mkdir(exist_ok=True)
                for key, value in values.items():
                    (usb / name / key).write_text(value + "\n")

            def status(text=""):
                return [d["status"] for d in find(usb, lambda name: text)]

            device("1-1", removable="removable", idVendor="0781", bDeviceClass="00")
            device("1-9", removable="fixed", idVendor="8087", bDeviceClass="e0",
                   bDeviceSubClass="01", bDeviceProtocol="01")
            self.assertEqual(status(), [], "a memory stick and the built-in radio")
            device("1-2", removable="unknown", idVendor="0a5c", idProduct="21e8")
            self.assertEqual(status(), ["dead"], "plugged in, but Linux has no radio")
            (usb / "1-2/1-2:1.0/bluetooth/hci0").mkdir(parents=True)
            self.assertEqual(status(), ["dead"], "does not answer")
            self.assertEqual(status(self.UP.replace("UP RUNNING PSCAN", "DOWN")), ["off"])
            self.assertEqual(status(self.UP), ["on"])
            self.assertEqual(status(self.UP + " ISCAN"), ["visible"])
            device("1-3", removable="removable", bDeviceClass="e0", bDeviceSubClass="01",
                   bDeviceProtocol="01")
            self.assertEqual(status(self.UP), ["on", "dead"], "any make counts")

    def test_describe(self):
        from dongle import describe

        def level(status, state="off"):
            return describe([{"address": "a", "status": status}],
                            [{"address": "a", "state": state, "host": "Switch"}])[0][0]

        self.assertEqual(describe([], [])[0][0], "missing")
        self.assertEqual([level("dead"), level("off"), level("on"), level("on", "waiting"),
                          level("visible", "waiting"), level("on", "ready")],
                         ["bad", "wait", "wait", "wait", "good", "good"])


if __name__ == "__main__":
    unittest.main()
