import Foundation
import Testing
import VoxCore

@testable import VoxFace

private let t0 = Date(timeIntervalSince1970: 1_800_000_000)

private func at(_ s: Double) -> Date { t0.addingTimeInterval(s) }

private func update(
    _ status: TaskStatus, steps: [TaskStepView] = [], current: String? = nil, summary: String? = nil,
    trace: String = "t-1"
) -> TaskUpdate {
    TaskUpdate(
        batch: nil, currentStepID: current, outcome: summary == nil ? nil : status.rawValue,
        startedAtMS: 1_800_000_000_000,
        status: status, steps: steps, summary: summary, title: "Set category", traceID: trace)
}

private func step(_ id: String, _ s: StepStatus) -> TaskStepView {
    TaskStepView(confidence: nil, goal: "Goal \(id)", id: id, latencyMS: nil, note: nil, status: s, tier: nil)
}

private func confirm(_ id: String) -> ConfirmRequest {
    ConfirmRequest(
        kind: .risk, readback: [ReadbackField(label: "Amount", spoken: nil, value: "₹48,500")], requestID: id,
        risk: .high, timeoutMS: 30_000, title: "Send invoice?")
}

@Suite struct FaceStateTests {
    @Test func idleByDefault() {
        let s = FaceState()
        #expect(s.pulse(at: t0) == .idle)
        #expect(!s.showsVoiceBar(at: t0) && !s.showsMissionControl(at: t0))
    }

    @Test func pushToTalkListensAtOnceAndForgetsOldCaptions() {
        var s = FaceState()
        s.apply(
            .uiState(
                UIState(
                    caption: "old", captionPartial: nil, hint: nil, intentChips: nil, localFallback: nil, mode: nil,
                    pulse: .planning)), at: t0)
        s.apply(.voicePressed, at: at(1))
        #expect(s.pulse(at: at(1)) == .listening)
        #expect(s.caption.isEmpty && s.showsVoiceBar(at: at(1)))
        s.apply(
            .uiState(
                UIState(
                    caption: nil, captionPartial: "category ko", hint: nil, intentChips: nil, localFallback: nil,
                    mode: nil, pulse: .listening)), at: at(1.5))
        #expect(s.partial == "category ko")
        s.apply(.voiceReleased(cancelled: false), at: at(2))
        s.apply(
            .uiState(
                UIState(
                    caption: "Category ko company kar do", captionPartial: nil, hint: nil,
                    intentChips: ["single action"], localFallback: nil, mode: nil, pulse: .planning)), at: at(2.2))
        #expect(s.pulse(at: at(2.2)) == .planning)
        #expect(s.caption == "Category ko company kar do" && s.partial.isEmpty && s.chips == ["single action"])
        // The caption fades after a while when nothing runs.
        #expect(s.showsVoiceBar(at: at(5)) && !s.showsVoiceBar(at: at(7)))
    }

    /// S24 (ADR-0028): key-up shows "thinking" at once, before the brain answers; it never sticks.
    @Test func keyUpShowsThinkingUntilTheBrainAnswers() {
        var s = FaceState()
        s.apply(.voicePressed, at: t0)
        s.apply(.voiceReleased(cancelled: false), at: at(1))
        #expect(s.pulse(at: at(1)) == .planning)  // no brain message yet
        // The brain's answer (here: nothing understood → idle) replaces it.
        s.apply(
            .uiState(
                UIState(
                    caption: "", captionPartial: nil, hint: "I didn't catch that.", intentChips: nil,
                    localFallback: nil, mode: nil, pulse: .idle)), at: at(1.3))
        #expect(s.pulse(at: at(1.3)) == .idle)
        // A cancelled tap shows nothing.
        var tap = FaceState()
        tap.apply(.voicePressed, at: t0)
        tap.apply(.voiceReleased(cancelled: true), at: at(0.1))
        #expect(tap.pulse(at: at(0.1)) == .idle)
    }

    @Test func keyUpThinkingEndsIfTheBrainNeverAnswers() {
        var s = FaceState()
        s.apply(.voicePressed, at: t0)
        s.apply(.voiceReleased(cancelled: false), at: at(1))
        #expect(s.pulse(at: at(5)) == .planning)
        #expect(s.pulse(at: at(1 + FaceState.releasedThinkingHold + 0.5)) == .idle)  // dropped utterance
        var gone = FaceState()
        gone.apply(.voicePressed, at: t0)
        gone.apply(.voiceReleased(cancelled: false), at: at(1))
        gone.apply(.connected(false), at: at(2))
        #expect(gone.pulse(at: at(2)) == .idle)  // the brain went away
    }

