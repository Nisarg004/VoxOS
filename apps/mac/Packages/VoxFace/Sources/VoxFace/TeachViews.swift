import AppKit
import SwiftUI
import VoxCore
import VoxHands

/// Teach mode on screen (PRD §7.2, flow E; ADR-0016): a red dashed frame around the app being taught, a pill
/// with the timer and Done / Cancel, and the review card for the compiled skill.
struct TeachFrameView: View {
    var body: some View {
        RoundedRectangle(cornerRadius: 10)
            .strokeBorder(Theme.stop, style: StrokeStyle(lineWidth: 3, dash: [10, 6]))
            .accessibilityHidden(true)
    }
}

struct TeachPillView: View {
    let model: FaceModel

    var body: some View {
        if let t = model.teaching {
            HStack(spacing: 10) {
                Circle().fill(Theme.stop).frame(width: 9, height: 9)
                TimelineView(.periodic(from: t.started, by: 1)) { ctx in
                    let s = max(0, Int(ctx.date.timeIntervalSince(t.started)))
                    Text(String(format: L10n.t("teach.recording"), t.appName, s / 60, s % 60))
                        .font(Typo.ui(13, weight: .medium))
                        .foregroundStyle(Theme.text)
                        .monospacedDigit()
                }
                Button(L10n.t("teach.done")) { model.teach(.stop) }
                    .buttonStyle(.borderedProminent)
                    .tint(Theme.ember)
                    .accessibilityLabel(L10n.t("teach.done"))
                Button(L10n.t("teach.cancel")) { model.teach(.cancel) }
                    .buttonStyle(.bordered)
                    .accessibilityLabel(L10n.t("teach.cancel"))
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .background(Capsule().fill(Theme.overlay))
            .overlay(Capsule().strokeBorder(Theme.lineStrong))
        }
    }
}

/// The review card (PRD §7.2 step 4): rename the skill, rename / delete / mark steps risky, keep a parameter
/// fixed; Save starts the validation run.
struct SkillReviewView: View {
    let model: FaceModel
    let review: SkillReview
    @State private var title: String
    @State private var labels: [String: String]
    @State private var deleted: Set<String> = []
    @State private var risky: Set<String> = []
    @State private var fixed: Set<String> = []

    init(model: FaceModel, review: SkillReview) {
        self.model = model
        self.review = review
        _title = State(initialValue: review.title)
        _labels = State(initialValue: Dictionary(uniqueKeysWithValues: review.steps.map { ($0.id, $0.label) }))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(L10n.t("review.heading")).font(Typo.display(20)).foregroundStyle(Theme.text)
            TextField(L10n.t("review.name"), text: $title)
                .textFieldStyle(.roundedBorder)
                .accessibilityLabel(L10n.t("review.name"))
            if let app = review.appName {
                Text(String(format: L10n.t("review.app"), app)).font(Typo.ui(12)).foregroundStyle(Theme.muted)
            }
            ForEach(review.warnings ?? [], id: \.self) { w in
                Label(w, systemImage: "exclamationmark.triangle").font(Typo.ui(12)).foregroundStyle(Theme.amber)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(review.steps.enumerated()), id: \.element.id) { i, step in
                        stepRow(i, step)
                    }
                }
            }
            .frame(maxHeight: 340)
            if !review.params.isEmpty {
                Text(L10n.t("review.params")).font(Typo.ui(13, weight: .semibold)).foregroundStyle(Theme.text)
                ForEach(review.params, id: \.name) { p in
                    Toggle(isOn: binding(p.name, in: $fixed)) {
                        Text(String(format: L10n.t("review.param_fixed"), p.label ?? p.name, p.example ?? ""))
                            .font(Typo.ui(12))
                    }
                    .accessibilityLabel(
                        String(format: L10n.t("review.param_fixed"), p.label ?? p.name, p.example ?? ""))
                }
            }
            HStack {
                Button(L10n.t("review.discard"), role: .destructive) {
                    model.finishReview(
                        SkillReviewResult(
                            edits: nil, fixedParams: nil, outcome: .discard, requestID: review.requestID,
                            title: nil))
                }
                Spacer()
                Button(L10n.t("review.save")) { save() }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
                    .tint(Theme.ember)
                    .disabled(deleted.count == review.steps.count)
            }
        }
        .padding(20)
        .frame(width: 480)
        .background(Theme.surface)
    }

    @ViewBuilder private func stepRow(_ i: Int, _ step: ReviewStep) -> some View {
        let gone = deleted.contains(step.id)
        HStack(alignment: .top, spacing: 8) {
            Text("\(i + 1)").font(Typo.mono(12)).foregroundStyle(Theme.muted).frame(width: 18)
            VStack(alignment: .leading, spacing: 3) {
                TextField("", text: Binding(get: { labels[step.id] ?? step.label }, set: { labels[step.id] = $0 }))
                    .textFieldStyle(.plain)
                    .font(Typo.ui(13))
                    .strikethrough(gone)
                    .accessibilityLabel(String(format: L10n.t("review.step"), i + 1))
                if let d = step.detail { Text(d).font(Typo.mono(11)).foregroundStyle(Theme.muted) }
                if let w = step.warning { Text(w).font(Typo.ui(11)).foregroundStyle(Theme.amber) }
            }
            Spacer()
            if step.risk == .high || risky.contains(step.id) {
                Text(L10n.t("review.risky")).font(Typo.ui(11, weight: .semibold)).foregroundStyle(Theme.amber)
            }
            Menu {
                Button(risky.contains(step.id) ? L10n.t("review.unmark_risky") : L10n.t("review.mark_risky")) {
                    toggle(step.id, in: &risky)
                }
                Button(gone ? L10n.t("review.restore") : L10n.t("review.delete")) { toggle(step.id, in: &deleted) }
            } label: {
                Image(systemName: "ellipsis.circle")
            }
            .menuStyle(.borderlessButton)
            .frame(width: 28)
            .accessibilityLabel(String(format: L10n.t("review.step_menu"), i + 1))
        }
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 8).fill(Theme.surface2))
        .opacity(gone ? 0.5 : 1)
    }

    private func toggle(_ id: String, in set: inout Set<String>) {
        if set.contains(id) { set.remove(id) } else { set.insert(id) }
    }

    private func binding(_ id: String, in set: Binding<Set<String>>) -> Binding<Bool> {
        Binding(
            get: { set.wrappedValue.contains(id) },
            set: { on in if on { set.wrappedValue.insert(id) } else { set.wrappedValue.remove(id) } })
    }

    private func save() {
        let edits: [ReviewEdit] = review.steps.compactMap { s in
            let label = labels[s.id].flatMap { $0 == s.label ? nil : $0 }
            let del = deleted.contains(s.id)
            let r = risky.contains(s.id)
            guard label != nil || del || r else { return nil }
            return ReviewEdit(delete: del ? true : nil, label: label, risky: r ? true : nil, stepID: s.id)
        }
        model.finishReview(
            SkillReviewResult(
                edits: edits.isEmpty ? nil : edits, fixedParams: fixed.isEmpty ? nil : fixed.sorted(), outcome: .save,
                requestID: review.requestID, title: title == review.title ? nil : title))
    }
}

