import Foundation
import VoxCore

/// Our own synthesized input carries this value in `eventSourceUserData`, so takeover detection can tell it
/// from the user's (physical events have pid 0 and no user data; other processes' events have their pid).
public let voxosEventMagic: Int64 = 0x564F_5853  // "VOXS"

/// Why the guard stopped the run. Maps 1:1 onto `user.interrupt.reason`.
public enum StopReason: String, Sendable, Equatable {
    case esc
    case stopButton = "stop_button"
    case takeover
    case screenLocked = "screen_locked"
    case rateLimit = "rate_limit"
    /// Push-to-talk pressed during a run (the spoken words decide stop / pause / resume).
    case voice

    public var interrupt: InterruptReason {
        switch self {
        case .esc: .esc
        case .stopButton: .stopButton
        case .takeover: .takeover
        case .screenLocked: .screenLocked
        case .rateLimit: .rateLimit
        case .voice: .voice
        }
    }
}

/// Run state shared by the guard and the hands. Thread-safe; the guard trips it from event monitors on the main
/// thread, the hands read it from their actor.
///
/// - `armed`: a run is active (from the first `act.preview` until `task.update` done/failed/cancelled, or 10 s
///   without actions). Takeover is only detected while armed: the user's normal mouse use is not a takeover.
/// - `paused`: set by a stop (Esc, Stop button, takeover, screen lock). While paused every `act.execute` is
///   refused with `paused`. Only the brain clears it, by sending `task.update` with status running/planning
///   (i.e. after the user said to continue).
public final class GuardState: @unchecked Sendable {
    public struct Stop: Sendable, Equatable {
        public let reason: StopReason
        /// When the triggering input happened (event timestamp) or was noticed.
        public let at: ContinuousClock.Instant
    }

    private let lock = NSLock()
    private var _paused: Stop?
    private var _armedUntil: ContinuousClock.Instant?
    private var observers: [@Sendable (Stop) -> Void] = []
    public static let armWindow: Duration = .seconds(10)

    public init(mode: ActingMode = .background, driveAllowed: Bool = false) {
        _driveAllowed = driveAllowed
        _mode = Self.effective(mode, driveAllowed: driveAllowed)
    }

    // MARK: Acting mode (ADR-0030)

    private var _mode: ActingMode
    private var _driveAllowed: Bool
    private var modeObservers: [@Sendable (ActingMode, Bool) -> Void] = []

    /// How VoxOS may act now. The executor enforces it on every action, whatever the brain sends.
    public var mode: ActingMode { lock.withLock { _mode } }
    public var driveAllowed: Bool { lock.withLock { _driveAllowed } }

    /// Dry-run and Guide show steps and never act.
    public var showOnly: Bool { Self.isShowOnly(mode) }
    public static func isShowOnly(_ m: ActingMode) -> Bool { m == .dryRun || m == .guide }

    /// Drive needs the user's opt-in; without it Drive falls back to Background.
    static func effective(_ m: ActingMode, driveAllowed: Bool) -> ActingMode {
        m == .drive && !driveAllowed ? .background : m
    }

    /// Sets the mode (and the Drive opt-in). Returns the mode now in force. Switching into a show-only mode
    /// mid-run also stops the run, so nothing in flight keeps acting.
    @discardableResult
    public func setMode(_ m: ActingMode, driveAllowed: Bool? = nil) -> ActingMode {
        let (now, was, allowed, changed, callbacks):
            (ActingMode, ActingMode, Bool, Bool, [@Sendable (ActingMode, Bool) -> Void]) = lock.withLock {
                if let driveAllowed { _driveAllowed = driveAllowed }
                let was = _mode
                let next = Self.effective(m, driveAllowed: _driveAllowed)
                let changed = next != _mode || driveAllowed != nil
                _mode = next
                return (next, was, _driveAllowed, changed, modeObservers)
            }
        if changed {
            // Only a run that may act is stopped; switching between Dry-run and Guide stops nothing.
            if Self.isShowOnly(now), !Self.isShowOnly(was), isArmed() { trip(.stopButton) }
            for cb in callbacks { cb(now, allowed) }
        }
        return now
    }

    /// Called (on the setting thread) after every mode or Drive opt-in change.
    public func onModeChange(_ observer: @escaping @Sendable (ActingMode, Bool) -> Void) {
        lock.withLock { modeObservers.append(observer) }
    }

