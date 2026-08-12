import Foundation
import Network

/// Receives broadcast packets and displays them. A diagnostic, not a gamepad.
///
/// iOS has no virtual HID layer, so this can never hand input to another app or
/// to the system — that is a hard platform limit, not a missing feature. What it
/// can do is prove the broadcast chain works end to end without needing a
/// computer, which is the whole point of it.
@MainActor
final class MonitorService: ObservableObject {
    enum State: Equatable {
        case idle
        case listening
        case failed(String)
    }

    @Published private(set) var state: State = .idle
    @Published private(set) var latest = PadPacket()
    @Published private(set) var peer: String?
    @Published private(set) var packets = 0
    @Published private(set) var dropped = 0
    @Published private(set) var receiving = false

    private var listener: NWListener?
    private var connections: [NWConnection] = []
    private var lastSeq: UInt32 = 0
    private var haveSeq = false
    private var lastPacketAt: Date?
    private var watchdog: Timer?

    /// Matches the receivers' default. Long enough to ride out Wi-Fi jitter,
    /// short enough that a dropped link is obvious.
    private static let silenceTimeout: TimeInterval = 0.25

    func start() {
        guard listener == nil else { return }

        do {
            // No fixed port: Bonjour advertises whatever the system assigns,
            // which is precisely what discovery is for.
            let listener = try NWListener(using: .udp)
            listener.service = NWListener.Service(
                name: UIDeviceName.current,
                type: Transport.serviceType
            )
            listener.newConnectionHandler = { [weak self] connection in
                Task { @MainActor in self?.accept(connection) }
            }
            listener.stateUpdateHandler = { [weak self] newState in
                Task { @MainActor in
                    switch newState {
                    case .ready:
                        self?.state = .listening
                    case .failed(let error):
                        // Almost always missing Local Network permission.
                        self?.state = .failed(error.localizedDescription)
                    default:
                        break
                    }
                }
            }
            listener.start(queue: .main)
            self.listener = listener
        } catch {
            state = .failed(error.localizedDescription)
            return
        }

        watchdog = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.checkLiveness() }
        }
    }

    func stop() {
        watchdog?.invalidate()
        watchdog = nil
        connections.forEach { $0.cancel() }
        connections.removeAll()
        listener?.cancel()
        listener = nil
        state = .idle
        peer = nil
        receiving = false
        latest = PadPacket()
        haveSeq = false
        packets = 0
        dropped = 0
    }

    private func accept(_ connection: NWConnection) {
        connections.append(connection)
        connection.start(queue: .main)
        receive(on: connection)
    }

    private func receive(on connection: NWConnection) {
        connection.receiveMessage { [weak self] data, _, isComplete, error in
            Task { @MainActor in
                guard let self else { return }
                if let data, !data.isEmpty {
                    self.ingest(data, from: connection)
                }
                if error != nil || (isComplete && data == nil) {
                    connection.cancel()
                    self.connections.removeAll { $0 === connection }
                    return
                }
                self.receive(on: connection)
            }
        }
    }

    private func ingest(_ data: Data, from connection: NWConnection) {
        guard let decoded = PadPacket.decode(data) else {
            dropped += 1
            return
        }

        // Wi-Fi reorders. Same rule the receivers use: accept only packets
        // ahead of the last one, tolerating u32 wraparound.
        if haveSeq {
            let delta = decoded.seq &- lastSeq
            guard delta > 0, delta <= 0x8000_0000 else {
                dropped += 1
                return
            }
        }
        lastSeq = decoded.seq
        haveSeq = true

        latest = decoded.packet
        packets += 1
        lastPacketAt = Date()
        receiving = true

        if peer == nil, case .hostPort(let host, _) = connection.endpoint {
            peer = "\(host)".components(separatedBy: "%").first
        }
    }

    private func checkLiveness() {
        guard receiving, let last = lastPacketAt else { return }
        if Date().timeIntervalSince(last) > Self.silenceTimeout {
            receiving = false
            latest = PadPacket()
            // Fresh baseline so a broadcaster restart (seq back to 0) is taken.
            haveSeq = false
        }
    }
}

/// The device's own name, used as the Bonjour instance name so the broadcaster
/// shows something recognisable rather than a UUID.
enum UIDeviceName {
    static var current: String {
        #if canImport(UIKit)
        return UIDevice.current.name
        #else
        return "iOS device"
        #endif
    }
}

#if canImport(UIKit)
import UIKit
#endif
