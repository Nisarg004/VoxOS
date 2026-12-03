import Foundation
import VoxCore

/// Recent perceptions by state hash, so `act.execute {candidate_id, state_hash}` can be resolved to the live
/// element it was decided on (PRD §4.2 rule 5). Perceptions of the same state merge their candidates (ids are
/// derived from the path, so they agree).
public final class SnapshotStore: @unchecked Sendable {
    public struct Entry: Sendable {
        public var app: AppInfo
        public var nodes: [String: FlatNode]
        public var elementHashes: [String: String]
        public var stored: ContinuousClock.Instant
    }

    private let lock = NSLock()
    private var entries: [String: Entry] = [:]
    private let capacity: Int

    public init(capacity: Int = 16) { self.capacity = capacity }

    public func put(_ s: PerceptionSnapshot) {
        lock.withLock {
            let hash = s.result.stateHash
            var e =
                entries[hash]
                ?? Entry(app: s.result.app, nodes: [:], elementHashes: [:], stored: .now)
            e.nodes.merge(s.candidates) { _, new in new }
            e.elementHashes.merge(s.candidateHashes) { _, new in new }
            e.stored = .now
            entries[hash] = e
            if entries.count > capacity, let oldest = entries.min(by: { $0.value.stored < $1.value.stored })?.key {
                entries.removeValue(forKey: oldest)
            }
        }
    }

    public func entry(_ stateHash: String) -> Entry? { lock.withLock { entries[stateHash] } }

    public func clear() { lock.withLock { entries.removeAll() } }
}
