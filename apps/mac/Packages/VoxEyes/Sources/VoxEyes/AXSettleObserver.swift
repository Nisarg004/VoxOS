import ApplicationServices
import Foundation
import VoxCore

/// Notifications that mean "the UI is still changing" (PRD §4.2 rule 6).
public enum SettleNotifications {
    public static let all: [String] = [
        kAXFocusedUIElementChangedNotification, kAXValueChangedNotification, kAXWindowCreatedNotification,
        kAXLayoutChangedNotification, kAXUIElementDestroyedNotification, kAXTitleChangedNotification,
        kAXSelectedChildrenChangedNotification, kAXSelectedRowsChangedNotification, kAXRowCountChangedNotification,
        kAXCreatedNotification, kAXFocusedWindowChangedNotification, kAXMainWindowChangedNotification,
        kAXMenuOpenedNotification, kAXMenuClosedNotification, kAXSheetCreatedNotification, kAXResizedNotification,
        kAXMovedNotification,
    ]
}

/// A thread with its own run loop for AXObserver sources, so settle works without the main run loop (tests,
/// the headless `--attach-brain` mode) and never waits on the UI thread.
final class AXObserverThread: Thread, @unchecked Sendable {
    static let shared: AXObserverThread = {
        let t = AXObserverThread()
        t.name = "voxos.ax-observer"
        t.qualityOfService = .userInteractive
        t.start()
        t.ready.wait()
        return t
    }()

    private let ready = DispatchSemaphore(value: 0)
    private(set) var runLoop: CFRunLoop!

    override func main() {
        runLoop = CFRunLoopGetCurrent()
        // A source keeps the run loop alive while no observer is attached.
        var context = CFRunLoopSourceContext()
        let keepAlive = CFRunLoopSourceCreate(nil, 0, &context)
        CFRunLoopAddSource(runLoop, keepAlive, .defaultMode)
        ready.signal()
        CFRunLoopRun()
    }

    /// Runs `block` on the observer thread and waits for it.
    func sync<T>(_ block: @escaping () -> T) -> T {
        let done = DispatchSemaphore(value: 0)
        nonisolated(unsafe) var result: T?
        CFRunLoopPerformBlock(runLoop, CFRunLoopMode.defaultMode.rawValue) {
            result = block()
            done.signal()
        }
        CFRunLoopWakeUp(runLoop)
        done.wait()
        return result!
    }
}

/// Waits until an app's UI settles, fed by AXObserver notifications.
public final class AXSettleObserver: @unchecked Sendable {
    private final class Box: @unchecked Sendable {
        let lock = NSLock()
        var tracker: SettleTracker
        init(_ tracker: SettleTracker) { self.tracker = tracker }
        func note() {
            lock.lock()
            tracker.note(at: .now)
            lock.unlock()
        }
        func snapshot() -> SettleTracker {
            lock.lock()
            defer { lock.unlock() }
            return tracker
        }
    }

    public init() {}

    /// Returns when `pid`'s UI has been quiet for `quiet`, or after `maxWait`.
    /// If no observer can be attached (app gone, AX not trusted) it waits the quiet period and reports it.
    public func waitForSettle(
        pid: pid_t, quiet: Duration = SettleTracker.defaultQuiet, maxWait: Duration = SettleTracker.defaultMaxWait
    ) async -> SettleInfo {
        let start = ContinuousClock.now
        let box = Box(SettleTracker(start: start, quiet: quiet, maxWait: maxWait))
        let refcon = Unmanaged.passRetained(box)
        let thread = AXObserverThread.shared
        let observer: AXObserver? = thread.sync {
            var obs: AXObserver?
            let callback: AXObserverCallback = { _, _, _, refcon in
                guard let refcon else { return }
                Unmanaged<Box>.fromOpaque(refcon).takeUnretainedValue().note()
            }
            guard AXObserverCreate(pid, callback, &obs) == .success, let obs else { return nil }
            let app = AXUIElementCreateApplication(pid)
            var attached = 0
            for name in SettleNotifications.all
            where AXObserverAddNotification(obs, app, name as CFString, refcon.toOpaque()) == .success {
                attached += 1
            }
            guard attached > 0 else { return nil }
            CFRunLoopAddSource(thread.runLoop, AXObserverGetRunLoopSource(obs), .defaultMode)
            return obs
        }

        var outcome: SettleOutcome
        while true {
            let tracker = box.snapshot()
            if let result = tracker.evaluate(at: .now) {
                outcome = result
                break
            }
            let wait = max(tracker.nextDeadline() - .now, .milliseconds(5))
            try? await Task.sleep(for: min(wait, .milliseconds(25)))
            if Task.isCancelled {
                outcome = .timeout
                break
            }
        }

        if let observer {
            thread.sync {
                CFRunLoopRemoveSource(thread.runLoop, AXObserverGetRunLoopSource(observer), .defaultMode)
                let app = AXUIElementCreateApplication(pid)
                for name in SettleNotifications.all { AXObserverRemoveNotification(observer, app, name as CFString) }
            }
        }
        refcon.release()
        let tracker = box.snapshot()
        let waited = (ContinuousClock.now - start).milliseconds
        return SettleInfo(notifications: tracker.notifications, outcome: outcome, waitedMS: waited)
    }
}

