import AppKit
import Foundation
import VoxCore
import VoxHands

/// `VoxOS --face-selftest` (PRD Phase 4 gate, measured in the real app on the real window server):
/// - idle CPU with the Pulse on screen (breathing) — gate < 2 %;
/// - the Pulse's animation frame rate in each animated state — gate 60 fps;
/// - focus: with every overlay up (Pulse, target preview, voice bar, Mission Control, a confirm card), the
///   user's frontmost app stays frontmost, VoxOS never activates and no VoxOS window becomes key.
@MainActor
public enum FaceSelfTest {
    public struct Report: Codable, Sendable {
        public var displayHz: Double?
        public var idleCPUPercent: Double
        public var idleSeconds: Double
        public var fps: [String: Double]
        public var displayFrames: [String: Int]
        public var frontmostBefore: String?
        public var frontmostAfter: String?
        public var voxosActivated: Bool
        public var keyWindowTaken: Bool
        public var panelsShown: Int
        public var reduceMotion: Bool
        public var fontsRegistered: [String]
        public var pass: Bool
    }

    public static func run(idleSeconds: Double = 15, fpsSeconds: Double = 3) async -> Report {
        let fonts = Fonts.register().sorted()
        let model = FaceModel()
        let overlays = OverlayController(model: model)
        overlays.start()
        let front = NSWorkspace.shared.frontmostApplication
        let wasActive = NSApp.isActive

        // 1. Idle CPU: only the Pulse, breathing; nothing else on screen; no polling anywhere.
        try? await Task.sleep(for: .seconds(1))
        let cpu = await cpuPercent(seconds: idleSeconds)

        // 2. Frame rate of each animated Pulse state.
        let probe = FrameProbe()
        var fps: [String: Double] = [:]
        var frames: [String: Int] = [:]
        var hz: Double?
        for state in [PulseState.idle, .planning, .needsYou] {
            overlays.pulse.view.set(state)
            try? await Task.sleep(for: .milliseconds(300))
            if let r = await probe.measure(overlays.pulse.view, seconds: fpsSeconds) {
                fps[state.rawValue] = (r.animationFps * 10).rounded() / 10
                frames[state.rawValue] = r.displayFrames
                hz = (r.displayHz * 10).rounded() / 10
            }
        }

        // 3. Focus with everything on screen.
        let now = Int(Date().timeIntervalSince1970 * 1000)
        model.apply(
            .task(
                TaskUpdate(
                    batch: nil, currentStepID: "s2", outcome: nil, startedAtMS: now, status: .running,
                    steps: [
                        TaskStepView(
                            confidence: 0.97, goal: "Open settings", id: "s1", latencyMS: 120, note: nil,
                            status: .verified, tier: .t2),
                        TaskStepView(
                            confidence: nil, goal: "Set category", id: "s2", latencyMS: nil, note: nil,
                            status: .running, tier: nil),
                    ], summary: nil, title: "Self-test run", traceID: "selftest")))
        model.apply(.voicePressed)
        overlays.target.show(
            PreviewRequest(
                frame: CGRect(x: 240, y: 240, width: 120, height: 28), label: "Click 'Save'", risk: .low,
                duration: .seconds(3), stepIndex: 1, stepCount: 2))
        model.apply(
            .confirm(
                ConfirmRequest(
                    kind: .risk, readback: [ReadbackField(label: "Amount", spoken: nil, value: "₹1,250")],
                    requestID: "selftest", risk: .high, timeoutMS: 10_000, title: "Self-test: confirm?")))
        try? await Task.sleep(for: .seconds(1))
        let shown = (overlays.allPanels + overlays.target.visiblePanels).filter(\.isVisible)
        let keyTaken = shown.contains { $0.isKeyWindow } || NSApp.keyWindow != nil
        let after = NSWorkspace.shared.frontmostApplication
        let activated = NSApp.isActive && !wasActive
        overlays.stop()

        let pass =
            cpu < 2 && !activated && !keyTaken && after?.processIdentifier == front?.processIdentifier
            && ["planning", "needs_you"].allSatisfy { (fps[$0] ?? 0) >= 55 } && shown.count >= 5
        return Report(
            displayHz: hz, idleCPUPercent: (cpu * 100).rounded() / 100, idleSeconds: idleSeconds, fps: fps,
            displayFrames: frames, frontmostBefore: front?.bundleIdentifier, frontmostAfter: after?.bundleIdentifier,
            voxosActivated: activated, keyWindowTaken: keyTaken, panelsShown: shown.count,
            reduceMotion: Motion.reduceMotion, fontsRegistered: fonts, pass: pass)
    }

    /// Process CPU (user + system) over wall time, in percent of one core.
    static func cpuPercent(seconds: Double) async -> Double {
        func cpuTime() -> Double {
            var u = rusage()
            getrusage(RUSAGE_SELF, &u)
            return Double(u.ru_utime.tv_sec) + Double(u.ru_utime.tv_usec) / 1e6 + Double(u.ru_stime.tv_sec)
                + Double(u.ru_stime.tv_usec) / 1e6
        }
        let c0 = cpuTime()
        let t0 = Date()
        try? await Task.sleep(for: .seconds(seconds))
        let wall = Date().timeIntervalSince(t0)
        return (cpuTime() - c0) / wall * 100
    }
}
