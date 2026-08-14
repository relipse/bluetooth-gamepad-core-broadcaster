import Combine
import Foundation
import GameController
import UIKit

/// Reads paired controllers and pushes frames to whichever transport is active.
///
/// iOS holds several paired pads at once, so all of them are listed and one is
/// broadcast at a time. Sending them all simultaneously would need a controller
/// index in the packet header — a protocol change, and one virtual pad per index
/// on the receiver.
///
/// The app never touches a Bluetooth API for this: iOS pairs the pad in Settings
/// and hands over clean input. That is the only reason any of it works.
@MainActor
final class ControllerReader: ObservableObject {
    struct Pad: Identifiable, Equatable {
        let id: Int
        let name: String
        let supported: Bool
    }

    @Published private(set) var pads: [Pad] = []
    @Published private(set) var controllerName: String?
    /// Set when a pad is paired but exposes no profile we can read.
    @Published private(set) var unsupportedNote: String?
    @Published private(set) var latest = PadPacket()

    @Published var selected: Int = 0 {
        didSet { if selected != oldValue { attachSelected() } }
    }

    /// Set by the app to whichever transport is active. A closure rather than a
    /// concrete type so Wi-Fi and Bluetooth can be swapped at runtime without
    /// the reader knowing either exists.
    var onFrame: ((PadPacket, Bool) -> Void)?

    private var keepalive: Timer?
    private var lastSent = PadPacket()
    private var observers: [NSObjectProtocol] = []
    private var controllers: [GCController] = []

    /// Heartbeat rate. Must stay comfortably under the receivers' timeout
    /// (0.25s) so ordinary jitter never looks like a dropped link.
    private static let keepaliveHz = 50.0

    func start() {
        guard observers.isEmpty else { return }

        let center = NotificationCenter.default
        observers = [
            center.addObserver(forName: .GCControllerDidConnect, object: nil, queue: .main) {
                [weak self] _ in
                Task { @MainActor in self?.refresh() }
            },
            center.addObserver(forName: .GCControllerDidDisconnect, object: nil, queue: .main) {
                [weak self] _ in
                Task { @MainActor in self?.refresh() }
            },
        ]

        refresh()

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
        detachAll()
        controllers.removeAll()
        pads.removeAll()
        controllerName = nil
    }

    private func refresh() {
        detachAll()
        controllers = GCController.controllers()

        pads = controllers.enumerated().map { index, controller in
            Pad(
                id: index,
                name: controller.vendorName ?? "Controller \(index + 1)",
                supported: Self.readable(controller) != nil
            )
        }

        if selected >= controllers.count { selected = max(0, controllers.count - 1) }
        attachSelected()
    }

    /// Prefer the full profile, but fall back so a d-pad-only pad — an 8BitDo
    /// SNES-style controller, say — still works instead of silently never
    /// appearing.
    private static func readable(_ controller: GCController) -> GCPhysicalInputProfile? {
        controller.extendedGamepad ?? controller.microGamepad
    }

    private func attachSelected() {
        detachAll()

        guard controllers.indices.contains(selected) else {
            controllerName = nil
            unsupportedNote = nil
            push(PadPacket())
            return
        }

        let controller = controllers[selected]
        controllerName = controller.vendorName ?? "Controller"

        if let extended = controller.extendedGamepad {
            unsupportedNote = nil
            extended.valueChangedHandler = { [weak self] gamepad, _ in
                Task { @MainActor in self?.push(PadPacket(gamepad)) }
            }
        } else if let micro = controller.microGamepad {
            unsupportedNote = "Basic profile: d-pad and two buttons only."
            micro.valueChangedHandler = { [weak self] gamepad, _ in
                Task { @MainActor in self?.push(PadPacket(gamepad)) }
            }
        } else {
            unsupportedNote = "This controller exposes no profile iOS can read."
            push(PadPacket())
        }
    }

    private func detachAll() {
        for controller in controllers {
            controller.extendedGamepad?.valueChangedHandler = nil
            controller.microGamepad?.valueChangedHandler = nil
        }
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
