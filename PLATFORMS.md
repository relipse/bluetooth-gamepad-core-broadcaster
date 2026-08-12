# Which devices can receive?

Short answer: **Windows and Linux get a true virtual gamepad. macOS works today
as keyboard + mouse; a real gamepad there needs an entitlement only Apple can
grant. Android needs root. iOS and iPadOS are impossible.**

The reason is worth understanding, because it is not about effort — the
transport is already platform-neutral and the hard part is elsewhere.

## The transport is not the problem

UDP and Bonjour/mDNS are universal. Every platform listed below can discover the
phone's broadcast and receive the packets: Windows has `zeroconf`, Linux has
Avahi, macOS has native Bonjour, Android has `NsdManager`. Nothing in
`PROTOCOL.md` is Apple- or Microsoft-specific.

The blocker is the **last inch**: creating a virtual gamepad that the operating
system presents to *other* apps as though it were real hardware. That is a
privileged act, and every OS draws the line somewhere different.

## The matrix

| Host | Receiver? | Mechanism | Status |
|---|---|---|---|
| **Windows 10/11** | Yes | ViGEmBus driver via `vgamepad` | Implemented |
| **Linux** (incl. Steam Deck) | Yes | `/dev/uinput` via `python-evdev` | Implemented |
| **macOS** | Partly | CGEvent keyboard + mouse | Implemented, works now |
| **macOS** (true gamepad) | Needs Apple's approval | `IOHIDUserDevice` via `vpad` | Code ready, entitlement blocked |
| **Android** | Only if rooted | `/dev/uinput` — same as Linux | Use the Linux backend |
| **iOS / iPadOS** | No | none exists | Permanently impossible |

## macOS

Two paths. One works today with reduced fidelity; the other is written and
waiting on Apple.

### What ships and works: CGEvent keyboard + mouse

`receiver/macos_input.py` synthesises keyboard and mouse events through
CoreGraphics. It needs only **Accessibility** permission — System Settings →
Privacy & Security → Accessibility → add your terminal — which you grant
yourself. No Apple involvement, no root.

    pip3 install zeroconf
    python3 receiver/receiver.py

The mapping, all of it editable in `DEFAULT_BUTTON_KEYS`:

| Input | Becomes |
|---|---|
| Left stick | `WASD` — **digital**, analog range lost |
| Right stick | Relative mouse movement — stays analog |
| Left trigger | Right mouse button |
| Right trigger | Left mouse button |
| Face / shoulder / dpad | Keys (`space`, `e`, `q`, `1`–`4`, …) |

The left stick is the real casualty: CGEvent has no concept of an absolute axis,
so there is no way to express "37% forward". The right stick keeps its analog
feel because relative mouse deltas *are* continuous, and a cube response curve
gives fine aim near centre with fast turns at the edge.

For most Mac games this is fine — many were built around WASD plus mouse in the
first place. For anything needing genuine analog movement, it is not.

### What is blocked: a true virtual HID gamepad

`IOKit.framework` exports `IOHIDUserDeviceCreateWithProperties`, which publishes
a real HID device from userspace — visible to both IOKit HID clients and the
GameController framework, exactly like a physical pad. The header ships in the
macOS SDK at `IOKit/hidsystem/IOHIDUserDevice.h`.

That header also states the catch:

> In order to create the device, the entitlement
> `com.apple.developer.hid.virtual.device` is required to validate the source
> of the device.

This is a **restricted** entitlement. Verified on macOS 26.5:

- Unprivileged: `IOServiceOpen: 0xe00002c2`, device is NULL.
- As root: identical failure. **Root is not a substitute.**
- Ad-hoc signed with the entitlement: AMFI kills the process on exec —
  `Error Code=-424 "The file is adhoc signed but contains restricted
  entitlements"`.

The only route is requesting the entitlement from Apple against a real team ID,
then signing the helper with a provisioning profile that carries it.

The code for that path is finished and in the tree:

- `receiver/macos/vpad.c` — ~40 line helper, creates the device and relays
  14-byte reports from stdin. Compiles clean.
- `MacOSBackend` in `backends.py` — spawns it, `READY` handshake, packs reports.
- `receiver/macos/selftest.py` — proves the device works, no phone needed.

`detect()` tries `MacOSBackend` first and silently falls back to keyboard/mouse.
The day the entitlement lands, sign `vpad` and macOS gets a real gamepad with no
other change — the protocol and the iOS app are already correct.

    clang -O2 -o receiver/macos/vpad receiver/macos/vpad.c \
        -framework IOKit -framework CoreFoundation
    codesign -f -s "Apple Development: …" \
        --entitlements receiver/macos/vpad.entitlements receiver/macos/vpad
    sudo python3 receiver/macos/selftest.py

### Worth remembering

A Mac can also just be a **source**: it pairs a DualShock natively over
Bluetooth, so it never had the re-pairing problem this app exists to solve.

## Android

`/dev/uinput` exists — Android is Linux — but it is not reachable by a normal
app's UID. The usual workaround, an Accessibility Service, can inject taps and
key events but has no way to express an **absolute axis**, so it cannot
represent a thumbstick at all. Analog input is the whole point here, so that
path is a dead end rather than a degraded one.

On a rooted device the Linux backend works unchanged. `backends.py` detects
Android and says so rather than failing with a confusing permission error.

## iOS and iPadOS

Not possible, now or plausibly ever. GameController is strictly read-only, and
there is no driver layer available to third-party apps at all. This is the same
wall that stops the phone from impersonating a Bluetooth gamepad — the reason
this project routes over the network instead.

An iPad can, like a Mac, be a **source**. It cannot be a destination.

## What this means for slots

Slots are counted by the broadcaster and are platform-blind: it fans the same 20
bytes to every receiver holding a slot. A slot spent on a Windows box and one
spent on a Steam Deck are identical to the phone. Adding a macOS backend later
would need no protocol change and no app change — only a new file in
`receiver/backends.py`.
