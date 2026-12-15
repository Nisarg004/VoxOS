import Foundation
import VoxCore

/// Everything the face shows (Pulse, voice bar, Mission Control, trust cards), as a pure value. `FaceModel`
/// feeds it events from the brain (IPC), the guard and the ear; the overlays only render it (ADR-0012).
///
/// The Pulse state is derived, in priority order: an open question (needs you) › the user is talking
/// (listening) › the run's status (planning / acting / needs you) › a short "done" or "stopped" flash ›
/// what the voice loop last said (listening / planning) › idle.
public struct FaceState: Equatable, Sendable {
    public struct Run: Equatable, Sendable {
        public var title: String
        public var traceID: String
        public var status: TaskStatus
        public var steps: [TaskStepView]
        public var currentStepID: String?
        public var startedAt: Date
        public var endedAt: Date?
        public var batch: BatchProgress?
        public var summary: String?
        public var outcome: String?

        public var isActive: Bool { [.planning, .running, .waitingUser].contains(status) }
        public var isPaused: Bool { status == .paused }
        public var verifiedCount: Int { steps.filter { $0.status == .verified }.count }
        public var failedCount: Int { steps.filter { $0.status == .failed }.count }
        /// "Step 4/6" for the current step (1-based), when known.
        public var currentStepPosition: (Int, Int)? {
            guard let id = currentStepID, let i = steps.firstIndex(where: { $0.id == id }) else { return nil }
            return (i + 1, steps.count)
        }
    }

    public enum Prompt: Equatable, Sendable {
        case confirm(ConfirmRequest, openedAt: Date)
        case choice(ChoiceRequest, openedAt: Date)
        case handoff(HandoffRequest, openedAt: Date)

        public var requestID: String {
            switch self {
            case .confirm(let r, _): r.requestID
            case .choice(let r, _): r.requestID
            case .handoff(let r, _): r.requestID
            }
        }

        public var openedAt: Date {
            switch self {
            case .confirm(_, let d), .choice(_, let d), .handoff(_, let d): d
            }
        }
    }

    /// The Done summary card (PRD §11.2 trust cards).
    public struct Summary: Equatable, Sendable {
        public var title: String
        public var text: String
        public var status: TaskStatus
        public var verified: Int
        public var failed: Int
        public var seconds: Double
        public var traceID: String
        public var shownAt: Date
    }

    /// The step being previewed (acting): drives the Pulse's Ember state and the target chip.
    public struct Target: Equatable, Sendable {
        public var label: String
        public var stepIndex: Int?
        public var stepCount: Int?
        public var risk: Risk?
        public var until: Date
    }

    public struct Flash: Equatable, Sendable {
        public var pulse: PulseState
        public var until: Date
    }

    // Brain / voice loop
    public var brainPulse: PulseState = .idle
    /// When key-up set "thinking" locally (S24); nil once the brain answered. Older than the hold → idle.
    public var releasedThinkingAt: Date?
    public static let releasedThinkingHold: TimeInterval = 10
    public var caption: String = ""
    public var partial: String = ""
    public var chips: [String] = []
    public var hint: String?
    public var captionAt: Date?
    public var mode: BrainMode?
    /// A cloud component is down (provider.status): the badge says so (flow I).
    public var degraded: [String] = []
    public var connected = false

    // Run
    public var run: Run?
    public var target: Target?
    public var prompts: [Prompt] = []
    public var summary: Summary?
    public var flash: Flash?
    public var stopReason: String?

    // Ear
    public var listening = false
    public var level: Double = 0

    // Mission Control
    public var missionCollapsed = false

    public static let doneHold: TimeInterval = 1.5
    public static let stoppedHold: TimeInterval = 3
    public static let captionHold: TimeInterval = 4
    public static let summaryHold: TimeInterval = 6
    public static let failureSummaryHold: TimeInterval = 12
    /// Mission Control stays up this long after a run ends (unless paused: then until resumed or stopped).
    public static let missionHold: TimeInterval = 8

    public init() {}

    // MARK: Derived

