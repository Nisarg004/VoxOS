import AppKit
import AudioToolbox
import CoreAudio
import Foundation
import VoxCore
import VoxEyes

/// Runs a VoxScript program (ADR-0024): steps whose dependencies are done run concurrently; every step with a side
/// effect goes through the app's guard (`ActionExecutor.preview` + `execute` → `admit`: hold, pause, kill switch,
/// takeover, rate limit); each op is verified by the event or read that proves it, with an op-specific timeout.
/// No fixed sleeps here (a test checks the source).
public actor FastExecutor {
    let hands: ActionExecutor
    let log: Log
    let menus: MenuCache

    public init(hands: ActionExecutor, log: Log, menus: MenuCache = MenuCache()) {
        self.hands = hands
        self.log = log.child("fast")
        self.menus = menus
    }

    public func run(_ program: VoxScript) async -> (ok: Bool, steps: [FastStepTrace]) {
        let t0 = ContinuousClock.now
        var done: [String: FastStepTrace] = [:]
        var pending = program.steps
        var failed = false
        while !pending.isEmpty, !failed {
            let ready = pending.filter { s in (s.after ?? []).allSatisfy { done[$0]?.ok == true } }
            guard !ready.isEmpty else { break }
            pending.removeAll { s in ready.contains { $0.id == s.id } }
            let results = await withTaskGroup(of: FastStepTrace.self) { group in
                for step in ready { group.addTask { await self.runStep(step, since: t0) } }
                var out: [FastStepTrace] = []
                for await r in group { out.append(r) }
                return out
            }
            for r in results {
                done[r.id] = r
                if !r.ok { failed = true }
            }
        }
        let ordered = program.steps.compactMap { done[$0.id] }
        return (!failed && ordered.count == program.steps.count, ordered)
    }

    func runStep(_ step: VoxStep, since t0: ContinuousClock.Instant) async -> FastStepTrace {
        let start = (ContinuousClock.now - t0).milliseconds
        func trace(_ ok: Bool, _ channel: String, _ verifiedBy: String?, value: String? = nil, error: String? = nil)
            -> FastStepTrace
        {
            FastStepTrace(
                channel: channel, endMS: (ContinuousClock.now - t0).milliseconds, error: error, id: step.id,
                ok: ok, op: step.op.rawValue, startMS: start, value: value, verifiedBy: verifiedBy)
        }
        switch step.op {
        case .mathEval:
            guard let expr = step.args?.expression, let v = MathEval.evaluate(expr) else {
                return trace(false, "local", nil, error: "not arithmetic")
            }
            return trace(true, "local", "exact decimal arithmetic", value: MathEval.format(v))
        case .appOpen, .appActivate:
            guard let id = step.app else { return trace(false, "workspace", nil, error: "no app") }
            let alreadyFront = await MainActor.run { NSWorkspace.shared.frontmostApplication?.bundleIdentifier == id }
            let waiter = WorkspaceEvent(NSWorkspace.didActivateApplicationNotification, bundleID: id)
            let running = await MainActor.run {
                !NSRunningApplication.runningApplications(withBundleIdentifier: id).isEmpty
            }
            let r = await act(step, Action.make(type: .actionTypeOpen, bundleID: id))
            guard r.ok else { return trace(false, "workspace", nil, error: r.error?.message) }
            // A running app activates in well under a second; a cold launch gets longer (SPEED_PLAN §2 floors).
            let ok = alreadyFront ? true : await waiter.wait(timeout: running ? .milliseconds(1500) : .seconds(8))
            let front = await MainActor.run { NSWorkspace.shared.frontmostApplication?.bundleIdentifier == id }
            return trace(
                ok || front, "workspace",
                alreadyFront ? "already frontmost" : (ok ? "didActivateApplication" : "frontmost read"),
                value: id, error: ok || front ? nil : "the app did not come to the front")
        case .appHide:
            guard let id = step.app else { return trace(false, "workspace", nil, error: "no app") }
            let waiter = WorkspaceEvent(NSWorkspace.didHideApplicationNotification, bundleID: id)
            let r = await act(step, Action.make(type: .hideApp, bundleID: id))
            guard r.ok else { return trace(false, "workspace", nil, error: r.error?.message) }
            let ok = r.method == "already_hidden" ? true : await waiter.wait(timeout: .milliseconds(1500))
            return trace(ok, "workspace", ok ? "didHideApplication" : nil, value: id, error: ok ? nil : "not hidden")
        case .appQuit:
            guard let id = step.app else { return trace(false, "workspace", nil, error: "no app") }
            let waiter = WorkspaceEvent(NSWorkspace.didTerminateApplicationNotification, bundleID: id)
            let r = await act(step, Action.make(type: .quitApp, bundleID: id))
            guard r.ok else { return trace(false, "workspace", nil, error: r.error?.message) }
            if r.method == "not_running" { return trace(true, "workspace", "was not running", value: id) }
            let ok = await waiter.wait(timeout: .seconds(4))
            return trace(
                ok, "workspace", ok ? "didTerminateApplication" : nil, value: id,
                error: ok ? nil : "asked to quit; it is still open (unsaved work may be waiting for you)")
        case .urlOpen:
            guard let url = step.args?.url else { return trace(false, "workspace", nil, error: "no url") }
            let r = await act(step, Action.make(type: .actionTypeOpen, url: url))
            return trace(
                r.ok, "workspace", r.ok ? "NSWorkspace.open returned true" : nil, value: url, error: r.error?.message)
        case .menuInvoke:
            return await runMenu(step, trace: trace)
        case .audioVolumeSet, .audioVolumeStep, .audioMute:
            let spec: String
            if let level = step.args?.level {
                spec = "level:\(level)"
            } else if let delta = step.args?.delta {
                spec = "delta:\(delta)"
            } else if let muted = step.args?.muted {
                spec = "mute:\(muted)"
            } else {
                return trace(false, "coreaudio", nil, error: "no volume args")
            }
            let r = await act(step, Action.make(type: .setVolume, value: spec))
            return trace(r.ok, "coreaudio", r.ok ? "CoreAudio read-back" : nil, value: r.value, error: r.error?.message)
        }
    }

    /// A menu command (ADR-0025): the app comes to the front if it isn't, the item is found in its live menus
    /// (by the compiled path, else by the intent's titles), pressed through the guard, and verified by the AX change
    /// it causes. "No visible change" is reported as such, not as a failure.
    func runMenu(
        _ step: VoxStep, trace: (Bool, String, String?, String?, String?) -> FastStepTrace
    ) async -> FastStepTrace {
        guard let id = step.app else { return trace(false, "menu", nil, nil, "no app") }
        let pid: pid_t? = await MainActor.run {
            NSRunningApplication.runningApplications(withBundleIdentifier: id).first?.processIdentifier
        }
        guard let pid else { return trace(false, "menu", nil, nil, "\(id) is not running") }
        let front = await MainActor.run { NSWorkspace.shared.frontmostApplication?.bundleIdentifier == id }
        if !front {
            let waiter = WorkspaceEvent(NSWorkspace.didActivateApplicationNotification, bundleID: id)
            _ = await MainActor.run {
                NSRunningApplication.runningApplications(withBundleIdentifier: id).first?.activate()
            }
            _ = await waiter.wait(timeout: .milliseconds(1500))
        }
        var path = step.args?.menuPath
        // "Close tab" is re-matched on live menus: a cached ⌘W item may have been "Close Window" while the window
        // had one tab, and stay valid (⇧⌘W) after more tabs opened (S22 gate review).
        if step.args?.command == "close_tab" { path = nil }
        if path == nil || MenuIndex.find(pid: pid, path: path ?? []) == nil {
            var items = await menus.items(bundleID: id, refresh: true) ?? []
            // A just-launched app builds its menu bar a moment later: re-read within a 1.5 s timeout.
            let deadline = ContinuousClock.now + .milliseconds(1500)
            while items.isEmpty, ContinuousClock.now < deadline {
                try? await Task.sleep(for: .milliseconds(100))  // bounded by the 1.5 s timeout above
                items = await menus.items(bundleID: id, refresh: true) ?? []
            }
            let titles = step.args?.menuTitles ?? []
            let intent = MenuMatch.intents.first { $0.id == step.args?.command }
            if let intent {
                path = MenuMatch.item(for: intent, in: items)?.path
            } else {
                path = items.first { titles.contains($0.normalized) }?.path
            }
        }
        guard let path else { return trace(false, "menu", nil, nil, "the app has no such menu command") }
        if MenuMatch.isRisky(path.last ?? "") { return trace(false, "menu", nil, nil, "risky: the brain must ask") }
        let changed = AXChange()
        let token = AXEventHub.shared.listen(pid: pid) { name in changed.fire(name) }
        defer { AXEventHub.shared.cancel(token) }
        let r = await act(step, Action.make(type: .menuCommand, bundleID: id, value: path.joined(separator: "\u{1F}")))
        guard r.ok else { return trace(false, "menu", nil, nil, r.error?.message) }
        let event = await changed.wait(timeout: .milliseconds(500))
        return trace(
            true, r.method ?? "menu", event.map { "AX \($0)" } ?? "pressed; no visible change within 500 ms",
            path.joined(separator: " > "), nil)
    }

    /// Through the guard, like a brain-planned action: preview (0 ms while acting for low risk, 250 ms before for
    /// anything riskier, ADR-0024), then execute.
    func act(_ step: VoxStep, _ action: Action) async -> ActResult {
        let actionID = "fast-\(step.id)-\(UUID().uuidString.prefix(8))"
        let previewMs = step.risk == .low ? 0 : 250
        await hands.preview(
            ActPreview(
                actionID: actionID, label: step.appName.map { "\(step.op.rawValue) \($0)" } ?? step.op.rawValue,
                previewMS: previewMs, risk: step.risk, stepCount: nil, stepIndex: nil, targetFrame: nil))
        if previewMs > 0 { try? await Task.sleep(for: .milliseconds(previewMs)) }  // the PRD's preview time, not a wait
        return await hands.execute(
            ActExecute(action: action, actionID: actionID, risk: step.risk, stateHash: nil, tier: .t0))
    }
}

