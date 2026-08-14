import Foundation
import GameController

/// Wire format v1 — see PROTOCOL.md. 20 bytes, little-endian, no padding.
struct PadPacket: Equatable {
    static let magic: UInt16 = 0x4250  // "PB"
    static let version: UInt8 = 1
    static let size = 20

    var buttons: UInt16 = 0
    var lx: Int16 = 0
    var ly: Int16 = 0
    var rx: Int16 = 0
    var ry: Int16 = 0
    var lt: UInt8 = 0
    var rt: UInt8 = 0

    /// Buttons are named by physical position, not by letter, because the
    /// letter depends entirely on whose controller you are holding:
    /// south is Xbox A, PlayStation ✕ and Nintendo B — all the same button.
    enum Button: Int {
        case south = 0, east, west, north
        case leftShoulder, rightShoulder
        case select, start
        case leftStick, rightStick
        case dpadUp, dpadDown, dpadLeft, dpadRight
        case guideButton
    }

    /// Which family's letters to show. Nintendo swaps A/B and X/Y relative to
    /// Xbox, so the same physical press reads differently on an 8BitDo.
    enum LabelStyle: String, CaseIterable, Identifiable {
        case xbox = "Xbox"
        case playstation = "PlayStation"
        case nintendo = "Nintendo"

        var id: String { rawValue }

        /// Guessed from the controller's own name so the labels usually match
        /// the pad in your hands without anyone touching the picker.
        static func guessed(from name: String?) -> LabelStyle {
            guard let name = name?.lowercased() else { return .xbox }
            if name.contains("dualshock") || name.contains("dualsense")
                || name.contains("playstation") { return .playstation }
            if name.contains("8bitdo") || name.contains("sn30") || name.contains("switch")
                || name.contains("nintendo") || name.contains("pro controller") {
                return .nintendo
            }
            return .xbox
        }
    }
}

extension PadPacket.Button {
    func label(_ style: PadPacket.LabelStyle) -> String {
        switch (self, style) {
        case (.south, .xbox): return "A"
        case (.south, .playstation): return "✕"
        case (.south, .nintendo): return "B"

        case (.east, .xbox): return "B"
        case (.east, .playstation): return "○"
        case (.east, .nintendo): return "A"

        case (.west, .xbox): return "X"
        case (.west, .playstation): return "□"
        case (.west, .nintendo): return "Y"

        case (.north, .xbox): return "Y"
        case (.north, .playstation): return "△"
        case (.north, .nintendo): return "X"

        case (.leftShoulder, .playstation): return "L1"
        case (.leftShoulder, .nintendo): return "L"
        case (.leftShoulder, .xbox): return "LB"

        case (.rightShoulder, .playstation): return "R1"
        case (.rightShoulder, .nintendo): return "R"
        case (.rightShoulder, .xbox): return "RB"

        case (.select, .playstation): return "Share"
        case (.select, .nintendo): return "−"
        case (.select, .xbox): return "Back"

        case (.start, .playstation): return "Opt"
        case (.start, .nintendo): return "+"
        case (.start, .xbox): return "Start"

        case (.leftStick, .playstation): return "L3"
        case (.leftStick, _): return "LS"
        case (.rightStick, .playstation): return "R3"
        case (.rightStick, _): return "RS"

        case (.guideButton, .playstation): return "PS"
        case (.guideButton, .nintendo): return "Home"
        case (.guideButton, .xbox): return "Guide"

        case (.dpadUp, _): return "↑"
        case (.dpadDown, _): return "↓"
        case (.dpadLeft, _): return "←"
        case (.dpadRight, _): return "→"
        }
    }
}

extension PadPacket {
    mutating func set(_ button: Button, _ pressed: Bool) {
        let bit = UInt16(1) << UInt16(button.rawValue)
        if pressed { buttons |= bit } else { buttons &= ~bit }
    }

    func isPressed(_ button: Button) -> Bool {
        buttons & (UInt16(1) << UInt16(button.rawValue)) != 0
    }

    /// `seq` and `keepalive` are supplied at send time so the same state can be
    /// re-sent as a heartbeat without being mistaken for new input.
    func encoded(seq: UInt32, keepalive: Bool) -> Data {
        var out = Data(capacity: Self.size)
        out.appendLE(Self.magic)
        out.append(Self.version)
        out.append(keepalive ? 1 : 0)
        out.appendLE(seq)
        out.appendLE(buttons)
        out.appendLE(lx)
        out.appendLE(ly)
        out.appendLE(rx)
        out.appendLE(ry)
        out.append(lt)
        out.append(rt)
        return out
    }
}

