import Foundation
import os

/// Fans values out to any number of `AsyncStream` subscribers.
public final class Broadcaster<Element: Sendable>: Sendable {
    private let continuations = OSAllocatedUnfairLock(initialState: [UUID: AsyncStream<Element>.Continuation]())

    public init() {}

    /// A new stream; it first receives `initial` (if any), then every later value.
    public func subscribe(initial: Element? = nil) -> AsyncStream<Element> {
        let (stream, continuation) = AsyncStream<Element>.makeStream(bufferingPolicy: .bufferingNewest(256))
        let id = UUID()
        if let initial { continuation.yield(initial) }
        continuation.onTermination = { [weak self] _ in
            self?.continuations.withLock { _ = $0.removeValue(forKey: id) }
        }
        continuations.withLock { $0[id] = continuation }
        return stream
    }

    public func yield(_ value: Element) {
        for continuation in continuations.withLock({ Array($0.values) }) {
            continuation.yield(value)
        }
    }

    public func finish() {
        for continuation in continuations.withLock({ Array($0.values) }) {
            continuation.finish()
        }
    }
}

/// p50/p95/max over a set of latency samples (nearest-rank percentiles).
public struct LatencyStats: Codable, Equatable, Sendable {
    public let n: Int
    public let p50Ms: Double
    public let p95Ms: Double
    public let maxMs: Double

    enum CodingKeys: String, CodingKey {
        case n
        case p50Ms = "p50_ms"
        case p95Ms = "p95_ms"
        case maxMs = "max_ms"
    }

    public init?(samplesMs: [Double]) {
        guard !samplesMs.isEmpty else { return nil }
        let sorted = samplesMs.sorted()
        func percentile(_ p: Double) -> Double {
            let rank = Int((p / 100 * Double(sorted.count)).rounded(.up))
            return sorted[min(max(rank, 1), sorted.count) - 1]
        }
        n = sorted.count
        p50Ms = percentile(50)
        p95Ms = percentile(95)
        maxMs = sorted[sorted.count - 1]
    }
}

extension Duration {
    /// The duration in (fractional) milliseconds.
    public var milliseconds: Double {
        let parts = components
        return Double(parts.seconds) * 1000 + Double(parts.attoseconds) / 1e15
    }
}
