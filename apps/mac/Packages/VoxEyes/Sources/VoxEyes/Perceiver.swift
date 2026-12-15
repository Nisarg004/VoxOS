import AppKit
import ApplicationServices
import Foundation
import VoxCore

/// Why a perception could not run. `code` is the IPC `error` code (docs/IPC.md).
public enum PerceptionError: Error, Equatable, Sendable {
    case accessibilityNotGranted
    case noTargetApp
    /// The target is VoxOS itself (PRD §4.2 rule 1: never read our own windows).
    case refusedOwnApp
    case appNotRunning(String)
    case noWindow(String)

    public var code: String {
        switch self {
        case .accessibilityNotGranted: "perceive.not_trusted"
        case .noTargetApp: "perceive.no_target"
        case .refusedOwnApp: "perceive.own_app"
        case .appNotRunning: "perceive.app_not_running"
        case .noWindow: "perceive.no_window"
        }
    }

    public var message: String {
        switch self {
        case .accessibilityNotGranted: "VoxOS does not have the Accessibility permission"
        case .noTargetApp: "no frontmost app other than VoxOS"
        case .refusedOwnApp: "VoxOS never perceives its own windows"
        case .appNotRunning(let id): "app \(id) is not running"
        case .noWindow(let id): "app \(id) has no window to read"
        }
    }
}

/// The app to perceive.
public struct TargetApp: Sendable, Equatable {
    public var pid: pid_t
    public var bundleID: String
    public var name: String
    public var bundleURL: URL?
}

/// Everything one perception produced. `result` goes over IPC; the rest stays in the app (VoxHands uses the
/// live handles and per-candidate subtree hashes in S4).
public struct PerceptionSnapshot: Sendable {
    public var result: PerceiveResult
    /// candidate id → flattened node (with its live AX handle).
    public var candidates: [String: FlatNode]
    /// candidate id → subtree hash at perception time.
    public var candidateHashes: [String: String]
    public var unlock: UnlockKind
}

/// Builds `perceive.result` from the live AX tree (PRD §4.2).
public final class Perceiver: @unchecked Sendable {
    public let ownPID: pid_t
    public let ownBundleID: String?
    private let reader = AXReader()
    private let unlocker = AppUnlocker()
    private let settle = AXSettleObserver()
    private let budget: WalkBudget
    private let isTrusted: @Sendable () -> Bool

    public init(
        ownPID: pid_t = ProcessInfo.processInfo.processIdentifier,
        ownBundleID: String? = Bundle.main.bundleIdentifier,
        budget: WalkBudget = WalkBudget(),
        isTrusted: @escaping @Sendable () -> Bool = { AXIsProcessTrusted() }
    ) {
        self.ownPID = ownPID
        self.ownBundleID = ownBundleID
        self.budget = budget
        self.isTrusted = isTrusted
    }

    // MARK: Target

    /// The app named by `bundleID`, or else the frontmost app that isn't VoxOS.
    public func resolveTarget(bundleID: String?, pid: pid_t? = nil) throws -> TargetApp {
        if let pid {
            guard pid != ownPID else { throw PerceptionError.refusedOwnApp }
            guard let app = NSRunningApplication(processIdentifier: pid) else {
                throw PerceptionError.appNotRunning("pid \(pid)")
            }
            return target(app)
        }
        if let bundleID {
            if bundleID == ownBundleID { throw PerceptionError.refusedOwnApp }
            let running = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
                .filter { !$0.isTerminated && $0.processIdentifier != ownPID }
            // Prefer the active instance, then the most recently launched.
            guard
                let app = running.first(where: \.isActive)
                    ?? running.max(by: { ($0.launchDate ?? .distantPast) < ($1.launchDate ?? .distantPast) })
            else { throw PerceptionError.appNotRunning(bundleID) }
            return target(app)
        }
        if let front = NSWorkspace.shared.frontmostApplication, front.processIdentifier != ownPID,
            front.bundleIdentifier != ownBundleID
        {
            return target(front)
        }
        // VoxOS is frontmost (e.g. its Console): use the topmost normal window that belongs to another app.
        if let pid = Self.topmostOtherWindowOwner(excluding: ownPID),
            let app = NSRunningApplication(processIdentifier: pid)
        {
            return target(app)
        }
        throw PerceptionError.noTargetApp
    }

    private func target(_ app: NSRunningApplication) -> TargetApp {
        TargetApp(
            pid: app.processIdentifier,
            bundleID: app.bundleIdentifier ?? "pid.\(app.processIdentifier)",
            name: app.localizedName ?? app.bundleIdentifier ?? "?",
            bundleURL: app.bundleURL
        )
    }

