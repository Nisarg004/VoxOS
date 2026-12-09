import SwiftUI
import VoxCore

/// Trust cards (PRD §6.6, §11.2): Confirm (with read-back), Choice, Handoff, and the Done summary. They float
/// beside the Pulse, never take focus by themselves, and answer by click, keyboard (after a click) or voice.
/// Safety: no card has a default button, so Return never confirms a risky action; Esc cancels; a confirm
/// that times out is a cancel (the brain decides that, never the card).
public struct TrustCardView: View {
    let model: FaceModel

    public init(model: FaceModel) { self.model = model }

    public var body: some View {
        Group {
            switch model.state.prompt {
            case .confirm(let r, let opened): ConfirmCard(model: model, request: r, openedAt: opened)
            case .choice(let r, _): ChoiceCard(model: model, request: r)
            case .handoff(let r, _): HandoffCard(model: model, request: r)
            case nil:
                if let s = model.state.summary { SummaryCard(model: model, summary: s) }
            }
        }
        .frame(width: 380)
        .environment(\.colorScheme, .dark)
    }
}

enum TrustCopy {
    static func handoffTitle(_ r: HandoffReason) -> String {
        switch r {
        case .otp: L10n.t("handoff.otp")
        case .captcha: L10n.t("handoff.captcha")
        case .secureField: L10n.t("handoff.secure_field")
        case .login: L10n.t("handoff.login")
        case .other: L10n.t("handoff.other")
        }
    }

    static func confirmEyebrow(_ k: ConfirmKind?) -> String {
        switch k {
        case .requests: L10n.t("card.heard_right")
        case .step: L10n.t("card.trying_skill")
        case .batch: L10n.t("card.batch")
        default: L10n.t("card.waiting")
        }
    }

    static func yes(_ k: ConfirmKind?) -> String {
        switch k {
        case .requests: L10n.t("card.yes_all")
        case .step: L10n.t("card.yes_step")
        case .batch: L10n.t("card.yes_batch")
        default: L10n.t("card.yes")
        }
    }
}

struct CardChrome<Content: View>: View {
    var accent: Color = Theme.amber
    var dashed = false
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 16) { content }
            .padding(22)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: Radius.card))
            .overlay(
                RoundedRectangle(cornerRadius: Radius.card)
                    .stroke(accent.opacity(0.45), style: StrokeStyle(lineWidth: 1, dash: dashed ? [5, 4] : []))
            )
            .foregroundStyle(Theme.text)
    }
}

struct Eyebrow: View {
    let text: String
    var color: Color = Theme.amber

    var body: some View {
        HStack(spacing: 10) {
            Circle().fill(color).frame(width: 10, height: 10).accessibilityHidden(true)
            Text(text).font(Typo.ui(13)).foregroundStyle(color)
        }
    }
}

struct ConfirmCard: View {
    let model: FaceModel
    let request: ConfirmRequest
    let openedAt: Date