    public var paused: Stop? { lock.withLock { _paused } }

    public func isArmed(at now: ContinuousClock.Instant = .now) -> Bool {
        lock.withLock { _armedUntil.map { now < $0 } ?? false }
    }

    /// Called on every preview/execute: keeps the run armed for `armWindow`.
    public func arm(at now: ContinuousClock.Instant = .now) {
        lock.withLock { _armedUntil = max(_armedUntil ?? now, now + Self.armWindow) }
    }

    /// A task is running (`task.update` running/planning): armed until `disarm()`.
    public func armUntilDisarmed() { lock.withLock { _armedUntil = .now + .seconds(86_400) } }

    /// The brain says a task is running or planning: clear a pause and arm takeover detection, except in
    /// Dry-run and Guide (ADR-0030), where the user moves the mouse while being shown.
    public func taskRunning() {
        resume()
        if !showOnly { armUntilDisarmed() }
    }

    public func disarm() {
        lock.withLock {
            _armedUntil = nil
            _hold = nil
        }
    }

    /// Brain said the task (re)started: clear a pause.
    public func resume() { lock.withLock { _paused = nil } }

    /// A new command given at `commandAt` (the fast path, ADR-0025): clears a pause only if it happened *before*
    /// the command — a stale stop from an earlier run. A kill switch, stop, takeover or lock at or after that
    /// moment stays: the user stopped after asking. Returns whether the guard is free to act.
    @discardableResult
    public func resume(ifStoppedBefore commandAt: ContinuousClock.Instant) -> Bool {
        lock.withLock {
            guard let p = _paused else { return true }
            guard p.at < commandAt else { return false }
            _paused = nil
            return true
        }
    }

    /// Registers a callback run (synchronously, on the tripping thread) on every stop.
    public func onStop(_ observer: @escaping @Sendable (Stop) -> Void) {
        lock.withLock { observers.append(observer) }
    }

    // MARK: Hold (ADR-0010)

    /// A soft stop: the user started speaking during a run (hands-free). Unlike a pause, a hold doesn't
    /// cancel anything and isn't refused: the next `act.execute` waits until the brain releases the hold
    /// (not a control phrase) or turns it into a pause (stop/pause phrase). A hold that is never resolved
    /// becomes a pause after `maxHold` (safe direction).
    public struct Hold: Sendable, Equatable {
        public let utteranceID: String
        public let at: ContinuousClock.Instant
    }

    private var _hold: Hold?
    public static let maxHold: Duration = .seconds(6)

    public var hold: Hold? { lock.withLock { _hold } }

    /// Starts a hold (only while armed and not paused). Returns false if none was started.
    @discardableResult
    public func startHold(utteranceID: String, at: ContinuousClock.Instant = .now) -> Bool {
        lock.withLock {
            guard _paused == nil, _armedUntil.map({ at < $0 }) ?? false else { return false }
            if _hold == nil { _hold = Hold(utteranceID: utteranceID, at: at) }
            return true
        }
    }

    /// Ends the hold (any utterance id, or only the given one).
    public func releaseHold(utteranceID: String? = nil) {
        lock.withLock {
            if utteranceID == nil || _hold?.utteranceID == utteranceID { _hold = nil }
        }
    }

    /// Waits while a hold is on. Returns when it is released or the run is paused; a hold older than
    /// `maxHold` trips a pause (reason voice).
    public func waitWhileHeld(poll: Duration = .milliseconds(10)) async {
        while let h = hold, paused == nil {
            if ContinuousClock.now - h.at >= Self.maxHold {
                trip(.voice)
                return
            }
            try? await Task.sleep(for: poll)
            if Task.isCancelled { return }
        }
    }

    /// Stops the run. Returns false if already paused (the first reason wins).
    @discardableResult
    public func trip(_ reason: StopReason, at: ContinuousClock.Instant = .now) -> Bool {
        let (stop, callbacks): (Stop?, [@Sendable (Stop) -> Void]) = lock.withLock {
            _hold = nil
            guard _paused == nil else { return (nil, []) }
            let s = Stop(reason: reason, at: at)
            _paused = s
            _armedUntil = nil
            return (s, observers)
        }
        guard let stop else { return false }
        for cb in callbacks { cb(stop) }
        return true
    }
}
