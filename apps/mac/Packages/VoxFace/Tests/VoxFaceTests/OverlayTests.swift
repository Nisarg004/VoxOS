import AppKit
import SwiftUI
import Testing
import VoxCore
import VoxHands

@testable import VoxFace

enum VoxHandsPreview {
    static func request(label: String, index: Int?, count: Int?, frame: CGRect? = nil) -> PreviewRequest {
        PreviewRequest(
            frame: frame, label: label, risk: .low, duration: .seconds(5), stepIndex: index, stepCount: count)
    }
}

@MainActor
func loadedFace() -> FaceModel {
    let m = FaceModel()
    let step = TaskStepView(
        confidence: 0.94, goal: "Click “Returns dashboard”", id: "s4", latencyMS: 142, note: nil, status: .running,
        tier: .t2)
    let done = TaskStepView(
        confidence: 0.97, goal: "Select November", id: "s3", latencyMS: 121, note: nil, status: .verified, tier: .t2)
    m.apply(
        .task(
            TaskUpdate(
                batch: nil, currentStepID: "s4", outcome: nil,
                startedAtMS: Int(Date().timeIntervalSince1970 * 1000) - 102_000,
                status: .running, steps: [done, step], summary: nil, title: "GSTR-1 status for November",
                traceID: "t-demo")))
    return m
}

/// PRD Phase 4 gate: "overlays never steal focus (test)".
@MainActor
@Suite(.serialized) struct OverlayFocusTests {
    @Test func showingEveryOverlayNeverTakesFocusOrActivatesVoxOS() async throws {
        _ = NSApplication.shared
        let frontBefore = NSWorkspace.shared.frontmostApplication?.processIdentifier
        let wasActive = NSApp.isActive
        let keyBefore = NSApp.keyWindow
        let model = loadedFace()
        let overlays = OverlayController(model: model)
        overlays.start()
        model.apply(.voicePressed)
        model.apply(
            .confirm(
                ConfirmRequest(
                    kind: .risk,
                    readback: [ReadbackField(label: "Amount", spoken: "four eight five", value: "₹48,500")],
                    requestID: "c1", risk: .high, timeoutMS: 30_000, title: "Send invoice INV-1043?")))
        overlays.target.show(
            VoxHandsPreview.request(
                label: "Click 'Save'", index: 1, count: 3, frame: CGRect(x: 200, y: 200, width: 90, height: 24)))
        // Teach mode's frame and pill (ADR-0016) are overlays too.
        model.teaching = TeachRecorder.Active(
            sessionID: "t1", bundleID: "com.voxos.bench", appName: "Bench", pid: 1,
            windowFrame: CGRect(x: 100, y: 100, width: 600, height: 400), started: Date())
        try await Task.sleep(for: .milliseconds(300))

        let panels = overlays.allPanels + overlays.target.visiblePanels
        #expect(panels.count >= 5)
        for p in panels {
            #expect(p.isVisible, "\(p)")
            #expect(!p.isKeyWindow && !p.isMainWindow)
            #expect(p.styleMask.contains(.nonactivatingPanel))
            #expect(!p.canBecomeMain)
            if !p.interactive {
                #expect(p.ignoresMouseEvents && !p.canBecomeKey)
            }
        }
        #expect(NSApp.keyWindow === keyBefore)
        #expect(NSApp.isActive == wasActive)
        #expect(NSWorkspace.shared.frontmostApplication?.processIdentifier == frontBefore)
        overlays.stop()
        #expect(overlays.allPanels.allSatisfy { !$0.isVisible })
    }

    @Test func interactivePanelsStepAsideFromATargetUnderThem() async throws {
        _ = NSApplication.shared
        let model = loadedFace()
        let overlays = OverlayController(model: model)
        overlays.start()
        try await Task.sleep(for: .milliseconds(100))
        #expect(overlays.mission.panel.isVisible)
        // A target right under Mission Control (AX coordinates are top-left).
        let f = overlays.mission.panel.frame
        let ax = CGRect(x: f.midX - 20, y: ScreenGeometry.primaryHeight - f.midY - 10, width: 40, height: 20)
        overlays.target.show(PreviewRequest(frame: ax, label: "Click", duration: .milliseconds(200)))
        #expect(!overlays.mission.panel.isVisible)
        try await Task.sleep(for: .milliseconds(2600))
        #expect(overlays.mission.panel.isVisible)
        overlays.stop()
    }
}