    @Test func runStatusesDriveThePulse() {
        var s = FaceState()
        s.apply(.task(update(.planning)), at: t0)
        #expect(s.pulse(at: t0) == .planning && s.showsMissionControl(at: t0))
        s.apply(.task(update(.running, steps: [step("a", .running)], current: "a")), at: at(1))
        #expect(s.pulse(at: at(1)) == .acting)
        #expect(s.run?.currentStepPosition?.0 == 1)
        s.apply(.task(update(.running, steps: [step("a", .verified)])), at: at(2))
        #expect(s.pulse(at: at(2)) == .planning)  // between steps: thinking again
        s.apply(.task(update(.waitingUser, steps: [step("a", .verified)])), at: at(3))
        #expect(s.pulse(at: at(3)) == .needsYou)
    }

    @Test func doneFlashesThenIdlesAndShowsTheSummary() {
        var s = FaceState()
        s.apply(.task(update(.running, steps: [step("a", .running)], current: "a")), at: t0)
        s.apply(.task(update(.done, steps: [step("a", .verified)], summary: "Done.")), at: at(10))
        #expect(s.pulse(at: at(10)) == .done)
        #expect(s.pulse(at: at(10 + FaceState.doneHold + 0.01)) == .idle)
        #expect(s.showsSummary(at: at(11)) && s.summary?.verified == 1)
        #expect(!s.showsSummary(at: at(10 + FaceState.summaryHold + 0.1)))
        #expect(s.showsMissionControl(at: at(12)) && !s.showsMissionControl(at: at(10 + FaceState.missionHold + 0.1)))
        #expect(s.nextDeadline(after: at(10)) == at(10 + FaceState.doneHold))
    }

    @Test func aQuestionAlwaysWinsAndClosesFromTheBrain() {
        var s = FaceState()
        s.apply(.task(update(.running, steps: [step("a", .running)], current: "a")), at: t0)
        s.apply(.confirm(confirm("c1")), at: at(1))
        #expect(s.pulse(at: at(1)) == .needsYou && s.prompt?.requestID == "c1")
        s.apply(.closed(RequestClosed(kind: .confirm, outcome: .answered, requestID: "c1", via: .voice)), at: at(2))
        #expect(s.prompt == nil && s.pulse(at: at(2)) == .acting)
    }

    @Test func clickedAnswerClosesTheCardAtOnce() {
        var s = FaceState()
        s.apply(
            .choice(
                ChoiceRequest(
                    options: [ChoiceOption(detail: nil, id: "a", label: "Company")], question: "Which?", requestID: "q1"
                )), at: t0)
        s.apply(
            .handoff(HandoffRequest(checkpointID: nil, message: "Enter the OTP", reason: .otp, requestID: "h1")),
            at: at(1))
        #expect(s.prompts.count == 2 && s.prompt?.requestID == "q1")
        s.apply(.answered(requestID: "q1"), at: at(2))
        #expect(s.prompt?.requestID == "h1")
    }

    @Test func guardStopFlashesRedAndPausedRunKeepsMissionControl() {
        var s = FaceState()
        s.apply(.task(update(.running, steps: [step("a", .running)], current: "a")), at: t0)
        s.apply(.guardStopped(reason: "esc"), at: at(1))
        s.apply(.task(update(.paused, steps: [step("a", .failed)], summary: "Paused (esc).")), at: at(1.2))
        #expect(s.pulse(at: at(1.3)) == .stopped && s.stopReason == "esc")
        #expect(s.pulse(at: at(1 + FaceState.stoppedHold + 0.1)) == .idle)
        #expect(s.showsMissionControl(at: at(60)))  // paused: stays until resumed or stopped
        #expect(s.run?.isPaused == true && s.summary?.status == .paused)
    }

    @Test func previewMeansActing() {
        var s = FaceState()
        s.apply(.task(update(.running, steps: [step("a", .pending)])), at: t0)
        let p = ActPreview(
            actionID: "x", label: "Click Save", previewMS: 300, risk: .low, stepCount: 3, stepIndex: 1, targetFrame: nil
        )
        s.apply(.preview(p), at: at(1))
        #expect(s.pulse(at: at(1.2)) == .acting && s.target?.stepIndex == 1)
    }

