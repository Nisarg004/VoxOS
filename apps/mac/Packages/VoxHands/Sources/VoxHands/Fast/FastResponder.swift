import AppKit
import Foundation
import VoxCore
import VoxGuard

/// Answers `fast.run` from the brain (ADR-0024): compile with T0, then run on the fast executor, or answer `ask` /
/// `pass`. `dry_run` compiles and resolves only (the `app_open` eval of the resolver).
public actor FastResponder {
    let executor: FastExecutor
    let log: Log
    let menus: MenuCache
    private var index: AppIndex?
    private var indexedAt: ContinuousClock.Instant?

    public init(hands: ActionExecutor, log: Log) {
        let menus = MenuCache()
        self.menus = menus
        self.executor = FastExecutor(hands: hands, log: log, menus: menus)
        self.log = log.child("fast")
    }

    /// Builds the app index now (startup), so the first command doesn't pay for it.
    public func warm() async {
        _ = await currentIndex(refresh: true)
        await MainActor.run { ScriptLibrary.shared.warm() }  // compile the adapter scripts once (ADR-0026)
    }

    func currentIndex(refresh: Bool = false) async -> AppIndex {
        if !refresh, let index { return index }
        let running: [(bundleID: String, name: String, path: String?)] = await MainActor.run {
            NSWorkspace.shared.runningApplications.compactMap { a in
                guard let id = a.bundleIdentifier, a.activationPolicy == .regular else { return nil }
                return (id, a.localizedName ?? id, a.bundleURL?.path)
            }
        }
        let fresh = AppIndex.scan(running: running)
        index = fresh
        indexedAt = .now
        log.info("fast.index", ["apps": String(fresh.entries.count)])
        return fresh
    }

    /// When an app comes to the front, read its menus and attach its AX observer in the background (read-only),
    /// so the first command in it doesn't pay for either (S22: ~300 ms each on first use).
    func prefetchOnActivation() {
        let menus = menus
        let center = NSWorkspace.shared.notificationCenter
        activationToken = center.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: nil
        ) { note in
            guard let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication,
                let id = app.bundleIdentifier, app.activationPolicy == .regular
            else { return }
            let pid = app.processIdentifier
            Task.detached(priority: .utility) {
                _ = await menus.items(bundleID: id)
                let token = AXEventHub.shared.listen(pid: pid) { _ in }
                AXEventHub.shared.cancel(token)
            }
        }
    }

    private var activationToken: (any NSObjectProtocol)?

    public func run(client: IPCClient, messages: AsyncStream<Envelope>) async {
        await warm()
        prefetchOnActivation()
        for await env in messages where env.messageType == .fastRun {
            guard let request = try? env.decodePayload(as: FastRun.self) else { continue }
            let result = await handle(request)
            guard
                let reply = try? Envelope.make(
                    .fastResult, payload: result, replyTo: env.id, taskID: env.taskID, stepID: env.stepID)
            else { continue }
            try? await client.send(reply)
        }
    }

    public func handle(_ request: FastRun) async -> FastResult {
        let t0 = ContinuousClock.now
        // When the user gave the command (the brain says how long ago it received it).
        let commandAt = t0 - .milliseconds(Int(request.receivedAgoMS ?? 0))
        if let program = request.program {
            // Already compiled and risk-checked by the brain (ADR-0025): run exactly this.
            return await execute(program, request: request, commandAt: commandAt, t0: t0, compileMs: 0)
        }
        let taskApp: String?
        if let pinned = request.bundleID {
            taskApp = pinned
        } else {
            taskApp = await MainActor.run { NSWorkspace.shared.frontmostApplication?.bundleIdentifier }
        }
        let running: Set<String> = await MainActor.run {
            Set(NSWorkspace.shared.runningApplications.compactMap(\.bundleIdentifier))
        }
        var menuItems: [String: [MenuItemInfo]] = [:]
        if let taskApp, running.contains(taskApp), let items = await menus.items(bundleID: taskApp) {
            menuItems[taskApp] = items
        }
        var compiler = FastCompiler(index: await currentIndex())
        func compileNow() -> FastCompiler.Outcome {
            compiler.compile(
                request.text, id: request.commandID, taskApp: taskApp, resolved: request.resolved ?? [:],
                menus: menuItems, running: running, contacts: contacts)
        }
        var contacts: [String: [ContactMatch]] = [:]
        var outcome = compileNow()
        for _ in 0..<3 {  // menus not read yet, or a person to look up in Contacts (ADR-0027)
            if case .needMenus(let bundle) = outcome {
                menuItems[bundle] = await menus.items(bundleID: bundle) ?? []
            } else if case .needContact(let name) = outcome {
                // No access to Contacts reads as "nobody found": WhatsApp then uses its own chat titles; Messages
                // passes (ADR-0027 §6).
                contacts[name.lowercased()] = (try? await ContactsLookup.find(name)) ?? []
            } else {
                break
            }
            outcome = compileNow()
        }
        if case .pass(let why) = outcome, why.hasPrefix("no app named"),
            let at = indexedAt, ContinuousClock.now - at > .seconds(30)
        {
            // An app installed since the last scan: rescan once, then try again.
            compiler = FastCompiler(index: await currentIndex(refresh: true))
            outcome = compileNow()
        }
        let compileMs = (ContinuousClock.now - t0).milliseconds
        func result(
            _ status: Status, ok: Bool? = nil, reason: String? = nil, program: VoxScript? = nil,
            steps: [FastStepTrace]? = nil, speak: String? = nil, askName: String? = nil, options: [FastOption]? = nil
        ) -> FastResult {
            FastResult(
                askName: askName, commandID: request.commandID, compileMS: compileMs, ok: ok, options: options,
                program: program, reason: reason, speak: speak, status: status, steps: steps,
                totalMS: (ContinuousClock.now - t0).milliseconds)
        }
        switch outcome {
        case .pass(let why):
            return result(.pass, reason: why)
        case .needMenus(let bundle):
            return result(.pass, reason: "menus of \(bundle) unreadable")
        case .needContact(let name):
            return result(.pass, reason: "contact \(name) not looked up")
        case .askContact(let name, let options):
            // Same one-word question as two apps: the pick comes back as `resolved[name] = "contact:<handle>"`.
            return result(
                .ask, reason: "\(options.count) numbers or people match \(name)", askName: name,
                options: options.map { o in
                    let tail = o.handle.contains("@") ? o.handle : "…" + String(o.handle.suffix(4))
                    let label = o.label.isEmpty ? "" : " \(o.label)"
                    return FastOption(bundleID: "contact:" + o.handle, name: "\(o.name)\(label) \(tail)", score: 1)
                })
        case .ask(let name, let options):
            return result(
                .ask, reason: "two apps match \(name)", askName: name,
                options: options.map { FastOption(bundleID: $0.entry.bundleID, name: $0.entry.name, score: $0.score) })
        case .program(let program):
            if request.dryRun == true { return result(.handled, ok: nil, reason: "dry run", program: program) }
            return await execute(program, request: request, commandAt: commandAt, t0: t0, compileMs: compileMs)
        }
    }

    func execute(
        _ program: VoxScript, request: FastRun, commandAt: ContinuousClock.Instant, t0: ContinuousClock.Instant,
        compileMs: Double
    ) async -> FastResult {
        func result(_ ok: Bool, reason: String?, steps: [FastStepTrace]?, speak: String?) -> FastResult {
            FastResult(
                askName: nil, commandID: request.commandID, compileMS: compileMs, ok: ok, options: nil,
                program: program, reason: reason, speak: speak, status: .handled, steps: steps,
                totalMS: (ContinuousClock.now - t0).milliseconds)
        }
        // Dry-run and Guide (ADR-0030): a program is shown, never run (each step would be refused anyway).
        let mode = executor.hands.guardState.mode
        if GuardState.isShowOnly(mode) {
            return result(
                false, reason: "\(mode.rawValue) mode: \(ActErrorCode.modeRefused.rawValue), nothing done", steps: [],
                speak: nil)
        }
        // A stop from an earlier run is cleared by this new command; one after the command was given is not.
        guard await executor.hands.beginCommand(at: commandAt) else {
            let why = executor.hands.guardState.paused?.reason.rawValue ?? "stop"
            return result(
                false, reason: "stopped (\(why)) after the command was given: nothing done", steps: [], speak: nil)
        }
        do {
            let run = await executor.run(program)
            log.info(
                "fast.run",
                [
                    "ok": String(run.ok), "steps": String(run.steps.count),
                    "ms": String(format: "%.0f", (ContinuousClock.now - t0).milliseconds),
                ])
            let answers = run.steps.compactMap { $0.op == VoxOp.mathEval.rawValue ? $0.value : nil }
            let speak = run.ok ? (answers.isEmpty ? program.speak : answers.joined(separator: ", ")) : nil
            return result(
                run.ok, reason: run.ok ? nil : run.steps.first { !$0.ok }?.error, steps: run.steps, speak: speak)
        }
    }
}