/// Shows the teach frame + pill while recording (non-activating overlays), and hands drafts to the review
/// window.
@MainActor
public final class TeachOverlay {
    let model: FaceModel
    let frame = HostedPanel(interactive: false, root: TeachFrameView())
    let pill: HostedPanel<TeachPillView>
    let reviewWindow: SkillReviewWindow

    public init(model: FaceModel) {
        self.model = model
        pill = HostedPanel(interactive: true, root: TeachPillView(model: model))
        reviewWindow = SkillReviewWindow(model: model)
    }

    public func start() { observe() }

    private func observe() {
        withObservationTracking {
            _ = model.teaching
            _ = model.review
        } onChange: { [weak self] in
            Task { @MainActor in
                self?.refresh()
                self?.observe()
            }
        }
    }

    func refresh() {
        if let t = model.teaching {
            let ph = ScreenGeometry.primaryHeight
            let win = t.windowFrame.map { ScreenGeometry.appKitRect(fromAX: $0, primaryHeight: ph) }
            let v = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame ?? .zero
            let box = (win ?? v).insetBy(dx: -4, dy: -4)
            frame.panel.setFrame(box, display: true)
            frame.panel.present()
            let size = pill.fittingSize
            let y = min(box.maxY + 8, v.maxY - size.height - 4)
            pill.panel.setFrame(
                NSRect(x: box.midX - size.width / 2, y: y, width: size.width, height: size.height), display: true)
            pill.panel.present()
        } else {
            frame.panel.dismiss()
            pill.panel.dismiss()
        }
        reviewWindow.show(model.review)
    }
}

/// The review card is a standard window, not an overlay: the user types into it (renaming), as in the
/// Console, so it is the one teach surface that takes the keyboard. It appears only after recording ended.
@MainActor
public final class SkillReviewWindow {
    let model: FaceModel
    private var window: NSWindow?
    private var shown: String?

    init(model: FaceModel) { self.model = model }

    func show(_ review: SkillReview?) {
        guard let r = review else {
            shown = nil
            window?.orderOut(nil)
            return
        }
        guard shown != r.requestID else { return }
        shown = r.requestID
        let host = NSHostingController(rootView: SkillReviewView(model: model, review: r))
        let w = window ?? NSWindow(contentViewController: host)
        w.contentViewController = host
        w.title = L10n.t("review.window")
        w.styleMask = [.titled, .closable]
        w.isReleasedWhenClosed = false
        w.center()
        window = w
        NSApp.activate()
        w.makeKeyAndOrderFront(nil)
    }
}