    @Test func lostBrainVoidsQuestionsAndPausesTheRun() {
        var s = FaceState()
        s.apply(.task(update(.waitingUser)), at: t0)
        s.apply(.confirm(confirm("c1")), at: at(1))
        s.apply(.connected(false), at: at(2))
        #expect(s.prompts.isEmpty && s.run?.status == .paused && !s.connected)
    }

    @Test func newTraceReplacesTheRun() {
        var s = FaceState()
        s.apply(.task(update(.done, summary: "Done.", trace: "t-1")), at: t0)
        s.apply(.task(update(.planning, trace: "t-2")), at: at(1))
        #expect(s.run?.traceID == "t-2" && s.summary == nil && s.flash == nil)
    }

    @Test func providerStatusMarksDegradedComponents() {
        var s = FaceState()
        let p = ProviderStatus(
            components: [
                ProviderComponentStatus(
                    component: .planner, detail: "timeout", fallbackActive: false, healthy: false, location: .cloud,
                    provider: "openrouter"),
                ProviderComponentStatus(
                    component: .stt, detail: nil, fallbackActive: false, healthy: true, location: .cloud,
                    provider: "sarvam"),
            ], mode: .cloud)
        s.apply(.providers(p), at: t0)
        #expect(s.degraded == ["planner"] && s.mode == .cloud)
    }
}

@Suite struct GeometryTests {
    // Primary 1440×900 at (0,0); a second display 1920×1080 to the right, top-aligned (AppKit y = -180).
    let primary = CGRect(x: 0, y: 0, width: 1440, height: 900)
    let second = CGRect(x: 1440, y: -180, width: 1920, height: 1080)

    @Test func axRectOnPrimary() {
        let r = ScreenGeometry.local(
            CGRect(x: 100, y: 50, width: 80, height: 20), screenFrame: primary, primaryHeight: 900)
        #expect(r == CGRect(x: 100, y: 50, width: 80, height: 20))
    }

    @Test func axRectOnSecondDisplay() {
        let ax = CGRect(x: 1500, y: 700, width: 100, height: 40)
        #expect(ScreenGeometry.local(ax, screenFrame: primary, primaryHeight: 900) == nil)
        #expect(
            ScreenGeometry.local(ax, screenFrame: second, primaryHeight: 900)
                == CGRect(x: 60, y: 700, width: 100, height: 40))
    }

    @Test func placeStaysOnScreen() {
        let v = CGRect(x: 0, y: 0, width: 1440, height: 875)
        let size = CGSize(width: 380, height: 300)
        let o = ScreenGeometry.place(size: size, near: CGPoint(x: 1400, y: 100), in: v)
        #expect(o.x + size.width <= v.maxX && o.y >= v.minY && o.x >= v.minX)
        let mid = ScreenGeometry.place(size: size, near: CGPoint(x: 400, y: 600), in: v)
        #expect(mid == CGPoint(x: 424, y: 276))  // below-right of the pointer
    }

    @Test func chipTextIsOneBased() {
        let r = VoxHandsPreview.request(label: "Click 'Save'", index: 3, count: 6)
        #expect(TargetPreview.chipText(r) == "Step 4/6 · Click 'Save'")
    }
}

@Suite struct ThemeTests {
    /// PRD §11.1: text contrast ≥ 4.5:1 on every surface it is drawn on.
    @Test func textContrast() {
        let h = Theme.hex
        let pairs: [(String, String)] = [
            ("text", "graphite"), ("text", "surface"), ("text", "surface2"), ("muted", "graphite"),
            ("muted", "surface"),
            ("muted", "surface2"), ("onAmber", "amber"), ("graphite", "verified"), ("amber", "surface"),
            ("ion", "surface"), ("ember", "surface"), ("verified", "surface"), ("stop", "surface"),
        ]
        for (fg, bg) in pairs {
            let r = Contrast.ratio(h[fg]!, h[bg]!)
            #expect(r >= 4.5, "\(fg) on \(bg): \(r)")
        }
    }

    @Test func bundledFontsRegister() {
        let got = Fonts.register()
        #expect(
            got == [Fonts.display, Fonts.ui, Fonts.mono, Fonts.devanagari],
            "\(got) dir=\(String(describing: Fonts.directory))")
    }
}
