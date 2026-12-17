import Foundation
import VoxCore
import VoxEar
import VoxEyes
import VoxGuard

/// Everything the app does for the brain: eyes (perceive), hands (preview/execute), guard (kill switch,
/// takeover, screen lock). One instance per app; `serve(client:)` runs until the client's stream ends.
@MainActor
public final class AppRuntime {
    public let guardState: GuardState
    public let store = SnapshotStore()
    public let inputGuard: InputGuard
    /// Kept alive here: the executor holds it weakly.
    public let presenter: (any PreviewPresenter)?
    public let perception: PerceptionResponder
    public let hands: HandsResponder
    public let voice: VoiceResponder
    /// Teach mode's recorder (ADR-0016).
    public let teach: TeachRecorder
    /// The run recorder (ADR-0019): screen recordings of runs, when the brain asks for one.
    public let recorder: RecorderResponder
    /// The fast path (ADR-0024): T0 compiler + executor for `fast.run`.
    public let fast: FastResponder

    public init(log: Log, presenter: (any PreviewPresenter)? = nil, modes: ModeSettings = .load()) {
        // The user's acting mode (ADR-0030); VOXOS_ACTING_MODE overrides it for evals and live tests.
        guardState = GuardState(mode: modes.mode, driveAllowed: modes.driveAllowed)
        self.presenter = presenter
        // Kill key: Esc by default (PRD §4.5, configurable). VOXOS_KILL_KEYCODE overrides it (tests use F19 so
        // an injected key can't disturb the user's own frontmost app).
        let killKey = ProcessInfo.processInfo.environment["VOXOS_KILL_KEYCODE"].flatMap(UInt16.init)
        inputGuard = InputGuard(state: guardState, killKeyCode: killKey ?? InputGuard.escKeyCode)
        perception = PerceptionResponder(store: store, log: log)
        let executor = ActionExecutor(
            guardState: guardState, store: store, log: log, presenter: presenter, vision: perception.vision,
            actingLock: ActingLock())
        hands = HandsResponder(executor: executor, guardState: guardState, log: log)
        fast = FastResponder(hands: executor, log: log)
        voice = VoiceResponder(log: log)
        teach = TeachRecorder(log: log)
        recorder = RecorderResponder(log: log)
        let guardState = guardState
        // Push-to-talk during a run pauses it at once; the words then decide stop / pause / resume (ADR-0009).
        voice.onPressDuringRun = {
            guard guardState.isArmed() else { return false }
            return guardState.trip(.voice)
        }
        // Hands-free speech during a run holds the next action at once; the brain's verdict on the words
        // releases the hold or turns it into a pause (ADR-0010).
        voice.onSpeechStart = { id in guardState.startHold(utteranceID: id) }
        let hlog = log.child("guard")
        voice.onHold = { h in
            switch h.action {
            case .release:
                guardState.releaseHold(utteranceID: h.utteranceID)
            case .pause:
                guardState.trip(.voice)
            }
            hlog.info("voice.hold", ["action": h.action.rawValue, "reason": h.reason ?? ""])
        }
    }

    /// Starts the input monitors (needs the main run loop) and answers the brain until the stream ends.
    /// Subscribes to the client's messages before returning, so call it before `connect` to miss nothing.
    @discardableResult
    public func start(client: IPCClient) -> Task<Void, Never> {
        inputGuard.start()
        let perception = perception
        let hands = hands
        let eyesStream = client.messages()
        let handsStream = client.messages()
        let teachStream = client.messages()
        let recordStream = client.messages()
        let fastStream = client.messages()
        let fast = fast
        let recorder = recorder
        let teachResponder = TeachResponder(recorder: teach)
        let env = ProcessInfo.processInfo.environment
        // VOXOS_PTT_HOTKEY overrides ⌥Space; "off" disables push-to-talk (evals, tests).
        let hotkey = env["VOXOS_PTT_HOTKEY"] ?? "option+space"
        let ear = voice.start(client: client, messages: client.messages(), hotkey: hotkey == "off" ? nil : hotkey)
        if let path = env["VOXOS_VOICE_INJECT"] { injectVoiceFile(path) }
        if let path = env["VOXOS_HANDSFREE_INJECT"] { injectHandsFreeOnSignal(path) }
        if let path = env["VOXOS_VOICE_INJECT_LIST"] { injectListOnSignal(path) }
        return Task {
            async let eyes: Void = perception.run(client: client, messages: eyesStream)
            async let act: Void = hands.run(client: client, messages: handsStream)
            async let learn: Void = teachResponder.run(client: client, messages: teachStream)
            async let record: Void = recorder.run(client: client, messages: recordStream)
            async let quick: Void = fast.run(client: client, messages: fastStream)
            _ = await (eyes, act, learn, record, quick)
            ear.cancel()
        }
    }

    /// Dev/test: speak a 16 kHz mono PCM16 WAV file as if push-to-talk were held (`VOXOS_VOICE_INJECT`).
    private func injectVoiceFile(_ path: String) {
        let voice = voice
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(2))
            guard let wav = FileManager.default.contents(atPath: path), wav.count > 44 else { return }
            await voice.injectUtterance(wav.subdata(in: 44..<wav.count))
        }
    }

    private var listSource: DispatchSourceSignal?

    /// Dev/test (S24 warm voice latency): a text file of 16 kHz WAV paths, one per line; each SIGUSR2 speaks the next
    /// one as a push-to-talk utterance (`VOXOS_VOICE_INJECT_LIST`), in the same running app and brain.
    private func injectListOnSignal(_ listPath: String) {
        signal(SIGUSR2, SIG_IGN)
        let src = DispatchSource.makeSignalSource(signal: SIGUSR2, queue: .main)
        let voice = voice
        var next = 0
        src.setEventHandler {
            let files = ((try? String(contentsOfFile: listPath, encoding: .utf8)) ?? "")
                .split(separator: "\n").map(String.init).filter { !$0.isEmpty }
            guard next < files.count, let wav = FileManager.default.contents(atPath: files[next]), wav.count > 44
            else { return }
            next += 1
            Task { @MainActor in await voice.injectUtterance(wav.subdata(in: 44..<wav.count)) }
        }
        src.resume()
        listSource = src
    }

    private var signalSource: DispatchSourceSignal?

    /// Dev/test: each SIGUSR1 feeds a 16 kHz mono PCM16 WAV into hands-free listening, as if spoken into the mic
    /// (`VOXOS_HANDSFREE_INJECT`; the "ruko" latency test sends the signal mid-run).
    private func injectHandsFreeOnSignal(_ path: String) {
        signal(SIGUSR1, SIG_IGN)
        let src = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
        let voice = voice
        src.setEventHandler {
            guard let wav = FileManager.default.contents(atPath: path), wav.count > 44 else { return }
            Task { @MainActor in _ = await voice.injectHandsFree(wav.subdata(in: 44..<wav.count)) }
        }
        src.resume()
        signalSource = src
    }

    /// The Stop button (and anything else in the UI that stops a run).
    public func stopButton() { guardState.trip(.stopButton) }
}
