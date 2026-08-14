import CoreBluetooth
import Foundation

/// Broadcasts over Bluetooth LE instead of Wi-Fi.
///
/// This is deliberately **not** a HID gamepad. iOS refuses to advertise the
/// HID-over-GATT service (0x1812), so the phone can never present itself as a
/// standard Bluetooth controller to a PC. A custom service is the only route,
/// and it requires our own receiver on the other end.
///
/// Worth it because it removes the network entirely: no shared Wi-Fi, no guest
/// network isolation, no Local Network permission. The cost is latency — iOS
/// connection intervals put this around 15-30 ms against 3-10 ms over Wi-Fi.
@MainActor
final class BLETransport: NSObject, ObservableObject {
    static let serviceUUID = CBUUID(string: "6E5B0001-9C3A-4B7E-9E2F-1D8A4C6B0E11")
    static let inputUUID = CBUUID(string: "6E5B0002-9C3A-4B7E-9E2F-1D8A4C6B0E11")

    enum State: Equatable {
        case idle
        case poweredOff
        case unauthorized
        case advertising
        case connected(Int)

        var label: String {
            switch self {
            case .idle: return "Starting…"
            case .poweredOff: return "Bluetooth is off"
            case .unauthorized: return "Bluetooth permission denied"
            case .advertising: return "Waiting for a computer to connect"
            case .connected(let n): return n == 1 ? "1 computer connected" : "\(n) computers connected"
            }
        }
    }

    @Published private(set) var state: State = .idle
    @Published private(set) var sentCount = 0
    @Published private(set) var droppedCount = 0
    /// Result of actually asking iOS to publish a standard HID gamepad service,
    /// rather than taking the documented restriction on faith.
    @Published private(set) var hidProbeResult: String?

    /// Bluetooth SIG's Human Interface Device service. A real gamepad advertises
    /// this; a host recognises it with no extra software.
    nonisolated static let hidServiceUUID = CBUUID(string: "1812")

    private var manager: CBPeripheralManager?
    private var characteristic: CBMutableCharacteristic?
    /// Ordered so slot limits drop the most recently connected, matching Wi-Fi.
    private var subscribers: [CBCentral] = []
    private var seq: UInt32 = 0
    private var backpressured = false

    var slotLimit: Int = SlotStore.freeSlots

    func start() {
        guard manager == nil else { return }
        state = .idle
        manager = CBPeripheralManager(delegate: self, queue: .main)
    }

    func stop() {
        manager?.stopAdvertising()
        manager?.removeAllServices()
        manager = nil
        characteristic = nil
        subscribers.removeAll()
        state = .idle
    }

    func send(_ packet: PadPacket, keepalive: Bool) {
        guard let manager, let characteristic, !subscribers.isEmpty else { return }

        // Drop rather than queue. A backed-up BLE queue delivers stale input,
        // which is worse than delivering none — the next frame is 20 ms away.
        guard !backpressured else {
            droppedCount &+= 1
            return
        }

        seq &+= 1
        let payload = packet.encoded(seq: seq, keepalive: keepalive)
        let targets = Array(subscribers.prefix(slotLimit))

        if manager.updateValue(payload, for: characteristic, onSubscribedCentrals: targets) {
            sentCount &+= 1
        } else {
            backpressured = true
            droppedCount &+= 1
        }
    }

    private func publish() {
        state = subscribers.isEmpty ? .advertising : .connected(min(subscribers.count, slotLimit))
    }
}

extension BLETransport: CBPeripheralManagerDelegate {
    nonisolated func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        Task { @MainActor in
            switch peripheral.state {
            case .poweredOn:
                self.configure(peripheral)
            case .unauthorized:
                self.state = .unauthorized
            case .poweredOff:
                self.state = .poweredOff
            default:
                self.state = .idle
            }
        }
    }

    @MainActor
    private func configure(_ peripheral: CBPeripheralManager) {
        let characteristic = CBMutableCharacteristic(
            type: Self.inputUUID,
            properties: [.notify],
            value: nil,
            permissions: [.readable]
        )
        let service = CBMutableService(type: Self.serviceUUID, primary: true)
        service.characteristics = [characteristic]

        peripheral.removeAllServices()
        peripheral.add(service)
        self.characteristic = characteristic

        // Ask iOS to publish a real HID gamepad service. If this ever succeeds,
        // the phone could act as a genuine Bluetooth controller and none of the
        // receiver software would be needed. The delegate records what actually
        // happens so the answer is measured, not assumed.
        let hid = CBMutableService(type: Self.hidServiceUUID, primary: true)
        peripheral.add(hid)

        // The service UUID must be advertised: iOS only includes the local name
        // while the app is foregrounded, so the receiver matches on the UUID.
        peripheral.startAdvertising([
            CBAdvertisementDataServiceUUIDsKey: [Self.serviceUUID],
            CBAdvertisementDataLocalNameKey: "BTGC Broadcaster",
        ])
        state = .advertising
    }

    nonisolated func peripheralManager(
        _ peripheral: CBPeripheralManager,
        central: CBCentral,
        didSubscribeTo characteristic: CBCharacteristic
    ) {
        Task { @MainActor in
            guard !self.subscribers.contains(where: { $0.identifier == central.identifier }) else { return }
            self.subscribers.append(central)
            self.publish()
        }
    }

    nonisolated func peripheralManager(
        _ peripheral: CBPeripheralManager,
        central: CBCentral,
        didUnsubscribeFrom characteristic: CBCharacteristic
    ) {
        Task { @MainActor in
            self.subscribers.removeAll { $0.identifier == central.identifier }
            self.publish()
        }
    }

    nonisolated func peripheralManagerIsReady(toUpdateSubscribers peripheral: CBPeripheralManager) {
        Task { @MainActor in self.backpressured = false }
    }

    nonisolated func peripheralManager(
        _ peripheral: CBPeripheralManager,
        didAdd service: CBService,
        error: Error?
    ) {
        guard service.uuid == Self.hidServiceUUID else { return }
        Task { @MainActor in
            if let error {
                self.hidProbeResult = "iOS refused the HID gamepad service: "
                    + error.localizedDescription
            } else {
                self.hidProbeResult = "iOS ACCEPTED the HID service — "
                    + "a real Bluetooth controller may be possible."
            }
        }
    }
}