    var body: some View {
        CardChrome {
            Eyebrow(text: TrustCopy.confirmEyebrow(request.kind))
            Text(request.title).font(Typo.display(20)).lineSpacing(2)
                .fixedSize(horizontal: false, vertical: true)
            let fields = request.readback.filter { $0.label != "Action" }
            if !fields.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(Array(fields.enumerated()), id: \.offset) { _, f in
                        HStack(alignment: .firstTextBaseline) {
                            Text(f.label).font(Typo.ui(13)).foregroundStyle(Theme.muted)
                            Spacer(minLength: 12)
                            Text(f.value).font(Typo.mono(13)).multilineTextAlignment(.trailing)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityElement(children: .combine)
                    }
                    let spoken = fields.compactMap { f in f.spoken.map { "\(f.label): \($0)" } }
                    if !spoken.isEmpty {
                        Text("\(L10n.t("card.read_aloud")): “\(spoken.joined(separator: ". "))”")
                            .font(Typo.ui(12.5)).foregroundStyle(Color(hex: 0xC9CDD3))
                            .padding(.top, 10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rectangle().fill(Color(hex: 0x1E2229)).frame(height: 1) }
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(14)
                .background(Theme.graphite, in: RoundedRectangle(cornerRadius: 12))
            }
            HStack(spacing: 10) {
                Button(TrustCopy.yes(request.kind)) {
                    model.respond(.confirm, requestID: request.requestID)
                }
                .buttonStyle(OverlayButtonStyle(kind: .amber))
                Button(L10n.t("card.cancel")) { model.respond(.cancel, requestID: request.requestID) }
                    .buttonStyle(OverlayButtonStyle(kind: .secondary))
                    .keyboardShortcut(.cancelAction)
            }
            HStack {
                Text(L10n.t("card.say_yes_no")).font(Typo.ui(12)).foregroundStyle(Theme.muted)
                Spacer()
                if let ms = request.timeoutMS {
                    Countdown(until: openedAt.addingTimeInterval(Double(ms) / 1000))
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Confirm: \(request.title)")
    }
}

/// "Cancels in 23 s" (a timeout is always a cancel).
struct Countdown: View {
    let until: Date

    var body: some View {
        TimelineView(.periodic(from: Date(), by: 1)) { ctx in
            let left = max(0, Int(until.timeIntervalSince(ctx.date).rounded(.up)))
            Text(L10n.f("card.cancels_in", left)).font(Typo.mono(11)).foregroundStyle(Theme.muted)
        }
    }
}

struct ChoiceCard: View {
    let model: FaceModel
    let request: ChoiceRequest

    var body: some View {
        CardChrome {
            Eyebrow(text: L10n.t("card.which"))
            Text(request.question).font(Typo.display(19)).fixedSize(horizontal: false, vertical: true)
            VStack(spacing: 8) {
                ForEach(Array(request.options.enumerated()), id: \.element.id) { n, o in
                    Button {
                        if o.id == "none" {
                            model.respond(.rejectChoice, requestID: request.requestID)
                        } else {
                            model.respond(.choice, requestID: request.requestID, choiceID: o.id)
                        }
                    } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text("\(n + 1)").font(Typo.mono(12)).foregroundStyle(Theme.amber)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(o.label).font(Typo.ui(14, weight: .medium))
                                if let d = o.detail { Text(d).font(Typo.ui(12)).foregroundStyle(Theme.muted) }
                            }
                            Spacer()
                        }
                        .padding(.horizontal, 12)
                        .frame(minHeight: 44)
                        .background(Theme.graphite, in: RoundedRectangle(cornerRadius: Radius.control))
                        .contentShape(RoundedRectangle(cornerRadius: Radius.control))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(L10n.f("card.option", n + 1)): \(o.label)")
                }
            }
            HStack {
                Text(L10n.t("card.say_number")).font(Typo.ui(12)).foregroundStyle(Theme.muted)
                Spacer()
                Button(L10n.t("card.cancel")) { model.respond(.cancel, requestID: request.requestID) }
                    .buttonStyle(.plain).font(Typo.ui(13)).foregroundStyle(Theme.muted)
                    .keyboardShortcut(.cancelAction)
                    .frame(minHeight: 44)
            }
        }
    }
}

struct HandoffCard: View {
    let model: FaceModel
    let request: HandoffRequest

    var body: some View {
        CardChrome {
            Eyebrow(text: TrustCopy.handoffTitle(request.reason))
            Text(request.message).font(Typo.ui(15)).fixedSize(horizontal: false, vertical: true)
            Text(L10n.t("card.handoff_saved"))
                .font(Typo.ui(12.5)).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 10) {
                Button(L10n.t("card.handoff_done")) { model.respond(.handoffDone, requestID: request.requestID) }
                    .buttonStyle(OverlayButtonStyle(kind: .amber))
                Button(L10n.t("card.cancel")) { model.respond(.cancel, requestID: request.requestID) }
                    .buttonStyle(OverlayButtonStyle(kind: .secondary))
                    .keyboardShortcut(.cancelAction)
            }
            Text(L10n.t("card.say_done")).font(Typo.ui(12)).foregroundStyle(Theme.muted)
        }
    }
}

struct SummaryCard: View {
    let model: FaceModel
    let summary: FaceState.Summary

    var body: some View {
        let ok = summary.status == .done
        CardChrome(accent: ok ? Theme.verified : Theme.stop) {
            HStack {
                Eyebrow(text: ok ? L10n.t("card.done") : headline, color: ok ? Theme.verified : Theme.stop)
                Spacer()
                Button {
                    model.apply(.dismissSummary)
                } label: {
                    Image(systemName: "xmark").frame(width: 28, height: 28)
                }
                .buttonStyle(.plain).foregroundStyle(Theme.muted)
                .keyboardShortcut(.cancelAction)
                .accessibilityLabel(L10n.t("card.dismiss"))
            }
            Text(summary.text).font(Typo.ui(15)).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 16) {
                Label(L10n.f("card.verified_n", summary.verified), systemImage: "checkmark.circle")
                if summary.failed > 0 { Label(L10n.f("card.failed_n", summary.failed), systemImage: "xmark.circle") }
                Label(RunTimer.format(summary.seconds), systemImage: "clock")
            }
            .font(Typo.mono(12)).foregroundStyle(Theme.muted)
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(ok ? "\(L10n.t("card.done")): \(summary.text)" : "\(headline): \(summary.text)")
    }

    private var headline: String {
        switch summary.status {
        case .paused: L10n.t("card.paused")
        case .cancelled: L10n.t("card.cancelled")
        default: L10n.t("card.stopped")
        }
    }
}
