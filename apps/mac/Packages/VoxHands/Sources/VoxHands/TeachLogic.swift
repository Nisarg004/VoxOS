import CoreGraphics
import Foundation
import VoxCore
import VoxEyes

/// The pure part of the teach recorder (ADR-0016): which element a click hit, what changed after an action,
/// and what a key press means. No AX or event calls here, so it is unit-tested on synthetic trees.
public enum TeachLogic {
    /// At most this many appeared elements / texts per event.
    static let maxAppeared = 8
    static let maxText = 120

    /// The element a click at `p` hit: the deepest visible actionable element whose frame holds the point (a
    /// button's label text is inside the button, a row's cell inside the row); else the deepest visible element.
    public static func hit(_ p: CGPoint, in flat: [FlatNode]) -> Int? {
        var best: (i: Int, depth: Int)?
        var fallback: (i: Int, depth: Int)?
        for (i, n) in flat.enumerated() {
            guard let f = n.visibleFrame, f.contains(p) else { continue }
            if AXRoles.actionable.contains(n.node.role) {
                if n.depth >= (best?.depth ?? -1) { best = (i, n.depth) }
            } else if n.node.role != AXRoles.window, n.depth >= (fallback?.depth ?? -1) {
                fallback = (i, n.depth)
            }
        }
        return best?.i ?? fallback?.i
    }

    /// One element of the AX hit-test chain at input time (the element under the pointer, then its ancestors).
    public struct HitLink: Equatable, Sendable {
        public var role: String
        public var identifier: String?
        public var title: String?
        public var frame: CGRect?
        public init(role: String, identifier: String? = nil, title: String? = nil, frame: CGRect? = nil) {
            self.role = role
            self.identifier = identifier
            self.title = title
            self.frame = frame
        }
    }

    /// The clicked element: the first link of the live hit chain (deepest first) that is an actionable element
    /// of the read, matched by identifier, else by role + frame. Nil when the read doesn't have it (it may be
    /// stale): the caller then falls back to geometry and marks the target unchecked.
    public static func hit(chain: [HitLink], in flat: [FlatNode]) -> Int? {
        for link in chain where AXRoles.actionable.contains(link.role) {
            if let id = link.identifier,
                let i = flat.firstIndex(where: { $0.identifier == id && $0.node.role == link.role && $0.isVisible })
            {
                return i
            }
            if let f = link.frame,
                let i = flat.firstIndex(where: { n in
                    n.node.role == link.role && n.isVisible
                        && (n.node.frame.map {
                            abs($0.minX - f.minX) < 1.5 && abs($0.minY - f.minY) < 1.5
                                && abs($0.width - f.width) < 1.5 && abs($0.height - f.height) < 1.5
                        } ?? false)
                })
            {
                return i
            }
        }
        return nil
    }

    /// The focused text input in a tree (the field the user is typing into).
    public static func focusedInput(in flat: [FlatNode]) -> Int? {
        flat.lastIndex { $0.node.focused && AXRoles.textInputs.contains($0.node.role) && $0.isVisible }
    }

    /// The same element in another read of the app: same identifier (when it has one), else same path + role.
    public static func find(_ n: FlatNode, in flat: [FlatNode]) -> FlatNode? {
        if let id = n.identifier, let m = flat.first(where: { $0.identifier == id && $0.node.role == n.node.role }) {
            return m
        }
        return flat.first { $0.path == n.path && $0.node.role == n.node.role }
    }

    /// The fingerprint a skill step stores for `n` (the Perceiver's own, so replay re-locates it the same way).
    public static func fingerprint(_ n: FlatNode) -> Fingerprint { Fingerprint(candidate: n) }

    /// The value a recorded event may carry for `n`: never a secure field's.
    public static func value(_ n: FlatNode) -> String? { n.node.isSecure ? nil : n.value }

    static func key(_ n: FlatNode) -> String {
        if let id = n.identifier { return "id:\(id)|\(n.node.role)" }
        return "path:\(n.path)|\(n.node.role)"
    }

    static func texts(_ flat: [FlatNode]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for n in flat where n.isVisible && AXRoles.textBearing.contains(n.node.role) && !n.node.isSecure {
            guard let t = Compressor.displayText(n), t.count <= maxText, seen.insert(t).inserted else { continue }
            out.append(t)
        }
        return out
    }

