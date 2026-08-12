import SwiftUI

/// Which link carries the controller. Wi-Fi is lower latency; Bluetooth needs
/// no shared network, which is the difference between working and not on a
/// guest network or away from home.
enum LinkKind: String, CaseIterable, Identifiable {
    case wifi = "Wi‑Fi"
    case bluetooth = "Bluetooth"

    var id: String { rawValue }
}

@main
struct BluetoothGamepadCoreBroadcasterApp: App {
    @StateObject private var transport = Transport()
    @StateObject private var ble = BLETransport()
    @StateObject private var reader = ControllerReader()
    @StateObject private var store = SlotStore()
    @StateObject private var monitor = MonitorService()

    @State private var link: LinkKind = .wifi

    var body: some Scene {
        WindowGroup {
            ContentView(
                transport: transport,
                ble: ble,
                reader: reader,
                store: store,
                monitor: monitor,
                link: $link
            )
            .onAppear {
                reader.start()
                apply(link)
            }
            .task {
                await store.load()
                transport.slotLimit = store.slotLimit
                ble.slotLimit = store.slotLimit
            }
            // A purchase, a restore, or an entitlement arriving from another
            // device all land here and admit queued receivers immediately.
            .onChange(of: store.slotLimit) { _, limit in
                transport.slotLimit = limit
                ble.slotLimit = limit
            }
            .onChange(of: link) { _, newLink in apply(newLink) }
        }
    }

    /// Exactly one transport runs at a time, and the reader is pointed at it.
    /// Running both would double every frame for no benefit.
    private func apply(_ link: LinkKind) {
        switch link {
        case .wifi:
            ble.stop()
            transport.start()
            reader.onFrame = { [weak transport] packet, keepalive in
                transport?.send(packet, keepalive: keepalive)
            }
        case .bluetooth:
            transport.stop()
            ble.start()
            reader.onFrame = { [weak ble] packet, keepalive in
                ble?.send(packet, keepalive: keepalive)
            }
        }
    }
}
