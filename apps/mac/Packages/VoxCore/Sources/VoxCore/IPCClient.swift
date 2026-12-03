import Foundation
import os

/// Where the brain's WebSocket server listens and how to authenticate (from the supervisor).
public struct IPCEndpoint: Sendable, Equatable, CustomStringConvertible {
    public let port: Int
    public let token: String

    public init(port: Int, token: String) {
        self.port = port
        self.token = token
    }

    public var url: URL { URL(string: "ws://127.0.0.1:\(port)/")! }

    /// Never includes the token.
    public var description: String { "IPCEndpoint(port: \(port))" }
}

public enum IPCConnectionState: Sendable, Equatable {
    case disconnected
    case connecting
    case connected
    case reconnecting(attempt: Int)
}

public enum IPCClientError: Error, Equatable, Sendable {
    case notConnected
    /// The brain rejected the token (HTTP 401 during the handshake).
    case unauthorized
    case connectionFailed(String)
    case timeout
    case disconnected
}

/// WebSocket client for the brain (docs/IPC.md).
///
/// - Validates every incoming envelope; replies `error` for bad JSON, envelopes, types or payloads.
/// - Answers `health.ping` with `health.pong` itself.
/// - Reconnects with backoff when the socket drops; `connect(to:)` with a new endpoint (after a brain
///   restart) replaces the old one.
public actor IPCClient {
    public static let defaultReconnectBackoff: [Double] = [0.1, 0.25, 0.5, 1, 2, 4]

    private let log: Log
    private let version: String
    private let mode: BrainMode?
    private let reconnectBackoff: [Double]
    private let startedAt = ContinuousClock.now
    private let session: URLSession

    private let stateBroadcaster = Broadcaster<IPCConnectionState>()
    private let messageBroadcaster = Broadcaster<Envelope>()

    public private(set) var state: IPCConnectionState = .disconnected {
        didSet {
            if state != oldValue { stateBroadcaster.yield(state) }
        }
    }

    private var endpoint: IPCEndpoint?
    private var socket: URLSessionWebSocketTask?
    /// Bumped on every connect/disconnect so callbacks from stale sockets are ignored.
    private var generation = 0
    private var receiveTask: Task<Void, Never>?
    private var reconnectTask: Task<Void, Never>?
    private var pending: [String: CheckedContinuation<Envelope, any Error>] = [:]
    private var pingSeq = 0

    public init(
        log: Log,
        version: String = "0.1.0",
        mode: BrainMode? = .hybrid,
        reconnectBackoff: [Double] = IPCClient.defaultReconnectBackoff
    ) {
        self.log = log.child("ipc")
        self.version = version
        self.mode = mode
        self.reconnectBackoff = reconnectBackoff.isEmpty ? IPCClient.defaultReconnectBackoff : reconnectBackoff
        let configuration = URLSessionConfiguration.ephemeral
        configuration.connectionProxyDictionary = [:]
        configuration.waitsForConnectivity = false
        session = URLSession(configuration: configuration)
    }

    // MARK: Streams

    /// Connection state changes, starting with the current state.
    public func connectionStates() -> AsyncStream<IPCConnectionState> {
        stateBroadcaster.subscribe(initial: state)
    }

    /// Valid incoming envelopes, except `health.ping` (answered here) and replies awaited via `request`.
    public nonisolated func messages() -> AsyncStream<Envelope> {
        messageBroadcaster.subscribe()
    }

    // MARK: Connection

    /// Connects (or reconnects to a new endpoint). Throws `.unauthorized` on a 401.
    public func connect(to endpoint: IPCEndpoint, timeout: Duration = .seconds(5)) async throws {
        self.endpoint = endpoint
        reconnectTask?.cancel()
        reconnectTask = nil
        state = .connecting
        do {
            try await open(endpoint, timeout: timeout)
        } catch {
            if case .connecting = state { state = .disconnected }
            throw error
        }
    }

    /// Closes the socket and stops reconnecting.
    public func disconnect() {
        endpoint = nil
        reconnectTask?.cancel()
        reconnectTask = nil
        closeSocket(reason: .disconnected)
        state = .disconnected
    }

    private func open(_ endpoint: IPCEndpoint, timeout: Duration) async throws {
        closeSocket(reason: .disconnected)
        generation += 1
        let myGeneration = generation
        var request = URLRequest(url: endpoint.url)
        request.setValue("Bearer \(endpoint.token)", forHTTPHeaderField: "Authorization")
        request.timeoutInterval = 10
        let task = session.webSocketTask(with: request)
        task.maximumMessageSize = 16 * 1024 * 1024
        socket = task
        task.resume()
        // Receive from the start: the brain may send right after the upgrade, and URLSession delivers the pong
        // of the handshake ping below only after earlier frames have been received.
        startReceiving(task, generation: myGeneration)

        // A WebSocket ping completes only once the upgrade has succeeded.
        let timedOut = OSAllocatedUnfairLock(initialState: false)
        let timeoutTask = Task {
            try await Task.sleep(for: timeout)
            timedOut.withLock { $0 = true }
            task.cancel(with: .goingAway, reason: nil)
        }
        defer { timeoutTask.cancel() }
        do {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, any Error>) in
                task.sendPing { error in
                    if let error { continuation.resume(throwing: error) } else { continuation.resume() }
                }
            }
        } catch {
            if socket === task {
                socket = nil
                receiveTask?.cancel()
                receiveTask = nil
            }
            if (task.response as? HTTPURLResponse)?.statusCode == 401 {
                log.warning("ipc.unauthorized", ["port": String(endpoint.port)])
                throw IPCClientError.unauthorized
            }
            if timedOut.withLock({ $0 }) { throw IPCClientError.timeout }
            log.warning("ipc.connect_failed", ["port": String(endpoint.port), "error": "\(error)"])
            throw IPCClientError.connectionFailed(error.localizedDescription)
        }
        guard myGeneration == generation else { throw IPCClientError.disconnected }
        state = .connected
        log.info("ipc.connected", ["port": String(endpoint.port)])
    }

    private func closeSocket(reason: IPCClientError) {
        receiveTask?.cancel()
        receiveTask = nil
        socket?.cancel(with: .normalClosure, reason: nil)
        socket = nil
        let waiting = pending
        pending.removeAll()
        for continuation in waiting.values { continuation.resume(throwing: reason) }
    }

    private func startReceiving(_ task: URLSessionWebSocketTask, generation myGeneration: Int) {
        receiveTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    let message = try await task.receive()
                    await self?.handle(message)
                } catch {
                    await self?.socketDropped(generation: myGeneration, error: error)
                    return
                }
            }
        }
    }

    private func socketDropped(generation myGeneration: Int, error: any Error) {
        // While connecting, `open` reports the failure itself.
        guard myGeneration == generation, endpoint != nil, state == .connected else { return }
        log.warning("ipc.socket_dropped", ["error": error.localizedDescription])
        closeSocket(reason: .disconnected)
        scheduleReconnect()
    }

    private func scheduleReconnect() {
        reconnectTask?.cancel()
        reconnectTask = Task { [weak self] in
            var attempt = 0
            while !Task.isCancelled {
                attempt += 1
                guard let self, let delay = await self.prepareReconnect(attempt: attempt) else { return }
                try? await Task.sleep(for: .seconds(delay))
                if Task.isCancelled { return }
                if await self.attemptReconnect() { return }
            }
        }
    }

    /// Returns the backoff delay for `attempt`, or nil if we should stop trying.
    private func prepareReconnect(attempt: Int) -> Double? {
        guard endpoint != nil else { return nil }
        state = .reconnecting(attempt: attempt)
        return reconnectBackoff[min(attempt - 1, reconnectBackoff.count - 1)]
    }

    private func attemptReconnect() async -> Bool {
        guard let endpoint else { return true }
        do {
            try await open(endpoint, timeout: .seconds(5))
            reconnectTask = nil
            return true
        } catch {
            return false
        }
    }

    // MARK: Sending

    public func send(_ envelope: Envelope) async throws {
        // `.connecting` too: a reply to a frame that arrived during the handshake (URLSession queues it).
        guard let socket, state == .connected || state == .connecting else { throw IPCClientError.notConnected }
        try await socket.send(.string(try envelope.jsonString()))
    }

    /// Sends `envelope` and waits for the message whose `reply_to` is its id.
    public func request(_ envelope: Envelope, timeout: Duration = .seconds(5)) async throws -> Envelope {
        guard socket != nil, state == .connected else { throw IPCClientError.notConnected }
        let id = envelope.id
        let timeoutTask = Task { [weak self] in
            try await Task.sleep(for: timeout)
            await self?.failPending(id, with: .timeout)
        }
        defer { timeoutTask.cancel() }
        return try await withCheckedThrowingContinuation { continuation in
            pending[id] = continuation
            Task { [weak self] in
                do {
                    try await self?.send(envelope)
                } catch {
                    await self?.failPending(id, with: .notConnected)
                }
            }
        }
    }

    private func failPending(_ id: String, with error: IPCClientError) {
        pending.removeValue(forKey: id)?.resume(throwing: error)
    }

    /// Sends `health.ping` and returns the round-trip time.
    public func ping(timeout: Duration = .seconds(2)) async throws -> Duration {
        pingSeq += 1
        let envelope = try Envelope.make(.healthPing, payload: HealthPing(seq: pingSeq))
        let clock = ContinuousClock()
        let start = clock.now
        let reply = try await request(envelope, timeout: timeout)
        let elapsed = clock.now - start
        guard reply.messageType == .healthPong else {
            throw IPCClientError.connectionFailed("unexpected reply \(reply.type)")
        }
        return elapsed
    }

    // MARK: Receiving

    private func handle(_ message: URLSessionWebSocketTask.Message) async {
        let data: Data
        switch message {
        case .string(let text): data = Data(text.utf8)
        case .data(let bytes): data = bytes
        @unknown default: return
        }
        let decoder = IPCCoding.makeDecoder()
        guard let raw = try? decoder.decode([String: JSONValue].self, from: data) else {
            log.warning("ipc.bad_json")
            await replyError(.badJSON, "frame is not a JSON object", replyTo: nil)
            return
        }
        guard let envelope = try? decoder.decode(Envelope.self, from: data) else {
            log.warning("ipc.bad_envelope")
            await replyError(.badEnvelope, "frame is not a valid envelope", replyTo: raw["id"]?.stringValue)
            return
        }
        do {
            try envelope.validate()
        } catch let error as IPCValidationError {
            log.warning("ipc.invalid_message", envelope.logFields.merging(["code": error.code.rawValue]) { a, _ in a })
            // Never answer an error with an error (avoids ping-pong loops).
            if envelope.type != MessageType.error.rawValue {
                await replyError(error.code, error.message, replyTo: envelope.id)
            }
            return
        } catch {
            return
        }

        if let replyTo = envelope.replyTo, let continuation = pending.removeValue(forKey: replyTo) {
            continuation.resume(returning: envelope)
            return
        }
        switch envelope.messageType {
        case .healthPing:
            await answerPing(envelope)
        case .error:
            let payload = try? envelope.decodePayload(as: ErrorMessage.self)
            log.warning("ipc.error_received", envelope.logFields.merging(["code": payload?.code ?? "?"]) { a, _ in a })
            messageBroadcaster.yield(envelope)
        default:
            messageBroadcaster.yield(envelope)
        }
    }

    private func answerPing(_ ping: Envelope) async {
        guard let seq = try? ping.decodePayload(as: HealthPing.self).seq else { return }
        let uptime = (ContinuousClock.now - startedAt).milliseconds / 1000
        let pong = HealthPong(mode: mode, seq: seq, uptimeS: uptime, version: version)
        guard let reply = try? Envelope.make(.healthPong, payload: pong, replyTo: ping.id) else { return }
        try? await send(reply)
    }

    private func replyError(_ code: IPCErrorCode, _ message: String, replyTo: String?) async {
        guard
            let reply = try? Envelope.make(
                .error, payload: ErrorMessage(code: code.rawValue, message: message), replyTo: replyTo)
        else { return }
        try? await send(reply)
    }
}

extension IPCClient {
    /// Sends `count` sequential `health.ping`s (after `warmup` unmeasured ones) and summarises RTTs.
    public func pingBenchmark(count: Int = 200, warmup: Int = 10) async throws -> LatencyStats {
        for _ in 0..<warmup { _ = try await ping() }
        var samples: [Double] = []
        samples.reserveCapacity(count)
        for _ in 0..<count { samples.append(try await ping().milliseconds) }
        guard let stats = LatencyStats(samplesMs: samples) else { throw IPCClientError.notConnected }
        return stats
    }
}