extension PadPacket {
    struct Decoded {
        let packet: PadPacket
        let seq: UInt32
        let keepalive: Bool
    }

    /// Inverse of `encoded`. Returns nil for anything that is not a well-formed
    /// v1 frame — length, magic and version are all checked, because a UDP
    /// listener will be handed whatever happens to arrive on the port.
    static func decode(_ data: Data) -> Decoded? {
        guard data.count == size else { return nil }
        let b = [UInt8](data)

        func u16(_ i: Int) -> UInt16 { UInt16(b[i]) | UInt16(b[i + 1]) << 8 }
        func i16(_ i: Int) -> Int16 { Int16(bitPattern: u16(i)) }
        func u32(_ i: Int) -> UInt32 {
            UInt32(b[i]) | UInt32(b[i + 1]) << 8 | UInt32(b[i + 2]) << 16 | UInt32(b[i + 3]) << 24
        }

        guard u16(0) == magic, b[2] == version else { return nil }

        var packet = PadPacket()
        packet.buttons = u16(8)
        packet.lx = i16(10)
        packet.ly = i16(12)
        packet.rx = i16(14)
        packet.ry = i16(16)
        packet.lt = b[18]
        packet.rt = b[19]

        return Decoded(packet: packet, seq: u32(4), keepalive: b[3] & 1 != 0)
    }

    /// GameController reports sticks as -1...1 with +Y up, and XInput expects
    /// +Y up too, so both axes pass through unflipped.
    init(_ pad: GCExtendedGamepad) {
        self.init()

        func axis(_ v: Float) -> Int16 {
            Int16((max(-1, min(1, v)) * 32767).rounded())
        }
        func trigger(_ v: Float) -> UInt8 {
            UInt8((max(0, min(1, v)) * 255).rounded())
        }

        lx = axis(pad.leftThumbstick.xAxis.value)
        ly = axis(pad.leftThumbstick.yAxis.value)
        rx = axis(pad.rightThumbstick.xAxis.value)
        ry = axis(pad.rightThumbstick.yAxis.value)
        lt = trigger(pad.leftTrigger.value)
        rt = trigger(pad.rightTrigger.value)

        set(.south, pad.buttonA.isPressed)
        set(.east, pad.buttonB.isPressed)
        set(.west, pad.buttonX.isPressed)
        set(.north, pad.buttonY.isPressed)
        set(.leftShoulder, pad.leftShoulder.isPressed)
        set(.rightShoulder, pad.rightShoulder.isPressed)
        set(.dpadUp, pad.dpad.up.isPressed)
        set(.dpadDown, pad.dpad.down.isPressed)
        set(.dpadLeft, pad.dpad.left.isPressed)
        set(.dpadRight, pad.dpad.right.isPressed)

        // These four are optional on the protocol and nil on some pads.
        set(.start, pad.buttonMenu.isPressed)
        set(.select, pad.buttonOptions?.isPressed ?? false)
        set(.guideButton, pad.buttonHome?.isPressed ?? false)
        set(.leftStick, pad.leftThumbstickButton?.isPressed ?? false)
        set(.rightStick, pad.rightThumbstickButton?.isPressed ?? false)
    }
}

extension PadPacket {
    /// Fallback for controllers with no sticks or triggers — a SNES-style
    /// 8BitDo, for instance. The d-pad carries movement, which is why the macOS
    /// receiver maps the d-pad to WASD as well as the left stick.
    init(_ pad: GCMicroGamepad) {
        self.init()
        set(.dpadUp, pad.dpad.up.isPressed)
        set(.dpadDown, pad.dpad.down.isPressed)
        set(.dpadLeft, pad.dpad.left.isPressed)
        set(.dpadRight, pad.dpad.right.isPressed)
        set(.south, pad.buttonA.isPressed)
        set(.west, pad.buttonX.isPressed)
        set(.start, pad.buttonMenu.isPressed)
    }
}

private extension Data {
    mutating func appendLE<T: FixedWidthInteger>(_ value: T) {
        var le = value.littleEndian
        Swift.withUnsafeBytes(of: &le) { append(contentsOf: $0) }
    }
}
