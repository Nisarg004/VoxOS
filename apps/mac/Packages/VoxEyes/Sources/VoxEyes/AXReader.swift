import AppKit
import ApplicationServices
import Foundation

/// Limits for one tree walk, so a huge or hung app can't stall perception.
public struct WalkBudget: Sendable, Equatable {
    public var maxNodes: Int
    public var maxDepth: Int
    public var maxChildren: Int
    public var maxTime: Duration

    public init(maxNodes: Int = 4000, maxDepth: Int = 60, maxChildren: Int = 400, maxTime: Duration = .seconds(1.5)) {
        self.maxNodes = maxNodes
        self.maxDepth = maxDepth
        self.maxChildren = maxChildren
        self.maxTime = maxTime
    }
}

/// Reads AX trees. Every read goes through `AXUIElementCopyMultipleAttributeValues` (one IPC round trip per
/// element instead of one per attribute).
public final class AXReader: @unchecked Sendable {
    /// Per-call timeout applied to every AX message (seconds); keeps a hung app from blocking us.
    public static let messagingTimeout: Float = 0.5

    static let attributes: [String] = [
        kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXHelpAttribute,
        kAXValueAttribute, kAXPlaceholderValueAttribute, kAXIdentifierAttribute, kAXEnabledAttribute,
        kAXFocusedAttribute, kAXPositionAttribute, kAXSizeAttribute, kAXChildrenAttribute,
    ]

    public init() {
        AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), Self.messagingTimeout)
    }

    public struct WalkResult: Sendable {
        public var root: AXNode
        public var nodes: Int
        public var truncated: Bool
    }

    /// Walks `element`'s subtree. Elements whose frame lies entirely outside `clip` (or an enclosing scroll
    /// area) are kept but not descended into (nothing inside can be visible), which keeps long lists cheap.
    public func walk(_ element: AXUIElement, budget: WalkBudget = WalkBudget(), clip: CGRect? = nil) -> WalkResult {
        let deadline = ContinuousClock.now + budget.maxTime
        var count = 0
        var truncated = false

        func visit(_ el: AXUIElement, depth: Int, clip: CGRect?) -> AXNode {
            count += 1
            var (node, children) = read(el)
            // Off-screen subtree (e.g. scrolled-out rows): keep the node, so sibling indices in path fingerprints
            // stay stable, but don't descend.
            if let c = clip, let f = node.frame, f.width > 0, f.height > 0, !f.intersects(c) { return node }
            var childClip = clip
            if AXRoles.clipping.contains(node.role), let f = node.frame, f.width > 0, f.height > 0 {
                childClip = clip.map { $0.intersection(f) } ?? f
            }
            guard depth < budget.maxDepth else {
                if !children.isEmpty { truncated = true }
                return node
            }
            if children.count > budget.maxChildren {
                truncated = true
                children = Array(children.prefix(budget.maxChildren))
            }
            for child in children {
                if count >= budget.maxNodes || ContinuousClock.now >= deadline {
                    truncated = true
                    break
                }
                node.children.append(visit(child, depth: depth + 1, clip: childClip))
            }
            return node
        }
        let root = visit(element, depth: 0, clip: clip)
        return WalkResult(root: root, nodes: count, truncated: truncated)
    }

    /// One element's attributes (no children nodes yet) and its child elements.
    public func read(_ el: AXUIElement) -> (AXNode, [AXUIElement]) {
        var values: CFArray?
        let err = AXUIElementCopyMultipleAttributeValues(el, Self.attributes as CFArray, [], &values)
        guard err == .success, let array = values as? [AnyObject], array.count == Self.attributes.count else {
            return (AXNode(role: "AXUnknown", enabled: false, handle: AXElementHandle(el)), [])
        }
        func value(_ i: Int) -> AnyObject? {
            let v = array[i]
            if CFGetTypeID(v) == AXValueGetTypeID(), AXValueGetType(v as! AXValue) == .axError { return nil }
            return v
        }
        let role = (value(0) as? String) ?? "AXUnknown"
        var node = AXNode(
            role: role,
            subrole: value(1) as? String,
            title: Self.string(value(2)),
            label: Self.string(value(3)),
            help: Self.string(value(4)),
            value: Self.string(value(5)),
            placeholder: Self.string(value(6)),
            identifier: value(7) as? String,
            enabled: (value(8) as? Bool) ?? true,
            focused: (value(9) as? Bool) ?? false,
            frame: Self.frame(position: value(10), size: value(11)),
            handle: AXElementHandle(el)
        )
        if role == "AXWebArea" { node.url = copyURL(el) }
        let children = (value(12) as? [AXUIElement]) ?? []
        return (node, children)
    }

    /// Reads one attribute.
    public func attribute(_ el: AXUIElement, _ name: String) -> AnyObject? {
        var out: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, name as CFString, &out) == .success else { return nil }
        return out
    }

    /// Reads an attribute whose value is an element (e.g. the focused window).
    public func element(_ el: AXUIElement, _ name: String) -> AXUIElement? {
        guard let v = attribute(el, name), CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
        return (v as! AXUIElement)
    }

    func copyURL(_ el: AXUIElement) -> String? {
        if let url = attribute(el, "AXURL") as? URL { return url.absoluteString }
        return attribute(el, "AXURL") as? String
    }

    // MARK: Conversions

    /// Strings, numbers, attributed strings, dates and URLs as text; other value types are ignored.
    static func string(_ v: AnyObject?) -> String? {
        switch v {
        case let s as String: return s
        case let a as NSAttributedString: return a.string
        case let n as NSNumber: return n.stringValue
        case let u as URL: return u.absoluteString
        case let d as Date:
            // Local calendar date: a date picker's midnight would read as the previous day in UTC+ zones.
            let f = ISO8601DateFormatter()
            f.formatOptions = [.withFullDate]
            f.timeZone = .current
            return f.string(from: d)
        default: return nil
        }
    }

    static func frame(position: AnyObject?, size: AnyObject?) -> CGRect? {
        guard let position, let size, CFGetTypeID(position) == AXValueGetTypeID(),
            CFGetTypeID(size) == AXValueGetTypeID()
        else { return nil }
        var p = CGPoint.zero
        var s = CGSize.zero
        guard AXValueGetValue(position as! AXValue, .cgPoint, &p), AXValueGetValue(size as! AXValue, .cgSize, &s)
        else { return nil }
        return CGRect(origin: p, size: s)
    }
}

/// Display frames in global top-left points (the AX coordinate space). AppKit's are bottom-left, relative to
/// the primary display.
public enum Screens {
    @MainActor
    public static func frames() -> [CGRect] {
        guard let primary = NSScreen.screens.first else { return [] }
        let h = primary.frame.height
        return NSScreen.screens.map { s in
            CGRect(x: s.frame.minX, y: h - s.frame.maxY, width: s.frame.width, height: s.frame.height)
        }
    }

    /// Backing scale (pixels per point) of the display showing most of `rect` (global top-left points).
    @MainActor
    public static func scale(containing rect: CGRect) -> CGFloat {
        let all = frames()
        var best: (area: CGFloat, scale: CGFloat) = (-1, NSScreen.main?.backingScaleFactor ?? 2)
        for (i, f) in all.enumerated() where i < NSScreen.screens.count {
            let inter = f.intersection(rect)
            let area = inter.isNull ? 0 : inter.width * inter.height
            if area > best.area { best = (area, NSScreen.screens[i].backingScaleFactor) }
        }
        return best.scale
    }
}
