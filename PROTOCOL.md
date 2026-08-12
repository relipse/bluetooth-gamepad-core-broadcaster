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
| 3      | u8   | `flags`   | bit0 = keepalive (state unchanged).          |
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

## Stale packet handling

Wi-Fi reorders. The receiver keeps `last_seq` and accepts a packet only if
`(seq - last_seq) mod 2^32` falls in `1 .. 2^31`, which tolerates wraparound
while rejecting anything that arrived late.
