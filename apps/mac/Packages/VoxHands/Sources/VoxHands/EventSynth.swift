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

    /// What a real mouse event does to the user's pointer (ADR-0030). Both go through the HID stream: on macOS 27
    /// a mouse click posted to a process (`postToPid`, with or without the window fields) never reached a SwiftUI
    /// button in our live probe, so there is no pointer-free click. `returning` (Background mode) puts the pointer
    /// straight back where the user left it; `stays` (Drive mode) leaves it at the target, like a person's hand.
    /// Most actions never get here: they go through Accessibility, which doesn't touch the pointer at all.
    public enum MouseRoute: Equatable, Sendable {
        case returning
        case stays

        /// Telemetry suffix for `act.result.method`: `_returned` when the pointer was put back.
        public var methodSuffix: String { self == .returning ? "_returned" : "" }
    }

    static func post(_ e: CGEvent) { tag(e).post(tap: .cghidEventTap) }

    /// Where the user's pointer is now (global top-left points).
    public static func pointer() -> CGPoint? { CGEvent(source: nil)?.location }

    /// Puts the pointer back after a `returning` click, once the click's events are on their way.
    static func putBack(_ home: CGPoint?) {
        guard let home else { return }
        usleep(15_000)
        CGWarpMouseCursorPosition(home)
        CGAssociateMouseAndMouseCursorPosition(1)  // no input freeze after the warp
    }

    /// A private source whose events aren't held back right after the user's own input.
    static func source() -> CGEventSource? {
        let s = CGEventSource(stateID: .privateState)
        s?.localEventsSuppressionInterval = 0
        return s
    }

    /// Mouse click at a global top-left point.
    public static func click(at p: CGPoint, button: CGMouseButton = .left, count: Int = 1, route: MouseRoute) {
        let (downType, upType): (CGEventType, CGEventType) =
            switch button {
            case .right: (.rightMouseDown, .rightMouseUp)
            case .center: (.otherMouseDown, .otherMouseUp)
            default: (.leftMouseDown, .leftMouseUp)
            }
        let src = source()
        let home = route == .returning ? pointer() : nil
        defer { putBack(home) }
        if let move = CGEvent(
            mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: button)
        {
            post(move)
        }
        for n in 1...max(1, count) {
            guard
                let down = CGEvent(
                    mouseEventSource: src, mouseType: downType, mouseCursorPosition: p, mouseButton: button),
                let up = CGEvent(mouseEventSource: src, mouseType: upType, mouseCursorPosition: p, mouseButton: button)
            else { return }
            down.setIntegerValueField(.mouseEventClickState, value: Int64(n))
            up.setIntegerValueField(.mouseEventClickState, value: Int64(n))
            post(down)
            post(up)
        }
    }

    /// Scroll wheel at a point (lines; positive = up/left).
    public static func scroll(at p: CGPoint, dy: Int32, dx: Int32, route: MouseRoute) {
        let src = source()
        let home = route == .returning ? pointer() : nil
        defer { putBack(home) }
        if let move = CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left)
        {
            post(move)
        }
        guard
            let e = CGEvent(
                scrollWheelEvent2Source: src, units: .line, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0)
        else { return }
        e.location = p
        post(e)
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