    /// Front-to-back on-screen windows; the first layer-0 window not owned by `excluding`.
    static func topmostOtherWindowOwner(excluding: pid_t) -> pid_t? {
        let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let info = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else { return nil }
        for window in info {
            guard let layer = window[kCGWindowLayer as String] as? Int, layer == 0,
                let owner = window[kCGWindowOwnerPID as String] as? pid_t, owner != excluding
            else { continue }
            return owner
        }
        return nil
    }

    // MARK: Perceive

    public func perceive(_ request: PerceiveRequest, pid: pid_t? = nil, screens: [CGRect]) async throws
        -> PerceptionSnapshot
    {
        guard isTrusted() else { throw PerceptionError.accessibilityNotGranted }
        let target = try resolveTarget(bundleID: request.bundleID, pid: pid)
        let unlock = UnlockKind.decide(
            bundleID: target.bundleID,
            hasElectronFramework: UnlockKind.hasElectronFramework(bundleURL: target.bundleURL))
        let justUnlocked = unlocker.unlockIfNeeded(pid: target.pid, kind: unlock)

        var settleInfo = SettleInfo(notifications: nil, outcome: .skipped, waitedMS: 0)
        if request.settle == true || justUnlocked {
            settleInfo = await settle.waitForSettle(pid: target.pid)
        }
        var snapshot = try read(target, request: request, screens: screens, settle: settleInfo, unlock: unlock)
        if justUnlocked, snapshot.result.treeEmpty == true {
            // A freshly unlocked Chromium/Electron app builds its tree asynchronously: give it one more chance.
            try? await Task.sleep(for: .milliseconds(500))
            snapshot = try read(target, request: request, screens: screens, settle: settleInfo, unlock: unlock)
        }
        return snapshot
    }

    /// The whole flattened, compressed tree of an app (with nearby text), as perception sees it before pruning.
    public struct FlatRead: Sendable {
        public var flat: [FlatNode]
        public var windowInfo: WindowInfo?
        public var windowFrame: CGRect?
        public var url: String?
        public var nodesRead: Int
        public var truncated: Bool
        /// Same hash as `perceive.result.state_hash` for this tree.
        public func stateHash(bundleID: String) -> String {
            StateHash.compute(bundleID: bundleID, windowTitle: windowInfo?.title, nodes: flat)
        }
    }

    /// Waits for the app's AX tree to settle (teach recorder: the after-state of a user action).
    public func waitForSettle(pid: pid_t) async -> SettleInfo {
        await settle.waitForSettle(pid: pid)
    }

    /// Reads the focused window (plus open menus) of `target` into a flat list (teach recorder, ADR-0016).
    public func readFlat(_ target: TargetApp, screens: [CGRect]) throws -> FlatRead {
        guard isTrusted() else { throw PerceptionError.accessibilityNotGranted }
        return try readFlat(target, scope: .window, region: nil, screens: screens)
    }

    private func readFlat(_ target: TargetApp, scope: PerceiveScope, region: Rect?, screens: [CGRect]) throws
        -> FlatRead
    {
        let app = AXUIElementCreateApplication(target.pid)

        // Roots to walk: the focused window (window/region scope) or every window (app scope), plus open menus.
        var roots: [(element: AXUIElement, path: String)] = []
        let windows = (reader.attribute(app, kAXWindowsAttribute) as? [AXUIElement]) ?? []
        var focused =
            reader.element(app, kAXFocusedWindowAttribute) ?? reader.element(app, kAXMainWindowAttribute)
            ?? windows.first
        // A focused sheet (e.g. an alert) is a child of its window: walk the window, which includes the sheet.
        if let f = focused, (reader.attribute(f, kAXRoleAttribute) as? String) == "AXSheet",
            let parent = reader.element(f, kAXParentAttribute)
        {
            focused = parent
        }
        switch scope {
        case .app:
            for (i, w) in windows.enumerated() { roots.append((w, "AXWindow[\(i)]")) }
        case .window, .region:
            if let focused { roots.append((focused, "AXWindow")) }
        }
        // Context and pop-up menus can hang off the application element rather than a window.
        let appChildren = (reader.attribute(app, kAXChildrenAttribute) as? [AXUIElement]) ?? []
        var menuIndex = 0
        for child in appChildren where (reader.attribute(child, kAXRoleAttribute) as? String) == "AXMenu" {
            roots.append((child, "AXMenu[\(menuIndex)]"))
            menuIndex += 1
        }
        // No window and no open menu: a running app with nothing open is a normal state (a fresh launch, the
        // last window closed). It reads as an empty screen, not an error (ADR-0023); the brain plans from it.
        if roots.isEmpty {
            return FlatRead(flat: [], windowInfo: nil, windowFrame: nil, url: nil, nodesRead: 0, truncated: false)
        }

        var nodesRead = 0
        var truncated = false
        var flat: [FlatNode] = []
        var windowInfo: WindowInfo?
        var windowFrame: CGRect?
        var url: String?
        let regionClip = scope == .region ? region.map(CGRect.init(rect:)) : nil
        for (element, path) in roots {
            let walk = reader.walk(element, budget: budget, clip: regionClip)
            nodesRead += walk.nodes
            truncated = truncated || walk.truncated
            if windowInfo == nil, walk.root.role == AXRoles.window {
                windowInfo = WindowInfo(frame: walk.root.frame.map(Rect.init(cgRect:)), title: walk.root.title ?? "")
                windowFrame = walk.root.frame
            }
            var part = Flattener.flatten(walk.root, rootPath: path, screens: screens)
            if let regionClip {
                for i in part.indices {
                    part[i].visibleFrame = part[i].visibleFrame.flatMap { f in
                        let r = f.intersection(regionClip)
                        return r.isNull || r.width < 1 || r.height < 1 ? nil : r
                    }
                }
            }
            if url == nil { url = part.first(where: { $0.node.url != nil })?.node.url }
            flat += part
        }

        Compressor.compress(&flat)
        NearbyText.fill(&flat)
        return FlatRead(
            flat: flat, windowInfo: windowInfo, windowFrame: windowFrame, url: url, nodesRead: nodesRead,
            truncated: truncated)
    }

