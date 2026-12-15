import AppKit
import Foundation
import VoxCore

/// Answers `fast.run` from the brain (ADR-0024): compile with T0, then run on the fast executor, or answer `ask` /
/// `pass`. `dry_run` compiles and resolves only (the `app_open` eval of the resolver).
public actor FastResponder {
    let executor: FastExecutor
    let log: Log
    private var index: AppIndex?
    private var indexedAt: ContinuousClock.Instant?

    public init(hands: ActionExecutor, log: Log) {
        self.executor = FastExecutor(hands: hands, log: log)
        self.log = log.child("fast")
    }

    /// Builds the app index now (startup), so the first command doesn't pay for it.
    public func warm() async { _ = await currentIndex(refresh: true) }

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

    public func run(client: IPCClient, messages: AsyncStream<Envelope>) async {
        await warm()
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
        let taskApp: String?
        if let pinned = request.bundleID {
            taskApp = pinned
        } else {
            taskApp = await MainActor.run { NSWorkspace.shared.frontmostApplication?.bundleIdentifier }
        }
        var compiler = FastCompiler(index: await currentIndex())
        var outcome = compiler.compile(
            request.text, id: request.commandID, taskApp: taskApp, resolved: request.resolved ?? [:])
        if case .pass(let why) = outcome, why.hasPrefix("no app named"),
            let at = indexedAt, ContinuousClock.now - at > .seconds(30)
        {
            // An app installed since the last scan: rescan once, then try again.
            compiler = FastCompiler(index: await currentIndex(refresh: true))
            outcome = compiler.compile(
                request.text, id: request.commandID, taskApp: taskApp, resolved: request.resolved ?? [:])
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
        case .ask(let name, let options):
            return result(
                .ask, reason: "two apps match \(name)", askName: name,
                options: options.map { FastOption(bundleID: $0.entry.bundleID, name: $0.entry.name, score: $0.score) })
        case .program(let program):
            if request.dryRun == true { return result(.handled, ok: nil, reason: "dry run", program: program) }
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
                .handled, ok: run.ok, reason: run.ok ? nil : run.steps.first { !$0.ok }?.error, program: program,
                steps: run.steps, speak: speak)
        }
    }
}
