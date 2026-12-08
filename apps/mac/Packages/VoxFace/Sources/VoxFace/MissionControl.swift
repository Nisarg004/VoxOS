import SwiftUI
import VoxCore

/// Mission Control (PRD §11.2): right-docked, collapsible to a pill. Run title, timer, batch progress, the
/// step timeline (state, tier badge, confidence, latency), the current step highlighted, handoff notes, Pause /
/// Resume / Stop, and the trace id (PRD §14 observability).
public struct MissionControlView: View {
    let model: FaceModel

    public init(model: FaceModel) { self.model = model }

    public var body: some View {
        Group {
            if let run = model.state.run {
                if model.state.missionCollapsed {
                    pill(run)
                } else {
                    panel(run)
                }
            }
        }
        .environment(\.colorScheme, .dark)
    }

    private func pill(_ run: FaceState.Run) -> some View {
        HStack(spacing: 10) {
            Circle().fill(statusColor(run.status)).frame(width: 10, height: 10).accessibilityHidden(true)
            Text(run.title).font(Typo.ui(13, weight: .medium)).lineLimit(1).frame(maxWidth: 170, alignment: .leading)
            RunTimer(run: run).font(Typo.mono(12)).foregroundStyle(Theme.muted)
            Button {
                model.apply(.toggleMission)
            } label: {
                Image(systemName: "chevron.left").frame(width: 28, height: 28)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(L10n.t("mc.expand"))
        }
        .foregroundStyle(Theme.text)
        .padding(.leading, 14).padding(.trailing, 6).padding(.vertical, 6)
        .background(Theme.overlay, in: Capsule())
        .overlay(Capsule().stroke(Color.white.opacity(0.1)))
    }

    private func panel(_ run: FaceState.Run) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(statusTitle(run)).font(Typo.ui(12)).foregroundStyle(statusColor(run.status))
                    Text(run.title).font(Typo.display(17)).foregroundStyle(Theme.text)
                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                RunTimer(run: run).font(Typo.mono(13)).foregroundStyle(Theme.muted)
                Button {
                    model.apply(.toggleMission)
                } label: {
                    Image(systemName: "chevron.right").frame(width: 28, height: 28)
                }
                .buttonStyle(.plain)
                .foregroundStyle(Theme.muted)
                .accessibilityLabel(L10n.t("mc.collapse"))
            }
            if let b = run.batch {
                VStack(alignment: .leading, spacing: 6) {
                    ProgressView(value: Double(b.done), total: Double(max(b.total, 1))).tint(Theme.ember)
                    Text(Self.batchLine(done: b.done, total: b.total, parked: b.parked, failed: b.failed))
                        .font(Typo.ui(12)).foregroundStyle(Theme.muted)
                }
            }
            if run.steps.isEmpty {
                Text(run.isActive ? L10n.t("mc.reading") : L10n.t("mc.no_steps"))
                    .font(Typo.ui(13)).foregroundStyle(Theme.muted)
            } else {
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(run.steps, id: \.id) { step in
                        StepRow(step: step, current: step.id == run.currentStepID)
                    }
                }
            }
            if case .handoff(let h, _) = model.state.prompt {
                VStack(alignment: .leading, spacing: 6) {
                    Text(TrustCopy.handoffTitle(h.reason)).font(Typo.ui(13, weight: .medium))
                        .foregroundStyle(Theme.amber)
                    Text(h.message).font(Typo.ui(12.5)).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.graphite, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.amber.opacity(0.45)))
            }
            if let summary = run.summary, !run.isActive {
                Text(summary).font(Typo.ui(13)).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
            }
            controls(run)
            Text(L10n.f("mc.trace", run.traceID)).font(Typo.mono(10.5)).foregroundStyle(Theme.muted)
                .textSelection(.enabled)
        }
        .padding(18)
        .frame(width: 340, alignment: .leading)
        .background(Theme.overlay, in: RoundedRectangle(cornerRadius: Radius.card))
        .overlay(RoundedRectangle(cornerRadius: Radius.card).stroke(Color.white.opacity(0.1)))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Mission Control: \(run.title)")
    }

    @ViewBuilder private func controls(_ run: FaceState.Run) -> some View {
        if run.isActive {
            HStack(spacing: 10) {
                Button(L10n.t("mc.pause")) { model.pause() }
                    .buttonStyle(OverlayButtonStyle(kind: .secondary))
                    .accessibilityHint("Stops the current action and keeps the run so you can resume it.")
                Button(L10n.t("mc.stop")) { model.stop() }
                    .buttonStyle(OverlayButtonStyle(kind: .danger))
                    .accessibilityHint("Stops the run. Nothing more is changed.")
            }
        } else if run.isPaused {
            HStack(spacing: 10) {
                Button(L10n.t("mc.resume")) { model.resume() }
                    .buttonStyle(OverlayButtonStyle(kind: .primary))
                    .accessibilityHint("Continues from the last verified step.")
                Button(L10n.t("mc.stop_short")) { model.stop() }
                    .buttonStyle(OverlayButtonStyle(kind: .danger))
            }
        }
    }

    private func statusTitle(_ run: FaceState.Run) -> String {
        switch run.status {
        case .planning: L10n.t("mc.planning")
        case .running: run.currentStepPosition.map { L10n.f("mc.step_of", $0.0, $0.1) } ?? L10n.t("mc.running")
        case .waitingUser: L10n.t("mc.needs_you")
        case .paused: L10n.t("mc.paused")
        case .done: L10n.t("mc.done")
        case .failed: L10n.t("mc.stopped")
        case .cancelled: L10n.t("mc.cancelled")
        }
    }
}

