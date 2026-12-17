import Foundation
import VoxCore
import VoxGuard

/// Routes `act.preview`, `act.execute` and `task.update` from the brain; reports guard stops as
/// `user.interrupt`.
public actor HandsResponder {
    public let executor: ActionExecutor
    private let guardState: GuardState
    private let log: Log

    public init(executor: ActionExecutor, guardState: GuardState, log: Log) {
        self.executor = executor
        self.guardState = guardState
        self.log = log.child("hands")
    }

    public func run(client: IPCClient) async {
        await run(client: client, messages: client.messages())
    }

    /// `messages` must be subscribed before the client connects, or early requests are missed.
    public func run(client: IPCClient, messages: AsyncStream<Envelope>) async {
        await executor.attachGuard()
        guardState.onStop { stop in
            Task {
                guard
                    let env = try? Envelope.make(.userInterrupt, payload: UserInterrupt(reason: stop.reason.interrupt))
                else { return }
                try? await client.send(env)
            }
        }
        // The acting mode (ADR-0030): the brain hears it now and after every change, so it plans show-only runs
        // in Dry-run and Guide. The app enforces the mode either way.
        guardState.onModeChange { mode, allowed in
            Task { await Self.sendMode(client, mode: mode, driveAllowed: allowed) }
        }
        await Self.sendMode(client, mode: guardState.mode, driveAllowed: guardState.driveAllowed)
        for await env in messages {
            switch env.messageType {
            case .actPreview:
                if let p = try? env.decodePayload(as: ActPreview.self) { await executor.preview(p) }
            case .actExecute:
                guard let request = try? env.decodePayload(as: ActExecute.self) else { continue }
                // Run concurrently so a long action doesn't block the next message (e.g. a preview).
                Task {
                    let result = await executor.execute(request)
                    guard
                        let reply = try? Envelope.make(
                            .actResult, payload: result, replyTo: env.id, taskID: env.taskID, stepID: env.stepID)
                    else { return }
                    try? await client.send(reply)
                }
            case .actAuthorize:
                // T3 (ADR-0014): the guard admits or refuses; the brain performs the DOM action itself.
                guard let request = try? env.decodePayload(as: ActExecute.self) else { continue }
                Task {
                    let result = await executor.authorize(request)
                    guard
                        let reply = try? Envelope.make(
                            .actResult, payload: result, replyTo: env.id, taskID: env.taskID, stepID: env.stepID)
                    else { return }
                    try? await client.send(reply)
                }
            case .taskUpdate:
                guard let update = try? env.decodePayload(as: TaskUpdate.self) else { continue }
                switch update.status {
                case .running, .planning:
                    guardState.resume()
                    guardState.armUntilDisarmed()
                case .done, .failed, .cancelled:
                    guardState.disarm()
                case .paused, .waitingUser:
                    guardState.disarm()
                }
            default:
                continue
            }
        }
    }

    static func sendMode(_ client: IPCClient, mode: ActingMode, driveAllowed: Bool) async {
        guard let env = try? Envelope.make(.modeState, payload: ModeState(driveAllowed: driveAllowed, mode: mode))
        else { return }
        try? await client.send(env)
    }
}
