# Controller Hub

Connect controllers to a Linux laptop and rebroadcast them over Bluetooth as
Switch Pro Controllers. Nothing is installed on the console.

```
PS4 / PS5 / Xbox / Nintendo / generic USB pad, or the keyboard
    -> laptop -> Bluetooth radio -> Switch, Switch 2, Mac or PC
```

## Install

Download `controller-hub_*_all.deb` from this repository's Releases, then:

    sudo apt install ./controller-hub_*_all.deb
    controller-hub                # or find Controller Hub in the menu

Or without installing: `sudo apt install python3-pyqt6 python3-evdev python3-dbus
python3-gi`, then `python3 switch/app.py`.

## Use

1. Plug in a controller by USB, or press **Pair a wireless controller** and put it
   in pairing mode (PS4: hold Share and PS until the light flashes fast).
2. On the line *Broadcast [controller] to [device] as [Pro Controller]*, pick the
   controller and press **Broadcast**.
3. On the Switch open **Controllers > Change Grip/Order** and wait.

Click any button in the pictures to remap it. Mappings are kept per controller
model in `~/.config/controller-hub.json`; **Save mappings** exports them.

Keyboard: F12 or Ctrl+backslash sends it to the controller and gets it back.
Ctrl+1 to Ctrl+9 picks the controller. The default keys are in `inputs.py`.

## How many controllers

One per Bluetooth radio, with no limit in the program (a Switch accepts 8). A
radio either broadcasts one controller or receives wireless gamepads. With a
built-in radio and one dongle that means either:

- wireless gamepads in, one controller out (the default), or
- USB gamepads only, two controllers out: set *Wireless controllers connect
  through* to *Nothing*.

Four wireless gamepads to four controllers takes the built-in radio and four
dongles. While the hub is on, Bluetooth audio on the laptop is paused.

## Code

| File | |
|---|---|
| `switch/app.py`, `padview.py` | window and controller pictures, run as you |
| `switch/helper.py` | root process the window talks to, JSON over stdin/stdout |
| `switch/engine.py` | the hub: one `Server` thread per broadcasting radio |
| `switch/procon.py` | Pro Controller protocol. Another kind of device needs another of these |
| `switch/bluez.py` | taking over Bluetooth, and giving it back |
| `switch/inputs.py` | reading, routing and remapping gamepads and keyboard |
| `switch/switch_controller.py` | command line version |
| `switch/build_deb.sh` | builds the package |

## How it was tested (2026-12-14)

- `python3 switch/test_switch.py`: protocol, mapping and routing, no hardware.
- `switch/fake_console.py`: a second radio plays the console over the air. Passes
  with two controllers at once, driven by two simulated PS4 pads.
- Linux's own Nintendo driver pairs with the emulated controller and accepts it,
  which also proves one radio can receive gamepads while another broadcasts.
- A MacBook Pro recognises it and completes the full Pro Controller setup.

Not yet confirmed: a real Switch or Switch 2, real PS4/PS5/Xbox pads, and button
input on the Mac.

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
