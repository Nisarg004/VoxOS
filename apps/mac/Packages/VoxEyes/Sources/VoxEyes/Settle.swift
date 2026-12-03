import Foundation
import VoxCore

/// The settle rule (PRD §4.2 rule 6): the UI has settled when no relevant AX notification arrived for
/// `quiet` (150 ms), or after `maxWait` (2 s) at the latest. Pure state machine; `AXSettleObserver` feeds it.
public struct SettleTracker: Sendable {
    public static let defaultQuiet: Duration = .milliseconds(150)
    public static let defaultMaxWait: Duration = .seconds(2)

    public let quiet: Duration
    public let maxWait: Duration
    public let start: ContinuousClock.Instant
    public private(set) var lastEvent: ContinuousClock.Instant
    public private(set) var notifications = 0

    public init(
        start: ContinuousClock.Instant, quiet: Duration = SettleTracker.defaultQuiet,
        maxWait: Duration = SettleTracker.defaultMaxWait
    ) {
        self.start = start
        self.quiet = quiet
        self.maxWait = maxWait
        lastEvent = start
    }

    public mutating func note(at instant: ContinuousClock.Instant) {
        notifications += 1
        if instant > lastEvent { lastEvent = instant }
    }

    /// `.quiet` or `.timeout` once settled; nil while still waiting.
    public func evaluate(at now: ContinuousClock.Instant) -> SettleOutcome? {
        if now - lastEvent >= quiet { return .quiet }
        if now - start >= maxWait { return .timeout }
        return nil
    }

    /// When `evaluate` can next change its answer.
    public func nextDeadline() -> ContinuousClock.Instant {
        min(lastEvent + quiet, start + maxWait)
    }
}
