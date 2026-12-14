# Acting as a Switch Pro Controller — findings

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
| Built-in `8087:0026` | Intel AX201, BT 5.2 | free for wireless gamepads |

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
