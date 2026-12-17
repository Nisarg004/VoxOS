import AppKit
import ApplicationServices
import Foundation
import VoxCore
import VoxEyes
import VoxGuard

/// What the target preview shows before an action (PRD §11.2): the target's frame (AX global, top-left
/// origin), the step's label and position in the plan, its risk, and for how long.
public struct PreviewRequest: Sendable, Equatable {
    public var frame: CGRect?
    public var label: String
    public var risk: Risk?
    public var duration: Duration
    public var stepIndex: Int?
    public var stepCount: Int?

    public init(
        frame: CGRect?, label: String, risk: Risk? = nil, duration: Duration, stepIndex: Int? = nil,
        stepCount: Int? = nil
    ) {
        self.frame = frame
        self.label = label
        self.risk = risk
        self.duration = duration
        self.stepIndex = stepIndex
        self.stepCount = stepCount
    }
}

/// Shows the target outline before an action (PRD §4.4): VoxFace's `TargetPreview` in the app; tests pass
/// nil. Called on the main actor.
public protocol PreviewPresenter: AnyObject, Sendable {
    @MainActor func show(_ request: PreviewRequest)
}

/// An action failure with its protocol code (`act.result.error.code`).
public struct ActFailure: Error, Equatable, Sendable {
    public var code: ActErrorCode
    public var message: String
    public init(_ code: ActErrorCode, _ message: String) {
        self.code = code
        self.message = message
    }
}

