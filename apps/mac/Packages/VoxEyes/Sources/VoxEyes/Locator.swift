import CryptoKit
import Foundation
import VoxCore

/// Matches `ElementQuery`s (PRD §5.2 conditions, §7.3 re-location) against a flattened, compressed tree.
/// All given criteria must hold. Only visible elements match ("exists" means on screen).
public enum Locator {
    /// A match score (higher is better), or nil if `n` doesn't satisfy `q`.
    public static func score(_ q: ElementQuery, _ n: FlatNode) -> Double? {
        guard n.isVisible else { return nil }
        let texts = visibleTexts(n).map { $0.lowercased() }
        var score = 1.0
        if let role = q.role, role != n.node.role { return nil }
        if let subrole = q.subrole, subrole != n.node.subrole { return nil }
        if let title = q.title?.lowercased(), !texts.contains(title) { return nil }
        if let part = q.titleContains?.lowercased(), !texts.contains(where: { $0.contains(part) }) { return nil }
        if let part = q.labelContains?.lowercased(), n.label?.lowercased().contains(part) != true { return nil }
        if let fp = q.fingerprint {
            guard let s = fingerprintScore(fp, n) else { return nil }
            score += s
        }
        return score
    }

    /// Title and label; for text-bearing elements (static text keeps its text in AXValue) the value too.
    static func visibleTexts(_ n: FlatNode) -> [String] {
        var out = [n.title, n.label].compactMap { $0 }
        if AXRoles.textBearing.contains(n.node.role), let v = n.value { out.append(v) }
        return out
    }

    static func fingerprintScore(_ fp: Fingerprint, _ n: FlatNode) -> Double? {
        var score = 0.0
        if let id = fp.identifier {
            guard id == n.identifier else { return nil }
            score += 10
        }
        if let role = fp.role {
            guard role == n.node.role else { return nil }
            score += 1
        }
        if let subrole = fp.subrole, subrole != n.node.subrole { score -= 0.5 }
        let texts = visibleTexts(n)
        if fp.identifier == nil {
            // Without an identifier the visible text must agree.
            if let title = fp.title, !texts.contains(title) { return nil }
            if let label = fp.label, !texts.contains(label) { return nil }
        }
        if fp.title != nil || fp.label != nil { score += 1 }
        if let path = fp.path, path == n.path { score += 2 }
        for t in fp.nearText ?? [] where n.nearbyText.contains(t) { score += 0.5 }
        // A fingerprint with nothing usable matches nothing.
        return score > 0 ? score : nil
    }

    /// Index of the best match in `nodes` and the number of matches.
    public static func locate(_ q: ElementQuery, in nodes: [FlatNode]) -> (best: Int?, count: Int) {
        var best: (index: Int, score: Double)?
        var count = 0
        for (i, n) in nodes.enumerated() {
            guard let s = score(q, n) else { continue }
            count += 1
            if s > (best?.score ?? -.infinity) { best = (i, s) }
        }
        return (best?.index, count)
    }
}

/// Candidate ids are derived from the path fingerprint, so the same element in the same state gets the same id
/// in every perception, whatever the goal (act.execute names a candidate by id + state hash).
public enum CandidateID {
    public static func make(path: String, length: Int = 6) -> String {
        let digest = SHA256.hash(data: Data(path.utf8))
        return "c" + digest.prefix((length + 1) / 2).map { String(format: "%02x", $0) }.joined().prefix(length)
    }
}

extension PerceiveRequest {
    /// Convenience with defaults (the generated memberwise init has every field).
    public init(
        scope: PerceiveScope, bundleID: String? = nil, goal: String? = nil, textBearing: Bool? = nil,
        max: Int? = nil, settle: Bool? = nil, region: Rect? = nil, locate: [ElementQuery]? = nil
    ) {
        self.init(
            bundleID: bundleID, goal: goal, includeTextBearing: textBearing, locate: locate, maxCandidates: max,
            region: region, scope: scope, settle: settle)
    }
}

extension ElementQuery {
    public init(identifier: String, role: String? = nil) {
        self.init(
            candidateID: nil,
            fingerprint: Fingerprint(
                dom: nil, identifier: identifier, label: nil, nearText: nil, path: nil, role: role, subrole: nil,
                title: nil),
            labelContains: nil, role: nil, subrole: nil, title: nil, titleContains: nil)
    }
}
