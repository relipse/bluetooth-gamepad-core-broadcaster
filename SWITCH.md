# Acting as a Switch Pro Controller

```
keyboard / gamepad -> Linux laptop -> USB Bluetooth dongle -> Switch or Switch 2
```

## Use it

    sudo apt install python3-evdev python3-dbus python3-gi
    sudo python3 switch/switch_controller.py

On the console open **Controllers > Change Grip/Order**. Wait for `READY`.
Wired gamepads work immediately. For the keyboard press **F12** (or
Ctrl+backslash) to send it to the console and again to get it back; the key list
is printed at startup. Ctrl+C quits and restores normal Bluetooth.

- While it runs, the laptop's other Bluetooth devices (headphones, mice,
  wireless gamepads) do not work, because BlueZ's plugins are off. Use a wired
  gamepad.
- **Up to 4 controllers at once, one per Bluetooth radio.** The dongle and the
  built-in radio give two; each extra dongle adds one. They can go to the same
  console or to different devices. `--controllers 1` limits it.
- Gamepads are shared out in the order they are plugged in. With the keyboard
  being sent, Ctrl+1 to Ctrl+4 chooses the controller it plays.
- Computers work as well. A host that asks for nothing for 3 seconds gets plain
  gamepad reports instead of the Switch protocol. A computer paired before
  2026-12-14 14:52 should forget the controller and pair again, to pick up the
  Nintendo device id.
- `-v` shows what the console asks for. Start there if pairing fails.

## How it was tested

- `python3 switch/test_switch.py`: protocol and input mapping, no hardware.
- `switch/fake_console.py`: the built-in radio acts as the console and runs the
  setup conversation with the dongle over the air. Passes as of 2026-12-14,
  including gamepad input.
- A MacBook Pro pairs with it, recognises it by its Nintendo device id and
  completes the full Pro Controller setup. Button input there is not yet confirmed.
- **Not yet confirmed on a real Switch or Switch 2.**

Blueman switches all radios off a few seconds after the Bluetooth service
restarts. The app turns the dongle back on, so it can take about 15 seconds to
become steadily visible.

# Findings

Goal: keyboard or gamepad on a Linux laptop -> USB Bluetooth dongle -> Switch /
Switch 2, with nothing installed on the console. Other consoles later.

## State on 2026-12-14

- `receiver/btgadget.py` (generic Bluetooth HID gamepad) was written but never
  run. It will not work on a Switch as it stands: the console only accepts
  devices that identify as Nintendo controllers and answer its subcommands.
- A search of all relipse repos for nxbt, joycontrol, "Pro Controller", 057e and
  "Switch 2" found no earlier Switch code. A Switch connection was made in an
  earlier test, but that test's code has not been found.

## Hardware seen on the laptop (Lubuntu 26.04 live USB, BlueZ 5.85)

| Adapter | Chip | Role |
|---|---|---|
| USB dongle `0a5c:21e8` (Kinivo BTD-400) | Broadcom BCM20702A1, BT 4.0 | pretends to be the controller |
| Built-in `8087:0026` | Intel AX201, BT 5.2 | second controller |

- hciN numbering can change between boots; identify the dongle by USB id.
- The kernel logs a missing optional patch, `brcm/BCM20702A1-0a5c-21e8.hcd`.
  The dongle runs on its ROM firmware. First suspect if the link is unstable.
- The live USB keeps home in RAM: anything not pushed is lost on reboot.

## Switch vs Switch 2

Both are targeted through the original Pro Controller protocol over Bluetooth
Classic. Community reports say the Switch 2 accepts it via Change Grip/Order:
https://gbatemp.net/posts/10874310/ and
https://hackaday.io/project/206290-bluetooth-nes-advantage/details
The second reports that the Switch 2 checks the Bluetooth class of device.
