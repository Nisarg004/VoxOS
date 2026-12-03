import Foundation
import VoxCore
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

    public init(log: Log, showPreview: Bool = true) {
        // Kill key: Esc by default (PRD §4.5, configurable). VOXOS_KILL_KEYCODE overrides it (tests use F19 so
        // an injected key can't disturb the user's own frontmost app).
        let killKey = ProcessInfo.processInfo.environment["VOXOS_KILL_KEYCODE"].flatMap(UInt16.init)
        inputGuard = InputGuard(state: guardState, killKeyCode: killKey ?? InputGuard.escKeyCode)
        perception = PerceptionResponder(store: store, log: log)
        let executor = ActionExecutor(
            guardState: guardState, store: store, log: log, presenter: showPreview ? overlay : nil)
        hands = HandsResponder(executor: executor, guardState: guardState, log: log)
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
        return Task {
            async let eyes: Void = perception.run(client: client, messages: eyesStream)
            async let act: Void = hands.run(client: client, messages: handsStream)
            _ = await (eyes, act)
        }
    }

    /// The Stop button (and anything else in the UI that stops a run).
    public func stopButton() { guardState.trip(.stopButton) }
}
