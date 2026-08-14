# Bluetooth Gamepad Core Broadcaster — wire protocol v1

Transport: UDP, unicast, phone -> PC. Fire and forget, no ACKs, no retransmits.
The PC advertises itself over Bonjour as `_btgamepadcore._udp`; the phone browses
for it, so no IP is ever hardcoded.

The service type is abbreviated because Bonjour caps service names at 15
characters (RFC 6763) — the full product name will not fit. This string appears
in three places and must match byte-for-byte in all of them:
`Transport.swift`, `receiver.py`, and `NSBonjourServices` in Info.plist.

## Packet layout (20 bytes, little-endian, no padding)

Python struct format: `<HBBIHhhhhBB`

| Offset | Type | Field     | Notes                                        |
|--------|------|-----------|----------------------------------------------|
| 0      | u16  | `magic`   | `0x4250` ("PB"). Anything else is discarded. |
| 2      | u8   | `version` | `1`.                                         |
| 3      | u8   | `flags`   | bit0 = keepalive; bits 4-7 = controller index |
| 4      | u32  | `seq`     | Monotonic. Wraps. Used to drop stale packets.|
| 8      | u16  | `buttons` | Bitmask, see below.                          |
| 10     | i16  | `lx`      | Left stick X, -32767..32767, +X = right.     |
| 12     | i16  | `ly`      | Left stick Y, -32767..32767, +Y = **up**.    |
| 14     | i16  | `rx`      | Right stick X.                               |
| 16     | i16  | `ry`      | Right stick Y, +Y = up.                      |
| 18     | u8   | `lt`      | Left trigger, 0..255.                        |
| 19     | u8   | `rt`      | Right trigger, 0..255.                       |

`+Y = up` matches both GameController's `yAxis` and XInput's convention, so the
axis passes straight through with no flip. Do not "fix" this.

## Button bitmask

| Bit | Meaning        | DualShock | Xbox   |
|-----|----------------|-----------|--------|
| 0   | south          | Cross     | A      |
| 1   | east           | Circle    | B      |
| 2   | west           | Square    | X      |
| 3   | north          | Triangle  | Y      |
| 4   | left shoulder  | L1        | LB     |
| 5   | right shoulder | R1        | RB     |
| 6   | select         | Share     | Back   |
| 7   | start          | Options   | Start  |
| 8   | left stick     | L3        | LS     |
| 9   | right stick    | R3        | RS     |
| 10  | dpad up        |           |        |
| 11  | dpad down      |           |        |
| 12  | dpad left      |           |        |
| 13  | dpad right     |           |        |
| 14  | guide          | PS        | Guide  |

## Liveness

The phone sends on every input change, plus a keepalive at 50 Hz when idle.
If the receiver sees no valid packet for `--timeout` seconds (default 0.25) it
zeroes the virtual pad, so a dropped Wi-Fi link cannot leave a stick jammed or
a trigger held down.

## Versions and the controller index

**v1** — 20 bytes, one controller. What the iOS app sends.

**v2** — same 20 bytes, with a controller index packed into the high nibble of
`flags`. The desktop broadcaster sends this so a machine with several pads
attached drives several virtual gamepads on each receiver.

Putting the index in spare `flags` bits rather than adding a field keeps the
packet exactly 20 bytes and the struct format unchanged. Receivers accept both
versions; a v1 frame is treated as controller 0, so the iOS app needed no change.

Each index is an independent stream: its own sequence number, its own liveness
timeout, its own virtual pad. One controller going quiet re-centres only itself.

Sixteen indices fit in four bits. Receivers default to a limit of four
(`--max-pads`), because creating idle virtual gamepads the OS then advertises to
every game is worse than refusing the extras.

## Stale packet handling

Wi-Fi reorders. The receiver keeps `last_seq` and accepts a packet only if
`(seq - last_seq) mod 2^32` falls in `1 .. 2^31`, which tolerates wraparound
while rejecting anything that arrived late.
