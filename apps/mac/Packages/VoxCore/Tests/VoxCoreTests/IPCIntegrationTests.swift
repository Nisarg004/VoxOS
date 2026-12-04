import Foundation
import XCTest

@testable import VoxCore

/// End-to-end against the real Python brain (Phase 0 gate). Skips when the brain isn't set up.
final class IPCIntegrationTests: XCTestCase {
    private let brainDir = TestPaths.repo.appendingPathComponent("brain")

    private func brainConfig(home: URL) throws -> BrainLaunchConfig {
        let python = brainDir.appendingPathComponent(".venv/bin/python")
        let main = brainDir.appendingPathComponent("voxos_brain/__main__.py")
        guard FileManager.default.isExecutableFile(atPath: python.path),
            FileManager.default.fileExists(atPath: main.path)
        else {
            throw XCTSkip("Brain not present (need \(python.path) and \(main.path)); run `uv sync` in brain/.")
        }
        return BrainLaunchConfig(
            executable: python,
            arguments: ["-m", "voxos_brain", "serve"],
            environment: ["VOXOS_HOME": home.path, "PYTHONUNBUFFERED": "1"],
            workingDirectory: brainDir
        )
    }

    func testLaunchConnectPingAndAuth() async throws {
        let home = try TestPaths.makeTempDir()
        defer { try? FileManager.default.removeItem(at: home) }
        let config = try brainConfig(home: home)
        let log = Log(category: "it", fileURL: home.appendingPathComponent("test.jsonl"), minimumLevel: .debug)
        let supervisor = BrainSupervisor(config: config, log: log)
        await supervisor.start()

        let deadline = Date().addingTimeInterval(30)
        var endpoint: IPCEndpoint?
        while Date() < deadline {
            if let ready = await supervisor.endpoint {
                endpoint = ready
                break
            }
            let state = await supervisor.state
            if state == .crashLoop { break }
            try await Task.sleep(for: .milliseconds(20))
        }
        guard let endpoint else {
            let state = await supervisor.state
            await supervisor.stop()
            return XCTFail("brain never became ready: \(state); see \(home.path)/test.jsonl")
        }

        // ipc.json: mode 0600, matching port and token.
        let ipcFile = home.appendingPathComponent("ipc.json")
        let mode = try FileManager.default.attributesOfItem(atPath: ipcFile.path)[.posixPermissions] as? Int
        XCTAssertEqual(mode, 0o600, "ipc.json must be 0600")
        let ipc = try JSONDecoder().decode([String: JSONValue].self, from: Data(contentsOf: ipcFile))
        XCTAssertEqual(ipc["port"]?.intValue, endpoint.port)
        XCTAssertEqual(ipc["token"]?.stringValue, endpoint.token)
        XCTAssertEqual(ipc["protocol"]?.intValue, 1)

        // 200 pings, gate p95 < 10 ms.
        let client = IPCClient(log: log)
        try await client.connect(to: endpoint)
        let stats = try await client.pingBenchmark(count: 200)
        print("IPC ping n=\(stats.n) p50=\(stats.p50Ms) ms p95=\(stats.p95Ms) ms max=\(stats.maxMs) ms")
        XCTAssertEqual(stats.n, 200)
        XCTAssertLessThan(stats.p95Ms, 10)

        // Unknown type ⇒ brain replies `error` (unknown_type) with reply_to and keeps the connection.
        let bogus = Envelope(
            id: UUID().uuidString.lowercased(), payload: [:], replyTo: nil, stepID: nil, taskID: nil,
            ts: epochMilliseconds(), type: "foo.bar")
        let reply = try await client.request(bogus)
        XCTAssertEqual(reply.messageType, .error)
        XCTAssertEqual(try reply.decodePayload(as: ErrorMessage.self).code, "unknown_type")
        _ = try await client.ping()

        // Console / Settings queries round-trip through the real brain (ADR-0013); the config is the test home's.
        let runs = try await client.request(try Envelope.make(.runsQuery, payload: RunsQuery(limit: 5, taskID: nil)))
        XCTAssertEqual(runs.messageType, .runsResult)
        XCTAssertEqual(try runs.decodePayload(as: RunsResult.self).runs, [])
        let cfg = try await client.request(try Envelope.make(.configGet, payload: ConfigGet()))
        let settings = try cfg.decodePayload(as: ConfigResult.self).settings
        XCTAssertEqual(settings.first { $0.key == "thresholds.act_direct_p" }?.editable, false)
        let set = try await client.request(
            try Envelope.make(
                .configSet, payload: ConfigSet(changes: [ConfigChange(key: "voice.speak", value: .string("never"))])))
        let setResult = try set.decodePayload(as: ConfigResult.self)
        XCTAssertNil(setResult.error)
        XCTAssertEqual(setResult.settings.first { $0.key == "voice.speak" }?.value, .string("never"))
        let refused = try await client.request(
            try Envelope.make(
                .configSet,
                payload: ConfigSet(changes: [ConfigChange(key: "thresholds.act_direct_p", value: .number(0.5))])))
        XCTAssertNotNil(try refused.decodePayload(as: ConfigResult.self).error)

        // Wrong token ⇒ rejected during the handshake (401).
        let intruder = IPCClient(log: log)
        do {
            try await intruder.connect(to: IPCEndpoint(port: endpoint.port, token: String(repeating: "0", count: 64)))
            XCTFail("wrong token was accepted")
        } catch {
            XCTAssertEqual(error as? IPCClientError, .unauthorized)
        }

        await client.disconnect()
        await supervisor.stop()
        XCTAssertFalse(FileManager.default.fileExists(atPath: ipcFile.path), "brain removes ipc.json on stdin EOF")
    }
}
