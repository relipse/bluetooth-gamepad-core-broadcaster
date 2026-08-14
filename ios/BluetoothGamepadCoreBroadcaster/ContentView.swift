import StoreKit
import SwiftUI

enum Mode: String, CaseIterable, Identifiable {
    case broadcast = "Broadcast"
    case monitor = "Monitor"

    var id: String { rawValue }
}

struct ContentView: View {
    @ObservedObject var transport: Transport
    @ObservedObject var ble: BLETransport
    @ObservedObject var reader: ControllerReader
    @ObservedObject var store: SlotStore
    @ObservedObject var monitor: MonitorService
    @Binding var link: LinkKind

    @State private var mode: Mode = .broadcast
    @State private var labelStyle: PadPacket.LabelStyle = .xbox

    var body: some View {
        NavigationStack {
            List {
                modeSection

                switch mode {
                case .broadcast:
                    controllerSection
                    linkSection
                    if link == .wifi {
                        receiversSection
                    } else {
                        bluetoothSection
                    }
                    if !store.hasExtraSlots {
                        upgradeSection
                    }
                    liveSection(reader.latest, sentLabel: "Packets sent",
                                count: link == .wifi ? transport.sentCount : ble.sentCount)
                case .monitor:
                    monitorSection
                    if monitor.receiving {
                        liveSection(monitor.latest, sentLabel: "Packets received",
                                    count: monitor.packets)
                    }
                }

                footerSection
            }
            .navigationTitle("Broadcaster")
            // Follow the pad in your hands, but leave the picker free so a
            // guess that lands wrong is one tap to correct.
            .onChange(of: reader.controllerName) { _, name in
                labelStyle = PadPacket.LabelStyle.guessed(from: name)
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Restore") {
                        Task { await store.restore() }
                    }
                    .disabled(store.restoreInFlight)
                }
            }
            .alert(
                "Something went wrong",
                isPresented: Binding(
                    get: { store.lastError != nil },
                    set: { if !$0 { store.lastError = nil } }
                )
            ) {
                Button("OK", role: .cancel) { store.lastError = nil }
            } message: {
                Text(store.lastError ?? "")
            }
        }
    }

    // MARK: - Sections

    private var modeSection: some View {
        Section {
            Picker("Mode", selection: $mode) {
                ForEach(Mode.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            .onChange(of: mode) { _, new in switchTo(new) }
        } footer: {
            Text(mode == .broadcast
                 ? "Sends this device's controller to every computer with a slot."
                 : "Receives another device's broadcast and shows it here. "
                   + "iOS cannot pass input to other apps, so this is a "
                   + "diagnostic — use it to prove the link works.")
        }
    }

    /// Only one role runs at a time. Besides being what you want, it stops the
    /// app discovering its own Bonjour advertisement.
    private func switchTo(_ new: Mode) {
        switch new {
        case .broadcast:
            monitor.stop()
            reader.start()
            // Resume whichever link is selected, not unconditionally Wi-Fi.
            if link == .wifi { transport.start() } else { ble.start() }
        case .monitor:
            reader.stop()
            transport.stop()
            ble.stop()
            monitor.start()
        }
    }

    private var linkSection: some View {
        Section {
            Picker("Link", selection: $link) {
                ForEach(LinkKind.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
        } footer: {
            Text(link == .wifi
                 ? "Lowest latency. Both devices must be on the same Wi‑Fi network."
                 : "No network needed at all — connects straight to the computer. "
                   + "Latency rises from roughly 3–10ms to 15–30ms.")
        }
    }

    private var bluetoothSection: some View {
        Section {
            HStack {
                dot(isBluetoothLive)
                VStack(alignment: .leading, spacing: 2) {
                    Text(ble.state.label)
                    if ble.droppedCount > 0 {
                        Text("\(ble.droppedCount) frames dropped to keep input fresh")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            if let probe = ble.hidProbeResult {
                Text(probe)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        } header: {
            Text("Bluetooth")
        } footer: {
            Text("Run the receiver with --bluetooth on each computer. "
                 + "This is a private link, not a standard Bluetooth gamepad — "
                 + "iOS does not allow that.")
        }
    }

    private var isBluetoothLive: Bool {
        if case .connected = ble.state { return true }
        return false
    }

    private var monitorSection: some View {
        Section("Incoming") {
            HStack {
                dot(monitor.receiving)
                VStack(alignment: .leading, spacing: 2) {
                    Text(monitorTitle)
                    if monitor.dropped > 0 {
                        Text("\(monitor.dropped) malformed or out-of-order")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private var monitorTitle: String {
        switch monitor.state {
        case .idle: return "Not listening"
        case .failed(let why): return "Failed: \(why)"
        case .listening:
            if monitor.receiving {
                return "Receiving from \(monitor.peer ?? "broadcaster")"
            }
            return "Listening — open the app on another device"
        }
    }

    private var controllerSection: some View {
        Section {
            if reader.pads.isEmpty {
                HStack {
                    dot(false)
                    Text("Not connected")
                    Spacer()
                    Text("Pair in Settings")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } else {
                // Only worth a picker when there is a choice to make.
                if reader.pads.count > 1 {
                    Picker("Broadcasting", selection: $reader.selected) {
                        ForEach(reader.pads) { Text($0.name).tag($0.id) }
                    }
                }
                HStack {
                    dot(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(reader.controllerName ?? "Controller")
                        if let note = reader.unsupportedNote {
                            Text(note)
                                .font(.caption)
                                .foregroundStyle(.orange)
                        }
                    }
                }
            }
        } header: {
            HStack {
                Text("Controller")
                Spacer()
                if reader.pads.count > 1 {
                    Text("\(reader.pads.count) paired")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        } footer: {
            if reader.pads.count > 1 {
                Text("One controller is broadcast at a time. Sending several at "
                     + "once needs a controller index in the packet, and one "
                     + "virtual pad per index on the receiver.")
            }
        }
    }

    private var receiversSection: some View {
        Section {
            if transport.discovery == .needsLocalNetwork || transport.searchStale {
                localNetworkHelp
            } else if transport.receivers.isEmpty {
                HStack {
                    dot(false)
                    Text(emptyDiscoveryText)
                        .foregroundStyle(.secondary)
                }
            } else {
                ForEach(transport.receivers) { receiver in
                    HStack {
                        dot(receiver.status == .ready)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(receiver.name)
                            Text(label(for: receiver.status))
                                .font(.caption)
                                .foregroundStyle(
                                    receiver.status == .noSlot ? .orange : .secondary
                                )
                        }
                    }
                }
            }
        } header: {
            HStack {
                Text("Devices")
                Spacer()
                Text("\(transport.usedSlots) of \(store.slotLimit) slots")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(.secondary)
            }
        } footer: {
            Text("Any computer running the receiver appears here automatically. "
                 + "Input is sent to all of them at once.")
        }
    }

    private var upgradeSection: some View {
        Section {
            Button {
                Task { await store.purchase() }
            } label: {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Add \(SlotStore.slotsPerPurchase) more slots")
                            .bold()
                        Text("Broadcast to \(SlotStore.freeSlots + SlotStore.slotsPerPurchase) "
                             + "devices at once. One-time purchase.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    if store.purchaseInFlight {
                        ProgressView()
                    } else {
                        // Price comes from StoreKit, localized per storefront.
                        Text(store.priceText).bold()
                    }
                }
            }
            .disabled(store.product == nil || store.purchaseInFlight)
        }
    }

    private func liveSection(_ pad: PadPacket, sentLabel: String, count: Int) -> some View {
        Section("Live input") {
            HStack(spacing: 32) {
                stick("L", x: pad.lx, y: pad.ly)
                stick("R", x: pad.rx, y: pad.ry)
            }
            .frame(maxWidth: .infinity)
            trigger("LT", value: pad.lt)
            trigger("RT", value: pad.rt)
            buttonGrid(pad)
            Picker("Labels", selection: $labelStyle) {
                ForEach(PadPacket.LabelStyle.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            HStack {
                Text(sentLabel)
                Spacer()
                Text("\(count)")
                    .font(.footnote.monospacedDigit())
                    .foregroundStyle(.secondary)
            }
        }
    }

    /// Display order only. Which letter each position shows depends on the
    /// label style — south is Xbox A, PlayStation ✕ and Nintendo B.
    private static let buttonOrder: [PadPacket.Button] = [
        .south, .east, .west, .north,
        .leftShoulder, .rightShoulder,
        .leftStick, .rightStick,
        .dpadUp, .dpadDown, .dpadLeft, .dpadRight,
        .select, .start, .guideButton,
    ]

    private func buttonGrid(_ pad: PadPacket) -> some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 5),
                  spacing: 6) {
            ForEach(Self.buttonOrder, id: \.rawValue) { button in
                let label = button.label(labelStyle)
                let on = pad.isPressed(button)
                Text(label)
                    .font(.caption2.monospaced())
                    .frame(maxWidth: .infinity, minHeight: 26)
                    .background(on ? Color.accentColor : Color.secondary.opacity(0.15),
                                in: RoundedRectangle(cornerRadius: 5))
                    .foregroundStyle(on ? .white : .secondary)
            }
        }
        .padding(.vertical, 2)
    }

    private var footerSection: some View {
        Section {
            Text("Keep this app in the foreground. iOS has no background mode "
                 + "for controller input, so input stops the moment you leave.")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }

    private var isMonitoring: Bool { mode == .monitor }

    // MARK: - Bits

    /// Shown instead of a raw NWError. The error text ("DefunctConnection") is
    /// accurate and completely unactionable; the toggle below is the actual fix.
    private var localNetworkHelp: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top) {
                dot(false)
                Text(transport.discovery == .needsLocalNetwork
                     ? "Local Network access is off"
                     : "No computers found")
                    .bold()
            }
            Text("Almost always Local Network access. When it is off iOS returns "
                 + "no results and no error, so this looks identical to an empty "
                 + "network. Turn it on and come straight back — discovery "
                 + "retries on its own.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            Text("If it is already on, check the phone is on the same Wi‑Fi as "
                 + "the computer, and not on cellular or a guest network.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            Text("Settings → Privacy & Security → Local Network → Bluetooth Gamepad Core Broadcaster")
                .font(.caption.monospaced())
                .foregroundStyle(.secondary)
            Button("Open Settings") {
                if let url = URL(string: UIApplication.openSettingsURLString) {
                    UIApplication.shared.open(url)
                }
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
        }
        .padding(.vertical, 4)
    }

    private var emptyDiscoveryText: String {
        switch transport.discovery {
        case .idle: return "Idle"
        case .searching: return "Looking for devices…"
        case .needsLocalNetwork: return "Local Network access is off"
        case .failed(let why): return "Discovery failed: \(why) — retrying…"
        }
    }

    private func label(for status: Transport.Status) -> String {
        switch status {
        case .connecting: return "Connecting…"
        case .ready: return "Receiving input"
        case .noSlot: return "No free slot — upgrade to connect"
        case .failed(let why): return "Failed: \(why)"
        }
    }

    private func dot(_ ok: Bool) -> some View {
        Circle()
            .fill(ok ? .green : .orange)
            .frame(width: 10, height: 10)
    }

    private func stick(_ label: String, x: Int16, y: Int16) -> some View {
        VStack(spacing: 6) {
            ZStack {
                Circle().stroke(.secondary.opacity(0.35), lineWidth: 1)
                Circle()
                    .fill(.tint)
                    .frame(width: 12, height: 12)
                    .offset(
                        x: CGFloat(x) / 32767 * 30,
                        y: -CGFloat(y) / 32767 * 30  // +Y is up on the wire, down in SwiftUI
                    )
            }
            .frame(width: 74, height: 74)
            Text(label).font(.caption).foregroundStyle(.secondary)
        }
    }

    private func trigger(_ label: String, value: UInt8) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("\(label) \(value)")
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)
            ProgressView(value: Double(value) / 255)
        }
    }
}
