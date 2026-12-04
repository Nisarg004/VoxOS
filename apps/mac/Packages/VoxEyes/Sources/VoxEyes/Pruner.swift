import CoreGraphics
import Foundation

/// The pruning pipeline of PRD §4.2 rule 3:
/// visible → enabled → actionable role (or text-bearing for reading steps) → score against the step goal
/// (lexical + spatial hints) → top N → stable order.
///
/// Embedding similarity (also named in rule 3) needs the embeddings provider from Phase 2 (S5); until then the
/// score is lexical + spatial only.
public struct Pruner: Sendable {
    /// Default (and the most a decision model sees, PRD §3.2).
    public static let maxCandidates = 15
    /// The most a request may ask for: the planner's view of the screen (ADR-0008).
    public static let planningMaxCandidates = 60

    public var includeTextBearing: Bool
    public var maxCandidates: Int

    public init(includeTextBearing: Bool = false, maxCandidates: Int = Pruner.maxCandidates) {
        self.includeTextBearing = includeTextBearing
        self.maxCandidates = max(1, min(maxCandidates, Pruner.planningMaxCandidates))
    }

    public struct Scored: Sendable {
        public var node: FlatNode
        public var score: Double
        /// Index in document order (stable tie-break).
        public var order: Int
    }

    public struct Output: Sendable {
        /// Kept candidates, best first.
        public var kept: [Scored]
        /// Visible nodes that passed the role and enabled filters (before the top-N cut).
        public var eligibleCount: Int
    }

    /// Whether a visible node can be a candidate at all.
    public func isEligible(_ n: FlatNode) -> Bool {
        guard n.isVisible else { return false }
        let role = n.node.role
        if AXRoles.actionable.contains(role) {
            return n.node.enabled
        }
        if includeTextBearing, AXRoles.textBearing.contains(role) {
            return Compressor.displayText(n) != nil
        }
        return false
    }

    /// `nodes` must be compressed (`Compressor.compress`) and carry nearby text (`NearbyText.fill`).
    /// `pinned` (indices into `nodes`, e.g. re-located elements) are always kept, first, whatever their role.
    public func prune(_ nodes: [FlatNode], goal: String?, window: CGRect?, pinned: [Int] = []) -> Output {
        let query = GoalQuery(goal ?? "")
        let anchor = query.relation.flatMap { relation in
            Anchor.find(relation.anchor, in: nodes).map { (relation.kind, $0) }
        }
        var scored: [Scored] = []
        for (order, n) in nodes.enumerated() where isEligible(n) {
            // An anchor ("below Period") is a landmark, not the target.
            if let (_, anchorNode) = anchor, anchorNode.path == n.path { continue }
            var score = Lexical.score(query: query.terms, node: n)
            if let frame = n.visibleFrame {
                if let window { score += Spatial.absoluteBonus(query.positions, frame: frame, window: window) }
                if let (kind, anchorNode) = anchor, let anchorFrame = anchorNode.visibleFrame {
                    score += Spatial.relativeBonus(kind, frame: frame, anchor: anchorFrame)
                }
            }
            if n.node.focused { score += 0.01 }
            scored.append(Scored(node: n, score: score, order: order))
        }
        let eligible = scored.count
        scored.sort { a, b in
            if a.score != b.score { return a.score > b.score }
            return a.order < b.order
        }
        var pins: [Scored] = []
        for i in pinned where !pins.contains(where: { $0.order == i }) {
            pins.append(Scored(node: nodes[i], score: .infinity, order: i))
        }
        pins = Array(pins.prefix(maxCandidates))
        let rest = scored.filter { s in !pins.contains { $0.order == s.order } }
        var kept = pins + rest.prefix(maxCandidates - pins.count)
        // The focused element is always reported (focused_candidate_id), even when it scored low.
        if !kept.contains(where: { $0.node.node.focused }), kept.count > pins.count,
            let focused = rest.dropFirst(maxCandidates - pins.count).first(where: { $0.node.node.focused })
        {
            kept[kept.count - 1] = focused
        }
        return Output(kept: kept, eligibleCount: eligible)
    }
}

