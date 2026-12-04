import SwiftUI
import VoxCore

/// Voice bar (PRD §11.2): bottom-centre, click-through. Ion waveform following the mic level, live captions
/// (Devanagari or Roman, as heard), intent chips, and how to stop.
public struct VoiceBarView: View {
    let model: FaceModel

    public init(model: FaceModel) { self.model = model }

    public var body: some View {
        let s = model.state
        let running = s.run?.isActive == true
        HStack(alignment: .center, spacing: 16) {
            Waveform(level: s.listening ? s.level : 0, active: s.listening, color: color(model.pulse))
                .frame(width: 56, height: 32)
            VStack(alignment: .leading, spacing: 6) {
                captions(s)
                if !s.chips.isEmpty {
                    HStack(spacing: 6) {
                        ForEach(s.chips, id: \.self) { chip in
                            Text(chip).font(Typo.ui(11, weight: .medium)).foregroundStyle(Theme.text)
                                .padding(.horizontal, 8).padding(.vertical, 3)
                                .background(Theme.surface2, in: Capsule())
                        }
                    }
                }
                if let hint = s.hint {
                    Label(hint, systemImage: "exclamationmark.triangle.fill")
                        .font(Typo.ui(12)).foregroundStyle(Theme.amber)
                }
            }
            Spacer(minLength: 8)
            if running || s.listening {
                Text(running ? L10n.t("voice.stop_hint") : L10n.t("voice.release"))
                    .font(Typo.ui(12)).foregroundStyle(Theme.muted).fixedSize()
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 14)
        .frame(width: 720, alignment: .leading)
        .background(Theme.overlay, in: RoundedRectangle(cornerRadius: Radius.bar))
        .overlay(RoundedRectangle(cornerRadius: Radius.bar).stroke(Color.white.opacity(0.1)))
        .environment(\.colorScheme, .dark)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(accessibilityText(s))
    }

    @ViewBuilder private func captions(_ s: FaceState) -> some View {
        if s.caption.isEmpty && s.partial.isEmpty {
            Text(s.listening ? L10n.t("voice.listening") : (s.run?.title ?? ""))
                .font(Typo.ui(15)).foregroundStyle(Theme.muted).lineLimit(1)
        } else {
            (Text(s.caption).foregroundStyle(Theme.text)
                + Text(s.caption.isEmpty || s.partial.isEmpty ? s.partial : " " + s.partial)
                .foregroundStyle(Theme.muted))
                .font(Typo.caption(s.caption + s.partial, size: 17))
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func color(_ p: PulseState) -> Color {
        switch p {
        case .acting: Theme.ember
        case .needsYou: Theme.amber
        case .stopped: Theme.stop
        case .done: Theme.verified
        default: Theme.ion
        }
    }

    private func accessibilityText(_ s: FaceState) -> String {
        let words = [s.caption, s.partial].filter { !$0.isEmpty }.joined(separator: " ")
        return s.listening ? "Listening. \(words)" : "Heard: \(words)"
    }
}

/// Seven bars whose heights follow the voice level (still under Reduce Motion: only the heights change).
struct Waveform: View {
    let level: Double
    let active: Bool
    let color: Color
    private let weights: [Double] = [0.45, 0.75, 0.6, 1, 0.7, 0.85, 0.5]

    var body: some View {
        HStack(alignment: .center, spacing: 4) {
            ForEach(weights.indices, id: \.self) { i in
                RoundedRectangle(cornerRadius: 2)
                    .fill(color.opacity(active ? 1 : 0.45))
                    .frame(
                        width: 3, height: max(4, 30 * (active ? 0.25 + 0.75 * level * weights[i] : 0.2 * weights[i])))
            }
        }
        .animation(Motion.reduceMotion ? nil : .easeOut(duration: Motion.fast), value: level)
        .accessibilityHidden(true)
    }
}
