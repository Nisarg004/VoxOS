import AppKit
import ApplicationServices
import Foundation
import VoxCore
import VoxEyes
import VoxGuard

/// Teach mode's recorder (PRD §7.2, ADR-0016): watches the user's own input in one app and streams one
/// `teach.event` per action, with its target (hit-tested in the settled read taken before the action) and the
/// settled after-state. Input VoxOS synthesizes (tagged) and input on VoxOS's own windows is never recorded.
/// Secure fields never yield a value.
@MainActor
public final class TeachRecorder {
    public struct Active: Equatable, Sendable {
        public var sessionID: String
        public var bundleID: String
        public var appName: String
        public var pid: pid_t
        public var windowFrame: CGRect?
        public var started: Date

        public init(
            sessionID: String, bundleID: String, appName: String, pid: pid_t, windowFrame: CGRect?, started: Date
        ) {
            self.sessionID = sessionID
            self.bundleID = bundleID
            self.appName = appName
            self.pid = pid
            self.windowFrame = windowFrame
            self.started = started
        }
    }

    enum Item {
        case click(TeachEventKind, CGPoint, chain: [TeachLogic.HitLink], t: Int)
        case typingStart
        case typed(FlatNode?, String?, t: Int, readAfter: Bool)
        case key([String], t: Int)
        case note(TeachEventKind, String, t: Int)
        case refresh
    }

    public private(set) var active: Active?
    /// The face shows the teach frame while this is non-nil.
    public var onChange: ((Active?) -> Void)?

    private let perceiver: Perceiver
    private let log: Log
    private var target: TargetApp?
    private var send: (@Sendable (Envelope) async -> Void)?
    private var monitors: [Any] = []
    private var terminationObserver: (any NSObjectProtocol)?
    private var snapshot: Perceiver.FlatRead?
    private var seq = 0
    private(set) var sent = 0
    private var queue: [Item] = []
    private var worker: Task<Void, Never>?
    private var typingNode: FlatNode?
    /// The element whose value changes started the current typing (from the value watcher).
    private var typingElement: AXElementHandle?
    private var watcher: AXValueWatcher?
    private var typing = false
    private var typedValue: String?
    private var valueRead: Task<Void, Never>?
    private var downPoint: CGPoint?
    private var dragReported = false

    public init(perceiver: Perceiver = Perceiver(), log: Log) {
        self.perceiver = perceiver
        self.log = log.child("teach")
    }

    // MARK: Start / stop

    public func start(sessionID: String, bundleID: String?, send: @escaping @Sendable (Envelope) async -> Void) async
        -> TeachStatus
    {
        if let a = active {
            return TeachStatus(
                appName: a.appName, bundleID: a.bundleID, error: "already recording", events: sent, recording: true,
                sessionID: a.sessionID)
        }
        let target: TargetApp
        do {
            target = try perceiver.resolveTarget(bundleID: (bundleID?.isEmpty ?? true) ? nil : bundleID)
        } catch let e as PerceptionError {
            return failed(sessionID, e.message)
        } catch {
            return failed(sessionID, "\(error)")
        }
        if target.bundleID == Bundle.main.bundleIdentifier || target.bundleID == WindowVision.ownBundleID {
            return failed(sessionID, "VoxOS can't learn from its own windows")
        }
        self.target = target
        self.send = send
        seq = 0
        sent = 0
        queue.removeAll()
        typing = false
        typingNode = nil
        snapshot = await read()
        active = Active(
            sessionID: sessionID, bundleID: target.bundleID, appName: target.name, pid: target.pid,
            windowFrame: snapshot?.windowFrame, started: Date())
        installMonitors()
        onChange?(active)
        log.info("teach.started", ["app": target.bundleID])
        return TeachStatus(
            appName: target.name, bundleID: target.bundleID, error: nil, events: 0, recording: true,
            sessionID: sessionID)
    }