/// Nearby text (PRD §4.2 `nearby_text[]`): the label left of or above a control, plus its section title.
public enum NearbyText {
    public static func fill(_ nodes: inout [FlatNode]) {
        let texts: [(frame: CGRect, text: String)] = nodes.compactMap { n in
            guard n.node.role == "AXStaticText" || n.node.role == "AXHeading", let frame = n.visibleFrame,
                let text = Compressor.clean(n.node.value ?? n.node.title ?? n.node.label, limit: 60)
            else { return nil }
            return (frame, text)
        }
        for i in nodes.indices {
            guard AXRoles.actionable.contains(nodes[i].node.role), let frame = nodes[i].visibleFrame else { continue }
            let own = Set([nodes[i].title, nodes[i].label, nodes[i].value].compactMap { $0 })
            var found: [(distance: CGFloat, text: String)] = []
            for t in texts where !own.contains(t.text) {
                if let d = distance(from: t.frame, to: frame) { found.append((d, t.text)) }
            }
            found.sort { $0.distance < $1.distance }
            var out: [String] = []
            for item in found where !out.contains(item.text) {
                out.append(item.text)
                if out.count == Compressor.maxNearby - 1 { break }
            }
            if let section = nodes[i].sectionTitle, !out.contains(section), !own.contains(section) {
                out.append(section)
            }
            nodes[i].nearbyText = out
        }
    }

    /// Distance from a label to a control when the label is left of it on the same line (≤ 300 pt) or above it
    /// with horizontal overlap (≤ 60 pt). Otherwise nil.
    static func distance(from label: CGRect, to control: CGRect) -> CGFloat? {
        let verticalOverlap = min(label.maxY, control.maxY) - max(label.minY, control.minY)
        if verticalOverlap > min(label.height, control.height) * 0.5 {
            let gap = control.minX - label.maxX
            if gap >= -2, gap <= 300 { return max(gap, 0) }
        }
        let horizontalOverlap = min(label.maxX, control.maxX) - max(label.minX, control.minX)
        if horizontalOverlap > 0 {
            let gap = control.minY - label.maxY
            if gap >= -2, gap <= 60 { return max(gap, 0) + 10 }  // prefer same-line labels
        }
        return nil
    }
}

// MARK: - Goal parsing

/// A step goal split into lexical terms, absolute position hints and one relative hint.
public struct GoalQuery: Sendable, Equatable {
    public enum Position: String, Sendable { case top, bottom, left, right }
    public enum RelationKind: String, Sendable { case below, above, leftOf, rightOf, near }
    public struct Relation: Sendable, Equatable {
        public var kind: RelationKind
        public var anchor: [String]
    }

    public var terms: [String]
    public var positions: Set<Position>
    public var relation: Relation?

    private static let relationPhrases: [(String, RelationKind)] = [
        ("to the right of", .rightOf), ("to the left of", .leftOf), ("right of", .rightOf), ("left of", .leftOf),
        ("next to", .near), ("beside", .near), ("near", .near), ("below", .below), ("under", .below),
        ("beneath", .below), ("underneath", .below), ("above", .above), ("over", .above),
    ]

    public init(_ goal: String) {
        var words = Lexical.tokenize(goal)
        var relation: Relation?
        // First relation phrase wins; everything after it (up to a filler word) is the anchor.
        search: for (phrase, kind) in Self.relationPhrases {
            let p = phrase.split(separator: " ").map(String.init)
            guard words.count > p.count else { continue }
            for start in 0...(words.count - p.count) where Array(words[start..<start + p.count]) == p {
                let anchor = words[(start + p.count)...].filter { !Lexical.stopwords.contains($0) }
                if !anchor.isEmpty {
                    relation = Relation(kind: kind, anchor: Array(anchor))
                    words = Array(words[..<start])
                    break search
                }
            }
        }
        var positions: Set<Position> = []
        var terms: [String] = []
        for w in words {
            switch w {
            case "top", "upper": positions.insert(.top)
            case "bottom", "lower": positions.insert(.bottom)
            case "left", "leftmost": positions.insert(.left)
            case "right", "rightmost": positions.insert(.right)
            case "corner": break
            default: terms.append(w)
            }
        }
        self.terms = terms
        self.positions = positions
        self.relation = relation
    }
}

// MARK: - Scoring

/// Token-overlap similarity between the goal and a node's text.
public enum Lexical {
    /// Ignored entirely.
    public static let stopwords: Set<String> = [
        "the", "a", "an", "to", "on", "in", "of", "and", "or", "for", "with", "into", "at", "my", "this", "that",
        "it", "is", "please", "then", "from", "by", "as", "its",
    ]
    /// Action verbs and widget nouns: weak evidence (weight 0.25).
    public static let weak: Set<String> = [
        "click", "press", "tap", "hit", "open", "select", "choose", "pick", "enter", "type", "set", "fill", "write",
        "button", "field", "box", "menu", "item", "link", "tab", "checkbox", "toggle", "switch", "row", "option",
        "go", "show", "find",
    ]

    public static func tokenize(_ text: String) -> [String] {
        text.lowercased()
            .split(whereSeparator: { !($0.isLetter || $0.isNumber) })
            .map(String.init)
    }