    public func pulse(at now: Date) -> PulseState {
        if !prompts.isEmpty { return .needsYou }
        if listening { return .listening }
        if let run, run.isActive {
            switch run.status {
            case .waitingUser: return .needsYou
            case .running:
                if let target, now < target.until { return .acting }
                return run.currentStepID != nil ? .acting : .planning
            default: return .planning
            }
        }
        if let flash, now < flash.until { return flash.pulse }
        if let at = releasedThinkingAt, now.timeIntervalSince(at) > Self.releasedThinkingHold {
            return .idle  // the brain never answered the utterance (dropped, crashed): not "thinking" forever
        }
        switch brainPulse {
        case .listening, .planning: return brainPulse
        default: return .idle
        }
    }

    /// The front question, shown as a trust card (others wait in the queue / the Console inbox).
    public var prompt: Prompt? { prompts.first }

    public func showsVoiceBar(at now: Date) -> Bool {
        if listening { return true }
        if run?.isActive == true { return true }
        if hint != nil, let at = captionAt, now.timeIntervalSince(at) < Self.captionHold { return true }
        guard let at = captionAt, !(caption.isEmpty && partial.isEmpty) else { return false }
        return now.timeIntervalSince(at) < Self.captionHold
    }

    public func showsMissionControl(at now: Date) -> Bool {
        guard let run else { return false }
        if run.isActive || run.isPaused { return true }
        guard let ended = run.endedAt else { return false }
        return now.timeIntervalSince(ended) < Self.missionHold
    }

    public func showsSummary(at now: Date) -> Bool {
        guard let summary, prompts.isEmpty else { return false }
        let hold = summary.status == .done ? Self.summaryHold : Self.failureSummaryHold
        return now.timeIntervalSince(summary.shownAt) < hold
    }

    /// When the next time-based change happens (so the model can schedule exactly one tick, no polling).
    public func nextDeadline(after now: Date) -> Date? {
        var dates: [Date] = []
        if let flash, flash.until > now { dates.append(flash.until) }
        if let target, target.until > now { dates.append(target.until) }
        if let at = captionAt { dates.append(at.addingTimeInterval(Self.captionHold)) }
        if let s = summary {
            dates.append(
                s.shownAt.addingTimeInterval(s.status == .done ? Self.summaryHold : Self.failureSummaryHold))
        }
        if let ended = run?.endedAt { dates.append(ended.addingTimeInterval(Self.missionHold)) }
        return dates.filter { $0 > now }.min()
    }

    // MARK: Events

    public enum Event: Sendable {
        case connected(Bool)
        case uiState(UIState)
        case task(TaskUpdate)
        case preview(ActPreview)
        case confirm(ConfirmRequest)
        case choice(ChoiceRequest)
        case handoff(HandoffRequest)
        case closed(RequestClosed)
        /// The user answered on a card (the brain's request.closed follows).
        case answered(requestID: String)
        case guardStopped(reason: String)
        case voicePressed
        case voiceReleased(cancelled: Bool)
        case level(Double)
        case providers(ProviderStatus)
        case dismissSummary
        case toggleMission
    }

