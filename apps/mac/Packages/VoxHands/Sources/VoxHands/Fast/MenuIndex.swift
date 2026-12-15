import AppKit
import ApplicationServices
import Foundation

/// The menu bar of an app as a list of commands (ADR-0025, SPEED_PLAN §4.3 "menu as API").
///
/// Only commands are indexed: the Apple menu and personal lists (History pages, Recent Items, Bookmarks, the open
/// windows in Window) are skipped — they are the user's data, not commands. In History / Bookmarks / Window only
/// items with a keyboard shortcut are kept (Back, Reopen Closed Tab, Show Next Tab, …).
public struct MenuItemInfo: Sendable, Equatable {
    public let path: [String]
    public let enabled: Bool
    public let cmdChar: String?
    /// AXMenuItemCmdModifiers: bit 0 shift, bit 1 option, bit 2 control, bit 3 = no ⌘.
    public let cmdModifiers: Int

    public var title: String { path.last ?? "" }
    public var normalized: String { MenuMatch.normalize(title) }
}

public enum MenuIndex {
    static let personalTop: Set<String> = ["History", "Bookmarks", "Window"]
    static let skippedSubmenus: Set<String> = ["Recent Items", "Open Recent", "Recently Closed", "Services"]
    static let maxDepth = 3

    /// Reads the app's menu bar now (≈ 100–300 ms for a large app; cached by `MenuCache`).
    public static func read(pid: pid_t) -> [MenuItemInfo] {
        let app = AXUIElementCreateApplication(pid)
        guard let bar = attr(app, kAXMenuBarAttribute) else { return [] }
        let menuBar = bar as! AXUIElement  // swiftlint:disable:this force_cast
        var out: [MenuItemInfo] = []
        let tops = children(menuBar)
        for (i, top) in tops.enumerated() where i > 0 {  // 0 = the Apple menu
            guard let title = string(top, kAXTitleAttribute), !title.isEmpty else { continue }
            walk(top, path: [title], personal: personalTop.contains(title), depth: 0, into: &out)
        }
        return out
    }

    static func walk(_ el: AXUIElement, path: [String], personal: Bool, depth: Int, into out: inout [MenuItemInfo]) {
        guard depth <= maxDepth else { return }
        for child in children(el) {
            let role = string(child, kAXRoleAttribute)
            if role == "AXMenu" {
                walk(child, path: path, personal: personal, depth: depth, into: &out)
                continue
            }
            guard role == "AXMenuItem", let title = string(child, kAXTitleAttribute), !title.isEmpty else { continue }
            if skippedSubmenus.contains(title) { continue }
            let p = path + [title]
            let cmd = string(child, "AXMenuItemCmdChar")
            let mods = (attr(child, "AXMenuItemCmdModifiers") as? Int) ?? 0
            let enabled = (attr(child, kAXEnabledAttribute) as? Bool) ?? false
            let hasSub = !children(child).isEmpty
            if !hasSub, !personal || (cmd != nil && !(cmd ?? "").isEmpty) {
                out.append(MenuItemInfo(path: p, enabled: enabled, cmdChar: cmd, cmdModifiers: mods))
            }
            if hasSub, !personal {
                walk(child, path: p, personal: personal, depth: depth + 1, into: &out)
            }
        }
    }

    /// Finds the live item for `path` (re-read at the moment of acting, so its enabled state is current).
    public static func find(pid: pid_t, path: [String]) -> AXUIElement? {
        let app = AXUIElementCreateApplication(pid)
        guard let barRef = attr(app, kAXMenuBarAttribute) else { return nil }
        var current: AXUIElement = barRef as! AXUIElement  // swiftlint:disable:this force_cast
        for (depth, title) in path.enumerated() {
            var candidates = children(current)
            if depth > 0 {  // an item's submenu: descend through its AXMenu
                candidates = candidates.flatMap { string($0, kAXRoleAttribute) == "AXMenu" ? children($0) : [$0] }
            }
            guard let next = candidates.first(where: { string($0, kAXTitleAttribute) == title }) else { return nil }
            current = next
        }
        return current
    }

    static func attr(_ el: AXUIElement, _ name: String) -> CFTypeRef? {
        var v: CFTypeRef?
        return AXUIElementCopyAttributeValue(el, name as CFString, &v) == .success ? v : nil
    }

    static func string(_ el: AXUIElement, _ name: String) -> String? { attr(el, name) as? String }

    static func children(_ el: AXUIElement) -> [AXUIElement] {
        (attr(el, kAXChildrenAttribute) as? [AXUIElement]) ?? []
    }
}

/// Menus per app version, read once and kept (ADR-0025). Reads happen off the caller's path where possible.
public actor MenuCache {
    struct Entry {
        let version: String
        let items: [MenuItemInfo]
        let at: ContinuousClock.Instant
    }

    private var entries: [String: Entry] = [:]

    public init() {}

    public func items(bundleID: String, refresh: Bool = false) async -> [MenuItemInfo]? {
        let info: (pid_t, String)? = await MainActor.run {
            guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first else {
                return nil
            }
            let version = app.bundleURL.flatMap { Bundle(url: $0)?.infoDictionary?["CFBundleVersion"] as? String } ?? ""
            return (app.processIdentifier, version)
        }
        guard let (pid, version) = info else { return nil }
        if !refresh, let e = entries[bundleID], e.version == version, ContinuousClock.now - e.at < .seconds(600) {
            return e.items
        }
        let items = await Task.detached(priority: .userInitiated) { MenuIndex.read(pid: pid) }.value
        if !items.isEmpty { entries[bundleID] = Entry(version: version, items: items, at: .now) }
        return items
    }
}
