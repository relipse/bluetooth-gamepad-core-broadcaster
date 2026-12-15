# Kinsman Controller Hub

Connect controllers to a Linux laptop and rebroadcast them over Bluetooth as
Switch Pro Controllers. Nothing is installed on the console.

```
PS4 / PS5 / Xbox / Nintendo / generic USB pad, or the keyboard
    -> laptop -> Bluetooth radio -> Switch, Switch 2, Mac or PC
```

You need a **USB Bluetooth dongle**, such as the Kinivo BTD-400:

![Kinivo USB Bluetooth dongle](switch/dongle.png)

The line at the top of the window says whether it is plugged in, working, and
sending its signal. Without one, the built-in Bluetooth is used if it can be.

## Install

Works on a live USB of Ubuntu or Lubuntu. While this repository is private, log
in to GitHub first:

    sudo apt install -y gh && gh auth login
    gh api -H "Accept: application/vnd.github.raw" \
      "repos/relipse/bluetooth-gamepad-core-broadcaster/contents/install.sh?ref=switch-pro-controller" | sh

`install.sh` fetches the package, installs it and starts the program. It works
without a login once the package is at a public address: set `HUB_URL` to the
folder holding the `.deb`, or make the release public.

Afterwards it is in the menu, or run `kinsman-controller-hub`.

### Or one file, without installing

`Controller-Hub-linux-x86_64` on the releases page has everything in it, for Ubuntu
22.04, Debian 12, Mint 21 or newer on an Intel or AMD computer:

    chmod +x Controller-Hub-linux-x86_64 && ./Controller-Hub-linux-x86_64

It asks for your password, since taking over Bluetooth needs root.
`switch/build_exe.sh` builds it.

## Use

1. Start it. It looks for controllers straight away.
2. Put yours in pairing mode (PS4: hold Share and PS until the light flashes
   fast), or plug it in by USB. It is paired and broadcast by itself.
3. Connect from the other device. For a Switch, see below; on a Mac or PC connect to
   *Pro Controller* in its Bluetooth settings.

### Connect to a Switch

1. On the Switch, open **System Settings > Controllers & Accessories > Change
   Grip/Order**. (On the first Switch: **Controllers** on the Home screen.)

   ![System Settings with Change Grip/Order selected](switch/switch-menu.jpg)

2. Wait on this screen. Your controller appears in a box. If it does not, press L and
   R together.

   ![The Change Grip/Order screen with one controller connected](switch/switch-grip.jpg)

3. Press A to finish: Cross on PlayStation, A on Xbox.

Each controller has its own tab, whose light is green once something is connected.
**Name** labels a controller, and it keeps the name whenever it reconnects.

After the first time, press PS on the controller to reconnect it.

Controllers start in **Nintendo Switch Mode**: each acts as a Pro Controller, with the
letters matched. Xbox A, B, X and Y are A, B, X and Y on the Switch; on PlayStation,
Cross is A, Circle B, Square X and Triangle Y. Nintendo controllers already match.
*Match positions* under **Layout** goes by place instead, so the bottom button is B.

**Remap** has ready-made layouts, **Guided setup** (press each button as it lights
up), and **Save layout as** to keep one per game. Clicking any button in the
pictures changes just that one. For keys, click in the yellow box to use a mouse
button or the wheel: left click as A, say. Layouts are kept per controller model in
`~/.config/kinsman-controller-hub.json`; *Settings > Save mappings* exports the
mappings in use. The log is `~/.cache/kinsman-controller-hub.log`.

### Keyboard and mouse

Press **Play with keyboard and mouse**, or F12. Both then belong to the Switch
until F12 is pressed again (Ctrl+backslash also works). **Pressing Esc three times
quickly always gives them back**, even if another key seems stuck. Moving the mouse moves the
right stick; **Remap** sets its speed, or the left stick, or nothing.

F11 or Ctrl+Tab switches layout while playing: Automatic, Shooter, Racing,
Platformer, then your own saved ones. They are starting points, not made for a
particular game. Ctrl+1 to Ctrl+9 picks the controller.

The Switch sees a stick, not a mouse, so aiming cannot turn faster than the game's
own limit. Raise the camera sensitivity in the game first, then the mouse speed.

### An extra mouse, also over Bluetooth

1. Open **Find controllers**, press **Find another** if it is not searching, and put the
   mouse in pairing mode (hold its Bluetooth or Connect button).
2. In a controller's tab choose the mouse next to **Broadcast** ("... only"), then press
   **Play with this mouse** or F12. Only that mouse is taken; the other mouse and the
   keyboard stay with the computer. F12 or Esc three times on any keyboard stops it.
3. To play with one keyboard and that mouse, choose the keyboard, then the mouse beside it.

## The PlayStation touchpad

Clicking it is **Capture**, the one button a PlayStation controller otherwise lacks. The
left and right half are separate buttons, so each can be set to anything under **Remap…**.
There, sliding a finger can also move a stick, which suits aiming. While the controller
plays, its touchpad no longer moves the computer's pointer.

To have several buttons do the same thing, tick **Add to what is already set** there.

## Cable and Bluetooth together