/// Calls back on every AX value change in one app (teach recorder, ADR-0016: typing is seen as the focused
/// field's value changing, which also covers paste, dictation and autocomplete).
public final class AXValueWatcher: @unchecked Sendable {
    private final class Box: @unchecked Sendable {
        let onChange: @Sendable (AXUIElement) -> Void
        init(_ onChange: @escaping @Sendable (AXUIElement) -> Void) { self.onChange = onChange }
    }

    private let pid: pid_t
    private var observer: AXObserver?
    private var refcon: Unmanaged<Box>?
    private static let notifications = [kAXValueChangedNotification]

    /// `onChange` runs on the AX observer thread; hop to your own actor from it.
    public init?(pid: pid_t, onChange: @escaping @Sendable (AXUIElement) -> Void) {
        self.pid = pid
        let box = Unmanaged.passRetained(Box(onChange))
        let thread = AXObserverThread.shared
        let obs: AXObserver? = thread.sync {
            var obs: AXObserver?
            let callback: AXObserverCallback = { _, element, _, refcon in
                guard let refcon else { return }
                Unmanaged<Box>.fromOpaque(refcon).takeUnretainedValue().onChange(element)
            }
            guard AXObserverCreate(pid, callback, &obs) == .success, let obs else { return nil }
            let app = AXUIElementCreateApplication(pid)
            var attached = 0
            for name in Self.notifications
            where AXObserverAddNotification(obs, app, name as CFString, box.toOpaque()) == .success {
                attached += 1
            }
            guard attached > 0 else { return nil }
            CFRunLoopAddSource(thread.runLoop, AXObserverGetRunLoopSource(obs), .defaultMode)
            return obs
        }
        guard let obs else {
            box.release()
            return nil
        }
        observer = obs
        refcon = box
    }

    public func stop() {
        guard let observer else { return }
        let pid = pid
        let thread = AXObserverThread.shared
        thread.sync {
            CFRunLoopRemoveSource(thread.runLoop, AXObserverGetRunLoopSource(observer), .defaultMode)
            let app = AXUIElementCreateApplication(pid)
            for name in Self.notifications { AXObserverRemoveNotification(observer, app, name as CFString) }
        }
        self.observer = nil
        refcon?.release()
        refcon = nil
    }

    deinit { stop() }
}

/// Calls back on chosen AX notifications from one app (the fast path's menu-command verification, ADR-0025): a
/// change caused by the action proves it ran. Observing starts in `init`, so subscribe before acting.
public final class AXEventWatcher: @unchecked Sendable {
    private final class Box: @unchecked Sendable {
        let onEvent: @Sendable (String) -> Void
        init(_ onEvent: @escaping @Sendable (String) -> Void) { self.onEvent = onEvent }
    }

    public static let changes: [String] = [
        kAXFocusedWindowChangedNotification, kAXMainWindowChangedNotification, kAXWindowCreatedNotification,
        kAXTitleChangedNotification, kAXValueChangedNotification, kAXFocusedUIElementChangedNotification,
        kAXUIElementDestroyedNotification, kAXSelectedChildrenChangedNotification, kAXWindowMiniaturizedNotification,
        kAXWindowDeminiaturizedNotification, kAXResizedNotification, kAXSheetCreatedNotification,
        kAXCreatedNotification,
    ]

    private let pid: pid_t
    private let names: [String]
    private var observer: AXObserver?
    private var refcon: Unmanaged<Box>?

    /// `onEvent` runs on the AX observer thread with the notification's name.
    public init?(
        pid: pid_t, notifications: [String] = AXEventWatcher.changes, onEvent: @escaping @Sendable (String) -> Void
    ) {
        self.pid = pid
        names = notifications
        let box = Unmanaged.passRetained(Box(onEvent))
        let thread = AXObserverThread.shared
        let obs: AXObserver? = thread.sync {
            var obs: AXObserver?
            let callback: AXObserverCallback = { _, _, name, refcon in
                guard let refcon else { return }
                Unmanaged<Box>.fromOpaque(refcon).takeUnretainedValue().onEvent(name as String)
            }
            guard AXObserverCreate(pid, callback, &obs) == .success, let obs else { return nil }
            let app = AXUIElementCreateApplication(pid)
            var attached = 0
            for name in notifications
            where AXObserverAddNotification(obs, app, name as CFString, box.toOpaque()) == .success {
                attached += 1
            }
            guard attached > 0 else { return nil }
            CFRunLoopAddSource(thread.runLoop, AXObserverGetRunLoopSource(obs), .defaultMode)
            return obs
        }
        guard let obs else {
            box.release()
            return nil
        }
        observer = obs
        refcon = box
    }

    public func stop() {
        guard let observer else { return }
        let pid = pid
        let names = names
        let thread = AXObserverThread.shared
        thread.sync {
            CFRunLoopRemoveSource(thread.runLoop, AXObserverGetRunLoopSource(observer), .defaultMode)
            let app = AXUIElementCreateApplication(pid)
            for name in names { AXObserverRemoveNotification(observer, app, name as CFString) }
        }
        self.observer = nil
        refcon?.release()
        refcon = nil
    }

    deinit { stop() }
}
