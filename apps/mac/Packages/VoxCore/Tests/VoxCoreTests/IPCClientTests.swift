import Foundation
import Network
import XCTest
import os

@testable import VoxCore

/// Minimal WebSocket server (Network.framework) standing in for the brain. It answers
/// `health.ping` itself and exposes everything else the client sends.
final class FakeBrainServer: @unchecked Sendable {
    private let listener: NWListener
    private let queue = DispatchQueue(label: "fake-brain")
    private let connections = OSAllocatedUnfairLock(initialState: [NWConnection]())
    let received: AsyncStream<Envelope>
    private let receivedContinuation: AsyncStream<Envelope>.Continuation
    let accepted = OSAllocatedUnfairLock(initialState: 0)
    /// Sent to every new connection right after it is accepted (a brain that talks first).
    let greeting = OSAllocatedUnfairLock<String?>(initialState: nil)

    init() throws {
        let parameters = NWParameters.tcp
        let options = NWProtocolWebSocket.Options()
        options.autoReplyPing = true
        parameters.defaultProtocolStack.applicationProtocols.insert(options, at: 0)
        parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
        listener = try NWListener(using: parameters)
        (received, receivedContinuation) = AsyncStream<Envelope>.makeStream()
    }

    func start() async throws -> Int {
        let ready = OSAllocatedUnfairLock<CheckedContinuation<Int, any Error>?>(initialState: nil)
        listener.newConnectionHandler = { [weak self] connection in self?.accept(connection) }
        return try await withCheckedThrowingContinuation { continuation in
            ready.withLock { $0 = continuation }
            listener.stateUpdateHandler = { [listener] state in
                switch state {
                case .ready:
                    ready.withLock { $0.take() }?.resume(returning: Int(listener.port?.rawValue ?? 0))
                case .failed(let error):
                    ready.withLock { $0.take() }?.resume(throwing: error)
                default: break
                }
            }
            listener.start(queue: queue)
        }
    }

    func stop() {
        listener.cancel()
        dropConnections()
        receivedContinuation.finish()
    }

    /// Drops every open connection (simulates a socket drop).
    func dropConnections() {
        let open = connections.withLock { connections in
            defer { connections.removeAll() }
            return connections
        }
        for connection in open { connection.cancel() }
    }

    private func accept(_ connection: NWConnection) {
        accepted.withLock { $0 += 1 }
        connections.withLock { $0.append(connection) }
        connection.start(queue: queue)
        receive(on: connection)
        if let text = greeting.withLock({ $0 }) { sendText(text, on: connection) }
    }

    private func receive(on connection: NWConnection) {
        connection.receiveMessage { [weak self] data, _, _, error in
            guard let self, error == nil else { return }
            if let data, let envelope = try? JSONDecoder().decode(Envelope.self, from: data) {
                if envelope.messageType == .healthPing, let seq = try? envelope.decodePayload(as: HealthPing.self).seq {
                    let pong = HealthPong(mode: .hybrid, seq: seq, uptimeS: 1, version: "fake")
                    if let reply = try? Envelope.make(.healthPong, payload: pong, replyTo: envelope.id) {
                        self.sendText((try? reply.jsonString()) ?? "", on: connection)
                    }
                } else {
                    self.receivedContinuation.yield(envelope)
                }
            }
            self.receive(on: connection)
        }
    }

    func broadcast(_ text: String) {
        for connection in connections.withLock({ $0 }) { sendText(text, on: connection) }
    }

    private func sendText(_ text: String, on connection: NWConnection) {
        let metadata = NWProtocolWebSocket.Metadata(opcode: .text)
        let context = NWConnection.ContentContext(identifier: "text", metadata: [metadata])
        connection.send(content: Data(text.utf8), contentContext: context, isComplete: true, completion: .idempotent)
    }
}

final class IPCClientTests: XCTestCase {
    private func next(_ iterator: inout AsyncStream<Envelope>.Iterator) async -> Envelope? {
        await iterator.next()
    }

