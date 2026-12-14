# Bluetooth Gamepad Core Broadcaster

## Kinsman Controller Hub (Linux)

![Controller Hub playing a Switch with a PS4 controller](marketing/link-preview-1280x640.png)

Play a Switch with PlayStation and Xbox controllers, a mouse or a keyboard. Install it
from [kinsman.cc/bthub](https://kinsman.cc/bthub); how it works is in [SWITCH.md](SWITCH.md).

## Phone broadcaster

Pair a DualShock/DualSense to your iPhone once, and it shows up as a virtual
gamepad on every computer you point it at. No re-pairing when you switch
machines, no extra hardware.

```
DualShock ──BT Classic──▶ iPhone ──Wi-Fi UDP──▶ Windows / macOS / Linux
            paired in       GameController      Bonjour    virtual gamepad
            Settings        framework           discovery  ──▶ games
```

The phone never touches a Bluetooth API — iOS pairs the pad itself and hands the
app clean input through GameController. That is the only reason this works;
iOS cannot act as a Bluetooth HID peripheral, so the phone can never pretend to
*be* the controller.

Three receivers are free; a one-time in-app purchase raises the limit to six.
Input goes to all of them at once.

## Receivers

Run one on every machine you want to control. Each advertises itself and the
phone finds them all. Full detail per platform in `PLATFORMS.md`.

**Windows** — virtual Xbox 360 pad via ViGEmBus.

```
pip install vgamepad zeroconf
python receiver\receiver.py
```

First run of `vgamepad` prompts to install the **ViGEmBus** driver — accept it and
reboot if asked. Let it through **Private network** in the Windows Firewall
prompt; a missed prompt leaves the port silently blocked, which is the single
most common reason the phone finds nothing.

**macOS** — keyboard + mouse via CGEvent. No root, no driver.

```
pip3 install zeroconf
python3 receiver/receiver.py
```

Grant **Accessibility** to your terminal in System Settings → Privacy &
Security → Accessibility, or the events go nowhere silently.

Left stick becomes WASD (digital), right stick drives the mouse (still analog),
triggers become mouse buttons. A *true* virtual gamepad on macOS needs the
restricted `com.apple.developer.hid.virtual.device` entitlement from Apple —
that code is written and waiting in `receiver/macos/`. See `PLATFORMS.md`.

**Linux** (including Steam Deck) — virtual Xbox 360 pad via `/dev/uinput`.

```
pip install evdev zeroconf
python3 receiver/receiver.py
```

If you get a permission error, add a udev rule rather than using sudo:

```
echo 'KERNEL=="uinput", MODE="0660", GROUP="input"' \
    | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo usermod -aG input $USER     # then log out and back in
```

All platforms accept:

- `--port N` (default 27900)
- `--timeout S` seconds of silence before the pad is zeroed (default 0.25)
- `-v` periodic state dump, useful for confirming axes and buttons map right
- `--dry-run` decode and report but inject nothing

## Desktop broadcaster

For the controllers a phone cannot reach — anything wired over USB, plus
Bluetooth pads iOS does not support. Runs on the machine the controllers are
attached to and sends them all out at once.

```
pip install pygame zeroconf
python broadcaster/broadcaster.py --list    # what's attached, what's listening
python broadcaster/broadcaster.py -v        # broadcast to every receiver found
```

Each controller gets its own index, so a receiver presents one virtual gamepad
per pad — four DualShocks on a laptop become four gamepads on the PC across the
room. Controllers can be plugged and unplugged while it runs.

SDL, through pygame, does the hard part: it normalises Xbox, PlayStation, Switch
and generic HID pads onto one button layout, wired or wireless, on all three
desktop platforms.

## Testing without a controller

`receiver/testbroadcast.py` impersonates the phone: it discovers receivers and
sends a synthetic pad with circling sticks, ramping triggers and cycling
buttons. No controller, no phone, no pairing.

```
../.venv/bin/python testbroadcast.py --list          # what's out there
../.venv/bin/python testbroadcast.py --only iPhone   # drive one target
```

With no `--only` it sends to **every** discovered receiver — including a macOS
one, which will move your mouse. Pair it with `--dry-run` on the receiver to
exercise the network path safely:

```
python3 receiver.py --dry-run -v
```

This is also how you test **Monitor mode** on an iPhone or iPad without owning
a second iOS device.

`receiver/test_mapping.py` checks the Windows and Linux button and axis mappings
by stubbing ViGEm and evdev, so you can catch a wrong button or a missing axis
inversion from any machine:

```
../.venv/bin/python test_mapping.py
```

## Modes in the app

- **Broadcast** — the default. Reads this device's controller and sends it to
  every computer holding a slot.
- **Monitor** — receives another device's broadcast and displays it live.
  A diagnostic only: iOS cannot pass input to other apps or to the system, so
  this proves the link works, it does not make an iPad into a gamepad.

Only one runs at a time, which also stops the app from discovering its own
Bonjour advertisement.

## iOS app

The project is generated from `project.yml` by [XcodeGen], so the `.xcodeproj`
is disposable — never edit it by hand.

```
brew install xcodegen
xcodegen generate
open BluetoothGamepadCoreBroadcaster.xcodeproj
```

`project.yml` already carries the signing team, the app icon, the StoreKit
config and the two mandatory plist keys:

- `NSLocalNetworkUsageDescription`
- `NSBonjourServices` → `_btgamepadcore._udp`

Both are mandatory. Without them Bonjour discovery returns nothing and the UDP
packets vanish with no error — iOS does not tell you it blocked you.

To build and install from the command line:

```
xcodebuild -project BluetoothGamepadCoreBroadcaster.xcodeproj \
    -scheme BluetoothGamepadCoreBroadcaster \
    -destination 'platform=iOS,id=<device-udid>' \
    -allowProvisioningUpdates build
xcrun devicectl device install app --device <device> <path-to>.app
```

[XcodeGen]: https://github.com/yonaskolb/XcodeGen

## In-app purchase

Three device slots are free; `com.jameskinsman.btgamepadcore.slots3` adds three
more for a one-time payment. `Products.storekit` is wired into the scheme, so
running from Xcode exercises the whole purchase and restore flow locally without
the product existing in App Store Connect yet.

The displayed price always comes from StoreKit, never a hardcoded string — the
real charge is localized per storefront.

## Using it

1. Hold **PS + Share** on the DualShock until the light bar double-flashes, pair
   it in iPhone Settings → Bluetooth. One time only.
2. Start the receiver on each computer you want to control.
3. Open Bluetooth Gamepad Core Broadcaster. Each machine appears under
   **Devices** and turns green.
4. Leave the app foregrounded. It holds the screen awake deliberately.

Test with `joy.cpl` on Windows, `evtest` or `jstest` on Linux, or Steam →
Settings → Controller anywhere.

## Known limits

- **Foreground only.** iOS has no background mode for controller input. Leaving
  the app stops input mid-game. This is a platform rule, not a bug to fix.
- **Wi-Fi jitter.** Adds ~3-10ms, worse on congested 2.4GHz. Put both devices on
  the same 5GHz AP. If jitter still bothers you, the USB tunnel via `usbmuxd` +
  `iproxy` is the fix — the app binds a localhost TCP listener instead.
- **Rumble does not travel back.** The wire protocol is one-way. ViGEm can report
  rumble from the game; feeding it back to the DualSense needs a return channel.
- **macOS gets keyboard + mouse, not a real gamepad.** Apple restricts virtual
  HID device creation to holders of an entitlement it grants case by case. The
  left stick loses its analog range as a result.
- **Sideload expiry.** A free Apple ID provisioning profile dies after 7 days.
  A paid account gets a year.

See `PROTOCOL.md` for the wire format and `PLATFORMS.md` for what each operating
system can and cannot host.

## License

[GPL-3.0](LICENSE). Parts of Controller Hub come from NXBT under the MIT license, see
[switch/LICENSE-NXBT](switch/LICENSE-NXBT).