/// Every card and bar renders (and, with VOXOS_FACE_SNAPSHOTS=<dir>, is written as a PNG for the phase report).
@MainActor
@Suite struct RenderTests {
    func render<V: View>(_ name: String, _ view: V) -> NSImage? {
        let r = ImageRenderer(content: view.background(Theme.graphite))
        r.scale = 2
        let img = r.nsImage
        if let dir = ProcessInfo.processInfo.environment["VOXOS_FACE_SNAPSHOTS"], let img,
            let tiff = img.tiffRepresentation,
            let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:])
        {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
        return img
    }

    @Test func cardsAndPanelsRender() {
        Fonts.register()
        let m = loadedFace()
        #expect(render("mission_control", MissionControlView(model: m))?.size.width ?? 0 > 300)
        m.apply(.voicePressed)
        m.apply(
            .uiState(
                UIState(
                    caption: "Is mahine ke saare clients ka GSTR-1 status check karo", captionPartial: "aur Excel mein",
                    hint: nil, intentChips: ["batch"], localFallback: nil, mode: nil, pulse: .listening)))
        #expect(render("voice_bar", VoiceBarView(model: m))?.size.width ?? 0 > 600)
        m.apply(
            .uiState(
                UIState(
                    caption: "कैटेगरी को कंपनी कर दो", captionPartial: nil, hint: nil, intentChips: nil, localFallback: nil,
                    mode: nil, pulse: .planning)))
        #expect(render("voice_bar_devanagari", VoiceBarView(model: m)) != nil)
        m.apply(
            .confirm(
                ConfirmRequest(
                    kind: .risk,
                    readback: [
                        ReadbackField(label: "To", spoken: "Rahul Sharma", value: "Rahul Sharma · +91 98•• ••4321"),
                        ReadbackField(label: "Amount", spoken: "four, eight, five, zero, zero", value: "₹48,500"),
                    ], requestID: "c1", risk: .high, timeoutMS: 30_000, title: "Send invoice INV-1043 to Rahul Sharma?")
            ))
        #expect(render("card_confirm", TrustCardView(model: m))?.size.height ?? 0 > 200)
        m.apply(.answered(requestID: "c1"))
        m.apply(
            .choice(
                ChoiceRequest(
                    options: [
                        ChoiceOption(detail: "Mumbai", id: "a", label: "Rahul Sharma"),
                        ChoiceOption(detail: "Pune", id: "b", label: "Rahul Verma"),
                        ChoiceOption(detail: nil, id: "none", label: "None of these"),
                    ], question: "Two contacts match “Rahul”. Which one?", requestID: "q1")))
        #expect(render("card_choice", TrustCardView(model: m)) != nil)
        m.apply(.answered(requestID: "q1"))
        m.apply(
            .handoff(
                HandoffRequest(
                    checkpointID: "cp", message: "The portal sent an OTP to your phone. Please enter it.", reason: .otp,
                    requestID: "h1")))
        #expect(render("card_handoff", TrustCardView(model: m)) != nil)
        #expect(render("mission_control_handoff", MissionControlView(model: m)) != nil)
        m.apply(.answered(requestID: "h1"))
        m.apply(
            .task(
                TaskUpdate(
                    batch: nil, currentStepID: nil, outcome: "done", startedAtMS: nil, status: .done,
                    steps: [
                        TaskStepView(
                            confidence: 0.97, goal: "Select November", id: "s3", latencyMS: 121, note: nil,
                            status: .verified, tier: .t2)
                    ], summary: "Category is now Company. Verified on screen.", title: "GSTR-1 status for November",
                    traceID: "t-demo")))
        #expect(render("card_done", TrustCardView(model: m)) != nil)
        m.apply(.toggleMission)
        #expect(render("mission_control_pill", MissionControlView(model: m)) != nil)
        let preview = TargetPreviewView(
            model: .init(
                rect: CGRect(x: 60, y: 60, width: 160, height: 44), chip: "Step 4/6 · Click “Returns dashboard”",
                risky: false, trailFrom: CGPoint(x: 20, y: 160), reduceMotion: true))
        #expect(render("target_preview", preview.frame(width: 300, height: 180)) != nil)
    }

    /// Flow A evidence: every onboarding step renders (written as PNGs with VOXOS_FACE_SNAPSHOTS).
    @Test func onboardingStepsRender() {
        Fonts.register()
        let app = AppModel(log: Log.app(category: "test"), launchConfig: nil)
        for step in OnboardingStep.allCases {
            let img = render(
                String(format: "onboarding_%d", step.rawValue + 1),
                OnboardingView(model: app, step: step, scrollable: false) {}.frame(width: 720, height: 560))
            #expect(img?.size.width ?? 0 >= 700, "\(step)")
        }
    }

    @Test func pulseDrawsEveryState() {
        let v = PulseView(reduceMotion: true)
        for s in [PulseState.idle, .listening, .planning, .acting, .needsYou, .done, .stopped] {
            v.set(s)
            #expect(v.pulse == s)
            #expect(v.accessibilityLabel() == PulseView.accessibilityText(s))
        }
    }
}
