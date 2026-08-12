import Combine
import Foundation
import GameController
import UIKit

/// Reads the paired DualShock/DualSense via GameController and pushes state to
/// the Transport. The pad is paired in Settings → Bluetooth; this app never
/// touches a Bluetooth API, which is the only reason any of this is possible
/// on iOS.
@MainActor
final class ControllerReader: ObservableObject {
    @Published private(set) var controllerName: String?
    @Published private(set) var latest = PadPacket()

    /// Set by the app to whichever transport is active. A closure rather than a
    /// concrete type so Wi-Fi and Bluetooth can be swapped at runtime without
    /// the reader knowing either exists.
    var onFrame: ((PadPacket, Bool) -> Void)?

    private var keepalive: Timer?
    private var lastSent = PadPacket()
    private var observers: [NSObjectProtocol] = []

    /// Heartbeat rate. Must stay comfortably under the receiver's --timeout
    /// (0.25s) so ordinary jitter never looks like a dropped link.
    private static let keepaliveHz = 50.0

    func start() {
        let center = NotificationCenter.default
        observers = [
            center.addObserver(forName: .GCControllerDidConnect, object: nil, queue: .main) {
                [weak self] note in
                guard let controller = note.object as? GCController else { return }
                Task { @MainActor in self?.attach(controller) }
            },
            center.addObserver(forName: .GCControllerDidDisconnect, object: nil, queue: .main) {
                [weak self] _ in
                Task { @MainActor in self?.detach() }
            },
        ]

        if let existing = GCController.controllers().first {
            attach(existing)
        }

        // No background mode exists for controller input; the app must stay
        // foregrounded with the screen awake.
        UIApplication.shared.isIdleTimerDisabled = true

        keepalive = Timer.scheduledTimer(withTimeInterval: 1.0 / Self.keepaliveHz, repeats: true) {
            [weak self] _ in
            Task { @MainActor in self?.tick() }
        }
    }

    func stop() {
        keepalive?.invalidate()
        keepalive = nil
        observers.forEach(NotificationCenter.default.removeObserver)
        observers.removeAll()
        UIApplication.shared.isIdleTimerDisabled = false
        detach()
    }

    private func attach(_ controller: GCController) {
        guard let pad = controller.extendedGamepad else { return }
        controllerName = controller.vendorName ?? "Controller"

        pad.valueChangedHandler = { [weak self] gamepad, _ in
            Task { @MainActor in self?.push(PadPacket(gamepad)) }
        }
    }

    private func detach() {
        controllerName = nil
        // Send one neutral frame so the PC releases anything held at the moment
        // the pad died, rather than waiting out the receiver timeout.
        push(PadPacket())
    }

    private func push(_ packet: PadPacket) {
        latest = packet
        guard packet != lastSent else { return }
        lastSent = packet
        onFrame?(packet, false)
    }

    private func tick() {
        onFrame?(lastSent, true)
    }
}
