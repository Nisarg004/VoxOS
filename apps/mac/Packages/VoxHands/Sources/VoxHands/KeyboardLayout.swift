import Carbon.HIToolbox
import CoreGraphics
import Foundation

/// Which physical key types a character on the user's current keyboard layout (ADR-0030, MIGRATE A9).
///
/// Virtual key codes are positions, not letters: on AZERTY the key at ANSI "a" (code 0) types "q", so sending
/// code 0 for `cmd+a` would press cmd+q. `KeyMap` asks this table first for one-character keys (letters, digits,
/// punctuation) and falls back to ANSI positions only for characters the layout has no key for. Named keys
/// (return, tab, arrows, f-keys …) are the same on every layout.
public struct KeyboardLayout: Sendable, Equatable {
    public struct Key: Sendable, Equatable {
        public var code: CGKeyCode
        /// Shift is needed to type the character (e.g. digits on AZERTY).
        public var shift: Bool
    }

    public let id: String
    public let keys: [Character: Key]

    public init(id: String, keys: [Character: Key]) {
        self.id = id
        self.keys = keys
    }

    public func key(for c: Character) -> Key? { keys[c] }

    // MARK: Current layout

    private static let cache = Cache()

    /// The layout in use now (cached per input source). Nil when macOS gives no Unicode layout data (some input
    /// methods): callers then use ANSI positions.
    public static func current() -> KeyboardLayout? {
        guard let source = TISCopyCurrentKeyboardLayoutInputSource()?.takeRetainedValue() else { return nil }
        let id = property(source, kTISPropertyInputSourceID) as String? ?? "?"
        if let hit = cache.get(id) { return hit }
        guard let raw = TISGetInputSourceProperty(source, kTISPropertyUnicodeKeyLayoutData) else { return nil }
        let data = Unmanaged<CFData>.fromOpaque(raw).takeUnretainedValue() as Data
        let layout = data.withUnsafeBytes { buf -> KeyboardLayout? in
            guard let base = buf.baseAddress?.assumingMemoryBound(to: UCKeyboardLayout.self) else { return nil }
            return build(id: id) { code, shift in translate(base, code: code, shift: shift) }
        }
        if let layout { cache.put(layout) }
        return layout
    }

    /// Builds the table from a translator (code, shift) → typed string. Unshifted keys win over shifted ones, and
    /// among equals the lowest code wins, so the table is deterministic. Keypad codes are skipped: shortcuts name
    /// the main keyboard's keys.
    static func build(id: String, translate: (CGKeyCode, Bool) -> String?) -> KeyboardLayout {
        var keys: [Character: Key] = [:]
        for shift in [false, true] {
            for code in CGKeyCode(0)..<CGKeyCode(128) where !keypad.contains(code) {
                guard let s = translate(code, shift), s.count == 1, let c = s.lowercased().first,
                    !c.isWhitespace, !c.isNewline, c.unicodeScalars.allSatisfy({ $0.value >= 0x20 })
                else { continue }
                if keys[c] == nil { keys[c] = Key(code: code, shift: shift) }
            }
        }
        return KeyboardLayout(id: id, keys: keys)
    }

    /// Numeric keypad and other keys that type characters but are not what a shortcut means.
    static let keypad: Set<CGKeyCode> = [65, 67, 69, 71, 75, 76, 78, 81, 82, 83, 84, 85, 86, 87, 88, 89, 91, 92]

    private static func translate(_ layout: UnsafePointer<UCKeyboardLayout>, code: CGKeyCode, shift: Bool) -> String? {
        var dead: UInt32 = 0
        var chars = [UniChar](repeating: 0, count: 4)
        var length = 0
        let modifiers: UInt32 = shift ? UInt32(shiftKey >> 8) & 0xFF : 0
        let status = UCKeyTranslate(
            layout, code, UInt16(kUCKeyActionDisplay), modifiers, UInt32(LMGetKbdType()),
            OptionBits(kUCKeyTranslateNoDeadKeysBit), &dead, chars.count, &length, &chars)
        guard status == noErr, length > 0 else { return nil }
        return String(utf16CodeUnits: chars, count: length)
    }

    private static func property(_ source: TISInputSource, _ key: CFString) -> String? {
        guard let raw = TISGetInputSourceProperty(source, key) else { return nil }
        return Unmanaged<CFString>.fromOpaque(raw).takeUnretainedValue() as String
    }

    private final class Cache: @unchecked Sendable {
        private let lock = NSLock()
        private var layout: KeyboardLayout?
        func get(_ id: String) -> KeyboardLayout? { lock.withLock { layout?.id == id ? layout : nil } }
        func put(_ l: KeyboardLayout) { lock.withLock { layout = l } }
    }
}
