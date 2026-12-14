import AVFoundation
import AVKit
import SwiftUI
import VoxCore

/// What the replay player steps through (PRD §11.2 "Runs: replay player synced to timeline", ADR-0019): the run's
/// timeline events (from the audit log) and the recording's blank spans, each at its video offset. The video's
/// offset 0 is the recording's `started_ms`, so an event at wall time W is at offset W - started_ms.
public struct ReplayTimeline: Equatable, Sendable {
    public struct Entry: Equatable, Sendable, Identifiable {
        public let id: String
        public let startMs: Int  // wall clock
        public let endMs: Int?
        public let kind: String
        public let label: String
        public let status: String?
        public let tier: String?
        public let isGap: Bool
    }

    public let startedMs: Int?
    public let durationMs: Int
    public let entries: [Entry]

    public init(timeline: [TimelineEvent], recording: RunRecording?) {
        startedMs = recording?.startedMS
        if let r = recording, let end = r.endedMS { durationMs = max(0, end - r.startedMS) } else { durationMs = 0 }
        var out = timeline.enumerated().map { i, e in
            Entry(
                id: "e\(e.seq ?? i)", startMs: e.tsMS, endMs: e.endMS, kind: e.kind, label: e.label, status: e.status,
                tier: e.tier, isGap: false)
        }
        for (i, g) in (recording?.gaps ?? []).enumerated() {
            out.append(
                Entry(
                    id: "g\(i)", startMs: g.fromMS, endMs: g.toMS, kind: "gap", label: g.reason, status: nil, tier: nil,
                    isGap: true))
        }
        entries = out.sorted { ($0.startMs, $0.isGap ? 1 : 0) < ($1.startMs, $1.isGap ? 1 : 0) }
    }

    public var hasVideo: Bool { startedMs != nil }

    /// The entry's place in the video, clamped to it. Nil without a recording.
    public func offset(of e: Entry) -> Int? {
        guard let s = startedMs else { return nil }
        return min(max(e.startMs - s, 0), max(durationMs, 0))
    }

    /// Whether the entry happened while the video was recording (events before the first frame or after the
    /// last are listed but can't be shown).
    public func isInVideo(_ e: Entry) -> Bool {
        guard let s = startedMs else { return false }
        let end = e.endMs ?? e.startMs
        return end >= s && e.startMs <= s + durationMs
    }

    /// Where a click on the entry seeks to: a little before it, so the target preview shown before an action
    /// is in view.
    public func seekOffset(for e: Entry, leadIn: Int = 300) -> Int? {
        offset(of: e).map { max(0, $0 - leadIn) }
    }

    /// The entry the video is showing at `offsetMs`: the latest event that has started (gaps don't count).
    public func activeIndex(atOffsetMs t: Int) -> Int? {
        guard let s = startedMs else { return nil }
        let wall = s + t
        return entries.indices.last { !entries[$0].isGap && entries[$0].startMs <= wall }
    }

    /// The blank span at `offsetMs`, if any (shown over the video: "not recorded: …").
    public func gap(atOffsetMs t: Int) -> Entry? {
        guard let s = startedMs else { return nil }
        let wall = s + t
        return entries.first { $0.isGap && $0.startMs <= wall && wall < ($0.endMs ?? $0.startMs) }
    }

    public static func format(_ ms: Int) -> String {
        let total = max(ms, 0)
        return String(format: "%d:%02d.%d", total / 60_000, (total / 1000) % 60, (total % 1000) / 100)
    }
}

/// Owns the AVPlayer and follows its clock (every 100 ms) for the timeline highlight.
@MainActor
@Observable
final class ReplayController {
    let player: AVPlayer
    var offsetMs = 0
    @ObservationIgnored private var observer: Any?

    init(url: URL) {
        player = AVPlayer(url: url)
        observer = player.addPeriodicTimeObserver(
            forInterval: CMTime(value: 1, timescale: 10), queue: .main
        ) { [weak self] time in
            let ms = Int((CMTimeGetSeconds(time) * 1000).rounded())
            MainActor.assumeIsolated { self?.offsetMs = ms }
        }
    }

    func seek(to ms: Int) {
        player.seek(
            to: CMTime(value: CMTimeValue(ms), timescale: 1000), toleranceBefore: .zero, toleranceAfter: .zero)
        offsetMs = ms
    }

    func stop() {
        player.pause()
        if let observer { player.removeTimeObserver(observer) }
        observer = nil
    }
}

struct PlayerView: NSViewRepresentable {
    let player: AVPlayer

    func makeNSView(context: Context) -> AVPlayerView {
        let v = AVPlayerView()
        v.player = player
        v.controlsStyle = .inline
        v.showsFullScreenToggleButton = true
        v.setAccessibilityLabel(L10n.t("runs.replay"))
        return v
    }

    func updateNSView(_ nsView: AVPlayerView, context: Context) {
        if nsView.player !== player { nsView.player = player }
    }
}