/// One long-lived AX observer per app, shared by every fast action (SPEED_PLAN §4.6): adding and removing an
/// observer's notifications costs a round trip to the app each (S22: ~100–300 ms per menu command), listening to a
/// kept one costs nothing.
final class AXEventHub: @unchecked Sendable {
    static let shared = AXEventHub()

    struct Token: Hashable {
        let pid: pid_t
        let id: UUID
    }

    private let lock = NSLock()
    private var watchers: [pid_t: AXEventWatcher] = [:]
    private var listeners: [pid_t: [UUID: @Sendable (String) -> Void]] = [:]

    func listen(pid: pid_t, _ handler: @escaping @Sendable (String) -> Void) -> Token {
        let token = Token(pid: pid, id: UUID())
        lock.lock()
        listeners[pid, default: [:]][token.id] = handler
        let needsWatcher = watchers[pid] == nil
        lock.unlock()
        if needsWatcher, let w = AXEventWatcher(pid: pid, onEvent: { [weak self] name in self?.fire(pid, name) }) {
            lock.lock()
            if watchers[pid] == nil { watchers[pid] = w } else { w.stop() }
            lock.unlock()
        }
        return token
    }

    func cancel(_ token: Token) {
        lock.lock()
        listeners[token.pid]?[token.id] = nil
        lock.unlock()
    }