    private func read(
        _ target: TargetApp, request: PerceiveRequest, screens: [CGRect], settle: SettleInfo, unlock: UnlockKind
    ) throws -> PerceptionSnapshot {
        let started = ContinuousClock.now
        let read = try readFlat(target, scope: request.scope, region: request.region, screens: screens)
        let flat = read.flat
        let windowInfo = read.windowInfo
        let windowFrame = read.windowFrame
        let url = read.url
        let nodesRead = read.nodesRead
        let truncated = read.truncated
        let pruner = Pruner(
            includeTextBearing: request.includeTextBearing ?? false,
            maxCandidates: request.maxCandidates ?? Pruner.maxCandidates)
        let lookups = (request.locate ?? []).map { Locator.locate($0, in: flat) }
        let output = pruner.prune(flat, goal: request.goal, window: windowFrame, pinned: lookups.compactMap(\.best))

        var candidates: [Candidate] = []
        var byID: [String: FlatNode] = [:]
        var hashes: [String: String] = [:]
        var focusedID: String?
        var idForPath: [String: String] = [:]
        for scored in output.kept {
            let n = scored.node
            var id = CandidateID.make(path: n.path)
            if byID[id] != nil { id = CandidateID.make(path: n.path, length: 12) }
            idForPath[n.path] = id
            byID[id] = n
            hashes[id] = StateHash.element(n.node)
            if n.node.focused { focusedID = id }
            candidates.append(
                Candidate(
                    enabled: n.node.enabled,
                    focused: n.node.focused,
                    frame: Rect(cgRect: n.node.frame ?? n.visibleFrame ?? .zero),
                    id: id,
                    identifier: n.identifier,
                    label: n.label,
                    nearbyText: n.nearbyText.isEmpty ? nil : n.nearbyText,
                    pathFingerprint: n.path,
                    placeholder: Compressor.clean(n.node.placeholder),
                    role: n.node.role,
                    source: .ax,
                    subrole: n.node.subrole,
                    title: n.title,
                    value: n.value,
                    valueRedacted: n.node.isSecure ? n.valueRedacted : nil
                ))
        }
        let visible = flat.filter(\.isVisible)
        let meaningful = visible.contains { n in
            AXRoles.actionable.contains(n.node.role)
                || (AXRoles.textBearing.contains(n.node.role) && Compressor.displayText(n) != nil)
        }
        let result = PerceiveResult(
            app: AppInfo(bundleID: target.bundleID, name: target.name, pid: Int(target.pid)),
            candidates: candidates,
            focusedCandidateID: focusedID,
            located: request.locate == nil
                ? nil
                : lookups.map { l in
                    LocateResult(candidateID: l.best.flatMap { idForPath[flat[$0].path] }, count: l.count)
                },
            secureFieldsPresent: visible.contains { $0.node.isSecure },
            settle: settle,
            stateHash: StateHash.compute(bundleID: target.bundleID, windowTitle: windowInfo?.title, nodes: flat),
            stats: PerceiveStats(
                elapsedMS: (ContinuousClock.now - started).milliseconds, eligible: output.eligibleCount,
                nodes: nodesRead, truncated: truncated, visible: visible.count),
            timestamp: epochMilliseconds(),
            treeEmpty: !meaningful,
            url: url,
            window: windowInfo
        )
        return PerceptionSnapshot(result: result, candidates: byID, candidateHashes: hashes, unlock: unlock)
    }
}

extension Rect {
    public init(cgRect r: CGRect) {
        self.init(h: Double(r.height), w: Double(r.width), x: Double(r.minX), y: Double(r.minY))
    }
}

extension CGRect {
    public init(rect r: Rect) {
        self.init(x: r.x, y: r.y, width: r.w, height: r.h)
    }
}