/// The replay section of a run's detail: the recording (when there is one) above the step timeline. Playing
/// highlights the step on screen; clicking a step seeks the video to it.
struct ReplaySection: View {
    let detail: RunDetail
    @State private var controller: ReplayController?

    private var timeline: ReplayTimeline {
        ReplayTimeline(timeline: detail.timeline ?? [], recording: detail.recording)
    }

    var body: some View {
        let tl = timeline
        VStack(alignment: .leading, spacing: 10) {
            Text(L10n.t("runs.replay")).font(Typo.ui(12, weight: .medium)).foregroundStyle(Theme.muted)
            if let rec = detail.recording, let controller {
                ZStack {
                    PlayerView(player: controller.player)
                        .aspectRatio(
                            CGFloat(rec.width ?? 16) / CGFloat(max(rec.height ?? 10, 1)), contentMode: .fit)
                    if let g = tl.gap(atOffsetMs: controller.offsetMs) {
                        Label(gapText(g.label), systemImage: "eye.slash")
                            .font(Typo.ui(13)).padding(10)
                            .background(Theme.overlay, in: RoundedRectangle(cornerRadius: 8))
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 8))
                integrity(rec)
            } else if detail.recording == nil {
                Label(L10n.t("runs.not_recorded"), systemImage: "video.slash")
                    .font(Typo.ui(12)).foregroundStyle(Theme.muted)
            }
            if !tl.entries.isEmpty {
                let active = controller.flatMap { tl.activeIndex(atOffsetMs: $0.offsetMs) }
                ForEach(Array(tl.entries.enumerated()), id: \.element.id) { i, e in
                    entryRow(e, active: i == active, timeline: tl)
                }
            }
        }
        .task(id: detail.recording?.path) {
            controller?.stop()
            controller = detail.recording.map { ReplayController(url: URL(fileURLWithPath: $0.path)) }
        }
        .onDisappear { controller?.stop() }
    }

    @ViewBuilder
    private func integrity(_ rec: RunRecording) -> some View {
        switch rec.intact {
        case true?:
            Label(L10n.t("runs.recording_intact"), systemImage: "checkmark.seal")
                .font(Typo.ui(12)).foregroundStyle(Theme.verified)
        case false?:
            Label(L10n.t("runs.recording_changed"), systemImage: "exclamationmark.triangle")
                .font(Typo.ui(12)).foregroundStyle(Theme.stop)
        case nil:
            EmptyView()
        }
    }

    private func gapText(_ reason: String) -> String {
        let key = "runs.gap.\(reason)"
        let t = L10n.t(key)
        return t == key ? L10n.t("runs.gap.paused") : t
    }

    @ViewBuilder
    private func entryRow(_ e: ReplayTimeline.Entry, active: Bool, timeline tl: ReplayTimeline) -> some View {
        let seekable = controller != nil && tl.isInVideo(e)
        Button {
            if let ms = tl.seekOffset(for: e) { controller?.seek(to: ms) }
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Text(tl.offset(of: e).map(ReplayTimeline.format) ?? "")
                    .font(Typo.mono(11.5)).foregroundStyle(Theme.muted).frame(width: 58, alignment: .trailing)
                Image(systemName: glyph(e)).foregroundStyle(color(e)).frame(width: 16).accessibilityHidden(true)
                Text(e.isGap ? gapText(e.label) : e.label).font(Typo.ui(12.5)).lineLimit(2)
                    .foregroundStyle(e.isGap ? Theme.muted : Theme.text)
                Spacer(minLength: 4)
                if let tier = e.tier { Text(tier).font(Typo.mono(11)).foregroundStyle(Theme.muted) }
                if let s = e.status { Text(L10n.t("status.\(s)")).font(Typo.ui(11.5)).foregroundStyle(color(e)) }
            }
            .padding(.vertical, 4).padding(.horizontal, 6)
            .background(active ? Theme.surface2 : .clear, in: RoundedRectangle(cornerRadius: 6))
            .overlay(alignment: .leading) {
                if active { Rectangle().fill(Theme.ember).frame(width: 2) }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!seekable)
        .accessibilityElement(children: .combine)
        .accessibilityHint(seekable ? L10n.t("runs.seek_hint") : "")
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private func glyph(_ e: ReplayTimeline.Entry) -> String {
        if e.isGap { return "eye.slash" }
        switch e.kind {
        case "command": return "text.bubble"
        case "plan": return "list.bullet"
        case "step": return e.status == "verified" ? "checkmark.circle" : "xmark.circle"
        case "confirm": return "questionmark.circle"
        case "handoff", "handoff_result": return "hand.raised"
        case "batch_row": return "tablecells"
        case "end", "batch_end": return "flag.checkered"
        default: return "circle"
        }
    }

    private func color(_ e: ReplayTimeline.Entry) -> Color {
        switch e.status {
        case "verified", "done", "approved": Theme.verified
        case "failed", "declined", "cancelled": Theme.stop
        case "parked", "waiting", "paused": Theme.amber
        default: Theme.muted
        }
    }
}
