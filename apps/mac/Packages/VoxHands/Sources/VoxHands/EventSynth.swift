import AppKit
import CoreGraphics
import Foundation
import VoxGuard

/// Synthesized input. Every event is tagged with `voxosEventMagic` so the takeover detector ignores it.
/// Keyboard events go to the target process (`postToPid`), never to whatever app the user has frontmost.
public enum EventSynth {
    static func tag(_ e: CGEvent) -> CGEvent {
        e.setIntegerValueField(.eventSourceUserData, value: voxosEventMagic)
        return e
    }

    public static func key(_ combo: KeyMap.Combo, pid: pid_t) {
        let src = CGEventSource(stateID: .privateState)
        guard let down = CGEvent(keyboardEventSource: src, virtualKey: combo.keyCode, keyDown: true),
            let up = CGEvent(keyboardEventSource: src, virtualKey: combo.keyCode, keyDown: false)
        else { return }
        down.flags = combo.flags
        up.flags = combo.flags
        tag(down).postToPid(pid)
        tag(up).postToPid(pid)
    }

    /// Types one chunk of text as unicode keyboard events (ASCII only: callers paste anything else).
    public static func type(_ text: String, pid: pid_t) {
        let src = CGEventSource(stateID: .privateState)
        let utf16 = Array(text.utf16)
        guard let down = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: true),
            let up = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: false)
        else { return }
        down.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: utf16)
        up.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: utf16)
        tag(down).postToPid(pid)
        tag(up).postToPid(pid)
    }

    /// Mouse click at a global top-left point (HID level: it moves the pointer).
    public static func click(at p: CGPoint, button: CGMouseButton = .left, count: Int = 1) {
        let (downType, upType): (CGEventType, CGEventType) =
            switch button {
            case .right: (.rightMouseDown, .rightMouseUp)
            case .center: (.otherMouseDown, .otherMouseUp)
            default: (.leftMouseDown, .leftMouseUp)
            }
        let src = CGEventSource(stateID: .privateState)
        if let move = CGEvent(
            mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: button)
        {
            tag(move).post(tap: .cghidEventTap)
        }
        for n in 1...max(1, count) {
            guard
                let down = CGEvent(
                    mouseEventSource: src, mouseType: downType, mouseCursorPosition: p, mouseButton: button),
                let up = CGEvent(mouseEventSource: src, mouseType: upType, mouseCursorPosition: p, mouseButton: button)
            else { return }
            down.setIntegerValueField(.mouseEventClickState, value: Int64(n))
            up.setIntegerValueField(.mouseEventClickState, value: Int64(n))
            tag(down).post(tap: .cghidEventTap)
            tag(up).post(tap: .cghidEventTap)
        }
    }

    /// Scroll wheel at a point (lines; positive = up/left).
    public static func scroll(at p: CGPoint, dy: Int32, dx: Int32) {
        let src = CGEventSource(stateID: .privateState)
        if let move = CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left)
        {
            tag(move).post(tap: .cghidEventTap)
        }
        guard
            let e = CGEvent(
                scrollWheelEvent2Source: src, units: .line, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0)
        else { return }
        e.location = p
        tag(e).post(tap: .cghidEventTap)
    }
}

/// Saves and restores the whole pasteboard (every item, every type) around a safe paste (PRD §4.4).
public struct ClipboardSnapshot: Sendable {
    let items: [[String: Data]]

    @MainActor
    public static func take(_ pb: NSPasteboard = .general) -> ClipboardSnapshot {
        let items = (pb.pasteboardItems ?? []).map { item in
            var out: [String: Data] = [:]
            for t in item.types { if let d = item.data(forType: t) { out[t.rawValue] = d } }
            return out
        }
        return ClipboardSnapshot(items: items)
    }

    @MainActor
    public func restore(_ pb: NSPasteboard = .general) {
        pb.clearContents()
        let restored = items.map { dict -> NSPasteboardItem in
            let item = NSPasteboardItem()
            for (t, d) in dict { item.setData(d, forType: NSPasteboard.PasteboardType(t)) }
            return item
        }
        if !restored.isEmpty { pb.writeObjects(restored) }
    }

    @MainActor
    public static func setString(_ s: String, _ pb: NSPasteboard = .general) {
        pb.clearContents()
        pb.setString(s, forType: .string)
    }

    @MainActor
    public static func string(_ pb: NSPasteboard = .general) -> String? { pb.string(forType: .string) }
}
