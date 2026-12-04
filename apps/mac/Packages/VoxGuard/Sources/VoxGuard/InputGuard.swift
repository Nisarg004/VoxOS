import AppKit
import Foundation

/// Kill switch and user-takeover detection (PRD §4.5), in Swift so they work even if the brain hangs.
///
/// Uses NSEvent global + local monitors (Accessibility is enough; the listen-only CGEventTap that needs Input
/// Monitoring is a later opt-in). Esc always trips `.esc` while a run is armed or an action is in flight.
/// Any other mouse/keyboard input that we did not synthesize trips `.takeover` while armed.
@MainActor
public final class InputGuard {
    public static let escKeyCode: UInt16 = 53

    private let state: GuardState
    /// The kill key (PRD §4.5: Esc, configurable).
    public let killKeyCode: UInt16
    private var monitors: [Any] = []
    private var lockObserver: (any NSObjectProtocol)?
    /// Mouse moves smaller than this (points, accumulated per event) are ignored as sensor noise.
    public var moveThreshold: CGFloat = 2

    public init(state: GuardState, killKeyCode: UInt16 = InputGuard.escKeyCode) {
        self.state = state
        self.killKeyCode = killKeyCode
    }

    public var isRunning: Bool { !monitors.isEmpty }

    public func start() {
        guard monitors.isEmpty else { return }
        let mask: NSEvent.EventTypeMask = [
            .keyDown, .leftMouseDown, .rightMouseDown, .otherMouseDown, .mouseMoved, .leftMouseDragged,
            .scrollWheel,
        ]
        if let global = NSEvent.addGlobalMonitorForEvents(
            matching: mask,
            handler: { [weak self] event in
                MainActor.assumeIsolated { self?.handle(event) }
            })
        {
            monitors.append(global)
        }
        if let local = NSEvent.addLocalMonitorForEvents(
            matching: mask,
            handler: { [weak self] event in
                MainActor.assumeIsolated { self?.handle(event, ownWindow: true) }
                return event
            })
        {
            monitors.append(local)
        }
        let state = state
        lockObserver = DistributedNotificationCenter.default().addObserver(
            forName: NSNotification.Name("com.apple.screenIsLocked"), object: nil, queue: .main
        ) { _ in
            state.trip(.screenLocked)
        }
    }

    public func stop() {
        for m in monitors { NSEvent.removeMonitor(m) }
        monitors.removeAll()
        if let lockObserver { DistributedNotificationCenter.default().removeObserver(lockObserver) }
        lockObserver = nil
    }

    /// Exposed for tests. `ownWindow`: the event went to one of VoxOS's own windows (Mission Control, a trust
    /// card, the Console). Using VoxOS is not taking over the target app, so there only the kill key counts
    /// (ADR-0012); the Stop / Pause buttons trip the guard themselves.
    public func handle(_ event: NSEvent, ownWindow: Bool = false) {
        // Stop time = when the input happened (event timestamp, seconds since boot), so latency measurements
        // include delivery delay.
        let age = max(0, ProcessInfo.processInfo.systemUptime - event.timestamp)
        let now = ContinuousClock.now - .seconds(min(age, 1))
        guard state.isArmed() else { return }
        if let cg = event.cgEvent, cg.getIntegerValueField(.eventSourceUserData) == voxosEventMagic { return }
        if event.type == .keyDown, event.keyCode == killKeyCode {
            state.trip(.esc, at: now)
            return
        }
        if ownWindow { return }
        if event.type == .mouseMoved || event.type == .leftMouseDragged {
            if abs(event.deltaX) + abs(event.deltaY) < moveThreshold { return }
        }
        if debug {
            let cg = event.cgEvent
            let pid = cg?.getIntegerValueField(.eventSourceUnixProcessID) ?? -1
            let msg =
                "InputGuard takeover: type=\(event.type.rawValue) dx=\(event.deltaX) dy=\(event.deltaY) pid=\(pid) "
                + "loc=\(NSEvent.mouseLocation) window=\(event.windowNumber)\n"
            FileHandle.standardError.write(Data(msg.utf8))
        }
        state.trip(.takeover, at: now)
    }

    private let debug = ProcessInfo.processInfo.environment["VOXOS_DEBUG_GUARD"] == "1"
}