    static func weight(_ term: String) -> Double {
        if stopwords.contains(term) { return 0 }
        return weak.contains(term) ? 0.25 : 1
    }

    static func matches(_ a: String, _ b: String) -> Bool {
        if a == b { return true }
        let (short, long) = a.count <= b.count ? (a, b) : (b, a)
        return short.count >= 4 && long.hasPrefix(short)
    }

    /// Similarity in [0, 1] between query terms and a text.
    public static func similarity(_ query: [String], _ text: String) -> Double {
        let textTerms = tokenize(text).filter { weight($0) > 0 }
        guard !textTerms.isEmpty else { return 0 }
        let total = query.reduce(0) { $0 + weight($1) }
        guard total > 0 else { return 0 }
        var matched = 0.0
        for term in query where textTerms.contains(where: { matches($0, term) }) { matched += weight(term) }
        let recall = matched / total
        let precision =
            Double(textTerms.filter { t in query.contains(where: { matches($0, t) }) }.count) / Double(textTerms.count)
        guard recall > 0 else { return 0 }
        return 0.7 * recall + 0.3 * precision
    }

    /// Best similarity over the node's own text; nearby text and the identifier count less.
    public static func score(query: [String], node n: FlatNode) -> Double {
        guard !query.isEmpty else { return 0 }
        let own = [n.title, n.label, n.value, Compressor.clean(n.node.placeholder), Compressor.clean(n.node.help)]
            .compactMap { $0 }
        var best = own.map { similarity(query, $0) }.max() ?? 0
        for text in n.nearbyText { best = max(best, 0.6 * similarity(query, text)) }
        if let identifier = n.identifier {
            let spaced = identifier.replacingOccurrences(of: "_", with: " ")
            best = max(best, 0.3 * similarity(query, spaced))
        }
        return best
    }
}

/// Spatial hints (PRD §4.2 rule 3): "top right", "below Period".
public enum Spatial {
    public static let absoluteWeight = 0.25
    public static let relativeWeight = 0.4

    public static func absoluteBonus(_ positions: Set<GoalQuery.Position>, frame: CGRect, window: CGRect) -> Double {
        guard !positions.isEmpty, window.width > 0, window.height > 0 else { return 0 }
        let cx = Double((frame.midX - window.minX) / window.width).clamped(0, 1)
        let cy = Double((frame.midY - window.minY) / window.height).clamped(0, 1)
        var bonus = 0.0
        for p in positions {
            switch p {
            case .top: bonus += 1 - cy
            case .bottom: bonus += cy
            case .left: bonus += 1 - cx
            case .right: bonus += cx
            }
        }
        return absoluteWeight * bonus / Double(positions.count)
    }

    public static func relativeBonus(_ kind: GoalQuery.RelationKind, frame c: CGRect, anchor a: CGRect) -> Double {
        let hOverlap = min(a.maxX, c.maxX) - max(a.minX, c.minX)
        let vOverlap = min(a.maxY, c.maxY) - max(a.minY, c.minY)
        let gap: CGFloat
        switch kind {
        case .below:
            guard c.minY >= a.midY, hOverlap > -40 else { return 0 }
            gap = max(0, c.minY - a.maxY)
        case .above:
            guard c.maxY <= a.midY, hOverlap > -40 else { return 0 }
            gap = max(0, a.minY - c.maxY)
        case .rightOf:
            guard c.minX >= a.midX, vOverlap > -10 else { return 0 }
            gap = max(0, c.minX - a.maxX)
        case .leftOf:
            guard c.maxX <= a.midX, vOverlap > -10 else { return 0 }
            gap = max(0, a.minX - c.maxX)
        case .near:
            let dx = max(0, max(a.minX - c.maxX, c.minX - a.maxX))
            let dy = max(0, max(a.minY - c.maxY, c.minY - a.maxY))
            gap = (dx * dx + dy * dy).squareRoot()
        }
        return relativeWeight * exp(-Double(gap) / 120)
    }
}

/// The landmark of a relative hint: the visible text node that best matches the anchor words.
enum Anchor {
    static func find(_ words: [String], in nodes: [FlatNode]) -> FlatNode? {
        var best: (score: Double, node: FlatNode)?
        for n in nodes where n.isVisible {
            guard let text = Compressor.displayText(n) else { continue }
            let s = Lexical.similarity(words, text)
            if s >= 0.5, s > (best?.score ?? 0) { best = (s, n) }
        }
        return best?.node
    }
}

extension Double {
    func clamped(_ lo: Double, _ hi: Double) -> Double { Swift.min(Swift.max(self, lo), hi) }
}
