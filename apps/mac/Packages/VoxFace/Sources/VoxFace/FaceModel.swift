import AppKit
import Foundation
import Observation
import VoxCore
import VoxEar
import VoxGuard
import VoxHands

/// The face's live state (`FaceState`) plus what the user does with it: answers on trust cards, Pause /
/// Resume / Stop, typed commands. Feeds the reducer from the brain (IPC), the guard and the ear, and
/// schedules exactly one wake-up for the next time-based change (no polling: PRD §14 idle CPU).
@MainActor
@Observable
public final class FaceModel {
    public private(set) var state = FaceState()
    /// The clock the views render against; moves on every event and at each deadline.
    public private(set) var now = Date()
    /// Teach mode (ADR-0016): the app being taught while the recorder runs, and the review card's draft.
    public var teaching: TeachRecorder.Active?
    public private(set) var review: SkillReview?

    @ObservationIgnored private var client: IPCClient?
    @ObservationIgnored private var guardState: GuardState?
    @ObservationIgnored private var tick: Task<Void, Never>?
    @ObservationIgnored private let log: Log?
    /// Every event applied, newest last (the flow recorder and tests read it).
    @ObservationIgnored public private(set) var journal: [(Date, String)] = []
    @ObservationIgnored public var onEvent: ((FaceState.Event) -> Void)?

    public init(log: Log? = nil) {
        self.log = log?.child("face")
    }

    public var pulse: PulseState { state.pulse(at: now) }

    // MARK: Inputs

    public func apply(_ event: FaceState.Event, at time: Date = Date()) {
        state.apply(event, at: time)
        now = time
        journal.append((time, Self.describe(event)))
        if journal.count > 500 { journal.removeFirst(journal.count - 500) }
        onEvent?(event)
        schedule()
    }

    private func schedule() {
        tick?.cancel()
        guard let next = state.nextDeadline(after: now) else { return }
        let delay = max(0.01, next.timeIntervalSince(Date()))
        tick = Task { [weak self] in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled, let self else { return }
            self.now = Date()
            self.schedule()
        }
    }

    /// Subscribes to the brain's messages, the guard's stops and the ear's local events. Call before the
    /// client connects so nothing is missed.
    public func attach(client: IPCClient, guardState: GuardState, voice: VoiceResponder?) -> Task<Void, Never> {
        self.client = client
        self.guardState = guardState
        guardState.onStop { [weak self] stop in
            Task { @MainActor in self?.apply(.guardStopped(reason: stop.reason.rawValue)) }
        }
        voice?.onLocal = { [weak self] e in
            switch e {
            case .pressed: self?.apply(.voicePressed)
            case .released(let cancelled): self?.apply(.voiceReleased(cancelled: cancelled))
            case .level(let l): self?.levelChanged(l)
            }
        }
        let messages = client.messages()
        let states = Task { [weak self] in
            for await s in await client.connectionStates() {
                self?.apply(.connected(s == .connected))
            }
        }
        return Task { [weak self] in
            for await env in messages {
                guard let self else { break }
                self.handle(env)
            }
            states.cancel()
        }
    }

    /// Level changes are frequent (20/s while talking): update without journalling or rescheduling.
    private func levelChanged(_ l: Double) {
        guard state.listening else { return }
        state.apply(.level(l))
    }

    func handle(_ env: Envelope) {
        switch env.messageType {
        case .uiState: if let p = try? env.decodePayload(as: UIState.self) { apply(.uiState(p)) }
        case .taskUpdate: if let p = try? env.decodePayload(as: TaskUpdate.self) { apply(.task(p)) }
        case .actPreview: if let p = try? env.decodePayload(as: ActPreview.self) { apply(.preview(p)) }
        case .confirmRequest: if let p = try? env.decodePayload(as: ConfirmRequest.self) { apply(.confirm(p)) }
        case .choiceRequest: if let p = try? env.decodePayload(as: ChoiceRequest.self) { apply(.choice(p)) }
        case .handoffRequest: if let p = try? env.decodePayload(as: HandoffRequest.self) { apply(.handoff(p)) }
        case .requestClosed: if let p = try? env.decodePayload(as: RequestClosed.self) { apply(.closed(p)) }
        case .providerStatus: if let p = try? env.decodePayload(as: ProviderStatus.self) { apply(.providers(p)) }
        case .skillReview: if let p = try? env.decodePayload(as: SkillReview.self) { review = p }
        default: break
        }
    }

    // MARK: User actions

    /// An answer clicked (or keyed) on a trust card.
    public func respond(
        _ kind: UserResponseKind, requestID: String, choiceID: String? = nil, via: ResponseVia = .click
    ) {
        apply(.answered(requestID: requestID))
        send(.userResponse, UserResponse(choiceID: choiceID, kind: kind, requestID: requestID, via: via))
    }

    /// Pause: the guard stops the current action at once; the brain keeps the checkpoint.
    public func pause() {
        guardState?.trip(.stopButton)
        send(.runControl, RunControl(action: .pause, taskID: state.run?.traceID))
    }

    /// Resume a paused task: the one on screen, or one from the Console inbox.
    public func resume(taskID: String? = nil) {
        send(.runControl, RunControl(action: .resume, taskID: taskID ?? state.run?.traceID))
    }

    /// Stop: like pause, then the brain cancels the task (a paused one from the inbox: cancelled as it is).
    public func stop(taskID: String? = nil) {
        if taskID == nil || taskID == state.run?.traceID, state.run?.isActive == true {
            guardState?.trip(.stopButton)
        }
        send(.runControl, RunControl(action: .stop, taskID: taskID ?? state.run?.traceID))
    }

    // MARK: Teach mode

    public func teach(_ action: TeachControlAction, bundleID: String? = nil) {
        send(.teachControl, TeachControl(action: action, bundleID: bundleID))
    }

    /// The review card's answer (save with the user's edits, or discard).
    public func finishReview(_ result: SkillReviewResult) {
        guard review?.requestID == result.requestID else { return }
        review = nil
        send(.skillReviewResult, result)
    }

    public func command(_ text: String, bundleID: String?) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        send(.commandText, CommandText(bundleID: bundleID, text: t))
    }

    private func send<P: Encodable & Sendable>(_ type: MessageType, _ payload: P) {
        guard let client, let env = try? Envelope.make(type, payload: payload) else { return }
        let log = log
        Task {
            do { try await client.send(env) } catch { log?.warning("face.send_failed", ["type": type.rawValue]) }
        }
    }

    static func describe(_ e: FaceState.Event) -> String {
        switch e {
        case .connected(let ok): "connected \(ok)"
        case .uiState(let u): "ui.state \(u.pulse.rawValue)"
        case .task(let t): "task.update \(t.status.rawValue) steps=\(t.steps.count) current=\(t.currentStepID ?? "-")"
        case .preview(let p): "act.preview \(p.label)"
        case .confirm(let r): "confirm.request \(r.requestID)"
        case .choice(let r): "choice.request \(r.requestID)"
        case .handoff(let r): "handoff.request \(r.requestID) \(r.reason.rawValue)"
        case .closed(let c): "request.closed \(c.requestID) \(c.outcome.rawValue)"
        case .answered(let id): "answered \(id)"
        case .guardStopped(let r): "guard.stop \(r)"
        case .voicePressed: "voice.pressed"
        case .voiceReleased(let c): "voice.released cancelled=\(c)"
        case .level: "level"
        case .providers(let p): "provider.status \(p.mode.rawValue)"
        case .dismissSummary: "dismiss.summary"
        case .toggleMission: "toggle.mission"
        }
    }
}