    /// Flushes pending typing, waits (≤ 4 s) for queued actions to be sent, and disarms.
    public func stop(sessionID: String? = nil) async -> TeachStatus {
        guard let a = active, sessionID == nil || sessionID == a.sessionID else {
            return TeachStatus(
                appName: nil, bundleID: nil, error: nil, events: sent, recording: false,
                sessionID: sessionID ?? "")
        }
        removeMonitors()
        flushTyping(readAfter: true)
        let deadline = ContinuousClock.now + .seconds(4)
        while worker != nil, ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(50))
        }
        worker?.cancel()
        worker = nil
        queue.removeAll()
        active = nil
        onChange?(nil)
        log.info("teach.stopped", ["events": "\(sent)"])
        return TeachStatus(
            appName: a.appName, bundleID: a.bundleID, error: nil, events: sent, recording: false,
            sessionID: a.sessionID)
    }

    private func failed(_ sessionID: String, _ message: String) -> TeachStatus {
        TeachStatus(appName: nil, bundleID: nil, error: message, events: 0, recording: false, sessionID: sessionID)
    }

    // MARK: Input

    private func installMonitors() {
        let mask: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .leftMouseDragged, .keyDown]
        if let m = NSEvent.addGlobalMonitorForEvents(
            matching: mask, handler: { [weak self] e in MainActor.assumeIsolated { self?.handle(e) } })
        {
            monitors.append(m)
        }
        guard let pid = target?.pid else { return }
        watcher = AXValueWatcher(pid: pid) { [weak self] element in
            let handle = AXElementHandle(element)
            Task { @MainActor in self?.valueChanged(handle) }
        }
        terminationObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didTerminateApplicationNotification, object: nil, queue: .main
        ) { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            guard app?.processIdentifier == pid else { return }
            MainActor.assumeIsolated { self?.targetQuit() }
        }
    }

    private func removeMonitors() {
        for m in monitors { NSEvent.removeMonitor(m) }
        monitors.removeAll()
        watcher?.stop()
        watcher = nil
        if let o = terminationObserver { NSWorkspace.shared.notificationCenter.removeObserver(o) }
        terminationObserver = nil
    }

    private func targetQuit() {
        guard let a = active else { return }
        Task {
            let st = await stop(sessionID: a.sessionID)
            let msg = TeachStatus(
                appName: st.appName, bundleID: st.bundleID, error: "\(a.appName) quit", events: st.events,
                recording: false, sessionID: st.sessionID)
            if let env = try? Envelope.make(.teachStatus, payload: msg) { await send?(env) }
        }
    }

    /// Exposed for tests.
    func handle(_ event: NSEvent) {
        guard active != nil, let target else { return }
        if let cg = event.cgEvent, cg.getIntegerValueField(.eventSourceUserData) == voxosEventMagic { return }
        let t = epochMilliseconds()
        switch event.type {
        case .leftMouseDown, .rightMouseDown:
            guard let p = event.cgEvent?.location else { return }
            downPoint = p
            dragReported = false
            let hit = Self.axHit(p)
            if let pid = hit?.pid, pid != target.pid {
                if pid == ProcessInfo.processInfo.processIdentifier { return }  // VoxOS's own panels
                flushTyping(readAfter: false)
                let other = NSRunningApplication(processIdentifier: pid)?.bundleIdentifier ?? "pid \(pid)"
                enqueue(.note(.otherApp, other, t: t))
                return
            }
            flushTyping(readAfter: false)
            let kind: TeachEventKind =
                event.type == .rightMouseDown ? .rightClick : (event.clickCount == 2 ? .doubleClick : .click)
            if event.clickCount > 2 { return }
            enqueue(.click(kind, p, chain: hit?.chain ?? [], t: t))
        case .leftMouseDragged:
            guard let start = downPoint, let p = event.cgEvent?.location, !dragReported else { return }
            if hypot(p.x - start.x, p.y - start.y) > 10 {
                dragReported = true
                enqueue(.note(.unsupported, "a drag (VoxOS can't repeat drags yet)", t: t))
            }
        case .keyDown:
            guard NSWorkspace.shared.frontmostApplication?.processIdentifier == target.pid else { return }
            let flags = event.cgEvent?.flags ?? []
            guard let names = TeachLogic.names(keyCode: CGKeyCode(event.keyCode), flags: flags) else { return }
            let chars = event.characters ?? ""
            let printable =
                !chars.isEmpty && chars.unicodeScalars.allSatisfy { !CharacterSet.controlCharacters.contains($0) }
            // Ask the app what has the focus now: the last settled read may predate the click into the field.
            let focus = Self.axFocus(pid: target.pid)
            if focus?.secure == true { return }  // never look at keys meant for a secure field
            let inText = typing || focus?.text == true
            switch TeachLogic.meaning(names: names, printable: printable, inTextField: inText) {
            case .typing:
                if typingNode?.node.isSecure == true { return }
                if !typing {
                    typing = true
                    typedValue = nil
                    enqueue(.typingStart)
                }
                scheduleValueRead()
            case .focusMove:
                flushTyping(readAfter: false)
                enqueue(.refresh)
            case .combo(let keys):
                flushTyping(readAfter: false)
                enqueue(.key(keys, t: t))
            case .ignore:
                return
            }
        default:
            return
        }
    }

    /// The app changed a value: if it is the focused, non-secure text input, the user is typing into it (keys,
    /// paste, dictation, autocomplete all end up here).
    private func valueChanged(_ handle: AXElementHandle) {
        guard active != nil, let target else { return }
        let el = handle.element
        AXUIElementSetMessagingTimeout(el, 0.25)
        var role: AnyObject?
        var subrole: AnyObject?
        AXUIElementCopyAttributeValue(el, kAXRoleAttribute as CFString, &role)
        AXUIElementCopyAttributeValue(el, kAXSubroleAttribute as CFString, &subrole)
        let r = role as? String ?? ""
        guard AXRoles.textInputs.contains(r), r != AXRoles.secureTextField,
            (subrole as? String) != AXRoles.secureTextField
        else { return }
        var focused: AnyObject?
        var isFocused = false
        if AXUIElementCopyAttributeValue(el, kAXFocusedAttribute as CFString, &focused) == .success {
            isFocused = (focused as? Bool) ?? false
        }
        guard isFocused else { return }  // the app changing another field is not the user typing
        _ = target
        if typing, let current = typingElement, current != handle {
            flushTyping(readAfter: false)
        }
        if !typing {
            typing = true
            typedValue = nil
            typingElement = handle
            enqueue(.typingStart)
        }
        scheduleValueRead()
    }

    /// Reads the typed field's value shortly after the last key (cheap: one AX attribute of a known element).
    private func scheduleValueRead() {
        valueRead?.cancel()
        valueRead = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(150))
            guard !Task.isCancelled, let self else { return }
            if let h = self.typingElement, let v = Self.axValue(h) {
                self.typedValue = v
            } else if let n = self.typingNode, let v = Self.axValue(n) {
                self.typedValue = v
            }
        }
    }

    private func flushTyping(readAfter: Bool) {
        guard typing else { return }
        typing = false
        valueRead?.cancel()
        var value = typedValue
        // The field's text right now, before the click that ended the typing lands.
        if let h = typingElement, let v = Self.axValue(h) {
            value = v
        } else if let n = typingNode, let v = Self.axValue(n) {
            value = v
        }
        enqueue(.typed(typingNode, value, t: epochMilliseconds(), readAfter: readAfter))
        typingNode = nil
        typingElement = nil
        typedValue = nil
    }

    // MARK: Processing (in order, one at a time)

    private func enqueue(_ item: Item) {
        queue.append(item)
        guard worker == nil else { return }
        worker = Task { [weak self] in
            while let self, !Task.isCancelled, !self.queue.isEmpty {
                let next = self.queue.removeFirst()
                await self.process(next)
            }
            self?.worker = nil
        }
    }

    private func read() async -> Perceiver.FlatRead? {
        guard let target else { return nil }
        let perceiver = perceiver
        let screens = Screens.frames()
        return try? await Task.detached { try perceiver.readFlat(target, screens: screens) }.value
    }

    private func settleAndRead() async -> (Perceiver.FlatRead?, String) {
        guard let target else { return (nil, "none") }
        let s = await perceiver.waitForSettle(pid: target.pid)
        return (await read(), s.outcome.rawValue)
    }

    private func process(_ item: Item) async {
        guard let target else { return }
        switch item {
        case .refresh:
            if let r = await read() { snapshot = r }
        case .typingStart:
            if let h = typingElement, let n = node(for: h) {
                typingNode = n
            } else if let s = snapshot, let i = TeachLogic.focusedInput(in: s.flat) {
                typingNode = s.flat[i]
                if typing { scheduleValueRead() }
            } else {
                // The field took focus after the last read (e.g. a click still settling): read again.
                if let r = await read() {
                    snapshot = r
                    if let i = TeachLogic.focusedInput(in: r.flat) { typingNode = r.flat[i] }
                }
            }
        case .typed(var node, var value, let t, let readAfter):
            if node == nil, let s = snapshot, let i = TeachLogic.focusedInput(in: s.flat) {
                node = s.flat[i]  // typing began while an earlier action was still settling
                value = value ?? Self.axValue(s.flat[i])
            }
            guard let node else {
                await emit(kind: .unsupported, t: t, note: "typing in a field VoxOS couldn't name")
                return
            }
            if node.node.isSecure { return }
            var after: Perceiver.FlatRead?
            var settle = "skipped"
            if readAfter { (after, settle) = await settleAndRead() }
            let before = snapshot
            let diff = TeachLogic.after(
                before: before?.flat ?? [], after: after?.flat ?? before?.flat ?? [], target: node,
                stateHash: after?.stateHash(bundleID: target.bundleID), windowTitle: after?.windowInfo?.title,
                settle: settle)
            let a = TeachAfter(
                appeared: diff.appeared, appearedText: diff.appearedText, disappearedText: diff.disappearedText,
                settle: diff.settle, stateHash: diff.stateHash, targetPresent: true, targetValue: value,
                windowTitle: diff.windowTitle)
            await emit(
                kind: .setValue, t: t, target: teachTarget(node, hit: true), value: value,
                beforeHash: before?.stateHash(bundleID: target.bundleID), after: a)
            if let after { snapshot = after }
        case .click(let kind, let p, let chain, let t):
            if snapshot == nil { snapshot = await read() }
            // What was under the pointer (asked live at input time) decides; geometry in the read is the fallback.
            let byChain = snapshot.flatMap { TeachLogic.hit(chain: chain, in: $0.flat) }
            guard let before = snapshot, let i = byChain ?? TeachLogic.hit(p, in: before.flat) else {
                await emit(kind: .unsupported, t: t, note: "a click on something VoxOS couldn't name")
                if let r = await read() { snapshot = r }
                return
            }
            let node = before.flat[i]
            let checked: Bool? = chain.isEmpty ? nil : byChain != nil
            let (after, settle) = await settleAndRead()
            if node.node.isSecure {
                await emit(kind: .secureFocus, t: t, target: teachTarget(node, hit: checked))
            } else {
                let diff = TeachLogic.after(
                    before: before.flat, after: after?.flat ?? [], target: node,
                    stateHash: after?.stateHash(bundleID: target.bundleID), windowTitle: after?.windowInfo?.title,
                    settle: settle)
                await emit(
                    kind: kind, t: t, target: teachTarget(node, hit: checked),
                    beforeHash: before.stateHash(bundleID: target.bundleID), after: diff)
            }
            if let after { snapshot = after }
        case .key(let keys, let t):
            let before = snapshot
            let focused = before.flatMap { s in TeachLogic.focusedInput(in: s.flat).map { s.flat[$0] } }
            let (after, settle) = await settleAndRead()
            let diff = TeachLogic.after(
                before: before?.flat ?? [], after: after?.flat ?? [], target: focused,
                stateHash: after?.stateHash(bundleID: target.bundleID), windowTitle: after?.windowInfo?.title,
                settle: settle)
            await emit(
                kind: .keyCombo, t: t, target: focused.map { teachTarget($0, hit: true) }, keys: keys,
                beforeHash: before?.stateHash(bundleID: target.bundleID), after: diff)
            if let after { snapshot = after }
        case .note(let kind, let note, let t):
            await emit(kind: kind, t: t, note: note)
        }
    }

    private func teachTarget(_ n: FlatNode, hit: Bool?) -> TeachTarget {
        TeachTarget(
            enabled: n.node.enabled, fingerprint: TeachLogic.fingerprint(n),
            frame: (n.node.frame ?? n.visibleFrame).map(Rect.init(cgRect:)), hitChecked: hit,
            secure: n.node.isSecure ? true : nil, value: TeachLogic.value(n))
    }

    private func emit(
        kind: TeachEventKind, t: Int, target: TeachTarget? = nil, value: String? = nil, keys: [String]? = nil,
        note: String? = nil, beforeHash: String? = nil, after: TeachAfter? = nil
    ) async {
        guard let a = active, let send else { return }
        let ev = TeachEvent(
            after: after, beforeHash: beforeHash, bundleID: a.bundleID, keys: keys, kind: kind, note: note, seq: seq,
            sessionID: a.sessionID, tMS: t, target: target, value: target?.secure == true ? nil : value)
        seq += 1
        guard let env = try? Envelope.make(.teachEvent, payload: ev) else { return }
        await send(env)
        sent += 1
        log.info("teach.event", ["kind": kind.rawValue, "seq": "\(ev.seq)"])
    }

    // MARK: AX helpers

    /// The element under a point at input time and its ancestors (up to the window), asked with a short timeout.
    static func axHit(_ p: CGPoint) -> (pid: pid_t, chain: [TeachLogic.HitLink])? {
        let system = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(system, 0.25)
        var hit: AXUIElement?
        guard AXUIElementCopyElementAtPosition(system, Float(p.x), Float(p.y), &hit) == .success, let hit else {
            return nil
        }
        var pid: pid_t = 0
        AXUIElementGetPid(hit, &pid)
        var chain: [TeachLogic.HitLink] = []
        var el: AXUIElement? = hit
        while let e = el, chain.count < 10 {
            AXUIElementSetMessagingTimeout(e, 0.25)
            let role = string(e, kAXRoleAttribute) ?? ""
            if role == "AXWindow" || role == "AXApplication" { break }
            chain.append(
                TeachLogic.HitLink(
                    role: role, identifier: string(e, kAXIdentifierAttribute), title: string(e, kAXTitleAttribute),
                    frame: frame(of: e)))
            var parent: AnyObject?
            guard AXUIElementCopyAttributeValue(e, kAXParentAttribute as CFString, &parent) == .success,
                let parent, CFGetTypeID(parent) == AXUIElementGetTypeID()
            else { break }
            el = (parent as! AXUIElement)
        }
        return (pid, chain)
    }

    static func string(_ e: AXUIElement, _ name: String) -> String? {
        var v: AnyObject?
        guard AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success else { return nil }
        return v as? String
    }

    static func frame(of el: AXUIElement) -> CGRect? {
        var pos: AnyObject?
        var size: AnyObject?
        AXUIElementCopyAttributeValue(el, kAXPositionAttribute as CFString, &pos)
        AXUIElementCopyAttributeValue(el, kAXSizeAttribute as CFString, &size)
        var p = CGPoint.zero
        var s = CGSize.zero
        guard let pos, let size, CFGetTypeID(pos) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID(),
            AXValueGetValue(pos as! AXValue, .cgPoint, &p), AXValueGetValue(size as! AXValue, .cgSize, &s)
        else { return nil }
        return CGRect(origin: p, size: s)
    }

    /// The focused element of an app right now: is it a text input, is it secure.
    static func axFocus(pid: pid_t) -> (text: Bool, secure: Bool)? {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.25)
        var el: AnyObject?
        guard AXUIElementCopyAttributeValue(app, kAXFocusedUIElementAttribute as CFString, &el) == .success,
            let el, CFGetTypeID(el) == AXUIElementGetTypeID()
        else { return nil }
        let e = el as! AXUIElement
        var role: AnyObject?
        var subrole: AnyObject?
        AXUIElementCopyAttributeValue(e, kAXRoleAttribute as CFString, &role)
        AXUIElementCopyAttributeValue(e, kAXSubroleAttribute as CFString, &subrole)
        let r = role as? String ?? ""
        let secure = r == AXRoles.secureTextField || (subrole as? String) == AXRoles.secureTextField
        return (AXRoles.textInputs.contains(r), secure)
    }

    /// The node of an element in the last read, reading again once if it isn't there.
    private func node(for h: AXElementHandle) -> FlatNode? {
        if let n = snapshot?.flat.first(where: { $0.node.handle == h }) { return n }
        return nil
    }

    static func axValue(_ h: AXElementHandle) -> String? {
        AXUIElementSetMessagingTimeout(h.element, 0.25)
        var v: AnyObject?
        guard AXUIElementCopyAttributeValue(h.element, kAXValueAttribute as CFString, &v) == .success else {
            return nil
        }
        return v as? String
    }

    /// A text field's current value (never a secure field's).
    static func axValue(_ n: FlatNode) -> String? {
        guard !n.node.isSecure, let h = n.node.handle else { return nil }
        AXUIElementSetMessagingTimeout(h.element, 0.25)
        var v: AnyObject?
        guard AXUIElementCopyAttributeValue(h.element, kAXValueAttribute as CFString, &v) == .success else {
            return nil
        }
        return v as? String
    }
}

/// Answers `teach.record` (start/stop) with `teach.status` (ADR-0016).
public actor TeachResponder {
    private let recorder: TeachRecorder
    public init(recorder: TeachRecorder) { self.recorder = recorder }

    public func run(client: IPCClient, messages: AsyncStream<Envelope>) async {
        for await env in messages where env.messageType == .teachRecord {
            guard let req = try? env.decodePayload(as: TeachRecord.self) else { continue }
            let recorder = recorder
            let status: TeachStatus
            switch req.action {
            case .start:
                status = await recorder.start(sessionID: req.sessionID, bundleID: req.bundleID) { env in
                    try? await client.send(env)
                }
            case .stop:
                status = await recorder.stop(sessionID: req.sessionID)
            }
            if let reply = try? Envelope.make(.teachStatus, payload: status, replyTo: env.id) {
                try? await client.send(reply)
            }
        }
    }
}
