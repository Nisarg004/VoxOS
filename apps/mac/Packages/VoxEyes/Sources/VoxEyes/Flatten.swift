import CoreGraphics
import Foundation

/// One node of the tree, flattened, with everything pruning and hashing need.
public struct FlatNode: Sendable {
    public var node: AXNode
    /// Path fingerprint, e.g. `AXWindow/AXGroup[0]/AXButton[2]`.
    public var path: String
    public var depth: Int
    /// The frame clipped to the screens, the window and every enclosing scroll area; nil if nothing is visible.
    public var visibleFrame: CGRect?
    /// Title of the nearest titled container (e.g. a GroupBox "Step 2 of 3").
    public var sectionTitle: String?
    /// Compressed text, filled by `Compressor`.
    public var title: String?
    public var label: String?
    public var value: String?
    public var valueRedacted = false
    public var identifier: String?
    public var nearbyText: [String] = []

    public var isVisible: Bool { visibleFrame != nil }
    public var role: String { node.role }
}

/// Walks an `AXNode` tree into a flat list in document order.
public enum Flattener {
    /// - Parameters:
    ///   - root: the window (or app) node.
    ///   - rootPath: path component of the root, e.g. `AXWindow`.
    ///   - screens: display frames in global top-left points. Empty = do not clip to screens.
    public static func flatten(_ root: AXNode, rootPath: String, screens: [CGRect]) -> [FlatNode] {
        var out: [FlatNode] = []
        out.reserveCapacity(root.count)
        visit(root, path: rootPath, depth: 0, clip: nil, section: nil, screens: screens, into: &out)
        return out
    }

    private static func visit(
        _ node: AXNode, path: String, depth: Int, clip: CGRect?, section: String?, screens: [CGRect],
        into out: inout [FlatNode]
    ) {
        let visible = visibleFrame(of: node.frame, clip: clip, screens: screens)
        out.append(FlatNode(node: node, path: path, depth: depth, visibleFrame: visible, sectionTitle: section))

        var childClip = clip
        if AXRoles.clipping.contains(node.role), let frame = node.frame, frame.width > 0, frame.height > 0 {
            childClip = clip.map { $0.intersection(frame) } ?? frame
        }
        var childSection = section
        if AXRoles.titledContainers.contains(node.role), let title = Compressor.clean(node.title) {
            childSection = title
        }
        let components = PathFingerprint.childComponents(of: node)
        for (child, component) in zip(node.children, components) {
            visit(
                child, path: PathFingerprint.join(path, component), depth: depth + 1, clip: childClip,
                section: childSection, screens: screens, into: &out)
        }
    }

    /// Visible part of `frame`, or nil. Elements without a usable frame are not visible.
    static func visibleFrame(of frame: CGRect?, clip: CGRect?, screens: [CGRect]) -> CGRect? {
        guard let frame, frame.width >= 1, frame.height >= 1, frame.origin.x.isFinite, frame.origin.y.isFinite
        else { return nil }
        var rect = frame
        if let clip {
            rect = rect.intersection(clip)
            guard !rect.isNull, rect.width >= 1, rect.height >= 1 else { return nil }
        }
        if !screens.isEmpty {
            let onSomeScreen = screens.contains { screen in
                let part = rect.intersection(screen)
                return !part.isNull && part.width >= 1 && part.height >= 1
            }
            guard onSomeScreen else { return nil }
        }
        return rect
    }
}

/// Text compression: trims, collapses whitespace, truncates, and redacts secure values (PRD §4.2).
public enum Compressor {
    public static let maxTextLength = 160
    public static let maxNearby = 3

    /// Trimmed, whitespace-collapsed, truncated text; nil if empty.
    public static func clean(_ text: String?, limit: Int = maxTextLength) -> String? {
        guard let text else { return nil }
        let collapsed = text.split(whereSeparator: { $0.isWhitespace || $0.isNewline }).joined(separator: " ")
        guard !collapsed.isEmpty else { return nil }
        if collapsed.count <= limit { return collapsed }
        return String(collapsed.prefix(limit - 1)) + "…"
    }

    /// Fills the compressed text fields of every node. Rows (and cells) without their own text take it from
    /// their content: SwiftUI and AppKit put the label (and AXIdentifier) on the row's text, not the row.
    public static func compress(_ nodes: inout [FlatNode]) {
        for i in nodes.indices {
            let node = nodes[i].node
            nodes[i].title = clean(node.title)
            nodes[i].label = clean(node.label)
            nodes[i].identifier = clean(node.identifier, limit: 120)
            if node.isSecure {
                // Never reported, whatever the app exposes (often nothing, sometimes bullets).
                nodes[i].value = nil
                nodes[i].valueRedacted = true
            } else {
                nodes[i].value = clean(node.value)
            }
            if node.role == AXRoles.row || node.role == "AXCell",
                nodes[i].title == nil, nodes[i].label == nil
            {
                let texts = descendantTexts(of: node, limit: 4)
                if !texts.isEmpty { nodes[i].label = clean(texts.joined(separator: " · ")) }
                if nodes[i].identifier == nil { nodes[i].identifier = firstDescendantIdentifier(of: node) }
            }
        }
    }

    /// Visible text of a subtree, depth first.
    public static func descendantTexts(of node: AXNode, limit: Int) -> [String] {
        var out: [String] = []
        func walk(_ n: AXNode) {
            for child in n.children {
                if out.count >= limit { return }
                if let text = clean(child.value) ?? clean(child.title) ?? clean(child.label),
                    !child.isSecure, AXRoles.textBearing.contains(child.role)
                {
                    out.append(text)
                }
                walk(child)
            }
        }
        walk(node)
        return out
    }

    static func firstDescendantIdentifier(of node: AXNode) -> String? {
        for child in node.children {
            if let id = clean(child.identifier, limit: 120) { return id }
            if let id = firstDescendantIdentifier(of: child) { return id }
        }
        return nil
    }

    /// The text a node shows: title, label, value (never a secure value), placeholder.
    public static func displayText(_ n: FlatNode) -> String? {
        n.title ?? n.label ?? n.value ?? clean(n.node.placeholder)
    }
}