/// Executes `act.execute` (PRD §4.3 T0 + T2, §4.4, §4.5). Every check that keeps the user safe happens here, in
/// the app, independent of the brain: pause state, preview-before-act, rate limit, target freshness, secure
/// fields. A stop (Esc, Stop, takeover, screen lock) cancels the action in flight.
public actor ActionExecutor {
    public struct Options: Sendable {
        /// Transit slack when checking that the preview was shown long enough.
        public var previewTolerance: Duration = .milliseconds(30)
        /// Delay between typed characters (keeps apps that coalesce input happy; also the cancel granularity).
        public var keystrokeDelay: Duration = .milliseconds(6)
        public var rateLimit = 8
        public init() {}
    }

    struct Preview {
        let received: ContinuousClock.Instant
        let previewMs: Int
        let risk: Risk?
    }

    let guardState: GuardState
    private let store: SnapshotStore
    /// Vision captures (T4): point targets are checked against the capture they came from.
    let vision: VisionStore
    private let perceiver: Perceiver
    private let reader = AXReader()
    private let log: Log
    let options: Options
    private weak var presenter: (any PreviewPresenter)?
    private var previews: [String: Preview] = [:]
    private var limiter: RateLimiter
    private var current: Task<ActResult, Never>?
    /// When the last stop happened (for the kill-switch latency measurement in act.result).
    public private(set) var lastStopLatency: Duration?
    /// One acting VoxOS per Mac (ADR-0030); nil in tests.
    private let actingLock: ActingLock?
    private var lockTouched: ContinuousClock.Instant?
    static let lockIdle: Duration = .seconds(10)

    public init(
        guardState: GuardState, store: SnapshotStore, perceiver: Perceiver = Perceiver(), log: Log,
        presenter: (any PreviewPresenter)? = nil, options: Options = Options(), vision: VisionStore = VisionStore(),
        actingLock: ActingLock? = nil
    ) {
        self.actingLock = actingLock
        self.guardState = guardState
        self.store = store
        self.vision = vision
        self.perceiver = perceiver
        self.log = log.child("hands")
        self.presenter = presenter
        self.options = options
        limiter = RateLimiter(limit: options.rateLimit)
    }

    /// Wire the guard's stops to cancellation. Call once.
    public func attachGuard() {
        guardState.onStop { [weak self] stop in
            Task { await self?.cancelCurrent(stop) }
        }
    }

    private func cancelCurrent(_ stop: GuardState.Stop) {
        guard let current else { return }
        current.cancel()
        log.info("hands.cancelled", ["reason": stop.reason.rawValue])
    }

    /// A new command from the user (the fast path, ADR-0025): ends a pause left by an earlier run — only one that
    /// happened before the command was given (`commandAt`). A stop after that stays. Returns whether acting is free.
    @discardableResult
    public func beginCommand(at commandAt: ContinuousClock.Instant) -> Bool {
        guardState.resume(ifStoppedBefore: commandAt)
    }

    // MARK: Preview

    public func preview(_ p: ActPreview) async {
        // Show-only modes (ADR-0030): the user is meant to move the mouse while being shown, so a preview there
        // never arms takeover detection.
        if !guardState.showOnly { guardState.arm() }
        previews[p.actionID] = Preview(received: .now, previewMs: p.previewMS, risk: p.risk)
        if previews.count > 64, let oldest = previews.min(by: { $0.value.received < $1.value.received })?.key {
            previews.removeValue(forKey: oldest)
        }
        let request = PreviewRequest(
            frame: p.targetFrame.map(CGRect.init(rect:)), label: p.label, risk: p.risk,
            duration: .milliseconds(max(p.previewMS, 0) + 150), stepIndex: p.stepIndex, stepCount: p.stepCount)
        if let presenter {
            await MainActor.run { presenter.show(request) }
        }
    }

    // MARK: Execute

    public func execute(_ request: ActExecute) async -> ActResult {
        let started = ContinuousClock.now
        func fail(_ f: ActFailure) -> ActResult {
            log.info("hands.refused", ["action": request.action.type.rawValue, "code": f.code.rawValue])
            return ActResult(
                actionID: request.actionID, durationMS: (ContinuousClock.now - started).milliseconds,
                error: ActError(code: f.code, message: f.message), method: nil, ok: false, postStateHash: nil,
                value: nil)
        }
        if let refusal = await admit(request) { return fail(refusal) }

        let work = Task { [self] () -> ActResult in
            do {
                let (method, value) = try await perform(request)
                return ActResult(
                    actionID: request.actionID, durationMS: (ContinuousClock.now - started).milliseconds, error: nil,
                    method: method, ok: true, postStateHash: nil, value: value)
            } catch let f as ActFailure {
                return ActResult(
                    actionID: request.actionID, durationMS: (ContinuousClock.now - started).milliseconds,
                    error: ActError(code: f.code, message: f.message), method: nil, ok: false, postStateHash: nil,
                    value: nil)
            } catch {
                let code: ActErrorCode = error is CancellationError ? .cancelled : .failed
                return ActResult(
                    actionID: request.actionID, durationMS: (ContinuousClock.now - started).milliseconds,
                    error: ActError(code: code, message: "\(error)"), method: nil, ok: false, postStateHash: nil,
                    value: nil)
            }
        }
        current = work
        var result = await work.value
        current = nil
        if let stop = guardState.paused, stop.at >= started {
            // Stopped while running: report it as cancelled even if the last step happened to finish.
            lastStopLatency = ContinuousClock.now - stop.at
            result = ActResult(
                actionID: result.actionID, durationMS: result.durationMS,
                error: ActError(
                    code: .cancelled,
                    message: String(
                        format: "stopped: %@ (%.1f ms after the input)", stop.reason.rawValue,
                        lastStopLatency!.milliseconds)),
                method: result.method, ok: false, postStateHash: nil, value: nil)
            log.info(
                "hands.stopped",
                [
                    "reason": stop.reason.rawValue,
                    "stop_latency_ms": String(format: "%.1f", lastStopLatency!.milliseconds),
                ])
        }
        return result
    }

    /// The guard checks every action passes before anything happens (ADR-0006 §3): hold, pause, preview shown for
    /// its full time (non-zero when risky), rate limit. Nil = admitted. Consumes the action's preview.
    private func admit(_ request: ActExecute) async -> ActFailure? {
        // Hands-free speech during the run (ADR-0010): wait until the brain says whether it was a control phrase.
        if let hold = guardState.hold {
            let started = ContinuousClock.now
            log.info("hands.held", ["action": request.action.type.rawValue, "utterance": hold.utteranceID])
            await guardState.waitWhileHeld()
            log.info(
                "hands.hold_over", ["waited_ms": String(format: "%.0f", (ContinuousClock.now - started).milliseconds)])
        }
        if let stop = guardState.paused {
            return ActFailure(.paused, "run is paused (\(stop.reason.rawValue)); waiting for the brain to resume")
        }
        // The acting mode (ADR-0030), checked here in the app whatever the brain sends.
        let mode = guardState.mode
        let effect = Self.hasSideEffect(request.action.type)
        if mode == .guide, effect {
            return ActFailure(.modeRefused, "Guide mode: VoxOS shows the steps and never acts")
        }
        if !GuardState.isShowOnly(mode) { guardState.arm() }
        guard effect else { return nil }
        guard let p = previews.removeValue(forKey: request.actionID) else {
            return ActFailure(.noPreview, "no act.preview for \(request.actionID)")
        }
        let risky = (request.risk ?? p.risk ?? .low) != .low
        if risky, p.previewMs == 0 {
            return ActFailure(.noPreview, "risky steps need a non-zero preview")
        }
        let shown = ContinuousClock.now - p.received
        if shown + options.previewTolerance < .milliseconds(p.previewMs) {
            return ActFailure(.noPreview, "executed \(shown.milliseconds) ms after a \(p.previewMs) ms preview")
        }
        if mode == .dryRun {
            // Every check passed, and nothing happens: the step was shown, not done.
            return ActFailure(.dryRun, "Dry-run mode: shown, not done")
        }
        guard claimActing() else {
            return ActFailure(.busy, "another VoxOS is acting on this Mac; try again when it has finished")
        }
        guard limiter.allow() else {
            return ActFailure(.rateLimited, "more than \(options.rateLimit) actions per second")
        }
        return nil
    }

    /// Claims the acting lock for this action and gives it up after `lockIdle` without actions.
    private func claimActing() -> Bool {
        guard let actingLock else { return true }
        guard actingLock.tryClaim() else { return false }
        lockTouched = .now
        Task { [weak self] in
            try? await Task.sleep(for: Self.lockIdle + .milliseconds(100))
            await self?.releaseActingIfIdle()
        }
        return true
    }

    private func releaseActingIfIdle() {
        guard let touched = lockTouched else { return }
        guard ContinuousClock.now - touched >= Self.lockIdle, current == nil else {
            // Still acting (a long action) or touched again: look again later, so the lock is never kept forever.
            Task { [weak self] in
                try? await Task.sleep(for: .seconds(2))
                await self?.releaseActingIfIdle()
            }
            return
        }
        actingLock?.release()
        lockTouched = nil
    }

    // MARK: Authorize (T3, ADR-0014)

    /// `act.authorize`: the brain performs a browser (DOM) action itself over CDP, but only after the app's guard
    /// admits it here, with exactly the checks `execute` runs. Nothing is performed. Only tier T3 is accepted.
    public func authorize(_ request: ActExecute) async -> ActResult {
        let started = ContinuousClock.now
        func reply(_ failure: ActFailure?) -> ActResult {
            if let failure {
                log.info(
                    "hands.refused",
                    ["action": request.action.type.rawValue, "code": failure.code.rawValue, "tier": "T3"])
            }
            return ActResult(
                actionID: request.actionID, durationMS: (ContinuousClock.now - started).milliseconds,
                error: failure.map { ActError(code: $0.code, message: $0.message) },
                method: failure == nil ? "authorized" : nil, ok: failure == nil, postStateHash: nil, value: nil)
        }
        guard request.tier == .t3 else {
            return reply(ActFailure(.unsupported, "act.authorize is for browser (T3) actions only"))
        }
        return reply(await admit(request))
    }

    static func hasSideEffect(_ t: ActionType) -> Bool { t != .read && t != .waitFor }

    // MARK: Target resolution

    struct Target {
        let element: AXUIElement
        let node: AXNode
        let pid: pid_t
    }

    /// Resolves `candidate_id` (+ `state_hash`) or a fingerprint, re-reads the element and refuses if it changed.
    func resolve(_ request: ActExecute) async throws -> Target? {
        guard let target = request.action.target else { return nil }
        if let id = target.candidateID {
            guard let hash = request.stateHash else {
                throw ActFailure(.staleState, "candidate_id needs the state_hash it came from")
            }
            guard let entry = store.entry(hash) else {
                throw ActFailure(.staleState, "unknown state \(hash.prefix(16))…; perceive again")
            }
            guard let flat = entry.nodes[id], let handle = flat.node.handle else {
                throw ActFailure(.notFound, "no candidate \(id) in that state")
            }
            let now = reader.walk(
                handle.element, budget: WalkBudget(maxNodes: 200, maxDepth: 3, maxTime: .milliseconds(300)))
            if now.root.role == "AXUnknown" {
                throw ActFailure(.staleState, "target is gone")
            }
            if let expected = entry.elementHashes[id], StateHash.element(now.root) != expected {
                throw ActFailure(.staleState, "target changed since perception")
            }
            return Target(element: handle.element, node: now.root, pid: pid_t(entry.app.pid ?? 0))
        }
        guard let fp = target.fingerprint else { throw ActFailure(.notFound, "target has neither id nor fingerprint") }
        // Like keystrokes, a re-located target must name its app: never "whatever is frontmost".
        guard request.action.bundleID != nil else {
            throw ActFailure(.notFound, "a fingerprint-only target needs bundle_id")
        }
        // Re-locate on a fresh read.
        let query = ElementQuery(
            candidateID: nil, fingerprint: fp, labelContains: nil, role: nil, subrole: nil, title: nil,
            titleContains: nil)
        let screens = await MainActor.run { Screens.frames() }
        let snap: PerceptionSnapshot
        do {
            snap = try await perceiver.perceive(
                PerceiveRequest(scope: .window, bundleID: request.action.bundleID, max: 1, locate: [query]),
                screens: screens)
        } catch let e as PerceptionError {
            throw ActFailure(e == .accessibilityNotGranted ? .permissionMissing : .notFound, e.message)
        }
        guard let id = snap.result.located?.first?.candidateID, let flat = snap.candidates[id],
            let handle = flat.node.handle
        else { throw ActFailure(.notFound, "no element matches the fingerprint") }
        return Target(element: handle.element, node: flat.node, pid: pid_t(snap.result.app.pid ?? 0))
    }

    /// The app to send keys to when the action has no target. It must be named: keystrokes never go to
    /// "whatever is frontmost" (that is usually the user's own app).
    func targetPID(for action: Action) throws -> pid_t {
        guard let bundleID = action.bundleID else {
            throw ActFailure(.notFound, "\(action.type.rawValue) without a target needs bundle_id")
        }
        do {
            return try perceiver.resolveTarget(bundleID: bundleID).pid
        } catch let e as PerceptionError {
            throw ActFailure(.notFound, e.message)
        }
    }

    // MARK: Secure-field guard (PRD §4.4: never type or paste into a secure field)

    static let textEntry: Set<ActionType> = [.setValue, .typeText, .keyCombo, .selectOption]

    func secureGuard(_ action: Action, target: Target?, pid: pid_t) throws {
        guard Self.textEntry.contains(action.type) else { return }
        if let target, target.node.isSecure || Self.isSecure(target.element) {
            throw ActFailure(.handoffRequiredSecureField, "target is a secure text field: the user types it")
        }
        // Keys go to the focused element: never let them land in a secure field either.
        let app = AXUIElementCreateApplication(pid)
        if let focused = reader.element(app, kAXFocusedUIElementAttribute), Self.isSecure(focused) {
            throw ActFailure(.handoffRequiredSecureField, "the focused element is a secure text field")
        }
    }

    static func isSecure(_ el: AXUIElement) -> Bool {
        var role: CFTypeRef?
        var subrole: CFTypeRef?
        AXUIElementCopyAttributeValue(el, kAXRoleAttribute as CFString, &role)
        AXUIElementCopyAttributeValue(el, kAXSubroleAttribute as CFString, &subrole)
        return (role as? String) == AXRoles.secureTextField || (subrole as? String) == AXRoles.secureTextField
    }

    // MARK: Actions

    func perform(_ request: ActExecute) async throws -> (method: String, value: String?) {
        let action = request.action
        if let point = action.target?.point { return try await performAtPoint(request, point: point) }
        let target = try await resolve(request)
        try Task.checkCancellation()
        switch action.type {
        case .actionTypeOpen: return try await open(action)
        case .applescript: return try await appleScript(action)
        case .quitApp: return try await quitApp(action)
        case .hideApp: return try await hideApp(action)
        case .menuCommand: return try await menuCommand(action)
        case .setVolume: return try setVolume(action.value ?? "")
        case .adapter: return try await adapter(action)
        case .closeWindow, .minimizeWindow: return try windowAction(action)
        case .waitFor: throw ActFailure(.unsupported, "wait_for is evaluated by the brain's verifier")
        case .read: return try await read(action, target)
        default: break
        }
        let pid = try target?.pid ?? targetPID(for: action)
        try secureGuard(action, target: target, pid: pid)
        try Task.checkCancellation()
        switch action.type {
        case .click: return try await click(target)
        case .doubleClick: return try await pointerClick(target, button: .left, count: 2)
        case .rightClick:
            if let t = target, AXActions.has(t.element, kAXShowMenuAction) {
                try AXActions.perform(t.element, kAXShowMenuAction)
                return ("ax_show_menu", nil)
            }
            return try await pointerClick(target, button: .right, count: 1)
        case .focus:
            guard let t = target else { throw ActFailure(.notFound, "focus needs a target") }
            try AXActions.set(t.element, kAXFocusedAttribute, kCFBooleanTrue)
            return ("ax_focus", nil)
        case .setValue: return try await setValue(action.value ?? "", target, pid: pid)
        case .typeText: return try await typeText(action.value ?? "", target, pid: pid)
        case .keyCombo:
            let combo: KeyMap.Combo
            do { combo = try KeyMap.parse(action.keys ?? []) } catch {
                throw ActFailure(.failed, "bad key_combo \(action.keys ?? []): \(error)")
            }
            if let t = target { try? AXActions.set(t.element, kAXFocusedAttribute, kCFBooleanTrue) }
            EventSynth.key(combo, pid: pid)
            return ("key_events", nil)
        case .selectOption: return try await selectOption(action.value ?? "", target)
        case .scroll: return try scroll(action, target)
        default: throw ActFailure(.unsupported, "\(action.type.rawValue) is not available in this tier")
        }
    }

    func click(_ target: Target?) async throws -> (String, String?) {
        guard let t = target else { throw ActFailure(.notFound, "click needs a target") }
        let role = t.node.role
        if role == AXRoles.row || role == "AXCell" {
            // Rows select through AXSelected; AXPress on a row's text does nothing (bench-native notes).
            if (try? AXActions.set(t.element, kAXSelectedAttribute, kCFBooleanTrue)) != nil {
                return ("ax_select", nil)
            }
        }
        guard AXActions.has(t.element, kAXPressAction) else {
            return try await pointerClick(t, activating: true)
        }
        if (try? AXActions.perform(t.element, kAXPressAction)) != nil { return ("ax_press", nil) }
        // Some controls (e.g. alert buttons) ignore AXPress while their app is in the background.
        guard AXActions.exists(t.element) else { throw ActFailure(.failed, "AXPress failed and the target is gone") }
        try await activate(t.pid)
        if (try? AXActions.perform(t.element, kAXPressAction)) != nil { return ("ax_press_active", nil) }
        return try await pointerClick(t, activating: false)
    }

    func activate(_ pid: pid_t) async throws {
        guard let app = NSRunningApplication(processIdentifier: pid), !app.isActive else { return }
        _ = await MainActor.run { app.activate() }
        for _ in 0..<25 where !app.isActive { try await Task.sleep(for: .milliseconds(20)) }
        try await Task.sleep(for: .milliseconds(50))
    }

    /// Pointer click at the element's live centre, only while it still exists (never at a stale frame).
    func pointerClick(_ t: Target, activating: Bool) async throws -> (String, String?) {
        if activating { try await activate(t.pid) }
        guard AXActions.exists(t.element), let frame = AXActions.frame(t.element), frame.width > 0 else {
            throw ActFailure(.failed, "no live frame to click")
        }
        try Task.checkCancellation()
        let route = mouseRoute(t.pid)
        EventSynth.click(at: CGPoint(x: frame.midX, y: frame.midY), route: route)
        return ("cgevent_click" + route.methodSuffix, nil)
    }

    func pointerClick(_ target: Target?, button: CGMouseButton, count: Int) async throws -> (String, String?) {
        guard let t = target else { throw ActFailure(.notFound, "a pointer click needs a target") }
        try await activate(t.pid)
        guard AXActions.exists(t.element), let frame = AXActions.frame(t.element), frame.width > 0 else {
            throw ActFailure(.failed, "no live frame to click")
        }
        try Task.checkCancellation()
        let route = mouseRoute(t.pid)
        EventSynth.click(at: CGPoint(x: frame.midX, y: frame.midY), button: button, count: count, route: route)
        return ("cgevent_click" + route.methodSuffix, nil)
    }

    /// What a real click does to the user's pointer in the current mode (ADR-0030): Drive leaves it at the target;
    /// every other mode puts it straight back.
    func mouseRoute(_ pid: pid_t) -> EventSynth.MouseRoute {
        guardState.mode == .drive ? .stays : .returning
    }

    func setValue(_ value: String, _ target: Target?, pid: pid_t) async throws -> (String, String?) {
        guard let t = target else { throw ActFailure(.notFound, "set_value needs a target") }
        switch t.node.role {
        case "AXCheckBox", "AXRadioButton", "AXSwitch", "AXToggle":
            let want = ["1", "true", "on", "yes"].contains(value.lowercased())
            let have = (AXActions.value(t.element) as? NSNumber)?.boolValue ?? false
            if want != have { try AXActions.perform(t.element, kAXPressAction) }
            return ("ax_press_toggle", nil)
        case "AXSlider":
            guard let n = Double(value) else { throw ActFailure(.failed, "slider value must be a number") }
            if (try? AXActions.set(t.element, kAXValueAttribute, NSNumber(value: n))) != nil,
                let now = (AXActions.value(t.element) as? NSNumber)?.doubleValue, abs(now - n) < 0.5
            {
                return ("ax_set_value", nil)
            }
            return try await nudge(t, to: n)
        case "AXIncrementor", "AXStepper":
            return try await stepTo(value, t)
        case "AXPopUpButton", "AXMenuButton":
            return try await selectOption(value, target)
        case "AXDateTimeArea":
            let f = ISO8601DateFormatter()
            f.formatOptions = [.withFullDate]
            f.timeZone = .current
            guard let date = f.date(from: value) else { throw ActFailure(.failed, "date must be YYYY-MM-DD") }
            try AXActions.set(t.element, kAXValueAttribute, date as CFDate)
            return ("ax_set_value", nil)
        default:
            break
        }
        // Text: AXValue first, then safe paste when the app ignores it (stock SwiftUI fields do).
        if (try? AXActions.set(t.element, kAXValueAttribute, value as CFString)) != nil {
            try await Task.sleep(for: .milliseconds(30))
            if AXActions.stringValue(t.element) == value { return ("ax_set_value", nil) }
        }
        try await safePaste(value, into: t, pid: pid, replace: true)
        return ("safe_paste", nil)
    }

    /// Inserts text at the cursor through AX (`AXSelectedText`), no keyboard involved. Works on background apps.
    func axInsert(_ text: String, into t: Target) async throws -> Bool {
        let before = AXActions.stringValue(t.element) ?? ""
        guard (try? AXActions.set(t.element, kAXSelectedTextAttribute, text as CFString)) != nil else { return false }
        try await Task.sleep(for: .milliseconds(30))
        let now = AXActions.stringValue(t.element) ?? ""
        return now != before && now.contains(text)
    }

    /// Moves a slider with AXIncrement/AXDecrement until it is as close to `target` as its step allows.
    func nudge(_ t: Target, to target: Double) async throws -> (String, String?) {
        var best = Double.infinity
        for _ in 0..<200 {
            try Task.checkCancellation()
            guard let have = (AXActions.value(t.element) as? NSNumber)?.doubleValue else { break }
            let gap = abs(have - target)
            if gap < 0.5 { return ("ax_increment", nil) }
            if gap >= best {
                // Can't get closer with this slider's step size; the postcondition decides.
                return ("ax_increment", nil)
            }
            best = gap
            try AXActions.perform(t.element, have < target ? kAXIncrementAction : kAXDecrementAction)
            try await Task.sleep(for: .milliseconds(10))
        }
        throw ActFailure(.failed, "could not move the slider to \(target)")
    }

    func stepTo(_ value: String, _ t: Target) async throws -> (String, String?) {
        guard let want = Int(value) else { throw ActFailure(.failed, "stepper value must be an integer") }
        if (try? AXActions.set(t.element, kAXValueAttribute, NSNumber(value: want))) != nil,
            (AXActions.value(t.element) as? NSNumber)?.intValue == want
        {
            return ("ax_set_value", nil)
        }
        for _ in 0..<60 {
            try Task.checkCancellation()
            guard let have = (AXActions.value(t.element) as? NSNumber)?.intValue else { break }
            if have == want { return ("ax_increment", nil) }
            try AXActions.perform(t.element, have < want ? kAXIncrementAction : kAXDecrementAction)
            try await Task.sleep(for: .milliseconds(15))
        }
        throw ActFailure(.failed, "could not step to \(want)")
    }

    func typeText(_ text: String, _ target: Target?, pid: pid_t) async throws -> (String, String?) {
        if let t = target { try? AXActions.set(t.element, kAXFocusedAttribute, kCFBooleanTrue) }
        // Never type non-ASCII (e.g. Devanagari) through key events: layout dependent. Insert or paste it.
        if !text.allSatisfy({ $0.isASCII }) {
            guard let t = target else { throw ActFailure(.notFound, "non-ASCII text needs a target to paste into") }
            if try await axInsert(text, into: t) { return ("ax_insert_text", nil) }
            try await safePaste(text, into: t, pid: pid, replace: false)
            return ("safe_paste", nil)
        }
        for ch in text {
            try Task.checkCancellation()
            if guardState.paused != nil { throw CancellationError() }
            EventSynth.type(String(ch), pid: pid)
            try await Task.sleep(for: options.keystrokeDelay)
        }
        return ("key_events", nil)
    }

    /// Safe paste (PRD §4.4): save clipboard → set text → (⌘A) ⌘V → verify the field → restore clipboard.
    func safePaste(_ text: String, into t: Target, pid: pid_t, replace: Bool) async throws {
        try await safePaste(text, element: t.element, pid: pid, replace: replace)
    }

    /// The same for an element found without a perception target (app adapters, ADR-0027).
    func safePaste(_ text: String, element: AXUIElement, pid: pid_t, replace: Bool) async throws {
        let t = (element: element, pid: pid)
        let before = AXActions.stringValue(t.element) ?? ""
        let saved = await MainActor.run { ClipboardSnapshot.take() }
        await MainActor.run { ClipboardSnapshot.setString(text) }
        defer {
            // Restore after the app has read the pasteboard.
            Task {
                try? await Task.sleep(for: .milliseconds(250))
                await MainActor.run { saved.restore() }
            }
        }
        // ⌘V is a menu key equivalent: it only works in the active app.
        let app = NSRunningApplication(processIdentifier: pid)
        if let app, !app.isActive {
            _ = await MainActor.run { app.activate() }
            for _ in 0..<20 where !app.isActive { try await Task.sleep(for: .milliseconds(20)) }
        }
        try? AXActions.set(t.element, kAXFocusedAttribute, kCFBooleanTrue)
        try await Task.sleep(for: .milliseconds(40))
        try Task.checkCancellation()
        if Self.isSecure(t.element) { throw ActFailure(.handoffRequiredSecureField, "secure field") }
        if replace { EventSynth.key(try KeyMap.parse(["cmd", "a"]), pid: pid) }
        EventSynth.key(try KeyMap.parse(["cmd", "v"]), pid: pid)
        for _ in 0..<20 {
            try await Task.sleep(for: .milliseconds(25))
            let now = AXActions.stringValue(t.element) ?? ""
            if replace ? now == text : (now.contains(text) && now != before) { return }
        }
        throw ActFailure(.failed, "the field did not take the pasted text")
    }

    func selectOption(_ value: String, _ target: Target?) async throws -> (String, String?) {
        guard let t = target else { throw ActFailure(.notFound, "select_option needs a target") }
        if t.node.role == "AXComboBox" {
            try AXActions.set(t.element, kAXValueAttribute, value as CFString)
            return ("ax_set_value", nil)
        }
        try AXActions.perform(t.element, kAXPressAction)
        let deadline = ContinuousClock.now + .seconds(1.5)
        while ContinuousClock.now < deadline {
            try Task.checkCancellation()
            if let item = AXActions.findMenuItem(titled: value, under: t.element) {
                try AXActions.perform(item, kAXPressAction)
                return ("ax_menu_select", nil)
            }
            try await Task.sleep(for: .milliseconds(30))
        }
        // Close the menu we opened.
        if let pid = Optional(t.pid), pid > 0 { EventSynth.key(try KeyMap.parse(["escape"]), pid: pid) }
        throw ActFailure(.notFound, "no option \"\(value)\"")
    }

    func scroll(_ action: Action, _ target: Target?) throws -> (String, String?) {
        guard let t = target, let frame = t.node.frame else { throw ActFailure(.notFound, "scroll needs a target") }
        let lines = Int32(max(1, action.amount ?? 3))
        let (dy, dx): (Int32, Int32) =
            switch action.direction ?? .down {
            case .up: (lines, 0)
            case .down: (-lines, 0)
            case .scrollDirectionLeft: (0, lines)
            case .scrollDirectionRight: (0, -lines)
            }
        let route = mouseRoute(t.pid)
        EventSynth.scroll(at: CGPoint(x: frame.midX, y: frame.midY), dy: dy, dx: dx, route: route)
        return ("cgevent_scroll" + route.methodSuffix, nil)
    }

    func read(_ action: Action, _ target: Target?) async throws -> (String, String?) {
        if let t = target {
            if t.node.isSecure { return ("ax_read", nil) }  // never read a secret back
            return ("ax_read", AXActions.stringValue(t.element) ?? t.node.title ?? t.node.label)
        }
        if action.value == "clipboard" {
            return ("pasteboard", await MainActor.run { ClipboardSnapshot.string() })
        }
        throw ActFailure(.notFound, "read needs a target or value \"clipboard\"")
    }

    // MARK: T0

    func open(_ action: Action) async throws -> (String, String?) {
        let ok: Bool = await MainActor.run {
            if let s = action.url, let url = URL(string: s) {
                // In a named browser (ADR-0026). Two instances (the user's + VoxOS's Chrome): Launch Services can't
                // pick one, so refuse rather than open it in VoxOS's automation profile.
                if let id = action.bundleID {
                    guard NSRunningApplication.runningApplications(withBundleIdentifier: id).count <= 1,
                        let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: id)
                    else { return false }
                    let config = NSWorkspace.OpenConfiguration()
                    config.activates = true
                    NSWorkspace.shared.open([url], withApplicationAt: app, configuration: config)
                    return true
                }
                return NSWorkspace.shared.open(url)
            }
            if let path = action.path { return NSWorkspace.shared.open(URL(fileURLWithPath: path)) }
            // VoxOS's own browser instance (same bundle id as the user's Chrome) is never the target: activate the
            // user's instance, or start one when only VoxOS's runs (ADR-0025, S22).
            if let id = action.bundleID, let mine = AppInstances.user(id).first,
                NSRunningApplication.runningApplications(withBundleIdentifier: id).count > 1
            {
                return mine.activate()
            }
            // Launch or bring forward through Launch Services even when it is running: that also "reopens" an
            // app whose windows are all closed (it shows a window), which activate() alone doesn't (ADR-0023).
            if let id = action.bundleID, let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: id) {
                let config = NSWorkspace.OpenConfiguration()
                config.activates = true
                config.createsNewApplicationInstance = AppInstances.onlyVoxOSDriven(id)
                NSWorkspace.shared.openApplication(at: url, configuration: config)
                return true
            }
            if let id = action.bundleID,
                let app = NSRunningApplication.runningApplications(withBundleIdentifier: id).first
            {
                return app.activate()
            }
            return false
        }
        guard ok else { throw ActFailure(.failed, "could not open the url, path or app") }
        return ("workspace_open", nil)
    }

    // MARK: Desktop (ADR-0023)

    /// Asks the app to quit, as Quit in its menu would: unsaved work still prompts in the app. Never forced.
    func quitApp(_ action: Action) async throws -> (String, String?) {
        guard let id = action.bundleID else { throw ActFailure(.notFound, "quit_app needs bundle_id") }
        if id == Bundle.main.bundleIdentifier { throw ActFailure(.failed, "VoxOS does not quit itself") }
        let state: Bool? = await MainActor.run {
            let apps = AppInstances.user(id)  // never VoxOS's own browser instance
            if apps.isEmpty { return nil }
            return apps.map { $0.terminate() }.contains(true)
        }
        guard let asked = state else { return ("not_running", nil) }
        guard asked else { throw ActFailure(.failed, "\(id) refused to quit") }
        return ("terminate", nil)
    }

    /// A menu command (ADR-0025): AXPress on the live item at `value` (path joined by U+001F); when the item is
    /// disabled in AX (menus validate lazily) or the press fails, its own shortcut is sent to that app's pid.
    func menuCommand(_ action: Action) async throws -> (String, String?) {
        guard let id = action.bundleID else { throw ActFailure(.notFound, "menu_command needs bundle_id") }
        let path = (action.value ?? "").components(separatedBy: "\u{1F}").filter { !$0.isEmpty }
        let userPID: pid_t? = await MainActor.run { AppInstances.user(id).first?.processIdentifier }
        guard let pid = userPID else { throw ActFailure(.notFound, "\(id) is not running (for the user)") }
        guard let item = MenuIndex.find(pid: pid, path: path) else {
            throw ActFailure(.notFound, "no menu item \(path.joined(separator: " > ")) in \(id)")
        }
        let enabled = (MenuIndex.attr(item, kAXEnabledAttribute) as? Bool) ?? false
        if enabled, AXUIElementPerformAction(item, kAXPressAction as CFString) == .success {
            return ("ax_menu_press", nil)
        }
        guard let char = MenuIndex.string(item, "AXMenuItemCmdChar"), !char.isEmpty,
            let combo = try? KeyMap.parse(
                Self.shortcutKeys(char, (MenuIndex.attr(item, "AXMenuItemCmdModifiers") as? Int) ?? 0))
        else {
            throw ActFailure(.failed, "\(path.last ?? "") is disabled and has no shortcut")
        }
        EventSynth.key(combo, pid: pid)
        return ("menu_shortcut", nil)
    }

    /// AXMenuItemCmdModifiers → KeyMap names: bit 0 shift, bit 1 option, bit 2 control, bit 3 = no ⌘.
    static func shortcutKeys(_ char: String, _ mods: Int) -> [String] {
        var keys: [String] = []
        if mods & 8 == 0 { keys.append("cmd") }
        if mods & 1 != 0 { keys.append("shift") }
        if mods & 2 != 0 { keys.append("option") }
        if mods & 4 != 0 { keys.append("ctrl") }
        let names: [String: String] = ["\t": "tab", "\r": "return", " ": "space", "\u{1B}": "esc"]
        keys.append(names[char] ?? char.lowercased())
        return keys
    }

    /// Hides an app (as ⌘H would): reversible, nothing closes.
    func hideApp(_ action: Action) async throws -> (String, String?) {
        guard let id = action.bundleID else { throw ActFailure(.notFound, "hide_app needs bundle_id") }
        let state: (String, [pid_t])? = await MainActor.run {
            let apps = AppInstances.user(id)  // never VoxOS's own browser instance
            guard !apps.isEmpty else { return nil }
            if apps.allSatisfy(\.isHidden) { return ("already_hidden", []) }
            return apps.map { $0.hide() }.contains(true) ? ("hide", []) : ("refused", apps.map(\.processIdentifier))
        }
        guard let state else { throw ActFailure(.notFound, "\(id) is not running") }
        if state.0 != "refused" { return (state.0, nil) }
        // A background (menu-bar) app may not hide another app through NSRunningApplication (S21: refused);
        // the app's own AXHidden attribute does it.
        for pid in state.1 {
            try AXActions.set(AXUIElementCreateApplication(pid), kAXHiddenAttribute, kCFBooleanTrue)
        }
        return ("ax_hidden", nil)
    }

    /// The default output's volume: "level:N" (0–100), "delta:±N", "mute:true|false". Read back to verify.
    func setVolume(_ spec: String) throws -> (String, String?) {
        let parts = spec.split(separator: ":", maxSplits: 1).map(String.init)
        guard parts.count == 2 else { throw ActFailure(.failed, "set_volume needs level:N, delta:N or mute:B") }
        switch parts[0] {
        case "mute":
            let on = parts[1] == "true"
            guard SystemVolume.setMuted(on), SystemVolume.muted() == on else {
                throw ActFailure(.failed, "the output device did not change its mute state")
            }
            return ("coreaudio_mute", on ? "muted" : "unmuted")
        case "level", "delta":
            guard let n = Int(parts[1]), let now = SystemVolume.get() else {
                throw ActFailure(.failed, "the output device has no volume control")
            }
            let target = parts[0] == "level" ? Float(n) / 100 : now + Float(n) / 100
            let clamped = min(max(target, 0), 1)
            if clamped > 0, SystemVolume.muted() == true { _ = SystemVolume.setMuted(false) }
            guard SystemVolume.set(clamped), let after = SystemVolume.get(), abs(after - clamped) < 0.02 else {
                throw ActFailure(.failed, "the volume did not change")
            }
            return ("coreaudio_volume", String(Int((after * 100).rounded())))
        default:
            throw ActFailure(.failed, "unknown volume spec \(spec)")
        }
    }

    /// Closes or minimises the app's focused (else main) window through its own AX close button / minimised
    /// attribute: no pointer, no keys.
    func windowAction(_ action: Action) throws -> (String, String?) {
        let pid = try targetPID(for: action)
        let app = AXUIElementCreateApplication(pid)
        let window: AXUIElement
        if let focused = reader.element(app, kAXFocusedWindowAttribute) {
            window = focused
        } else if let main = reader.element(app, kAXMainWindowAttribute) {
            window = main
        } else {
            throw ActFailure(.notFound, "the app has no open window")
        }
        if action.type == .minimizeWindow {
            try AXActions.set(window, kAXMinimizedAttribute, kCFBooleanTrue)
            return ("ax_minimize", nil)
        }
        guard let close = reader.element(window, kAXCloseButtonAttribute) else {
            throw ActFailure(.notFound, "the window has no close button")
        }
        try AXActions.perform(close, kAXPressAction)
        return ("ax_close_window", nil)
    }

    func appleScript(_ action: Action) async throws -> (String, String?) {
        guard let source = action.script else { throw ActFailure(.failed, "applescript needs script") }
        let (output, error): (String?, String?) = await MainActor.run {
            var info: NSDictionary?
            let result = NSAppleScript(source: source)?.executeAndReturnError(&info)
            if let info { return (nil, (info[NSAppleScript.errorMessage] as? String) ?? "AppleScript error") }
            return (result?.stringValue, nil)
        }
        if let error { throw ActFailure(.failed, error) }
        return ("applescript", output)
    }
}