    private func fire(_ pid: pid_t, _ name: String) {
        lock.lock()
        let handlers = Array((listeners[pid] ?? [:]).values)
        lock.unlock()
        for h in handlers { h(name) }
    }
}

/// The first AX change notification after an action (menu commands).
final class AXChange: @unchecked Sendable {
    private let lock = NSLock()
    private var name: String?
    private var continuation: CheckedContinuation<String?, Never>?

    func fire(_ n: String) {
        lock.lock()
        guard name == nil else {
            lock.unlock()
            return
        }
        name = n
        let c = continuation
        continuation = nil
        lock.unlock()
        c?.resume(returning: n)
    }

    func wait(timeout: Duration) async -> String? {
        let timer = Task { [weak self] in
            try? await Task.sleep(for: timeout)
            self?.timeout()
        }
        defer { timer.cancel() }
        return await withCheckedContinuation { c in
            lock.lock()
            if let name {
                lock.unlock()
                c.resume(returning: name)
                return
            }
            continuation = c
            lock.unlock()
        }
    }

    private func timeout() {
        lock.lock()
        let c = continuation
        continuation = nil
        lock.unlock()
        c?.resume(returning: nil)
    }
}

/// Waits for one NSWorkspace notification about one app. Observing starts in `init`, before the action, so the
/// event can't be missed.
final class WorkspaceEvent: @unchecked Sendable {
    private let lock = NSLock()
    private var fired = false
    private var continuation: CheckedContinuation<Bool, Never>?
    private var token: (any NSObjectProtocol)?

