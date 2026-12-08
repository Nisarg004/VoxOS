import AppKit
import SwiftUI
import VoxCore
import VoxHands

/// Puts the face on screen: the Pulse beside the cursor, the target preview, the voice bar, Mission Control
/// and the trust cards, each in its own `OverlayPanel`, shown and hidden from `FaceModel`'s state.
/// Nothing here activates VoxOS or takes keyboard focus (tested in `OverlayFocusTests`).
@MainActor
public final class OverlayController {
    public let model: FaceModel
    public let pulse = PulseOverlay()
    public let target = TargetPreview()
    let voiceBar: HostedPanel<VoiceBarView>
    let mission: HostedPanel<MissionControlView>
    let card: HostedPanel<TrustCardView>
    /// Teach mode: the frame, the timer pill and the review window (ADR-0016).
    public let teach: TeachOverlay
    /// Show the Pulse while idle (PRD: idle breathes; Settings can hide it).
    public var showIdlePulse = true {
        didSet { refresh() }
    }
    /// Exclude every overlay from screen capture (Settings › Privacy during screen share).
    public var hideFromCapture = false {
        didSet { for p in allPanels { p.setHiddenFromCapture(hideFromCapture) } }
    }
    private var cardKey: String?
    private var voiceBarScreen: NSScreen?
    private var stepAsideUntil: Date?
    private var started = false

    public init(model: FaceModel) {
        self.model = model
        voiceBar = HostedPanel(interactive: false, root: VoiceBarView(model: model))
        mission = HostedPanel(interactive: true, root: MissionControlView(model: model))
        card = HostedPanel(interactive: true, level: .popUpMenu, root: TrustCardView(model: model))
        teach = TeachOverlay(model: model)
        let pulse = pulse
        target.trailOrigin = { pulse.isVisible ? pulse.center : nil }
        target.onShow = { [weak self] r in self?.stepAside(for: r) }
    }

    var allPanels: [OverlayPanel] {
        [pulse.panel, voiceBar.panel, mission.panel, card.panel, teach.frame.panel, teach.pill.panel]
    }

    public func start() {
        guard !started else { return }
        started = true
        Fonts.register()
        pulse.start()
        teach.start()
        observe()
        refresh()
    }

    public func stop() {
        pulse.stop()
        for p in allPanels { p.dismiss() }
        target.hide()
    }

    private func observe() {
        withObservationTracking {
            _ = model.state
            _ = model.now
        } onChange: { [weak self] in
            Task { @MainActor in
                guard let self else { return }
                self.refresh()
                self.observe()
            }
        }
    }

    func refresh() {
        guard started else { return }
        let now = model.now
        let s = model.state
        let p = s.pulse(at: now)
        pulse.view.set(p)
        pulse.view.setLevel(s.level)
        pulse.show(showIdlePulse || p != .idle)

        if s.showsVoiceBar(at: now) {
            let size = voiceBar.fittingSize
            if !voiceBar.panel.isVisible || voiceBarScreen == nil {
                voiceBarScreen = ScreenGeometry.screen(containing: NSEvent.mouseLocation)
            }
            if let screen = voiceBarScreen {
                let v = screen.visibleFrame
                voiceBar.panel.setFrame(
                    NSRect(x: v.midX - size.width / 2, y: v.minY + 36, width: size.width, height: size.height),
                    display: true)
            }
            voiceBar.panel.present()
        } else {
            voiceBar.panel.dismiss()
            voiceBarScreen = nil
        }

        let asideNow = stepAsideUntil.map { now < $0 } ?? false
        if s.showsMissionControl(at: now), !asideNow {
            let size = mission.fittingSize
            if let v = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame {
                mission.panel.setFrame(
                    NSRect(
                        x: v.maxX - size.width - 16, y: v.maxY - size.height - 16, width: size.width,
                        height: size.height),
                    display: true)
            }
            mission.panel.present()
        } else {
            mission.panel.dismiss()
        }

        let key: String? =
            s.prompt?.requestID ?? (s.showsSummary(at: now) ? s.summary.map { "done-\($0.traceID)" } : nil)
        if let key, !asideNow || s.prompt != nil {
            let size = card.fittingSize
            if key != cardKey || !card.panel.isVisible {
                let anchor = pulse.center
                let v = ScreenGeometry.screen(containing: anchor)?.visibleFrame ?? .zero
                let origin = ScreenGeometry.place(size: size, near: anchor, in: v)
                card.panel.setFrame(NSRect(origin: origin, size: size), display: true)
            } else {
                var f = card.panel.frame
                f.origin.y += f.height - size.height
                f.size = size
                card.panel.setFrame(f, display: true)
            }
            card.panel.present()
        } else if card.panel.isVisible {
            card.panel.dismiss()
        }
        cardKey = key
    }

    /// A pointer-click fallback must never land on VoxOS's own panel: when the target is under Mission
    /// Control or a card, those step aside for the preview and the action (ADR-0012).
    func stepAside(for r: PreviewRequest) {
        guard let frame = r.frame else { return }
        let target = ScreenGeometry.appKitRect(fromAX: frame, primaryHeight: ScreenGeometry.primaryHeight)
            .insetBy(dx: -12, dy: -12)
        let covered = [mission.panel, card.panel].contains { $0.isVisible && $0.frame.intersects(target) }
        guard covered else { return }
        stepAsideUntil = Date().addingTimeInterval(r.duration.seconds + 2)
        mission.panel.dismiss()
        if model.state.prompt == nil { card.panel.dismiss() }
        let until = stepAsideUntil
        Task { [weak self] in
            try? await Task.sleep(for: r.duration + .seconds(2.05))
            guard let self, self.stepAsideUntil == until else { return }
            self.stepAsideUntil = nil
            self.refresh()
        }
    }
}

extension Duration {
    var seconds: Double { Double(components.seconds) + Double(components.attoseconds) / 1e18 }
}
