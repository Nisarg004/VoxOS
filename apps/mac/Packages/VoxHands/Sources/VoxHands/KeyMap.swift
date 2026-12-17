import CoreGraphics
import Foundation

/// `key_combo` names → virtual key codes (on the current layout, `KeyboardLayout`; ANSI positions as fallback) and modifier flags. Names are lowercase:
/// modifiers `cmd`, `shift`, `alt`/`option`, `ctrl`/`control`, `fn`; keys `a`–`z`, `0`–`9`, `return`/`enter`,
/// `tab`, `space`, `delete`/`backspace`, `forward_delete`, `escape`/`esc`, arrows `up`/`down`/`left`/`right`,
/// `home`, `end`, `pageup`, `pagedown`, `f1`–`f12`, and punctuation `- = [ ] \ ; ' , . / \``.
public enum KeyMap {
    public struct Combo: Equatable, Sendable {
        public var keyCode: CGKeyCode
        public var flags: CGEventFlags
    }

    public enum ParseError: Error, Equatable {
        case unknownKey(String)
        case noKey
        case twoKeys
    }

    static let modifiers: [String: CGEventFlags] = [
        "cmd": .maskCommand, "command": .maskCommand, "shift": .maskShift, "alt": .maskAlternate,
        "option": .maskAlternate, "opt": .maskAlternate, "ctrl": .maskControl, "control": .maskControl,
        "fn": .maskSecondaryFn,
    ]

    static let keys: [String: CGKeyCode] = {
        var k: [String: CGKeyCode] = [
            "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
            "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
            "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
            "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
            ".": 47, "`": 50, "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51,
            "escape": 53, "esc": 53, "forward_delete": 117, "home": 115, "end": 119, "pageup": 116,
            "pagedown": 121, "left": 123, "right": 124, "down": 125, "up": 126,
        ]
        let f: [CGKeyCode] = [122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111]
        for (i, code) in f.enumerated() { k["f\(i + 1)"] = code }
        return k
    }()

    /// Parses a combo for the user's current keyboard layout (ADR-0030): one-character keys go to the key that
    /// types that character on this layout (with Shift when the layout needs it), else to the ANSI position.
    public static func parse(_ names: [String]) throws -> Combo {
        try parse(names, layout: KeyboardLayout.current())
    }

    public static func parse(_ names: [String], layout: KeyboardLayout?) throws -> Combo {
        var flags: CGEventFlags = []
        var key: CGKeyCode?
        for raw in names {
            let name = raw.lowercased()
            if let m = modifiers[name] {
                flags.insert(m)
            } else if name.count == 1, let c = name.first, let k = layout?.key(for: c) {
                if key != nil { throw ParseError.twoKeys }
                key = k.code
                if k.shift { flags.insert(.maskShift) }
            } else if let code = keys[name] {
                if key != nil { throw ParseError.twoKeys }
                key = code
            } else {
                throw ParseError.unknownKey(raw)
            }
        }
        guard let key else { throw ParseError.noKey }
        return Combo(keyCode: key, flags: flags)
    }
}
