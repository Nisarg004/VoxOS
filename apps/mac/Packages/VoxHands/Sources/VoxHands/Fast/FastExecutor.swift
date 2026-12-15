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
            let alreadyFront = await MainActor.run { AppInstances.userIsFront(id) }
            let waiter = WorkspaceEvent(NSWorkspace.didActivateApplicationNotification, bundleID: id)
            let running = await MainActor.run { !AppInstances.user(id).isEmpty }
            let r = await act(step, Action.make(type: .actionTypeOpen, bundleID: id))
            guard r.ok else { return trace(false, "workspace", nil, error: r.error?.message) }
            // A running app activates in well under a second; a cold launch gets longer (SPEED_PLAN §2 floors).
            // Office apps can take 10–15 s to launch cold (S23b: Excel 13 s); still an event, not a poll.
            let ok =
                alreadyFront ? true : await waiter.wait(timeout: running ? .milliseconds(1500) : .seconds(20))
            let front = await MainActor.run { AppInstances.userIsFront(id) }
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
            guard let browser = step.app else {
                let r = await act(step, Action.make(type: .actionTypeOpen, url: url))
                return trace(
                    r.ok, "workspace", r.ok ? "NSWorkspace.open returned true" : nil, value: url,
                    error: r.error?.message)
            }
            // In a named browser: a running browser must show the page (below);
            // one that wasn't running must come to the front. "Already in front" alone proves nothing (S23: a
            // search was reported done with no tab opened).
            let pid: pid_t? = await MainActor.run { AppInstances.user(browser).first?.processIdentifier }
            let waiter = WorkspaceEvent(NSWorkspace.didActivateApplicationNotification, bundleID: browser)
            let titleBefore = pid.flatMap { Self.focusedWindowTitle(pid: $0) }
            let r = await act(step, Action.make(type: .actionTypeOpen, bundleID: browser, url: url))
            guard r.ok else { return trace(false, "workspace", nil, value: url, error: r.error?.message) }
            if let pid {
                // Proof = the page is showing: the browser's front window title holds the search words (Google and
                // YouTube put the query in the title), else the title changed from what it was (S23 gate review:
                // "any AX event" could be another tab's title ticking).
                // If the window already showed those words (the same search open before), nothing on screen can
                // tell the new page from the old: say so instead of claiming it (S23 gate reviews: "any AX event"
                // and the old title both gave false dones).
                let expected = Self.queryWords(url)
                if let expected, (titleBefore ?? "").lowercased().contains(expected) {
                    return trace(
                        false, "workspace", nil, value: url,
                        error: "this search was already showing; I can't confirm a new page opened")
                }
                let ok = await Self.axWait(pid: pid, timeout: .seconds(5)) {
                    guard let title = Self.focusedWindowTitle(pid: pid) else { return false }
                    if let expected { return title.lowercased().contains(expected) }
                    return title != titleBefore
                }
                return trace(
                    ok, "workspace", ok ? "front window shows the page" : nil, value: url,
                    error: ok ? nil : "the browser did not show the page")
            }
            let ok = await waiter.wait(timeout: .seconds(8))
            return trace(
                ok, "workspace", ok ? "\(browser) launched with the page" : nil, value: url,
                error: ok ? nil : "the browser did not come to the front")
        case .notesCreate, .remindersCreate, .calendarCreate, .textInsert, .folderOpen, .mediaPlay, .mediaPause,
            .mailDraft, .settingsOpen, .documentCreate, .messageDraft:
            return await runAdapter(step, trace: trace)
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
            AppInstances.user(id).first?.processIdentifier
        }
        guard let pid else { return trace(false, "menu", nil, nil, "\(id) is not running") }
        let front = await MainActor.run { AppInstances.userIsFront(id) }
        if !front {
            let waiter = WorkspaceEvent(NSWorkspace.didActivateApplicationNotification, bundleID: id)
            _ = await MainActor.run {
                AppInstances.user(id).first?.activate()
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

    /// An app adapter op (ADR-0026) through the guard, then verified by reading back what it made.
    func runAdapter(
        _ step: VoxStep, trace: (Bool, String, String?, String?, String?) -> FastStepTrace
    ) async -> FastStepTrace {
        let args = step.args.flatMap { try? JSONEncoder().encode($0) }.map { String(decoding: $0, as: UTF8.self) }
        // Finder already in front sends no activation: then nothing to wait for (S23: 1.5 s lost per folder).
        let finderFront = await MainActor.run {
            NSWorkspace.shared.frontmostApplication?.bundleIdentifier == Self.finder
        }
        let waitFinder =
            step.op == .folderOpen && !finderFront
            ? WorkspaceEvent(NSWorkspace.didActivateApplicationNotification, bundleID: Self.finder) : nil
        // Settings, messaging and document apps come to the front: waited for by event, never polled.
        let appWaiter: WorkspaceEvent? = await {
            guard [.settingsOpen, .messageDraft, .documentCreate].contains(step.op), let app = step.app else {
                return nil
            }
            let front = await MainActor.run { NSWorkspace.shared.frontmostApplication?.bundleIdentifier == app }
            return front ? nil : WorkspaceEvent(NSWorkspace.didActivateApplicationNotification, bundleID: app)
        }()
        let r = await act(
            step, Action.make(type: .adapter, bundleID: step.app, value: step.op.rawValue, script: args))
        let channel = r.method ?? "adapter"
        guard r.ok else { return trace(false, channel, nil, nil, r.error?.message) }
        let value = r.value ?? ""
        let a = step.args
        switch step.op {
        case .notesCreate:
            let text = await MainActor.run { try? ScriptLibrary.shared.call("notes", "note_text", [value]) }
            // The whole text, every line (S23 gate review: the first line alone left the body unchecked).
            guard let text, Self.loose(text).contains(Self.loose(a?.text ?? "")) else {
                return trace(false, channel, nil, value, "the new note could not be read back")
            }
            _ = await MainActor.run { try? ScriptLibrary.shared.call("notes", "show_note", [value]) }
            return trace(true, channel, "note \(value) read back", value, nil)
        case .textInsert:
            let ok = Self.loose(value).contains(Self.loose(a?.text ?? ""))
            return trace(ok, channel, ok ? "text read back" : nil, nil, ok ? nil : "the text is not in the field")
        case .mailDraft:
            let yes = await MainActor.run { try? ScriptLibrary.shared.call("mail", "draft_exists", [value]) }
            let ok = yes == "yes"
            return trace(ok, channel, ok ? "draft \(value) exists (not sent)" : nil, value, ok ? nil : "no draft")
        case .mediaPlay, .mediaPause:
            let want = step.op == .mediaPlay ? "playing" : "paused"
            let ok = value == want || (step.op == .mediaPause && value == "stopped")
            return trace(ok, channel, ok ? "player state \(value)" : nil, value, ok ? nil : "player state is \(value)")
        case .remindersCreate:
            let found = await MainActor.run { EventKitAdapter.shared.reminder(value)?.title }
            let ok = found == a?.title
            return trace(ok, channel, ok ? "reminder read back" : nil, value, ok ? nil : "the reminder is not there")
        case .calendarCreate:
            let found = await MainActor.run { EventKitAdapter.shared.event(value)?.title }
            let ok = found == a?.title
            return trace(ok, channel, ok ? "event read back" : nil, value, ok ? nil : "the event is not there")
        case .folderOpen:
            let name = FileManager.default.displayName(atPath: value)
            if let waitFinder { _ = await waitFinder.wait(timeout: .milliseconds(1500)) }
            // Finder has no second instance: read its pid from the workspace directly (S23: once nil via the
            // instance filter, cause not found).
            let pid = await MainActor.run {
                NSWorkspace.shared.runningApplications.first { $0.bundleIdentifier == Self.finder }?.processIdentifier
            }
            guard let pid else { return trace(false, channel, nil, value, "Finder is not running") }
            let ok = await Self.axWait(pid: pid, timeout: .milliseconds(1500)) {
                Self.focusedWindowTitle(pid: pid) == name
            }
            return trace(
                ok, channel, ok ? "Finder window \(name)" : nil, value, ok ? nil : "no Finder window for \(name)")
        case .settingsOpen:
            if let appWaiter { _ = await appWaiter.wait(timeout: .seconds(5)) }
            let want = Self.titleKey(a?.paneTitle ?? "")
            let pid = await MainActor.run {
                NSWorkspace.shared.runningApplications.first { $0.bundleIdentifier == step.app }?.processIdentifier
            }
            guard let pid else { return trace(false, channel, nil, value, "System Settings is not running") }
            let ok = await Self.axWait(pid: pid, timeout: .seconds(3)) {
                // Some panes add live status to the title ("Battery – Charging: 52%"): the pane name starts it.
                Self.titleKey(Self.focusedWindowTitle(pid: pid) ?? "").hasPrefix(want)
            }
            return trace(
                ok, channel, ok ? "Settings window \(a?.paneTitle ?? "")" : nil, value,
                ok ? nil : "System Settings did not show \(a?.paneTitle ?? "the pane")")
        case .documentCreate:
            let lib = ActionExecutor.documentApps[step.app ?? ""] ?? ""
            let text = await MainActor.run { try? ScriptLibrary.shared.call(lib, "doc_text", [value]) }
            let want = a?.text ?? ""
            let ok = text != nil && (want.isEmpty || Self.loose(text ?? "").contains(Self.loose(want)))
            if let appWaiter { _ = await appWaiter.wait(timeout: .seconds(5)) }
            return trace(
                ok, channel, ok ? "document \(value) read back" : nil, value,
                ok ? nil : "the new document could not be read back")
        case .messageDraft:
            // Proof = the text is in the app's focused text field (the chat's composer). Nothing is sent.
            if let appWaiter { _ = await appWaiter.wait(timeout: .seconds(8)) }
            let pid = await MainActor.run { AppInstances.user(step.app ?? "").first?.processIdentifier }
            guard let pid else { return trace(false, channel, nil, nil, "\(step.appName ?? "the app") is not running") }
            let want = Self.loose(a?.text ?? "")
            // By chat title (no number): the open chat must be that one, and its message box must hold the text.
            let chat = a?.handle == nil ? WhatsAppChat.key(a?.to ?? "") : nil
            let ok = await Self.axWait(pid: pid, timeout: .seconds(5)) {
                if let chat {
                    guard WhatsAppChat.openChat(pid: pid) == chat, let box = WhatsAppChat.composer(pid: pid),
                        let v = TextInsert.value(box)
                    else { return false }
                    return Self.loose(v).contains(want)
                }
                guard let el = TextInsert.focused(pid: pid), let v = TextInsert.value(el) else { return false }
                return Self.loose(v).contains(want)
            }
            return trace(
                ok, channel, ok ? "draft text in the composer (not sent)" : nil, nil,
                ok ? nil : "I couldn't see the draft in \(step.appName ?? "the app")'s message box")
        default:
            return trace(false, channel, nil, nil, "not an adapter op")
        }
    }

    static let finder = "com.apple.finder"

    /// Window titles compared loosely ("Wi‑Fi" has a non-breaking hyphen; "&" vs "and").
    static func titleKey(_ s: String) -> String {
        loose(s.replacingOccurrences(of: "\u{2011}", with: "-").replacingOccurrences(of: "&", with: "and"))
    }

    /// The search words of a search URL (`q`, `search_query`), lower case; nil for other URLs.
    static func queryWords(_ url: String) -> String? {
        guard let items = URLComponents(string: url)?.queryItems else { return nil }
        let q = items.first { $0.name == "q" || $0.name == "search_query" }?.value
        return q.map { $0.lowercased().trimmingCharacters(in: .whitespaces) }.flatMap { $0.isEmpty ? nil : $0 }
    }

    /// Case and space insensitive, for read-backs (Notes and fields may re-wrap or re-space text).
    static func loose(_ s: String) -> String {
        s.lowercased().components(separatedBy: .whitespacesAndNewlines).joined()
    }

    static func focusedWindowTitle(pid: pid_t) -> String? {
        let app = AXUIElementCreateApplication(pid)
        var w: CFTypeRef?
        guard AXUIElementCopyAttributeValue(app, kAXFocusedWindowAttribute as CFString, &w) == .success, let w,
            CFGetTypeID(w) == AXUIElementGetTypeID()
        else { return nil }
        var t: CFTypeRef?
        AXUIElementCopyAttributeValue(w as! AXUIElement, kAXTitleAttribute as CFString, &t)
        return t as? String
    }

    /// True as soon as `check` holds: checked now, then after each AX notification of the app, until `timeout`.
    static func axWait(pid: pid_t, timeout: Duration, _ check: @escaping @Sendable () -> Bool) async -> Bool {
        if check() { return true }
        let deadline = ContinuousClock.now + timeout
        while ContinuousClock.now < deadline {
            let change = AXChange()
            let token = AXEventHub.shared.listen(pid: pid) { change.fire($0) }
            if check() {
                AXEventHub.shared.cancel(token)
                return true
            }
            _ = await change.wait(timeout: deadline - ContinuousClock.now)
            AXEventHub.shared.cancel(token)
            if check() { return true }
        }
        return false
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

    /// Whether a notification has arrived.
    var seen: Bool {
        lock.lock()
        defer { lock.unlock() }
        return name != nil
    }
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
    static func make(
        type: ActionType, bundleID: String? = nil, url: String? = nil, value: String? = nil, script: String? = nil
    ) -> Action {
        Action(
            amount: nil, bundleID: bundleID, condition: nil, direction: nil, keys: nil, path: nil, script: script,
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