Wired and wireless controllers, mice and keyboards all work at once. A PlayStation
controller can change from one to the other while on. A controller with its own mode
switch (8BitDo, for example) in Bluetooth mode uses the cable only for charging: pair
it under **Find controllers**, or switch it to its wired mode.

A controller that is plugged in but sends no buttons gets a tab with a red light. The
hub tries to start it by itself; **Reconnect it** does what pulling the cable out and in
does. With no tab at all, the computer does not see it: the cable may only charge.

Cheap copies of PlayStation and Nintendo controllers often fail the checks of Linux's
own driver for them, and then send nothing. The hub then starts them with Linux's plain
controller driver, and sets up their buttons to match. A PlayStation controller of the
same model as one already playing over Bluetooth may be that one, charging; its tab
says so, and **Start it** starts it if it is another.

**Help > Copy a report for help** copies what Linux sees of every controller and
dongle, and what has happened, without serial numbers or Bluetooth addresses.

## The light on a PlayStation controller

It turns yellowish green when the hub has the controller, and bright blue once the
Pro Controller it plays is connected to the Switch. When the hub closes it goes back
to dim blue.

## Controllers that do not come back

Press the Home or PS button once. A wireless controller calls only the radio it was last
paired with, so keep the same dongles plugged in, and pair again after using it with a
console or another computer. A live USB stick without saved changes forgets every pairing
at shutdown. With three or four wireless controllers on one radio, plug some in by cable.

## How many controllers

One for each Bluetooth radio, with no limit in the program (a Switch accepts 8): a
laptop alone gives one, with one USB dongle two, with three dongles four. Every
radio appears to the console as its own Pro Controller.

Every connected controller has a tab. One with a red light has no radio left: plug in
another dongle. During a game its tab then offers **Use the new dongle now**, since that
restarts Bluetooth and drops everyone for about half a minute.

**Settings > Check for updates** finds and installs a newer version.

**Help > Test players** says how many can play now, and watches everyone at once: who is
on the Switch, whose buttons work, and who drops out or lags. Delays between a wireless
controller and the computer cannot be measured, so play a game as well.

Wireless gamepads connect to the built-in radio, which broadcasts a controller as
well. If gamepads lag or drop out, turn that off under *Settings*, or plug them in
by USB. While the hub is on, Bluetooth audio on the laptop is paused.

Each controller takes its own gamepad, keyboard or mouse. With several keyboards or
mice connected, each is listed by name ("... only") and F12 takes only the ones that
play a controller. Each controller has its own key layout, so two people can share
one keyboard: give both controllers *Keyboard and mouse* and pick the two *Two
players* layouts.

## Code

| File | |
|---|---|
| `switch/app.py`, `padview.py` | window and controller pictures, run as you |
| `switch/helper.py` | root process the window talks to, JSON over stdin/stdout |
| `switch/engine.py` | the hub: one `Server` thread per broadcasting radio |
| `switch/procon.py` | Pro Controller protocol. Another kind of device needs another of these |
| `switch/bluez.py` | taking over Bluetooth, and giving it back |
| `switch/dongle.py` | finds USB dongles and says how they are doing |
| `switch/inputs.py` | reading, routing and remapping gamepads and keyboard |
| `switch/hidp.py` | hands a gamepad that reconnects to a shared radio to the kernel |
| `switch/switch_controller.py` | command line version |
| `switch/build_deb.sh` | builds the package |

## How it was tested (2026-12-14)

- `python3 switch/test_switch.py`: protocol, mapping and routing, no hardware.
- `switch/fake_console.py`: a second radio plays the console over the air. Passes
  with two controllers at once, driven by two simulated PS4 pads.
- Linux's own Nintendo driver pairs with the emulated controller and accepts it,
  which also proves one radio can receive gamepads while another broadcasts.
- With the installed 1.1 program and nothing clicked: a wireless gamepad in
  pairing mode is found, paired and connected, and a simulated PS4 pad is
  broadcast and reaches the stand-in console.
- A MacBook Pro recognises it and completes the full Pro Controller setup.

- 1.3, installed: a simulated PS4 pad and a separate simulated keyboard played two
  stand-in consoles at once. A wireless gamepad paired with, and later came back to,
  a radio that was also advertising a controller.
- Keyboard and mouse: virtual devices through the real input path, without a
  console.

- A real DualShock 4 in pairing mode was found, paired and broadcast by 1.2.1 with
  nothing clicked.

- A real Switch accepted two controllers at once from 1.7.0.

Not yet confirmed: more than two at once on a real Switch, one radio carrying a wireless gamepad
and a console at the same moment, real PS5/Xbox pads, and button
input on the Mac.

# Findings

- An 8BitDo USB Adapter 2 shows up as a gamepad in a search but did not answer
  pairing. It is a receiver for controllers, so the hub ignores it.
- Blueman switches every radio off a few seconds after the Bluetooth service
  restarts, if one was slow to come up. Pairing at that moment is lost, so the
  hub waits for the radios to stay on before it searches.
- BlueZ refuses input from a gamepad that connects without a stored key
  ("Rejected connection from !bonded device"). It has to be paired first.
- BlueZ refuses to pair again with a device whose old key it still has, unless
  `JustWorksRepairing = always`. The hub sets that while it runs.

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