    func testClientProtocolBehaviour() async throws {
        let server = try FakeBrainServer()
        let port = try await server.start()
        defer { server.stop() }
        let client = IPCClient(log: testLog, reconnectBackoff: [0.05])
        try await client.connect(to: IPCEndpoint(port: port, token: String(repeating: "a", count: 64)))
        let connected = await client.state
        XCTAssertEqual(connected, .connected)

        let rtt = try await client.ping()
        XCTAssertLessThan(rtt, .seconds(1))

        var fromClient = server.received.makeAsyncIterator()

        // Brain-initiated health.ping ⇒ the client answers health.pong with reply_to.
        let ping = try Envelope.make(.healthPing, payload: HealthPing(seq: 9), id: "p-1")
        server.broadcast(try ping.jsonString())
        let pongMaybe = await next(&fromClient)
        let pong = try XCTUnwrap(pongMaybe)
        XCTAssertEqual(pong.messageType, .healthPong)
        XCTAssertEqual(pong.replyTo, "p-1")
        XCTAssertEqual(try pong.decodePayload(as: HealthPong.self).seq, 9)

        // Unknown type ⇒ error unknown_type.
        server.broadcast(#"{"id":"u-1","type":"foo.bar","ts":1,"payload":{}}"#)
        let unknownMaybe = await next(&fromClient)
        let unknown = try XCTUnwrap(unknownMaybe)
        XCTAssertEqual(unknown.messageType, .error)
        XCTAssertEqual(unknown.replyTo, "u-1")
        XCTAssertEqual(try unknown.decodePayload(as: ErrorMessage.self).code, "unknown_type")

        // Bad JSON, bad envelope, bad payload.
        server.broadcast("not json")
        let badJSONMaybe = await next(&fromClient)
        let badJSON = try XCTUnwrap(badJSONMaybe)
        XCTAssertEqual(try badJSON.decodePayload(as: ErrorMessage.self).code, "bad_json")
        server.broadcast(#"{"id":"e-1","type":"health.ping"}"#)
        let badEnvelopeMaybe = await next(&fromClient)
        let badEnvelope = try XCTUnwrap(badEnvelopeMaybe)
        XCTAssertEqual(try badEnvelope.decodePayload(as: ErrorMessage.self).code, "bad_envelope")
        XCTAssertEqual(badEnvelope.replyTo, "e-1")
        server.broadcast(#"{"id":"b-1","type":"health.ping","ts":1,"payload":{"seq":"x"}}"#)
        let badPayloadMaybe = await next(&fromClient)
        let badPayload = try XCTUnwrap(badPayloadMaybe)
        XCTAssertEqual(try badPayload.decodePayload(as: ErrorMessage.self).code, "bad_payload")

        // Valid messages reach subscribers.
        let messages = client.messages()
        var incoming = messages.makeAsyncIterator()
        let fixture = try String(
            contentsOf: TestPaths.repo.appendingPathComponent("shared/fixtures/ipc/ui.state.json"), encoding: .utf8)
        server.broadcast(fixture)
        let uiStateMaybe = await next(&incoming)
        let uiState = try XCTUnwrap(uiStateMaybe)
        XCTAssertEqual(uiState.messageType, .uiState)

        // Socket drop ⇒ reconnect with backoff, then pings work again.
        server.dropConnections()
        let deadline = Date().addingTimeInterval(5)
        while Date() < deadline, server.accepted.withLock({ $0 }) < 2 {
            try await Task.sleep(for: .milliseconds(20))
        }
        while Date() < deadline, await client.state != .connected {
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertEqual(server.accepted.withLock { $0 }, 2)
        _ = try await client.ping()

        await client.disconnect()
        let disconnected = await client.state
        XCTAssertEqual(disconnected, .disconnected)
        do {
            _ = try await client.ping()
            XCTFail("ping after disconnect must fail")
        } catch {
            XCTAssertEqual(error as? IPCClientError, .notConnected)
        }
    }

    /// Regression (S3): a brain that sends a request the moment the socket opens must not stall the handshake.
    /// URLSession delivers the handshake ping's pong only after earlier frames have been received.
    func testBrainThatTalksFirstDoesNotStallTheHandshake() async throws {
        let server = try FakeBrainServer()
        let request = try Envelope.make(
            .perceiveRequest,
            payload: PerceiveRequest(
                bundleID: nil, goal: "x", includeTextBearing: nil, locate: nil, maxCandidates: nil, region: nil,
                scope: .window,
                settle: nil), id: "first")
        server.greeting.withLock { $0 = try? request.jsonString() }
        let port = try await server.start()
        defer { server.stop() }
        let client = IPCClient(log: testLog, reconnectBackoff: [0.05])
        var incoming = client.messages().makeAsyncIterator()
        try await client.connect(
            to: IPCEndpoint(port: port, token: String(repeating: "a", count: 64)), timeout: .seconds(3))
        let first = await incoming.next()
        XCTAssertEqual(first?.id, "first")
        _ = try await client.ping()
        await client.disconnect()
    }

    func testConnectToClosedPortFails() async throws {
        let client = IPCClient(log: testLog)
        do {
            try await client.connect(to: IPCEndpoint(port: 1, token: "x"), timeout: .seconds(2))
            XCTFail("expected failure")
        } catch {
            XCTAssertNotNil(error as? IPCClientError)
        }
        let state = await client.state
        XCTAssertEqual(state, .disconnected)
    }
}