    public mutating func apply(_ event: Event, at now: Date = Date()) {
        switch event {
        case .connected(let ok):
            connected = ok
            if !ok {
                // A brain that went away answers nothing: its questions are void (the next brain re-asks), and the
                // "thinking" shown since key-up ends (S24 gate review).
                prompts.removeAll()
                if releasedThinkingAt != nil { brainPulse = .idle }
                releasedThinkingAt = nil
                if run?.isActive == true { endRun(status: .paused, now: now) }
            }
        case .uiState(let u):
            brainPulse = u.pulse
            releasedThinkingAt = nil
            if let c = u.caption {
                caption = c
                partial = ""
                captionAt = now
            }
            if let p = u.captionPartial {
                partial = p
                captionAt = now
            }
            if let chips = u.intentChips { self.chips = chips }
            hint = u.hint
            if u.hint != nil { captionAt = now }
            if let m = u.mode { mode = m }
            if u.pulse == .listening, u.caption == nil, u.captionPartial == nil, !listening {
                // A new utterance (hands-free): forget the previous caption.
                caption = ""
                partial = ""
            }
        case .task(let t):
            applyTask(t, now: now)
        case .preview(let p):
            target = Target(
                label: p.label, stepIndex: p.stepIndex, stepCount: p.stepCount, risk: p.risk,
                until: now.addingTimeInterval(Double(max(p.previewMS, 0)) / 1000 + 0.6))
        case .confirm(let r):
            open(.confirm(r, openedAt: now))
        case .choice(let r):
            open(.choice(r, openedAt: now))
        case .handoff(let r):
            open(.handoff(r, openedAt: now))
        case .closed(let c):
            prompts.removeAll { $0.requestID == c.requestID }
        case .answered(let id):
            prompts.removeAll { $0.requestID == id }
        case .guardStopped(let reason):
            stopReason = reason
            flash = Flash(pulse: .stopped, until: now.addingTimeInterval(Self.stoppedHold))
            target = nil
        case .voicePressed:
            listening = true
            caption = ""
            partial = ""
            chips = []
            hint = nil
            captionAt = now
            summary = nil
        case .voiceReleased(let cancelled):
            listening = false
            level = 0
            captionAt = now
            // Key-up is acknowledged at once (S24): thinking, until the brain says what it heard (any ui.state
            // from the brain replaces it), at most `releasedThinkingHold`.
            if !cancelled {
                brainPulse = .planning
                releasedThinkingAt = now
            }
        case .level(let l):
            level = max(0, min(1, l))
        case .providers(let p):
            mode = p.mode
            degraded = p.components.filter { !$0.healthy }.map { $0.component.rawValue }.sorted()
        case .dismissSummary:
            summary = nil
        case .toggleMission:
            missionCollapsed.toggle()
        }
    }

    private mutating func open(_ p: Prompt) {
        prompts.removeAll { $0.requestID == p.requestID }
        prompts.append(p)
        summary = nil
    }

    private mutating func applyTask(_ t: TaskUpdate, now: Date) {
        let started = t.startedAtMS.map { Date(timeIntervalSince1970: Double($0) / 1000) }
        if var run, run.traceID == t.traceID {
            run.title = t.title
            run.status = t.status
            run.steps = t.steps
            run.currentStepID = t.currentStepID
            run.batch = t.batch ?? run.batch
            if let started { run.startedAt = started }
            if t.summary != nil { run.summary = t.summary }
            if t.outcome != nil { run.outcome = t.outcome }
            self.run = run
        } else {
            run = Run(
                title: t.title, traceID: t.traceID, status: t.status, steps: t.steps, currentStepID: t.currentStepID,
                startedAt: started ?? now, endedAt: nil, batch: t.batch, summary: t.summary, outcome: t.outcome)
            summary = nil
            stopReason = nil
            flash = nil
        }
        if run?.isActive == true {
            run?.endedAt = nil
            if t.status != .running || t.currentStepID == nil { target = nil }
            return
        }
        endRun(status: t.status, now: now)
    }

    private mutating func endRun(status: TaskStatus, now: Date) {
        guard var run else { return }
        run.status = status
        run.currentStepID = nil
        if run.endedAt == nil { run.endedAt = now }
        self.run = run
        target = nil
        brainPulse = .idle
        switch status {
        case .done:
            flash = Flash(pulse: .done, until: now.addingTimeInterval(Self.doneHold))
        case .failed, .cancelled, .paused:
            if flash?.pulse != .stopped || (flash?.until ?? now) <= now {
                flash = Flash(pulse: .stopped, until: now.addingTimeInterval(Self.stoppedHold))
            }
        default:
            break
        }
        if let text = run.summary, !text.isEmpty {
            summary = Summary(
                title: run.title, text: text, status: status, verified: run.verifiedCount, failed: run.failedCount,
                seconds: max(0, run.endedAt!.timeIntervalSince(run.startedAt)), traceID: run.traceID, shownAt: now)
        }
    }
}
