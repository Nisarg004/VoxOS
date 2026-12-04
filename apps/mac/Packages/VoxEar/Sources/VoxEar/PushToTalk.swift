import Carbon.HIToolbox
import Foundation

/// Global push-to-talk hotkey (PRD §6.1, default ⌥Space): hold to speak, release to end.
///
/// A Carbon hot key: the system delivers both press and release, consumes the key (it never reaches the
/// frontmost app) and needs no Accessibility or Input Monitoring grant. Events arrive on the main thread.
@MainActor
public final class PushToTalk {
    public var onPress: (() -> Void)?
    public var onRelease: (() -> Void)?
    public private(set) var isDown = false

    private var hotKey: EventHotKeyRef?
    private var handler: EventHandlerRef?

    public init() {}

    /// Parses "option+space", "cmd+shift+k"… into (Carbon modifiers, virtual key code).
    public static func parse(_ spec: String) -> (modifiers: UInt32, keyCode: UInt32)? {
        var mods: UInt32 = 0
        var key: UInt32?
        for part in spec.lowercased().split(separator: "+").map({ $0.trimmingCharacters(in: .whitespaces) }) {
            switch part {
            case "option", "opt", "alt": mods |= UInt32(optionKey)
            case "cmd", "command": mods |= UInt32(cmdKey)
            case "ctrl", "control": mods |= UInt32(controlKey)
            case "shift": mods |= UInt32(shiftKey)
            case "space": key = UInt32(kVK_Space)
            case "f19": key = UInt32(kVK_F19)
            case "f18": key = UInt32(kVK_F18)
            case "return", "enter": key = UInt32(kVK_Return)
            default:
                if part.count == 1, let c = part.unicodeScalars.first, let code = letterCodes[Character(c)] {
                    key = code
                } else {
                    return nil
                }
            }
        }
        guard let key else { return nil }
        return (mods, key)
    }

    private static let letterCodes: [Character: UInt32] = [
        "a": UInt32(kVK_ANSI_A), "b": UInt32(kVK_ANSI_B), "c": UInt32(kVK_ANSI_C), "d": UInt32(kVK_ANSI_D),
        "e": UInt32(kVK_ANSI_E), "f": UInt32(kVK_ANSI_F), "g": UInt32(kVK_ANSI_G), "h": UInt32(kVK_ANSI_H),
        "i": UInt32(kVK_ANSI_I), "j": UInt32(kVK_ANSI_J), "k": UInt32(kVK_ANSI_K), "l": UInt32(kVK_ANSI_L),
        "m": UInt32(kVK_ANSI_M), "n": UInt32(kVK_ANSI_N), "o": UInt32(kVK_ANSI_O), "p": UInt32(kVK_ANSI_P),
        "q": UInt32(kVK_ANSI_Q), "r": UInt32(kVK_ANSI_R), "s": UInt32(kVK_ANSI_S), "t": UInt32(kVK_ANSI_T),
        "u": UInt32(kVK_ANSI_U), "v": UInt32(kVK_ANSI_V), "w": UInt32(kVK_ANSI_W), "x": UInt32(kVK_ANSI_X),
        "y": UInt32(kVK_ANSI_Y), "z": UInt32(kVK_ANSI_Z),
    ]

    /// Registers the hotkey. False if the spec is invalid or another app already owns the combination.
    @discardableResult
    public func register(_ spec: String = "option+space") -> Bool {
        unregister()
        guard let (mods, code) = Self.parse(spec) else { return false }
        var types = [
            EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
            EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased)),
        ]
        let me = Unmanaged.passUnretained(self).toOpaque()
        let status = InstallEventHandler(
            GetApplicationEventTarget(),
            { _, event, userData -> OSStatus in
                guard let event, let userData else { return OSStatus(eventNotHandledErr) }
                let kind = GetEventKind(event)
                let ptt = Unmanaged<PushToTalk>.fromOpaque(userData).takeUnretainedValue()
                MainActor.assumeIsolated {
                    if kind == UInt32(kEventHotKeyPressed) { ptt.pressed() } else { ptt.released() }
                }
                return noErr
            },
            types.count, &types, me, &handler)
        guard status == noErr else { return false }
        let id = EventHotKeyID(signature: OSType(0x564F_5850), id: 1)  // "VOXP"
        let reg = RegisterEventHotKey(code, mods, id, GetApplicationEventTarget(), 0, &hotKey)
        if reg != noErr {
            unregister()
            return false
        }
        return true
    }

    public func unregister() {
        if let hotKey { UnregisterEventHotKey(hotKey) }
        if let handler { RemoveEventHandler(handler) }
        hotKey = nil
        handler = nil
        isDown = false
    }

    private func pressed() {
        guard !isDown else { return }  // ignore key repeat
        isDown = true
        onPress?()
    }

    private func released() {
        guard isDown else { return }
        isDown = false
        onRelease?()
    }
}
