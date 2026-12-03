import ApplicationServices
import Foundation

/// Unlocks hidden accessibility trees (PRD §4.2 rule 2): Electron apps build their AX tree only when
/// `AXManualAccessibility` is set; Chromium browsers when `AXEnhancedUserInterface` is set on the app element.
public enum UnlockKind: String, Sendable, Equatable {
    case none
    case electron
    case chromium

    /// Attribute to set to `true` on the application element.
    public var attribute: String? {
        switch self {
        case .none: nil
        case .electron: "AXManualAccessibility"
        case .chromium: "AXEnhancedUserInterface"
        }
    }

    /// Chromium-based browsers (the DOM tier, Phase 5, is preferred for web content; this is the AX fallback).
    public static let chromiumBundleIDs: Set<String> = [
        "com.google.Chrome", "com.google.Chrome.beta", "com.google.Chrome.dev", "com.google.Chrome.canary",
        "org.chromium.Chromium", "com.microsoft.edgemac", "com.microsoft.edgemac.Beta", "com.brave.Browser",
        "com.vivaldi.Vivaldi", "com.operasoftware.Opera", "company.thebrowser.Browser",
    ]

    public static func decide(bundleID: String?, hasElectronFramework: Bool) -> UnlockKind {
        if hasElectronFramework { return .electron }
        if let bundleID, chromiumBundleIDs.contains(bundleID) { return .chromium }
        return .none
    }

    /// Electron apps ship `Contents/Frameworks/Electron Framework.framework`.
    public static func hasElectronFramework(bundleURL: URL?) -> Bool {
        guard let bundleURL else { return false }
        let framework = bundleURL.appendingPathComponent("Contents/Frameworks/Electron Framework.framework")
        return FileManager.default.fileExists(atPath: framework.path)
    }
}

/// Applies the unlock once per process.
public final class AppUnlocker: @unchecked Sendable {
    private let lock = NSLock()
    private var unlocked: [pid_t: UnlockKind] = [:]

    public init() {}

    /// Sets the unlock attribute if this app needs it and it hasn't been set for this pid yet.
    /// Returns true when it was just set (the app may need a moment to build its tree).
    @discardableResult
    public func unlockIfNeeded(pid: pid_t, kind: UnlockKind) -> Bool {
        guard let attribute = kind.attribute else { return false }
        lock.lock()
        defer { lock.unlock() }
        if unlocked[pid] != nil { return false }
        let app = AXUIElementCreateApplication(pid)
        let err = AXUIElementSetAttributeValue(app, attribute as CFString, kCFBooleanTrue)
        // Remember failures too: retrying every perception would only add latency.
        unlocked[pid] = kind
        return err == .success
    }
}
