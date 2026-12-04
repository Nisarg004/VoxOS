import AppKit
import SwiftUI
import VoxCore
import VoxHands

/// Target preview (PRD §11.2, §4.4 preview-before-act): before every action, an Ember outline (2 px, rounded)
/// around the target, a chip "Step 4/6 · Click 'Returns dashboard'", and a dashed trail from the Pulse.
/// One full-screen click-through panel per display; nothing here takes input or focus.
@MainActor
public final class TargetPreview: PreviewPresenter {
    private var panels: [CGDirectDisplayID: HostedPanel<TargetPreviewView>] = [:]
    private var hideTask: Task<Void, Never>?
    /// Where the trail starts (the Pulse's centre, AppKit global); nil: no trail.
    public var trailOrigin: (() -> CGPoint?)?
    /// The last request shown (tests, flow recorder).
    public private(set) var last: PreviewRequest?
    /// Called before the outline is drawn (the overlay controller moves its own panels off the target).
    public var onShow: ((PreviewRequest) -> Void)?

    public init() {}

    public func show(_ request: PreviewRequest) {
        last = request
        onShow?(request)
        guard let frame = request.frame, frame.width > 0, frame.height > 0 else { return }
        let primaryHeight = ScreenGeometry.primaryHeight
        let origin = trailOrigin?()
        var shownOn = Set<CGDirectDisplayID>()
        for screen in NSScreen.screens {
            guard let id = screen.displayID,
                let rect = ScreenGeometry.local(frame, screenFrame: screen.frame, primaryHeight: primaryHeight)
            else { continue }
            let model = TargetPreviewView.Model(
                rect: rect, chip: Self.chipText(request), risky: (request.risk ?? .low) != .low,
                trailFrom: origin.flatMap { o in
                    NSMouseInRect(o, screen.frame, false) ? ScreenGeometry.local(o, screenFrame: screen.frame) : nil
                },
                reduceMotion: Motion.reduceMotion)
            let hosted = panels[id] ?? HostedPanel(interactive: false, root: TargetPreviewView(model: model))
            panels[id] = hosted
            hosted.host.rootView = TargetPreviewView(model: model)
            hosted.panel.setFrame(screen.frame, display: false)
            hosted.panel.present()
            shownOn.insert(id)
        }
        for (id, p) in panels where !shownOn.contains(id) { p.panel.dismiss() }
        hideTask?.cancel()
        hideTask = Task { [weak self] in
            try? await Task.sleep(for: request.duration)
            guard !Task.isCancelled else { return }
            self?.hide()
        }
    }

    public func hide() {
        for p in panels.values { p.panel.dismiss() }
    }

    public var isVisible: Bool { panels.values.contains { $0.panel.isVisible } }
    var visiblePanels: [OverlayPanel] { panels.values.map(\.panel).filter(\.isVisible) }

    /// "Step 4/6 · Click 'Save'" (1-based; the step index from the brain is 0-based).
    public nonisolated static func chipText(_ r: PreviewRequest) -> String {
        if let i = r.stepIndex, let n = r.stepCount, n > 0 {
            return "Step \(i + 1)/\(n) · \(r.label)"
        }
        return r.label
    }
}

public struct TargetPreviewView: View {
    public struct Model: Equatable {
        var rect: CGRect
        var chip: String
        var risky: Bool
        var trailFrom: CGPoint?
        var reduceMotion: Bool
    }

    let model: Model
    @State private var appeared = false
    @State private var phase: CGFloat = 0

    public var body: some View {
        let r = model.rect.insetBy(dx: -4, dy: -4)
        let color = model.risky ? Theme.amber : Theme.ember
        ZStack(alignment: .topLeading) {
            if let from = model.trailFrom {
                Path { p in
                    p.move(to: from)
                    p.addLine(to: nearest(on: r, to: from))
                }
                .stroke(color.opacity(0.8), style: StrokeStyle(lineWidth: 1.5, dash: [4, 4], dashPhase: phase))
            }
            RoundedRectangle(cornerRadius: Radius.target)
                .stroke(color, lineWidth: 2)
                .frame(width: r.width, height: r.height)
                .offset(x: r.minX, y: r.minY)
                .scaleEffect(appeared || model.reduceMotion ? 1 : 1.06, anchor: .center)
            HStack(spacing: 8) {
                Circle().fill(color).frame(width: 8, height: 8)
                Text(model.chip).font(Typo.ui(12, weight: .medium)).foregroundStyle(Theme.text).lineLimit(1)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(Theme.overlay, in: RoundedRectangle(cornerRadius: Radius.chip))
            .overlay(RoundedRectangle(cornerRadius: Radius.chip).stroke(color.opacity(0.5)))
            .fixedSize()
            .offset(x: r.minX, y: max(4, r.minY - 34))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .opacity(appeared || model.reduceMotion ? 1 : 0)
        .onAppear {
            guard !model.reduceMotion else { return }
            withAnimation(.easeOut(duration: Motion.base)) { appeared = true }
            withAnimation(.linear(duration: 0.8).repeatForever(autoreverses: false)) { phase = -16 }
        }
        .accessibilityHidden(true)
    }

    private func nearest(on r: CGRect, to p: CGPoint) -> CGPoint {
        CGPoint(x: min(max(p.x, r.minX), r.maxX), y: min(max(p.y, r.minY), r.maxY))
    }
}

extension NSScreen {
    var displayID: CGDirectDisplayID? {
        (deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber).map {
            CGDirectDisplayID($0.uint32Value)
        }
    }
}
