import Foundation
import VoxCore
import VoxEar
import VoxEyes
import VoxGuard

/// Everything the app does for the brain: eyes (perceive), hands (preview/execute), guard (kill switch,
/// takeover, screen lock). One instance per app; `serve(client:)` runs until the client's stream ends.
@MainActor
public final class AppRuntime {
    public let guardState = GuardState()
    public let store = SnapshotStore()
    public let inputGuard: InputGuard
    public let overlay = PreviewOverlay()
    public let perception: PerceptionResponder
    public let hands: HandsResponder
    public let voice: VoiceResponder

    public init(log: Log, showPreview: Bool = true) {
        // Kill key: Esc by default (PRD §4.5, configurable). VOXOS_KILL_KEYCODE overrides it (tests use F19 so
        // an injected key can't disturb the user's own frontmost app).
        let killKey = ProcessInfo.processInfo.environment["VOXOS_KILL_KEYCODE"].flatMap(UInt16.init)
        inputGuard = InputGuard(state: guardState, killKeyCode: killKey ?? InputGuard.escKeyCode)
        perception = PerceptionResponder(store: store, log: log)
        let executor = ActionExecutor(
            guardState: guardState, store: store, log: log, presenter: showPreview ? overlay : nil)
        hands = HandsResponder(executor: executor, guardState: guardState, log: log)
        voice = VoiceResponder(log: log)
        let guardState = guardState
        // Push-to-talk during a run pauses it at once; the words then decide stop / pause / resume (ADR-0009).
        voice.onPressDuringRun = {
            guard guardState.isArmed() else { return false }
            return guardState.trip(.voice)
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
        let env = ProcessInfo.processInfo.environment
        // VOXOS_PTT_HOTKEY overrides ⌥Space; "off" disables push-to-talk (evals, tests).
        let hotkey = env["VOXOS_PTT_HOTKEY"] ?? "option+space"
        let ear = voice.start(client: client, messages: client.messages(), hotkey: hotkey == "off" ? nil : hotkey)
        if let path = env["VOXOS_VOICE_INJECT"] { injectVoiceFile(path) }
        return Task {
            async let eyes: Void = perception.run(client: client, messages: eyesStream)
            async let act: Void = hands.run(client: client, messages: handsStream)
            _ = await (eyes, act)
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

    /// The Stop button (and anything else in the UI that stops a run).
    public func stopButton() { guardState.trip(.stopButton) }
}
