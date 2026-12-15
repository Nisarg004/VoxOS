import AppKit
import Darwin
import Foundation

/// Which running instance of an app is the user's (ADR-0025, S22): VoxOS drives its own Chrome (the browser tier's
/// profile, launched with a remote-debugging port and a VoxOS profile folder), with the same bundle id as the user's
/// Chrome. A command about "Chrome" must never act on that one (S22: New Tab went to the VoxOS instance and the
/// user's Chrome got nothing, reported done).
public enum AppInstances {
    /// The process's launch arguments (KERN_PROCARGS2); empty when unreadable.
    static func arguments(pid: pid_t) -> [String] {
        var mib: [Int32] = [CTL_KERN, KERN_PROCARGS2, pid]
        var size = 0
        guard sysctl(&mib, 3, nil, &size, nil, 0) == 0, size > 0 else { return [] }
        var buf = [UInt8](repeating: 0, count: size)
        guard sysctl(&mib, 3, &buf, &size, nil, 0) == 0, size > MemoryLayout<Int32>.size else { return [] }
        let argc = buf.withUnsafeBytes { $0.load(as: Int32.self) }
        var i = MemoryLayout<Int32>.size
        while i < size, buf[i] != 0 { i += 1 }  // executable path
        while i < size, buf[i] == 0 { i += 1 }  // padding
        var args: [String] = []
        while args.count < argc, i < size {
            let start = i
            while i < size, buf[i] != 0 { i += 1 }
            args.append(String(decoding: buf[start..<i], as: UTF8.self))
            i += 1
        }
        return args
    }

    /// Launched by VoxOS for its browser tier: a debugging port and a profile folder under VoxOS's support dir.
    public static func isVoxOSDriven(arguments args: [String]) -> Bool {
        let debug = args.contains { $0.hasPrefix("--remote-debugging-port") }
        let profile = args.first { $0.hasPrefix("--user-data-dir=") } ?? ""
        return debug && (profile.contains("/VoxOS/") || profile.contains("eval-home") || profile.contains("voxos"))
    }

    public static func isVoxOSDriven(pid: pid_t) -> Bool { isVoxOSDriven(arguments: arguments(pid: pid)) }

    /// The user's instances of an app, frontmost first (VoxOS's own browser excluded).
    @MainActor
    public static func user(_ bundleID: String) -> [NSRunningApplication] {
        NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            .filter { !$0.isTerminated && !isVoxOSDriven(pid: $0.processIdentifier) }
            .sorted { a, _ in a.isActive }
    }

    /// The user's instance of the app is the frontmost app (not VoxOS's instance with the same bundle id).
    @MainActor
    public static func userIsFront(_ bundleID: String) -> Bool {
        guard let front = NSWorkspace.shared.frontmostApplication, front.bundleIdentifier == bundleID else {
            return false
        }
        return !isVoxOSDriven(pid: front.processIdentifier)
    }

    /// Whether VoxOS's own instance of this app is the only one running.
    @MainActor
    public static func onlyVoxOSDriven(_ bundleID: String) -> Bool {
        let all = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).filter { !$0.isTerminated }
        return !all.isEmpty && user(bundleID).isEmpty
    }
}
