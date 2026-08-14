"""Bluetooth LE transport: connect to the phone directly, no Wi-Fi involved.

The phone advertises a custom GATT service and pushes input frames as
notifications; this connects as a central and feeds them to the same PadRouter
the UDP path uses.

Why not just be a Bluetooth gamepad? iOS refuses to advertise the HID-over-GATT
service (0x1812), so the phone can never present itself as a standard
controller. A custom service is the only Bluetooth route, and it needs a
receiver that speaks it — this file.

Trade-off vs Wi-Fi: no shared network required, which removes guest-network
isolation and Local Network permission from the picture entirely. In exchange,
iOS connection intervals put latency around 15-30 ms rather than 3-10 ms.

    pip install bleak
    python receiver.py --bluetooth
"""

from __future__ import annotations

import asyncio

from packets import BLE_INPUT_CHAR_UUID, BLE_NAME_PREFIX, BLE_SERVICE_UUID, PadRouter


async def _find(timeout: float):
    from bleak import BleakScanner

    print(f"scanning for a broadcaster ({timeout:g}s)…")

    # Match on the service UUID rather than the name: iOS only puts the local
    # name in the advertisement while the app is foregrounded, but the service
    # UUID is always present.
    device = await BleakScanner.find_device_by_filter(
        lambda d, adv: BLE_SERVICE_UUID.lower() in [u.lower() for u in adv.service_uuids]
        or (adv.local_name or "").startswith(BLE_NAME_PREFIX),
        timeout=timeout,
    )
    return device


async def _session(sink: PadRouter, timeout: float) -> bool:
    """One connect-and-stream cycle. Returns True if we ever connected."""
    from bleak import BleakClient

    device = await _find(timeout)
    if device is None:
        print("no broadcaster found. Is the app open with Bluetooth selected?")
        return False

    label = device.name or device.address
    print(f"found {label} — connecting…")

    async with BleakClient(device) as client:
        print(f"connected to {label}")

        def on_notify(_sender, data: bytearray) -> None:
            sink.feed(bytes(data), source="Bluetooth")

        await client.start_notify(BLE_INPUT_CHAR_UUID, on_notify)
        print("streaming. Ctrl-C to stop.")

        try:
            while client.is_connected:
                # The sink is fed from the notification callback; this loop only
                # exists to notice silence and re-centre the pad.
                sink.check_liveness()
                await asyncio.sleep(0.05)
        finally:
            try:
                await client.stop_notify(BLE_INPUT_CHAR_UUID)
            except Exception:
                pass  # already gone; nothing useful to do

    print("disconnected")
    return True


async def _run(sink: PadRouter, scan_timeout: float, reconnect: bool) -> int:
    while True:
        try:
            await _session(sink, scan_timeout)
        except Exception as exc:
            print(f"bluetooth error: {exc}")

        # Whatever happened, no pad may stay where it was.
        for state in sink.pads.values():
            state.backend.neutral()
            state.connected = False

        if not reconnect:
            return 0
        print("retrying in 3s…")
        await asyncio.sleep(3.0)


def run(sink: PadRouter, scan_timeout: float = 12.0, reconnect: bool = True) -> int:
    try:
        import bleak  # noqa: F401
    except ImportError:
        print("bluetooth support needs bleak:  pip install bleak")
        return 2

    try:
        return asyncio.run(_run(sink, scan_timeout, reconnect))
    except KeyboardInterrupt:
        print("\nshutting down")
        return 0
    finally:
        sink.close()
