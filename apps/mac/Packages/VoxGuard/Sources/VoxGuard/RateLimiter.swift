import Foundation

/// Safety brake (PRD §4.5): at most `limit` actions in any `window` (default 8 per second).
public struct RateLimiter: Sendable {
    public let limit: Int
    public let window: Duration
    private var stamps: [ContinuousClock.Instant] = []

    public init(limit: Int = 8, window: Duration = .seconds(1)) {
        self.limit = max(1, limit)
        self.window = window
    }

    /// Records an action at `now` if allowed; returns false (and records nothing) when over the limit.
    public mutating func allow(at now: ContinuousClock.Instant = .now) -> Bool {
        stamps.removeAll { now - $0 >= window }
        guard stamps.count < limit else { return false }
        stamps.append(now)
        return true
    }
}
