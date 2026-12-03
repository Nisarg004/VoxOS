import CoreGraphics
import CryptoKit
import Foundation

/// State hashes (PRD §4.2 rule 5). Every visible node contributes one canonical line; secure values never do.
/// Frames are rounded to whole points so sub-pixel jitter doesn't change the hash, but moves do (a click
/// target that moved is a different state).
public enum StateHash {
    public static func line(_ n: FlatNode) -> String {
        let f = n.visibleFrame ?? .zero
        let value =
            n.node.isSecure ? (n.node.value?.isEmpty == false ? "<secure:set>" : "<secure>") : (n.node.value ?? "")
        let fields: [String] = [
            n.path, n.node.role, n.node.subrole ?? "", n.node.identifier ?? "", n.node.title ?? "",
            n.node.label ?? "", value, n.node.enabled ? "1" : "0", n.node.focused ? "F" : "",
            "\(Int(f.minX.rounded())),\(Int(f.minY.rounded())),\(Int(f.width.rounded())),\(Int(f.height.rounded()))",
        ]
        return fields.map { $0.replacingOccurrences(of: "\u{1F}", with: " ") }.joined(separator: "\u{1F}")
    }

    /// Hash of the whole visible state: app, window title, and every visible node.
    public static func compute(bundleID: String, windowTitle: String?, nodes: [FlatNode]) -> String {
        var hasher = SHA256()
        hasher.update(data: Data("\(bundleID)\u{1E}\(windowTitle ?? "")\u{1E}".utf8))
        for n in nodes where n.isVisible { hasher.update(data: Data((line(n) + "\u{1E}").utf8)) }
        return format(hasher.finalize())
    }

    /// Hash of one element's subtree (the target check before an action, PRD §4.2 rule 5).
    public static func subtree(_ path: String, in nodes: [FlatNode]) -> String {
        var hasher = SHA256()
        for n in nodes where n.isVisible && PathFingerprint.isInside(n.path, path) {
            hasher.update(data: Data((line(n) + "\u{1E}").utf8))
        }
        return format(hasher.finalize())
    }

    static func format(_ digest: SHA256.Digest) -> String {
        "sha256:" + digest.map { String(format: "%02x", $0) }.joined()
    }

    /// Identity hash of one element and its content (depth ≤ 3), from raw frames, ignoring focus. Computed at
    /// perception time and again just before acting: a mismatch means the target changed (`stale_state`).
    public static func element(_ node: AXNode, depth: Int = 3) -> String {
        var hasher = SHA256()
        func visit(_ n: AXNode, _ level: Int) {
            let f = n.frame ?? .zero
            let value = n.isSecure ? (n.value?.isEmpty == false ? "<secure:set>" : "<secure>") : (n.value ?? "")
            let line = [
                n.role, n.subrole ?? "", n.identifier ?? "", n.title ?? "", n.label ?? "", value, n.enabled ? "1" : "0",
                "\(Int(f.minX.rounded())),\(Int(f.minY.rounded())),\(Int(f.width.rounded())),\(Int(f.height.rounded()))",
                "\(level)",
            ].joined(separator: "\u{1F}")
            hasher.update(data: Data((line + "\u{1E}").utf8))
            guard level < depth else { return }
            for c in n.children { visit(c, level + 1) }
        }
        visit(node, 0)
        return format(hasher.finalize())
    }
}
