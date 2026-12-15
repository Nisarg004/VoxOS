import Foundation
import VoxCore

/// The app's ear and mouth (PRD §6): push-to-talk or hands-free listening → mic → `voice.event` +
/// `audio.frame` to the brain; `speak` / `earcon` / `ui.state` / `voice.listen` / `voice.hold` from the
/// brain → speech, sounds, captions, mic and guard hold.
///
/// - Key-down: barge-in (stop any speech), the "listening" earcon (local, instant), mic on, `ptt_start`.
///   During a run, `onPressDuringRun` lets the guard pause the run at once (the words decide what next).
/// - Key-up: mic off unless hands-free listening is on (the last partial chunk is sent), `ptt_end`. Taps
///   shorter than `minHold` are cancelled.
/// - Hands-free (ADR-0010): while the brain has listening on, mic samples go through `HandsFreeListener`;
///   speech during a run calls `onSpeechStart` (guard hold) before `speech_start` is sent.
/// - No microphone permission: `mic_denied` and an error earcon. `VOXOS_MIC=off` never opens the real mic
///   (evals and tests inject audio instead).
@MainActor
public final class VoiceResponder {
    public let output = SpeechOutput()
    public let ptt = PushToTalk()
    public let hands = HandsFreeListener()
    public var minHold: Duration = .milliseconds(150)
    /// Return true when a run is active; it is then paused (guard trip) before listening.
    public var onPressDuringRun: (() -> Bool)?
    /// Hands-free speech started during a run (audio thread): return true when the guard was put on hold.
    public var onSpeechStart: (@Sendable (String) -> Bool)? {
        didSet { hands.onSpeechStart = onSpeechStart }
    }
    /// The brain's verdict on a held utterance.
    public var onHold: ((VoiceHold) -> Void)?
    public private(set) var caption: String = ""
    public private(set) var partial: String = ""
    public var onUIState: ((UIState) -> Void)?
    /// Local events for the face (Pulse ring, voice bar waveform): instant, before the brain hears anything.
    public var onLocal: ((LocalVoiceEvent) -> Void)?
    private let meter = LevelMeter()
    private var tapTask: Task<Void, Never>?

    private let log: Log
    private let mic = MicCapture()
    private var client: IPCClient?
    private var outbox: AsyncStream<Outgoing>.Continuation?
    private var utterance: String?
    private var pressedAt: ContinuousClock.Instant?
    private var micOK = false
    private let micDisabled: Bool
    private let gate = SampleGate()
    private let clock = ContinuousClock()
    private let origin = ContinuousClock.now

    enum Outgoing: Sendable {
        case event(VoiceEvent)
        case frame(Data, String)
    }

    /// Which samples go where (audio thread): push-to-talk chunks, or hands-free samples, never both.
    final class SampleGate: @unchecked Sendable {
        private let lock = NSLock()
        private var _ptt = false
        private var _injecting = false
        var ptt: Bool {
            get { lock.withLock { _ptt } }
            set { lock.withLock { _ptt = newValue } }
        }
        var injecting: Bool {
            get { lock.withLock { _injecting } }
            set { lock.withLock { _injecting = newValue } }
        }
    }

    public init(log: Log) {
        self.log = log.child("ear")
        micDisabled = ProcessInfo.processInfo.environment["VOXOS_MIC"] == "off"
    }

    private func tMs() -> Double {
        let d = clock.now - origin
        return Double(d.components.seconds) * 1000 + Double(d.components.attoseconds) / 1e15
    }

    nonisolated private static func event(
        _ kind: VoiceEventKind, utterance: String? = nil, speak: String? = nil, detail: String? = nil,
        handsFree: Bool? = nil, held: Bool? = nil, t: Double
    ) -> VoiceEvent {
        VoiceEvent(
            detail: detail, event: kind, handsFree: handsFree, held: held, speakID: speak, tMS: t,
            utteranceID: utterance)
    }