/// Thin AX helpers.
enum AXActions {
    static func has(_ el: AXUIElement, _ action: String) -> Bool {
        var names: CFArray?
        guard AXUIElementCopyActionNames(el, &names) == .success, let list = names as? [String] else { return false }
        return list.contains(action)
    }

    static func perform(_ el: AXUIElement, _ action: String) throws {
        let err = AXUIElementPerformAction(el, action as CFString)
        // -25205 (cannotComplete) is returned by e.g. alert buttons that tear their window down mid-call; the
        // action did happen. The verifier decides.
        guard err == .success || err == .cannotComplete else {
            throw ActFailure(.failed, "\(action) failed (AXError \(err.rawValue))")
        }
    }

    static func set(_ el: AXUIElement, _ attribute: String, _ value: CFTypeRef) throws {
        let err = AXUIElementSetAttributeValue(el, attribute as CFString, value)
        guard err == .success else { throw ActFailure(.failed, "set \(attribute) failed (AXError \(err.rawValue))") }
    }

    /// The element is still alive (its role can be read).
    static func exists(_ el: AXUIElement) -> Bool {
        var v: CFTypeRef?
        return AXUIElementCopyAttributeValue(el, kAXRoleAttribute as CFString, &v) == .success
    }

    static func frame(_ el: AXUIElement) -> CGRect? {
        var p: CFTypeRef?
        var z: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, kAXPositionAttribute as CFString, &p) == .success,
            AXUIElementCopyAttributeValue(el, kAXSizeAttribute as CFString, &z) == .success
        else { return nil }
        var point = CGPoint.zero
        var size = CGSize.zero
        guard AXValueGetValue(p as! AXValue, .cgPoint, &point), AXValueGetValue(z as! AXValue, .cgSize, &size) else {
            return nil
        }
        return CGRect(origin: point, size: size)
    }

    static func value(_ el: AXUIElement) -> AnyObject? {
        var v: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, kAXValueAttribute as CFString, &v) == .success else { return nil }
        return v
    }

    static func stringValue(_ el: AXUIElement) -> String? {
        switch value(el) {
        case let s as String: return s
        case let a as NSAttributedString: return a.string
        case let n as NSNumber: return n.stringValue
        default: return nil
        }
    }

    /// Depth-first search for an `AXMenuItem` whose title matches (case-insensitive), below `root`.
    static func findMenuItem(titled title: String, under root: AXUIElement, depth: Int = 4) -> AXUIElement? {
        guard depth > 0 else { return nil }
        var children: CFTypeRef?
        guard AXUIElementCopyAttributeValue(root, kAXChildrenAttribute as CFString, &children) == .success,
            let list = children as? [AXUIElement]
        else { return nil }
        for child in list {
            var role: CFTypeRef?
            var t: CFTypeRef?
            AXUIElementCopyAttributeValue(child, kAXRoleAttribute as CFString, &role)
            AXUIElementCopyAttributeValue(child, kAXTitleAttribute as CFString, &t)
            if (role as? String) == "AXMenuItem", (t as? String)?.lowercased() == title.lowercased() { return child }
            if let found = findMenuItem(titled: title, under: child, depth: depth - 1) { return found }
        }
        return nil
    }
}
