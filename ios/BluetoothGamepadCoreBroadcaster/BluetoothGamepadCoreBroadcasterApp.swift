import SwiftUI

@main
struct BluetoothGamepadCoreBroadcasterApp: App {
    @StateObject private var transport: Transport
    @StateObject private var reader: ControllerReader
    @StateObject private var store = SlotStore()
    @StateObject private var monitor = MonitorService()

    init() {
        // One Transport, shared: the reader pushes into the same instance the
        // view observes. Declaring it inline would build a second, unused one.
        let transport = Transport()
        _transport = StateObject(wrappedValue: transport)
        _reader = StateObject(wrappedValue: ControllerReader(transport: transport))
    }

    var body: some Scene {
        WindowGroup {
            ContentView(transport: transport, reader: reader, store: store, monitor: monitor)
                .onAppear {
                    transport.start()
                    reader.start()
                }
                .task {
                    await store.load()
                    transport.slotLimit = store.slotLimit
                }
                // A purchase, a restore, or an entitlement arriving from another
                // device all land here and admit queued receivers immediately.
                .onChange(of: store.slotLimit) { _, limit in
                    transport.slotLimit = limit
                }
        }
    }
}
