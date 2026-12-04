import AppKit
import Foundation
import SwiftUI
import VoxCore

/// Dev/test: records what the face showed during a run (`--attach-brain --face-record <dir>`), for the Phase 4
/// flow recordings: `journal.jsonl` (every event with the Pulse, open question, run status and current step) and
/// a PNG of the visible surfaces whenever what is shown changes. Frames are rendered from the live `FaceModel`
/// with the same SwiftUI views the overlays use (works with the screen locked; it is not a screen capture).
@MainActor
public final class FaceRecorder {
    let model: FaceModel
    let dir: URL
    private var journal: FileHandle?
    private var frame = 0
    private var lastSignature = ""
    private let t0 = Date()

    public init(model: FaceModel, dir: URL) {
        self.model = model
        self.dir = dir
        try? FileManager.default.createDirectory(
            at: dir.appendingPathComponent("frames"), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: dir.appendingPathComponent("journal.jsonl").path, contents: nil)
        journal = try? FileHandle(forWritingTo: dir.appendingPathComponent("journal.jsonl"))
        Fonts.register()
    }

    public func record(_ event: FaceState.Event) {
        if case .level = event { return }
        let s = model.state
        let now = model.now
        let pulse = s.pulse(at: now)
        var line: [String: Any] = [
            "t_ms": Int(now.timeIntervalSince(t0) * 1000),
            "event": FaceModel.describe(event),
            "pulse": pulse.rawValue,
        ]
        if let p = s.prompt { line["prompt"] = Self.kind(p) + ":" + p.requestID }
        if let r = s.run {
            line["run_status"] = r.status.rawValue
            line["current_step"] = r.currentStepID ?? ""
            line["steps"] = r.steps.map { "\($0.status.rawValue):\($0.goal)" }
        }
        if s.showsSummary(at: now), let sum = s.summary { line["summary"] = sum.text }
        if !s.degraded.isEmpty { line["degraded"] = s.degraded }
        if let data = try? JSONSerialization.data(withJSONObject: line, options: [.sortedKeys]) {
            journal?.write(data + Data("\n".utf8))
        }
        let signature = [
            pulse.rawValue, s.prompt?.requestID ?? "", s.run?.status.rawValue ?? "", s.run?.currentStepID ?? "",
            "\(s.run?.steps.count ?? 0)", s.showsSummary(at: now) ? "sum" : "", s.degraded.joined(),
        ].joined(separator: "|")
        guard signature != lastSignature else { return }
        lastSignature = signature
        frame += 1
        let name = String(format: "%03d_%@.png", frame, pulse.rawValue)
        render(FrameView(model: model, pulse: pulse, now: now), to: dir.appendingPathComponent("frames/\(name)"))
    }

    static func kind(_ p: FaceState.Prompt) -> String {
        switch p {
        case .confirm: "confirm"
        case .choice: "choice"
        case .handoff: "handoff"
        }
    }

    private func render<V: View>(_ view: V, to url: URL) {
        let r = ImageRenderer(content: view)
        r.scale = 1.5
        guard let img = r.nsImage, let tiff = img.tiffRepresentation,
            let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:])
        else { return }
        try? png.write(to: url)
    }

    /// One frame: the Pulse (as a labelled swatch), and every surface that is on screen at that moment.
    struct FrameView: View {
        let model: FaceModel
        let pulse: PulseState
        let now: Date

        var body: some View {
            let s = model.state
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 8) {
                        Circle().fill(color).frame(width: 14, height: 14)
                        Text("Pulse: \(pulse.rawValue)").font(Typo.mono(13)).foregroundStyle(Theme.text)
                        if !s.degraded.isEmpty {
                            Text("⚠︎ \(s.degraded.joined(separator: ", ")) unavailable").font(Typo.ui(12))
                                .foregroundStyle(Theme.amber)
                        }
                    }
                    if s.prompt != nil || s.showsSummary(at: now) { TrustCardView(model: model) }
                    if s.showsVoiceBar(at: now) { VoiceBarView(model: model) }
                }
                if s.showsMissionControl(at: now) { MissionControlView(model: model) }
            }
            .padding(20)
            .background(Theme.graphite)
            .environment(\.colorScheme, .dark)
        }

        private var color: Color {
            switch pulse {
            case .idle: Color(hex: 0x2A2E36)
            case .listening, .planning: Theme.ion
            case .acting: Theme.ember
            case .needsYou: Theme.amber
            case .done: Theme.verified
            case .stopped: Theme.stop
            }
        }
    }
}

/// Dev/test: a scripted user for the flow recordings (`VOXOS_FACE_SCRIPT`, JSON list of rules). Each rule
/// answers the way a click would, through `FaceModel` (the same code path as the card buttons):
/// `{"on": "confirm|choice|handoff|acting|paused", "do": "confirm|cancel|choice:<n>|handoff_done|pause|resume|stop",
///   "delay_ms": 600, "once": true}`.
@MainActor
public final class FaceScript {
    struct Rule: Decodable {
        let on: String
        let `do`: String
        let delayMS: Int?
        let once: Bool?

        enum CodingKeys: String, CodingKey {
            case on, `do`, once
            case delayMS = "delay_ms"
        }
    }

    private var rules: [Rule]
    private var used = Set<Int>()
    private let model: FaceModel
    private var handled = Set<String>()

    public init?(json: String, model: FaceModel) {
        guard let data = json.data(using: .utf8), let r = try? JSONDecoder().decode([Rule].self, from: data) else {
            return nil
        }
        rules = r
        self.model = model
    }

    public func observe(_ event: FaceState.Event) {
        let trigger: String?
        var key = ""
        switch event {
        case .confirm(let r):
            trigger = "confirm"
            key = r.requestID
        case .choice(let r):
            trigger = "choice"
            key = r.requestID
        case .handoff(let r):
            trigger = "handoff"
            key = r.requestID
        case .preview(let p):
            trigger = "acting"
            key = p.actionID
        case .task(let t) where t.status == .paused:
            trigger = "paused"
            key = "paused-\(t.traceID)-\(used.count)"
        default:
            trigger = nil
        }
        guard let trigger, handled.insert("\(trigger)|\(key)").inserted else { return }
        guard let (i, rule) = rules.enumerated().first(where: { $0.element.on == trigger && !used.contains($0.offset) })
        else { return }
        if rule.once ?? false { used.insert(i) }
        let prompt = model.state.prompt
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: .milliseconds(rule.delayMS ?? 600))
            self?.act(rule.do, prompt: prompt)
        }
    }

    private func act(_ action: String, prompt: FaceState.Prompt?) {
        let id = prompt?.requestID ?? ""
        switch action {
        case "confirm": model.respond(.confirm, requestID: id)
        case "cancel": model.respond(.cancel, requestID: id)
        case "handoff_done": model.respond(.handoffDone, requestID: id)
        case "pause": model.pause()
        case "resume": model.resume()
        case "stop": model.stop()
        default:
            if action.hasPrefix("choice:"), case .choice(let r, _) = prompt, let n = Int(action.dropFirst(7)),
                r.options.indices.contains(n)
            {
                model.respond(.choice, requestID: id, choiceID: r.options[n].id)
            }
        }
    }
}
