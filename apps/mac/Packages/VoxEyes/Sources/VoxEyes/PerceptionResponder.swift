import Foundation
import VoxCore

/// Answers the brain's `perceive.request` with `perceive.result` (or `error`), reply_to = the request id.
public actor PerceptionResponder {
    private let perceiver: Perceiver
    private let log: Log
    public nonisolated let store: SnapshotStore
    /// Vision captures (T4, ADR-0015), kept for the hands' point-target checks.
    public nonisolated let vision: VisionStore
    /// The latest snapshot, kept for the hands (S4: target re-check by subtree hash before acting).
    public private(set) var last: PerceptionSnapshot?

    public init(
        perceiver: Perceiver = Perceiver(), store: SnapshotStore = SnapshotStore(), vision: VisionStore = VisionStore(),
        log: Log
    ) {
        self.perceiver = perceiver
        self.store = store
        self.vision = vision
        self.log = log.child("eyes")
    }

    /// Handles incoming messages until the stream ends. Returns when `client`'s message stream finishes.
    public func run(client: IPCClient) async {
        await run(client: client, messages: client.messages())
    }

    /// `messages` must be subscribed before the client connects, or early requests are missed.
    public func run(client: IPCClient, messages: AsyncStream<Envelope>) async {
        for await envelope in messages
        where envelope.messageType == .perceiveRequest || envelope.messageType == .visionCapture {
            let reply =
                envelope.messageType == .visionCapture ? await handleVision(envelope) : await handle(envelope)
            do {
                try await client.send(reply)
            } catch {
                log.warning("eyes.reply_failed", ["error": "\(error)"])
            }
        }
    }

    /// Builds the reply envelope for one `perceive.request`.
    public func handle(_ envelope: Envelope) async -> Envelope {
        do {
            let request = try envelope.decodePayload(as: PerceiveRequest.self)
            let screens = await MainActor.run { Screens.frames() }
            let snapshot = try await perceiver.perceive(request, screens: screens)
            last = snapshot
            store.put(snapshot)
            let r = snapshot.result
            log.info(
                "eyes.perceived",
                [
                    "app": r.app.bundleID, "candidates": "\(r.candidates.count)", "nodes": "\(r.stats?.nodes ?? 0)",
                    "elapsed_ms": String(format: "%.1f", r.stats?.elapsedMS ?? 0),
                    "settle": r.settle?.outcome.rawValue ?? "-",
                ])
            return try Envelope.make(
                .perceiveResult, payload: r, replyTo: envelope.id, taskID: envelope.taskID, stepID: envelope.stepID)
        } catch let error as PerceptionError {
            log.warning("eyes.perceive_failed", ["code": error.code])
            return Self.errorReply(code: error.code, message: error.message, to: envelope)
        } catch {
            log.warning("eyes.perceive_failed", ["error": "\(error)"])
            return Self.errorReply(code: "perceive.failed", message: "perception failed", to: envelope)
        }
    }

    /// Builds the reply envelope for one `vision.capture` (T4, ADR-0015).
    public func handleVision(_ envelope: Envelope) async -> Envelope {
        do {
            let request = try envelope.decodePayload(as: VisionCapture.self)
            let snapshot = try await WindowVision.capture(VisionRequest(request))
            vision.put(snapshot)
            let r = snapshot.result
            log.info(
                "eyes.vision",
                [
                    "app": r.bundleID, "ocr": "\(r.ocr.count)",
                    "capture_ms": String(format: "%.1f", r.stats?.captureMS ?? 0),
                    "ocr_ms": String(format: "%.1f", r.stats?.ocrMS ?? 0),
                ])
            return try Envelope.make(
                .visionResult, payload: r, replyTo: envelope.id, taskID: envelope.taskID, stepID: envelope.stepID)
        } catch let error as VisionError {
            log.warning("eyes.vision_failed", ["code": error.code])
            return Self.errorReply(code: error.code, message: error.message, to: envelope)
        } catch {
            log.warning("eyes.vision_failed", ["error": "\(error)"])
            return Self.errorReply(code: "vision.failed", message: "capture failed: \(error)", to: envelope)
        }
    }

    static func errorReply(code: String, message: String, to envelope: Envelope) -> Envelope {
        // ErrorMessage always encodes; `try!` is safe here.
        try! Envelope.make(
            .error, payload: ErrorMessage(code: code, message: message), replyTo: envelope.id,
            taskID: envelope.taskID, stepID: envelope.stepID)
    }
}
