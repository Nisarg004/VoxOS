import Foundation
import VoxCore

/// The app's ear and mouth (PRD §6): push-to-talk → mic → `voice.event` + `audio.frame` to the brain;
/// `speak` / `earcon` / `ui.state` from the brain → speech, sounds, captions.
///
/// - Key-down: barge-in (stop any speech), the "listening" earcon (local, instant), mic on, `ptt_start`.
///   During a run, `onPressDuringRun` lets the guard pause the run at once (the words decide what next).
/// - Key-up: mic off (the last partial chunk is sent), `ptt_end`. Taps shorter than `minHold` are cancelled.
/// - No microphone permission: `mic_denied` and an error earcon.
@MainActor
public final class VoiceResponder {
    public let output = SpeechOutput()
    public let ptt = PushToTalk()
    public var minHold: Duration = .milliseconds(150)
    /// Return true when a run is active; it is then paused (guard trip) before listening.
    public var onPressDuringRun: (() -> Bool)?
    public private(set) var caption: String = ""
    public private(set) var partial: String = ""
    public var onUIState: ((UIState) -> Void)?

    private let log: Log
    private let mic = MicCapture()
    private var client: IPCClient?
    private var outbox: AsyncStream<Outgoing>.Continuation?
    private var utterance: String?
    private var pressedAt: ContinuousClock.Instant?
    private var micOK = false
    private let clock = ContinuousClock()
    private let origin = ContinuousClock.now

    enum Outgoing: Sendable {
        case event(VoiceEvent)
        case frame(Data, String)
    }

    public init(log: Log) {
        self.log = log.child("ear")
    }

    private func tMs() -> Double {
        let d = clock.now - origin
        return Double(d.components.seconds) * 1000 + Double(d.components.attoseconds) / 1e15
    }

    /// Wires the hotkey and the mic, and handles the brain's messages until the stream ends.
    public func start(client: IPCClient, messages: AsyncStream<Envelope>, hotkey: String?) -> Task<Void, Never> {
        self.client = client
        let (stream, cont) = AsyncStream<Outgoing>.makeStream(bufferingPolicy: .unbounded)
        outbox = cont
        mic.onChunk = { [cont] data in
            // Tagged with the utterance by the sender (frames arrive in order with the events).
            cont.yield(.frame(data, ""))
        }
        output.onFinish = { [weak self] id, finish in
            self?.send(
                VoiceEvent(
                    detail: nil, event: finish == .done ? .playbackDone : .playbackStopped,
                    speakID: id, tMS: self?.tMs(), utteranceID: nil))
        }
        if let hotkey {
            ptt.onPress = { [weak self] in self?.pressed() }
            ptt.onRelease = { [weak self] in self?.released() }
            if !ptt.register(hotkey) { log.warning("push-to-talk hotkey not registered", ["hotkey": hotkey]) }
        }
        micOK = MicCapture.authorization == .authorized
        let log = log
        let sender = Task { [weak self] in
            var seq = 0
            var current = ""
            for await item in stream {
                let env: Envelope?
                switch item {
                case .event(let ev):
                    if ev.event == .pttStart, let id = ev.utteranceID {
                        current = id
                        seq = 0
                    }
                    env = try? Envelope.make(.voiceEvent, payload: ev)
                case .frame(let data, _):
                    seq += 1
                    let frame = AudioFrame(
                        pcm16B64: data.base64EncodedString(), sampleRate: 16_000, seq: seq, utteranceID: current)
                    env = try? Envelope.make(.audioFrame, payload: frame)
                }
                guard let env else { continue }
                do { try await client.send(env) } catch { log.debug("voice send failed") }
                _ = self
            }
        }
        let handler = Task { [weak self] in
            for await env in messages {
                guard let self else { return }
                self.handle(env)
            }
            sender.cancel()
        }
        return handler
    }

    private func send(_ ev: VoiceEvent) { outbox?.yield(.event(ev)) }

    // MARK: push-to-talk

    public func pressed() {
        output.stop()  // barge-in
        if onPressDuringRun?() == true { log.info("push-to-talk during a run: paused") }
        output.earcon("listening")
        let id = "u-\(UUID().uuidString.prefix(8))"
        utterance = id
        pressedAt = clock.now
        send(VoiceEvent(detail: nil, event: .pttStart, speakID: nil, tMS: tMs(), utteranceID: id))
        if micOK {
            startMic()
        } else {
            Task { [weak self] in
                let ok = await MicCapture.requestAccess()
                guard let self else { return }
                self.micOK = ok
                if ok, self.utterance == id, self.ptt.isDown || self.pressedAt != nil { self.startMic() }
                if !ok {
                    self.output.earcon("error")
                    self.send(
                        VoiceEvent(
                            detail: "microphone permission denied", event: .micDenied, speakID: nil,
                            tMS: self.tMs(), utteranceID: id))
                }
            }
        }
    }

    public func released() {
        guard let id = utterance else { return }
        utterance = nil
        mic.stop()  // emits the last partial chunk first
        let held = pressedAt.map { clock.now - $0 } ?? .zero
        pressedAt = nil
        let kind: VoiceEventKind = held < minHold ? .pttCancel : .pttEnd
        send(VoiceEvent(detail: nil, event: kind, speakID: nil, tMS: tMs(), utteranceID: id))
    }

    private func startMic() {
        do {
            try mic.start()
        } catch {
            log.error("mic start failed", ["error": "\(error)"])
            output.earcon("error")
        }
    }

    /// Feeds PCM16 directly (tests and the `--voice-file` dev path), as if spoken while the key is held.
    public func injectUtterance(_ pcm16: Data, chunkBytes: Int = 3200, realtime: Bool = true) async {
        let id = "u-\(UUID().uuidString.prefix(8))"
        send(VoiceEvent(detail: "injected", event: .pttStart, speakID: nil, tMS: tMs(), utteranceID: id))
        var chunker = PCMChunker(chunkBytes: chunkBytes)
        for chunk in chunker.push(pcm16) {
            outbox?.yield(.frame(chunk, id))
            if realtime { try? await Task.sleep(for: .milliseconds(100)) }
        }
        if let rest = chunker.flush() { outbox?.yield(.frame(rest, id)) }
        send(VoiceEvent(detail: "injected", event: .pttEnd, speakID: nil, tMS: tMs(), utteranceID: id))
    }

    // MARK: brain → app

    private func handle(_ env: Envelope) {
        switch env.messageType {
        case .speak:
            guard let s = try? env.decodePayload(as: Speak.self) else { return }
            let id = s.speakID ?? UUID().uuidString
            if let b64 = s.audioB64, let wav = Data(base64Encoded: b64), output.play(wav: wav, id: id) {
                send(VoiceEvent(detail: "cloud", event: .playbackStarted, speakID: id, tMS: tMs(), utteranceID: nil))
            } else {
                output.speakLocal(s.text, language: s.language?.rawValue, id: id)
                send(VoiceEvent(detail: "local", event: .playbackStarted, speakID: id, tMS: tMs(), utteranceID: nil))
            }
        case .earcon:
            guard let e = try? env.decodePayload(as: Earcon.self) else { return }
            if e.kind != .listening { output.earcon(e.kind.rawValue) }  // listening is played locally on key-down
        case .uiState:
            guard let u = try? env.decodePayload(as: UIState.self) else { return }
            if let c = u.caption { caption = c }
            partial = u.captionPartial ?? ""
            onUIState?(u)
        default:
            return
        }
    }
}