    /// Wires the hotkey and the mic, and handles the brain's messages until the stream ends.
    public func start(client: IPCClient, messages: AsyncStream<Envelope>, hotkey: String?) -> Task<Void, Never> {
        self.client = client
        let (stream, cont) = AsyncStream<Outgoing>.makeStream(bufferingPolicy: .unbounded)
        outbox = cont
        let gate = gate
        let hands = hands
        mic.onChunk = { [cont] data in
            // Push-to-talk audio; tagged with the utterance by the sender (frames arrive in order with events).
            if gate.ptt { cont.yield(.frame(data, "")) }
        }
        let meter = meter
        mic.onSamples = { samples in
            if !gate.ptt, !gate.injecting { hands.feed(samples) }
            meter.feed(samples)
        }
        meter.onLevel = { [weak self] level in
            Task { @MainActor in self?.onLocal?(.level(level)) }
        }
        let origin = origin
        hands.emit = { [cont] e in
            let d = ContinuousClock.now - origin
            let t = Double(d.components.seconds) * 1000 + Double(d.components.attoseconds) / 1e15
            switch e {
            case .start(let id, let held, let preroll):
                cont.yield(
                    .event(
                        Self.event(.speechStart, utterance: id, detail: "hands_free", handsFree: true, held: held, t: t)
                    ))
                for p in preroll { cont.yield(.frame(p, id)) }
            case .frame(let data):
                cont.yield(.frame(data, ""))
            case .end(let id, let forced):
                cont.yield(
                    .event(
                        Self.event(
                            .speechEnd, utterance: id, detail: forced ? "forced" : "vad", handsFree: true, t: t)))
            }
        }
        output.onFinish = { [weak self] id, finish in
            guard let self else { return }
            self.hands.mute(false)
            self.send(Self.event(finish == .done ? .playbackDone : .playbackStopped, speak: id, t: self.tMs()))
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
                    if ev.event == .pttStart || ev.event == .speechStart, let id = ev.utteranceID {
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
        hands.mute(false, tail: .zero)
        if onPressDuringRun?() == true { log.info("push-to-talk during a run: paused") }
        hands.suspend(true)
        output.earcon("listening")
        let id = "u-\(UUID().uuidString.prefix(8))"
        utterance = id
        pressedAt = clock.now
        send(Self.event(.pttStart, utterance: id, t: tMs()))
        onLocal?(.pressed)
        gate.ptt = true
        if micOK || micDisabled {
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
                        Self.event(.micDenied, utterance: id, detail: "microphone permission denied", t: self.tMs()))
                }
            }
        }
    }

    public func released() {
        let releasedAt = clock.now  // T_ack counts from here: the mic stop below is part of it (S24 review)
        guard let id = utterance else { return }
        utterance = nil
        if hands.isOn {
            // Hands-free keeps the mic: send what is buffered of this utterance by flushing the chunker.
            mic.stop()
            gate.ptt = false
            startMic()
        } else {
            mic.stop()  // emits the last partial chunk first
            gate.ptt = false
        }
        hands.suspend(false)
        let held = pressedAt.map { clock.now - $0 } ?? .zero
        pressedAt = nil
        let kind: VoiceEventKind = held < minHold ? .pttCancel : .pttEnd
        if kind == .pttEnd {
            // T_ack (SPEED_PLAN §4.7): the "heard" earcon and the Pulse's thinking state on key-up, here in the
            // app, before the brain or speech-to-text answer. The brain gets how long it took with `ptt_end`.
            acknowledgeRelease()
            let ackMs = (clock.now - releasedAt).milliseconds
            send(Self.event(kind, utterance: id, detail: String(format: "ack_ms=%.2f", ackMs), t: tMs()))
        } else {
            send(Self.event(kind, utterance: id, t: tMs()))
            onLocal?(.released(cancelled: true))
        }
    }

    /// Plays "heard" and tells the face the key is up (it shows thinking). Returns the time taken (ms) from the
    /// release reaching this code to both being done.
    @discardableResult
    func acknowledgeRelease() -> Double {
        let t0 = clock.now
        output.earcon("heard")
        lastLocalHeard = clock.now
        onLocal?(.released(cancelled: false))
        return (clock.now - t0).milliseconds
    }

    /// When "heard" was last played locally (the brain's own "heard" after the transcript is then not repeated).
    private var lastLocalHeard: ContinuousClock.Instant?

    /// "Start listening" from the menu (no key held): listens like push-to-talk and ends by itself after
    /// `silence` of quiet once speech was heard, or after `maxDuration`. A second call ends it early.
    public func tapToTalk(silence: Duration = .milliseconds(1200), maxDuration: Duration = .seconds(10)) {
        if let tapTask {
            tapTask.cancel()
            self.tapTask = nil
            released()
            return
        }
        pressed()
        let meter = meter
        tapTask = Task { [weak self] in
            let start = ContinuousClock.now
            var heard = false
            var quietSince: ContinuousClock.Instant?
            while !Task.isCancelled, ContinuousClock.now - start < maxDuration {
                try? await Task.sleep(for: .milliseconds(50))
                let level = meter.last
                if level > LevelMeter.speech {
                    heard = true
                    quietSince = nil
                } else if heard, level < LevelMeter.quiet {
                    quietSince = quietSince ?? .now
                    if let q = quietSince, ContinuousClock.now - q >= silence { break }
                }
            }
            guard !Task.isCancelled, let self else { return }
            self.tapTask = nil
            self.released()
        }
    }

    private func startMic() {
        guard !micDisabled, !mic.isRunning else { return }
        do {
            try mic.start()
        } catch {
            log.error("mic start failed", ["error": "\(error)"])
            output.earcon("error")
        }
    }

    // MARK: hands-free (voice.listen)

    private func listen(_ l: VoiceListen) {
        hands.configure(mode: l.mode, holdOnSpeech: l.holdOnSpeech ?? false, maxUtteranceMs: l.maxUtteranceMS)
        log.info("listen", ["mode": l.mode.rawValue, "hold": "\(l.holdOnSpeech ?? false)"])
        if l.mode == .off {
            if utterance == nil { mic.stop() }
            return
        }
        guard !micDisabled else { return }
        if micOK {
            startMic()
            return
        }
        Task { [weak self] in
            let ok = await MicCapture.requestAccess()
            guard let self else { return }
            self.micOK = ok
            if ok, self.hands.isOn {
                self.startMic()
            } else if !ok {
                self.send(Self.event(.micDenied, detail: "microphone permission denied", t: self.tMs()))
            }
        }
    }

    // MARK: injection (tests, evals)

    /// Feeds PCM16 directly, as if spoken while the key is held (`VOXOS_VOICE_INJECT`).
    public func injectUtterance(_ pcm16: Data, chunkBytes: Int = 3200, realtime: Bool = true) async {
        let id = "u-\(UUID().uuidString.prefix(8))"
        send(Self.event(.pttStart, utterance: id, detail: "injected", t: tMs()))
        var chunker = PCMChunker(chunkBytes: chunkBytes)
        for chunk in chunker.push(pcm16) {
            outbox?.yield(.frame(chunk, id))
            if realtime { try? await Task.sleep(for: .milliseconds(100)) }
        }
        if let rest = chunker.flush() { outbox?.yield(.frame(rest, id)) }
        let ackMs = acknowledgeRelease()  // as a real key-up (measured the same way)
        send(Self.event(.pttEnd, utterance: id, detail: String(format: "injected ack_ms=%.2f", ackMs), t: tMs()))
    }

    /// Feeds PCM16 into hands-free listening in real time (20 ms pieces), as if it came from the mic. Real mic
    /// samples are ignored meanwhile. Waits up to `waitForListen` for listening to be on. Returns the app
    /// clock (ms) when feeding started, or nil if listening never came on.
    @discardableResult
    public func injectHandsFree(_ pcm16: Data, waitForListen: Duration = .seconds(3)) async -> Double? {
        let deadline = clock.now + waitForListen
        while !hands.isOn {
            if clock.now >= deadline {
                log.warning("hands-free inject dropped: listening is off")
                return nil
            }
            try? await Task.sleep(for: .milliseconds(20))
        }
        let samples: [Int16] = pcm16.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
        let hands = hands
        gate.injecting = true
        let t0 = tMs()
        log.info("hands-free inject", ["samples": "\(samples.count)", "t_ms": String(format: "%.1f", t0)])
        let start = clock.now
        var i = 0
        var n = 0
        while i < samples.count {
            let piece = Array(samples[i..<min(i + 320, samples.count)])
            hands.feed(piece)
            i += 320
            n += 1
            try? await Task.sleep(until: start + .milliseconds(20 * n), clock: .continuous)
        }
        // Trailing quiet so the VAD sees the end of speech.
        for k in 0..<30 {
            hands.feed([Int16](repeating: 0, count: 320))
            try? await Task.sleep(until: start + .milliseconds(20 * (n + k + 1)), clock: .continuous)
        }
        gate.injecting = false
        return t0
    }

    // MARK: brain → app

    private func handle(_ env: Envelope) {
        switch env.messageType {
        case .speak:
            guard let s = try? env.decodePayload(as: Speak.self) else { return }
            let id = s.speakID ?? UUID().uuidString
            hands.mute(true)
            if let b64 = s.audioB64, let wav = Data(base64Encoded: b64), output.play(wav: wav, id: id) {
                send(Self.event(.playbackStarted, speak: id, detail: "cloud", t: tMs()))
            } else {
                output.speakLocal(s.text, language: s.language?.rawValue, id: id)
                send(Self.event(.playbackStarted, speak: id, detail: "local", t: tMs()))
            }
        case .earcon:
            guard let e = try? env.decodePayload(as: Earcon.self) else { return }
            // "listening" is played locally on key-down, "heard" on key-up (S24): not again when the brain says so.
            // One brain "heard" per local one (consumed), within 15 s: a later hands-free "heard" still plays.
            let heardLocally = e.kind == .heard && lastLocalHeard.map { clock.now - $0 < .seconds(15) } == true
            if heardLocally { lastLocalHeard = nil }
            if e.kind != .listening && !heardLocally {
                hands.mute(for: .milliseconds(600))
                output.earcon(e.kind.rawValue)
            }
        case .uiState:
            guard let u = try? env.decodePayload(as: UIState.self) else { return }
            if let c = u.caption { caption = c }
            partial = u.captionPartial ?? ""
            onUIState?(u)
        case .voiceListen:
            guard let l = try? env.decodePayload(as: VoiceListen.self) else { return }
            listen(l)
        case .voiceHold:
            guard let h = try? env.decodePayload(as: VoiceHold.self) else { return }
            onHold?(h)
        default:
            return
        }
    }
}
