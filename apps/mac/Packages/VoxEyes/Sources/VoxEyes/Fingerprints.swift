import Foundation
import VoxCore

/// Path fingerprints (PRD §4.2): `AXWindow/AXGroup[0]/AXButton[2]`, where the index counts siblings with the
/// same role. Same-role indices make the path survive the insertion of unrelated siblings.
public enum PathFingerprint {
    /// Path components for each child of `node`, in order.
    public static func childComponents(of node: AXNode) -> [String] {
        var seen: [String: Int] = [:]
        return node.children.map { child in
            let index = seen[child.role, default: 0]
            seen[child.role] = index + 1
            return "\(child.role)[\(index)]"
        }
    }

    public static func join(_ parent: String, _ component: String) -> String {
        parent.isEmpty ? component : "\(parent)/\(component)"
    }

    /// True if `path` is `ancestor` or lies inside it.
    public static func isInside(_ path: String, _ ancestor: String) -> Bool {
        path == ancestor || path.hasPrefix(ancestor + "/")
    }
}

extension Fingerprint {
    /// The stable description of a candidate used to re-locate it later (skills, retries).
    public init(candidate: FlatNode) {
        self.init(
            dom: nil,
            identifier: candidate.identifier,
            label: candidate.label,
            nearText: candidate.nearbyText.isEmpty ? nil : candidate.nearbyText,
            path: candidate.path,
            role: candidate.node.role,
            subrole: candidate.node.subrole,
            title: candidate.title
        )
    }
}