    /// What changed between two reads, as a `teach.event`'s after-state.
    public static func after(
        before: [FlatNode], after: [FlatNode], target: FlatNode?, stateHash: String?, windowTitle: String?,
        settle: String?
    ) -> TeachAfter {
        let beforeKeys = Set(before.filter(\.isVisible).map(key))
        var withID: [Fingerprint] = []
        var other: [Fingerprint] = []
        for n in after where n.isVisible && !beforeKeys.contains(key(n)) {
            let role = n.node.role
            guard AXRoles.actionable.contains(role) || AXRoles.textBearing.contains(role) else { continue }
            let fp = Fingerprint(
                dom: nil, identifier: n.identifier, label: n.label, nearText: nil, path: n.path, role: role,
                subrole: n.node.subrole, title: n.title ?? (AXRoles.textBearing.contains(role) ? n.value : nil))
            if n.identifier != nil {
                withID.append(fp)
            } else if fp.title != nil || fp.label != nil {
                other.append(fp)
            }
        }
        let beforeTexts = Set(texts(before))
        let afterTexts = texts(after)
        let afterSet = Set(afterTexts)
        let appearedText = afterTexts.filter { !beforeTexts.contains($0) }
        let disappearedText = texts(before).filter { !afterSet.contains($0) }
        let now = target.flatMap { find($0, in: after) }
        return TeachAfter(
            appeared: Array((withID + other).prefix(maxAppeared)),
            appearedText: Array(appearedText.prefix(maxAppeared)),
            disappearedText: Array(disappearedText.prefix(maxAppeared)),
            settle: settle,
            stateHash: stateHash,
            targetPresent: target == nil ? nil : (now?.isVisible ?? false),
            targetValue: now.flatMap(value),
            windowTitle: windowTitle)
    }

    // MARK: Keys

    public enum KeyMeaning: Equatable {
        /// Changes the text of the focused field (letters, delete, paste…): part of a `set_value`.
        case typing
        /// Moves the focus between fields: dropped (replay targets fields by fingerprint).
        case focusMove
        /// A key with its own effect (Return, Escape, arrows outside text, ⌘S…): a `key_combo`.
        case combo([String])
        /// Modifier-only or unknown: ignored.
        case ignore
    }

    static let editingKeys: Set<String> = ["delete", "forward_delete", "left", "right", "home", "end"]
    static let editingCombos: Set<String> = ["a", "v", "x", "z"]

    /// `names`: the key's name and modifiers (KeyMap names); `printable`: it types a character.
    public static func meaning(names: [String], printable: Bool, inTextField: Bool) -> KeyMeaning {
        let mods = Set(names.filter { ["cmd", "ctrl", "alt", "shift"].contains($0) })
        guard let key = names.last(where: { !["cmd", "ctrl", "alt", "shift"].contains($0) }) else { return .ignore }
        if key == "tab", mods.subtracting(["shift"]).isEmpty { return .focusMove }
        if inTextField {
            if printable, mods.isDisjoint(with: ["cmd", "ctrl"]) { return .typing }
            if editingKeys.contains(key), mods.isDisjoint(with: ["cmd", "ctrl"]) { return .typing }
            if mods == ["cmd"] || mods == ["cmd", "shift"], editingCombos.contains(key) { return .typing }
        } else if printable, mods.isDisjoint(with: ["cmd", "ctrl"]) {
            return .combo(names)  // a letter outside a text field is a shortcut in that app (type-to-select…)
        }
        return .combo(names)
    }

    /// KeyMap names for a key code + flags, modifiers first (e.g. ["cmd", "s"]).
    public static func names(keyCode: CGKeyCode, flags: CGEventFlags) -> [String]? {
        guard let key = KeyMap.name(for: keyCode) else { return nil }
        var out: [String] = []
        if flags.contains(.maskCommand) { out.append("cmd") }
        if flags.contains(.maskControl) { out.append("ctrl") }
        if flags.contains(.maskAlternate) { out.append("alt") }
        if flags.contains(.maskShift) { out.append("shift") }
        return out + [key]
    }
}

extension KeyMap {
    /// The canonical name of a key code (the first spelling `parse` accepts), or nil for unknown keys.
    public static func name(for code: CGKeyCode) -> String? {
        let preferred = [
            "return", "tab", "space", "delete", "escape", "forward_delete", "home", "end", "pageup", "pagedown",
            "left", "right", "down", "up",
        ]
        if let p = preferred.first(where: { keys[$0] == code }) { return p }
        return keys.filter { $0.value == code }.map(\.key).min()
    }
}
