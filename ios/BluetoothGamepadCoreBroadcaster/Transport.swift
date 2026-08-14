import Foundation
import Network

/// Discovers receivers via Bonjour and fans the same packet out to every one
/// that holds a slot.
///
/// UDP by design: a retransmit stall is far worse for input than a lost frame,
/// and each receiver re-centers its pad on silence anyway. Fan-out is cheap
/// because there is no per-peer state to keep — the same 20 bytes go to all.
@MainActor
final class Transport: ObservableObject {
    /// Bonjour caps service types at 15 characters (RFC 6763), so the full
    /// product name cannot be used here. Must match SERVICE_TYPE in the
    /// receiver and NSBonjourServices in Info.plist exactly.
    static let serviceType = "_btgamepadcore._udp"

    enum Status: Equatable {
        case connecting
        case ready
        /// Discovered, but every slot is taken. Purchasing more admits it.
        case noSlot
        case failed(String)
    }

    struct Receiver: Identifiable, Equatable {
        let id: String
        let name: String
        var status: Status
    }

    enum Discovery: Equatable {
        case idle
        case searching
        /// Bonjour was refused in a way that means Local Network access is off.
        /// Distinguished from a generic failure because the fix is a specific
        /// Settings toggle, not "try again".
        case needsLocalNetwork
        case failed(String)
    }

    @Published private(set) var receivers: [Receiver] = []
    @Published private(set) var discovery: Discovery = .idle
    @Published private(set) var sentCount = 0

    /// Raising this admits queued receivers immediately; lowering it drops the
    /// most recently discovered first, so the slots you were already using stay.
    var slotLimit: Int = SlotStore.freeSlots {
        didSet { if slotLimit != oldValue { reconcile() } }
    }

    var usedSlots: Int { receivers.filter { $0.status != .noSlot }.count }

    private var browser: NWBrowser?
    private var connections: [String: NWConnection] = [:]
    /// Discovery order decides who gets a slot. Stable, so a receiver does not
    /// lose its slot just because another one reappeared.
    private var order: [String] = []
    private var endpoints: [String: NWEndpoint] = [:]
    private var names: [String: String] = [:]
    private var seq: UInt32 = 0
    private var retries = 0
    private var wantsDiscovery = false
    private var staleTimer: Timer?

    /// True once browsing has run a while with nothing found. A denied Local
    /// Network permission usually produces exactly this — no results and no
    /// error — so silence is the only signal there is.
    @Published private(set) var searchStale = false

    private static let staleAfter: TimeInterval = 8

    func start() {
        wantsDiscovery = true
        guard browser == nil else { return }
        discovery = .searching

        let params = NWParameters()
        params.includePeerToPeer = false  // AWDL is Apple-to-Apple; we want the LAN

        let browser = NWBrowser(
            for: .bonjour(type: Self.serviceType, domain: nil),
            using: params
        )
        browser.browseResultsChangedHandler = { [weak self] results, _ in
            Task { @MainActor in self?.ingest(results) }
        }
        browser.stateUpdateHandler = { [weak self] state in
            Task { @MainActor in
                guard let self else { return }
                switch state {
                case .ready:
                    self.retries = 0
                    if self.discovery != .needsLocalNetwork { self.discovery = .searching }
                case .failed(let error), .waiting(let error):
                    self.handleBrowserFailure(error)
                default:
                    break
                }
            }
        }
        browser.start(queue: .main)
        self.browser = browser

        staleTimer?.invalidate()
        staleTimer = Timer.scheduledTimer(withTimeInterval: Self.staleAfter, repeats: false) {
            [weak self] _ in
            Task { @MainActor in
                guard let self, self.receivers.isEmpty else { return }
                self.searchStale = true
            }
        }
    }

