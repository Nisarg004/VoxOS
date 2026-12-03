// Test helper: posts input the way a person would (HID level, no VoxOS tag), from a separate process.
//   swift scripts/inject_input.swift key <keycode>     # key down + up (e.g. 80 = F19)
//   swift scripts/inject_input.swift nudge [points]    # move the pointer right by N points (default 6) and back
// Used by brain/tests/test_guard_live.py to measure the kill switch and takeover latencies.
import CoreGraphics
import Foundation

let args = CommandLine.arguments.dropFirst()
switch args.first {
case "key":
    guard let code = args.dropFirst().first.flatMap(UInt16.init) else { exit(2) }
    let src = CGEventSource(stateID: .hidSystemState)
    CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: true)?.post(tap: .cghidEventTap)
    usleep(20_000)
    CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: false)?.post(tap: .cghidEventTap)
case "nudge":
    let dx = args.dropFirst().first.flatMap(Double.init) ?? 6
    let at = CGEvent(source: nil)?.location ?? .zero
    // Physical mice report relative motion; set the delta fields like one does.
    func move(to p: CGPoint, delta: Double) {
        let e = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left)
        e?.setIntegerValueField(.mouseEventDeltaX, value: Int64(delta))
        e?.post(tap: .cghidEventTap)
    }
    move(to: CGPoint(x: at.x + dx, y: at.y), delta: dx)
    usleep(150_000)
    move(to: at, delta: -dx)
default:
    FileHandle.standardError.write(Data("usage: inject_input.swift key <code> | nudge [points]\n".utf8))
    exit(2)
}
// Stay alive briefly: events from a process that exits right after posting can be dropped by the window server.
usleep(100_000)
