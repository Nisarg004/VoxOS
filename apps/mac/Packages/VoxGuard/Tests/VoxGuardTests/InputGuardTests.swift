import AppKit
import Testing

@testable import VoxGuard

/// Input on VoxOS's own windows (Mission Control, trust cards) is using VoxOS, not taking over the target app:
/// only the kill key counts there (ADR-0012).
@MainActor
@Suite struct InputGuardOwnWindowTests {
    func key(_ code: UInt16) -> NSEvent {
        NSEvent.keyEvent(
            with: .keyDown, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
            windowNumber: 0, context: nil, characters: "", charactersIgnoringModifiers: "", isARepeat: false,
            keyCode: code)!
    }

    func click() -> NSEvent {
        NSEvent.mouseEvent(
            with: .leftMouseDown, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
            windowNumber: 0, context: nil, eventNumber: 1, clickCount: 1, pressure: 1)!
    }

    @Test func clicksOnOwnWindowsAreNotATakeover() {
        let s = GuardState()
        let g = InputGuard(state: s)
        s.arm()
        g.handle(click(), ownWindow: true)
        g.handle(key(0), ownWindow: true)
        #expect(s.paused == nil)
        g.handle(click())
        #expect(s.paused?.reason == .takeover)
    }

    @Test func killKeyStopsEvenOnOwnWindows() {
        let s = GuardState()
        let g = InputGuard(state: s)
        s.arm()
        g.handle(key(InputGuard.escKeyCode), ownWindow: true)
        #expect(s.paused?.reason == .esc)
    }
}
