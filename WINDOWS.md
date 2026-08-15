# Picking this up on Windows

Everything below has been built by CI on `windows-latest` but **never run on a
real Windows machine**. Expect to find things.

## Get set up

```powershell
git clone https://github.com/relipse/bluetooth-gamepad-core-broadcaster
cd bluetooth-gamepad-core-broadcaster

python -m venv .venv
.venv\Scripts\activate
pip install zeroconf pygame bleak

# vgamepad LAST, and expect the ViGEmBus driver installer to appear.
# Accept it. Its setup.py launches that installer, which is why CI needs a
# workaround, but interactively it is exactly what you want.
pip install vgamepad
```

Reboot if ViGEmBus asks.

## Receive a controller from the phone or another machine

```powershell
python receiver\receiver.py -v
```

Creates a virtual Xbox 360 pad — games see a real controller, not keystrokes.
This is the platform where the project's core idea actually pays off.

**Allow it through Windows Firewall on Private networks** when prompted. A missed
prompt leaves the port silently blocked, and the broadcaster simply never finds
this machine. That is the single most common failure.

Test with `joy.cpl`, or Steam → Settings → Controller.

Useful flags: `--dry-run` (decode but inject nothing), `--max-pads N`,
`--bluetooth` (connect straight to the phone, no network needed).

## Broadcast the controllers plugged into this machine

```powershell
python broadcaster\broadcaster.py --list    # what's attached, what's listening
python broadcaster\broadcaster.py -v
```

Each controller gets its own index, so four pads here become four virtual pads on
every receiver. Hot-plug works.

## Prebuilt binaries

CI produces `btgc-receiver.exe` and an installer on every push. Grab them from
the Actions tab, or build locally:

```powershell
pyinstaller packaging\receiver.spec
```

The installer adds the private-network firewall rule for you, which is worth it
for the reason above.

## What is known to work, and what is not

**Proven on hardware:** DualShock 4 -> iPhone -> Bluetooth LE -> macOS receiver,
4,400 packets, zero dropped. Three simultaneous virtual pads with independent
liveness. Windows and Linux button and axis mappings, 15/15 via stubs
(`python receiver\test_mapping.py`).

**Never run anywhere:** the Windows receiver against a real ViGEmBus pad, and the
desktop broadcaster against a real controller. Both build and import cleanly on
CI; neither has seen hardware.

**Not possible on Windows:** acting as a Bluetooth gamepad for another device.
There is no HID peripheral API, same as macOS and iOS. That path is Linux only —
see `receiver/btgadget.py` and `PLATFORMS.md`.

## The USB Bluetooth dongle

A Kinivo BTD-400 (Broadcom BCM20702, `0a5c:21e8`). Windows will drive it as an
ordinary Bluetooth adapter, so it is useful only as a spare radio here. Its real
job is on the Linux machine, where it becomes the second adapter that lets that
box impersonate a controller while its built-in radio stays free for pairing.

macOS ignores it entirely — Apple dropped third-party USB Bluetooth support, and
the Mac never attaches a driver to it.