    /// A dead NWBrowser never recovers on its own, so rebuild it. Without this a
    /// single transient failure leaves discovery permanently broken until the
    /// app is relaunched — which is exactly what a DefunctConnection looked like.
    private func handleBrowserFailure(_ error: NWError) {
        if Self.meansLocalNetworkDenied(error) {
            discovery = .needsLocalNetwork
        } else {
            discovery = .failed(error.localizedDescription)
        }

        browser?.cancel()
        browser = nil

        guard wantsDiscovery else { return }

        // Back off, but keep trying: flipping the Settings toggle should heal
        // this without the user having to relaunch anything.
        let delay = min(pow(2.0, Double(retries)), 20.0)
        retries += 1
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, self.wantsDiscovery, self.browser == nil else { return }
            self.start()
        }
    }

    /// -65569 DefunctConnection and -65570 PolicyDenied both surface when
    /// mDNSResponder refuses the app, which in practice means Local Network
    /// access is off. There is no API to query that permission directly.
    private static func meansLocalNetworkDenied(_ error: NWError) -> Bool {
        if case .dns(let code) = error {
            return code == -65569 || code == -65570
        }
        return false
    }

    func stop() {
        wantsDiscovery = false
        retries = 0
        staleTimer?.invalidate()
        staleTimer = nil
        searchStale = false
        browser?.cancel()
        browser = nil
        connections.values.forEach { $0.cancel() }
        connections.removeAll()
        order.removeAll()
        endpoints.removeAll()
        names.removeAll()
        receivers.removeAll()
        discovery = .idle
    }

    private func ingest(_ results: Set<NWBrowser.Result>) {
        var seen = Set<String>()

        for result in results {
            guard case .service(let service, _, _, _) = result.endpoint else { continue }
            let id = service
            seen.insert(id)
            endpoints[id] = result.endpoint
            names[id] = service
            if !order.contains(id) { order.append(id) }
        }

        // Drop receivers that vanished from the network entirely.
        for id in order where !seen.contains(id) {
            connections[id]?.cancel()
            connections[id] = nil
            endpoints[id] = nil
            names[id] = nil
        }
        order.removeAll { !seen.contains($0) }

        if !order.isEmpty { searchStale = false }
        reconcile()
    }

    /// Brings connections in line with the current slot limit and discovery set.
    private func reconcile() {
        for (index, id) in order.enumerated() {
            if index < slotLimit {
                open(id)
            } else if let connection = connections[id] {
                connection.cancel()
                connections[id] = nil
            }
        }
        publish()
    }

    private func open(_ id: String) {
        guard connections[id] == nil, let endpoint = endpoints[id] else { return }

        let connection = NWConnection(to: endpoint, using: .udp)
        connection.stateUpdateHandler = { [weak self] state in
            Task { @MainActor in
                guard let self else { return }
                switch state {
                case .failed(let error), .waiting(let error):
                    self.connections[id]?.cancel()
                    self.connections[id] = nil
                    self.note(id, .failed(error.localizedDescription))
                default:
                    self.publish()
                }
            }
        }
        connections[id] = connection
        connection.start(queue: .main)
    }

    private func note(_ id: String, _ status: Status) {
        guard let index = receivers.firstIndex(where: { $0.id == id }) else { return }
        receivers[index].status = status
    }

    private func publish() {
        receivers = order.enumerated().map { index, id in
            let status: Status
            if index >= slotLimit {
                status = .noSlot
            } else if connections[id]?.state == .ready {
                status = .ready
            } else {
                status = .connecting
            }
            return Receiver(id: id, name: names[id] ?? id, status: status)
        }
    }

    func send(_ packet: PadPacket, keepalive: Bool) {
        let live = connections.values.filter { $0.state == .ready }
        guard !live.isEmpty else { return }

        // One sequence number shared across peers. Each receiver tracks its own
        // last-seen value, so a shared counter is fine and keeps the encode to
        // a single allocation regardless of peer count.
        seq &+= 1
        let payload = packet.encoded(seq: seq, keepalive: keepalive)

        for connection in live {
            connection.send(content: payload, completion: .idempotent)
        }
        sentCount &+= 1
    }
}