func statusColor(_ s: TaskStatus) -> Color {
    switch s {
    case .planning: Theme.ion
    case .running: Theme.ember
    case .waitingUser: Theme.amber
    case .paused, .failed, .cancelled: Theme.stop
    case .done: Theme.verified
    }
}

/// One step: a glyph *and* a word for its state (never colour alone, PRD §11.1), tier, confidence, latency.
extension MissionControlView {
    /// "3 of 10 · 1 needs you · 2 failed". Built in steps with explicit types: as one `+` chain over optional
    /// maps it exceeded the type checker's time limit on CI's Xcode 26.4 (it compiled locally on Xcode 27).
    static func batchLine(done: Int, total: Int, parked: Int?, failed: Int?) -> String {
        var line: String = L10n.f("mc.of", done, total)
        if let parked {
            line += " · " + L10n.f("mc.need_you_n", parked)
        }
        if let failed {
            line += " · " + L10n.f("mc.failed_n", failed)
        }
        return line
    }
}

struct StepRow: View {
    let step: TaskStepView
    let current: Bool

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: glyph).foregroundStyle(color).frame(width: 14).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(step.goal).font(Typo.ui(13, weight: current ? .medium : .regular))
                    .foregroundStyle(step.status == .pending ? Theme.muted : Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                let meta = [
                    step.tier?.rawValue, step.confidence.map { String(format: "%.2f", $0) },
                    step.latencyMS.map { "\(Int($0.rounded())) ms" },
                ].compactMap { $0 }
                if !meta.isEmpty {
                    Text(meta.joined(separator: " · ")).font(Typo.mono(11)).foregroundStyle(Theme.muted)
                }
                if let note = step.note, step.status == .failed {
                    Text(note).font(Typo.ui(11.5)).foregroundStyle(Theme.stop.opacity(0.9))
                }
            }
        }
        .padding(.vertical, 5)
        .padding(.horizontal, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(current ? Theme.ember.opacity(0.10) : .clear, in: RoundedRectangle(cornerRadius: 8))
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(stateWord): \(step.goal)")
    }

    private var glyph: String {
        switch step.status {
        case .verified: "checkmark.circle.fill"
        case .running: "circle.inset.filled"
        case .pending: "circle"
        case .failed: "xmark.circle.fill"
        case .skipped: "arrow.uturn.right.circle"
        case .waitingUser: "hand.raised.circle.fill"
        }
    }

    private var color: Color {
        switch step.status {
        case .verified: Theme.verified
        case .running: Theme.ember
        case .pending, .skipped: Theme.muted
        case .failed: Theme.stop
        case .waitingUser: Theme.amber
        }
    }

    private var stateWord: String {
        switch step.status {
        case .verified: L10n.t("step.verified")
        case .running: L10n.t("step.now")
        case .pending: L10n.t("step.next")
        case .failed: L10n.t("step.failed")
        case .skipped: L10n.t("step.skipped")
        case .waitingUser: L10n.t("step.waiting")
        }
    }
}

/// mm:ss since the run started; ticks once a second only while the run is active.
struct RunTimer: View {
    let run: FaceState.Run

    var body: some View {
        if run.isActive {
            TimelineView(.periodic(from: run.startedAt, by: 1)) { ctx in
                Text(Self.format(ctx.date.timeIntervalSince(run.startedAt)))
            }
        } else {
            Text(Self.format((run.endedAt ?? Date()).timeIntervalSince(run.startedAt)))
        }
    }

    static func format(_ t: TimeInterval) -> String {
        let s = max(0, Int(t))
        return String(format: "%02d:%02d", s / 60, s % 60)
    }
}

struct OverlayButtonStyle: ButtonStyle {
    enum Kind { case primary, secondary, danger, amber }
    let kind: Kind

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(Typo.ui(14, weight: .medium))
            .foregroundStyle(foreground)
            .frame(maxWidth: .infinity, minHeight: 44)
            .background(
                background.opacity(configuration.isPressed ? 0.8 : 1),
                in: RoundedRectangle(cornerRadius: Radius.control)
            )
            .overlay(RoundedRectangle(cornerRadius: Radius.control).stroke(border))
            .contentShape(RoundedRectangle(cornerRadius: Radius.control))
    }

    private var foreground: Color {
        switch kind {
        case .amber: Theme.onAmber
        case .primary: Theme.graphite
        case .secondary, .danger: Theme.text
        }
    }

    private var background: Color {
        switch kind {
        case .amber: Theme.amber
        case .primary: Theme.verified
        case .secondary: .clear
        case .danger: Theme.stop.opacity(0.16)
        }
    }

    private var border: Color {
        switch kind {
        case .secondary: Theme.lineStrong
        case .danger: Theme.stop.opacity(0.6)
        default: .clear
        }
    }
}
