import AppKit
import AudioToolbox
import CoreAudio
import Foundation
import VoxCore

/// Runs a VoxScript program (ADR-0024): steps whose dependencies are done run concurrently; every step with a side
/// effect goes through the app's guard (`ActionExecutor.preview` + `execute` → `admit`: hold, pause, kill switch,
/// takeover, rate limit); each op is verified by the event or read that proves it, with an op-specific timeout.
/// No fixed sleeps here (a test checks the source).
public actor FastExecutor {
    let hands: ActionExecutor
    let log: Log

    public init(hands: ActionExecutor, log: Log) {
        self.hands = hands
        self.log = log.child("fast")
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