    init(_ name: Notification.Name, bundleID: String) {
        token = NSWorkspace.shared.notificationCenter.addObserver(forName: name, object: nil, queue: nil) {
            [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            guard app?.bundleIdentifier == bundleID else { return }
            self?.finish(true)
        }
    }

    deinit {
        if let token { NSWorkspace.shared.notificationCenter.removeObserver(token) }
    }

    private func finish(_ value: Bool) {
        lock.lock()
        if fired {
            lock.unlock()
            return
        }
        fired = true
        let c = continuation
        continuation = nil
        lock.unlock()
        c?.resume(returning: value)
    }

    func wait(timeout: Duration) async -> Bool {
        let timer = Task { [weak self] in
            try? await Task.sleep(for: timeout)
            self?.finish(false)
        }
        defer { timer.cancel() }
        return await withCheckedContinuation { c in
            lock.lock()
            if fired {
                lock.unlock()
                c.resume(returning: true)
                return
            }
            continuation = c
            lock.unlock()
        }
    }
}

extension Action {
    static func make(type: ActionType, bundleID: String? = nil, url: String? = nil, value: String? = nil) -> Action {
        Action(
            amount: nil, bundleID: bundleID, condition: nil, direction: nil, keys: nil, path: nil, script: nil,
            target: nil, timeoutMS: nil, type: type, url: url, value: value)
    }
}

/// Default-output volume through CoreAudio (no AppleScript, no subprocess).
enum SystemVolume {
    static func outputDevice() -> AudioObjectID? {
        var id = AudioObjectID(0)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        var addr = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDefaultOutputDevice, mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain)
        let err = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &id)
        return err == noErr ? id : nil
    }

    static func volumeAddress() -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(
            mSelector: kAudioHardwareServiceDeviceProperty_VirtualMainVolume, mScope: kAudioDevicePropertyScopeOutput,
            mElement: kAudioObjectPropertyElementMain)
    }

    static func get() -> Float? {
        guard let dev = outputDevice() else { return nil }
        var addr = volumeAddress()
        var v = Float32(0)
        var size = UInt32(MemoryLayout<Float32>.size)
        return AudioObjectGetPropertyData(dev, &addr, 0, nil, &size, &v) == noErr ? v : nil
    }

    static func set(_ level: Float) -> Bool {
        guard let dev = outputDevice() else { return false }
        var addr = volumeAddress()
        var v = Float32(min(max(level, 0), 1))
        return AudioObjectSetPropertyData(dev, &addr, 0, nil, UInt32(MemoryLayout<Float32>.size), &v) == noErr
    }

    static func muted() -> Bool? {
        guard let dev = outputDevice() else { return nil }
        var addr = AudioObjectPropertyAddress(
            mSelector: kAudioDevicePropertyMute, mScope: kAudioDevicePropertyScopeOutput,
            mElement: kAudioObjectPropertyElementMain)
        var v = UInt32(0)
        var size = UInt32(MemoryLayout<UInt32>.size)
        return AudioObjectGetPropertyData(dev, &addr, 0, nil, &size, &v) == noErr ? v != 0 : nil
    }

    static func setMuted(_ on: Bool) -> Bool {
        guard let dev = outputDevice() else { return false }
        var addr = AudioObjectPropertyAddress(
            mSelector: kAudioDevicePropertyMute, mScope: kAudioDevicePropertyScopeOutput,
            mElement: kAudioObjectPropertyElementMain)
        var v = UInt32(on ? 1 : 0)
        return AudioObjectSetPropertyData(dev, &addr, 0, nil, UInt32(MemoryLayout<UInt32>.size), &v) == noErr
    }
}
