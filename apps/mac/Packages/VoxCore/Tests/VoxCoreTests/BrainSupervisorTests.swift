import Foundation
import XCTest
import os

@testable import VoxCore

/// Supervisor tests with fake `/bin/sh` brains (no Python needed).
final class BrainSupervisorTests: XCTestCase {
    private var tempDir: URL!

    override func setUpWithError() throws {
        tempDir = try TestPaths.makeTempDir()
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: tempDir)
    }

    private func fakeBrain(_ script: String, out: URL? = nil) -> BrainLaunchConfig {
        BrainLaunchConfig(
            executable: URL(fileURLWithPath: "/bin/sh"),
            arguments: ["-c", script],
            environment: ["OUT": out?.path ?? "/dev/null"]
        )
    }

    private static let readyLine = #"echo "VOXOS_BRAIN_READY {\"port\": 4321, \"pid\": $$}""#

    /// Polls until `predicate(state)` holds.
    private func waitFor(
        _ supervisor: BrainSupervisor,
        timeout: Double = 10,
        _ predicate: (BrainState) -> Bool
    ) async throws -> BrainState {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            let state = await supervisor.state
            if predicate(state) { return state }
            try await Task.sleep(for: .milliseconds(10))
        }
        let state = await supervisor.state
        XCTFail("timed out waiting; state = \(state)")
        return state
    }

    private func lines(_ url: URL) -> [String] {
        ((try? String(contentsOf: url, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
    }

    /// Keys from the app reach the brain's environment, and a restart picks up the current ones (ADR-0033).
    func testKeysAreReadAtEveryLaunch() async throws {
        let out = tempDir.appendingPathComponent("keys.txt")
        let script = #"read tok; echo "$VOXOS_KEYCHAIN_T" >> "$OUT"; "# + Self.readyLine + "; cat > /dev/null"
        let n = OSAllocatedUnfairLock(initialState: 0)
        let supervisor = BrainSupervisor(
            config: fakeBrain(script, out: out), log: testLog,
            keys: {
                let launch = n.withLock { count in
                    count += 1
                    return count
                }
                return ["VOXOS_KEYCHAIN_T": "k\(launch)"]
            })
        await supervisor.start()
        _ = try await waitFor(supervisor) { if case .running = $0 { true } else { false } }
        await supervisor.restart()
        _ = try await waitFor(supervisor) { if case .running = $0 { true } else { false } }
        await supervisor.stop()
        XCTAssertEqual(lines(out), ["k1", "k2"])
    }

    // (c) token arrives on stdin line 1, and (d) READY is parsed into the running state.
    func testTokenOnStdinAndReadyLine() async throws {
        let out = tempDir.appendingPathComponent("token.txt")
        let script = #"read tok; printf '%s' "$tok" > "$OUT"; "# + Self.readyLine + "; cat > /dev/null"
        let supervisor = BrainSupervisor(config: fakeBrain(script, out: out), log: testLog)
        await supervisor.start()
        let state = try await waitFor(supervisor) { if case .running = $0 { true } else { false } }

        let pid = await supervisor.pid
        XCTAssertEqual(state, .running(port: 4321, pid: try XCTUnwrap(pid)))
        let maybeEndpoint = await supervisor.endpoint
        let endpoint = try XCTUnwrap(maybeEndpoint)
        XCTAssertEqual(endpoint.port, 4321)
        XCTAssertEqual(endpoint.token.count, 64)
        XCTAssertEqual(try String(contentsOf: out, encoding: .utf8), endpoint.token)
        XCTAssertFalse("\(endpoint)".contains(endpoint.token), "description must not leak the token")

        // stdin EOF makes `cat` (the fake brain) exit: stop() is quick and needs no signal.
        let started = Date()
        await supervisor.stop()
        XCTAssertLessThan(Date().timeIntervalSince(started), 1.5)
        let stopped = await supervisor.state
        XCTAssertEqual(stopped, .stopped)
        let endpointAfterStop = await supervisor.endpoint
        XCTAssertNil(endpointAfterStop)
    }

    // (a) unexpected exits are restarted with the backoff schedule and a new token each time.
    func testRestartsAfterCrashWithBackoff() async throws {
        let out = tempDir.appendingPathComponent("tokens.txt")
        let script = #"read tok; echo "$tok" >> "$OUT"; "# + Self.readyLine + "; sleep 0.1; exit 3"
        let policy = BrainSupervisor.Policy(backoff: [0.1, 0.2, 0.4], crashLoopLimit: 100)
        let supervisor = BrainSupervisor(config: fakeBrain(script, out: out), log: testLog, policy: policy)
        let updates = await supervisor.stateUpdates()
        await supervisor.start()

        var restarts: [(attempt: Int, delay: Double)] = []
        var sawRunning = 0
        for await state in updates {
            switch state {
            case .running: sawRunning += 1
            case .restarting(let attempt, let delay): restarts.append((attempt, delay))
            default: break
            }
            if restarts.count == 4 { break }
        }
        await supervisor.stop()

        XCTAssertEqual(restarts.map(\.attempt), [1, 2, 3, 4])
        XCTAssertEqual(restarts.map(\.delay), [0.1, 0.2, 0.4, 0.4], "backoff grows, then stays at the max")
        XCTAssertGreaterThanOrEqual(sawRunning, 4)
        let tokens = lines(out)
        XCTAssertGreaterThanOrEqual(tokens.count, 4)
        XCTAssertEqual(Set(tokens).count, tokens.count, "each launch gets a new token")
    }

    func testDefaultBackoffSchedule() {
        XCTAssertEqual(BrainSupervisor.defaultBackoff, [0.5, 1, 2, 4, 8, 10])
        let policy = BrainSupervisor.Policy()
        XCTAssertEqual(policy.crashLoopLimit, 5)
        XCTAssertEqual(policy.crashLoopWindow, 60)
        XCTAssertEqual(policy.stopGrace, 2)
    }

    // (b) 5 quick unexpected exits ⇒ crashLoop; retry() starts again.
    func testCrashLoopGuardTrips() async throws {
        let policy = BrainSupervisor.Policy(backoff: [0.02, 0.05], crashLoopLimit: 5, crashLoopWindow: 60)
        // Exits without reading stdin, so the token write may hit EPIPE (must not crash the test process).
        let supervisor = BrainSupervisor(config: fakeBrain("exit 1"), log: testLog, policy: policy)
        await supervisor.start()
        _ = try await waitFor(supervisor) { $0 == .crashLoop }
        let launches = await supervisor.launchCount
        XCTAssertEqual(launches, 5)

        try await Task.sleep(for: .milliseconds(300))
        let launchesLater = await supervisor.launchCount
        XCTAssertEqual(launchesLater, 5, "no restarts while in crash loop")
        let stillLooping = await supervisor.state
        XCTAssertEqual(stillLooping, .crashLoop)

        await supervisor.retry()
        _ = try await waitFor(supervisor) { $0 == .crashLoop }
        let afterRetry = await supervisor.launchCount
        XCTAssertEqual(afterRetry, 10, "retry() resets the guard and launches again")
        await supervisor.stop()
    }

    func testMissingExecutableCountsAsCrash() async throws {
        let config = BrainLaunchConfig(executable: URL(fileURLWithPath: "/nonexistent/python"), arguments: [])
        let policy = BrainSupervisor.Policy(backoff: [0.01], crashLoopLimit: 3)
        let supervisor = BrainSupervisor(config: config, log: testLog, policy: policy)
        await supervisor.start()
        _ = try await waitFor(supervisor) { $0 == .crashLoop }
        await supervisor.stop()
    }

    func testReadyTimeoutKillsAndRestarts() async throws {
        let policy = BrainSupervisor.Policy(backoff: [5], crashLoopLimit: 100, readyTimeout: 0.3)
        let supervisor = BrainSupervisor(config: fakeBrain("read tok; cat > /dev/null"), log: testLog, policy: policy)
        await supervisor.start()
        let state = try await waitFor(supervisor) { if case .restarting = $0 { true } else { false } }
        XCTAssertEqual(state, .restarting(attempt: 1, delay: 5))
        await supervisor.stop()
        let stopped = await supervisor.state
        XCTAssertEqual(stopped, .stopped)
    }

    func testStopSendsSIGTERMWhenStdinIsIgnored() async throws {
        let script = "read tok; " + Self.readyLine + "; while true; do sleep 0.05; done"
        let policy = BrainSupervisor.Policy(stopGrace: 0.3)
        let supervisor = BrainSupervisor(config: fakeBrain(script), log: testLog, policy: policy)
        await supervisor.start()
        _ = try await waitFor(supervisor) { if case .running = $0 { true } else { false } }
        let maybePID = await supervisor.pid
        let pid = try XCTUnwrap(maybePID)
        let started = Date()
        await supervisor.stop()
        let elapsed = Date().timeIntervalSince(started)
        XCTAssertGreaterThanOrEqual(elapsed, 0.25)
        XCTAssertLessThan(elapsed, 2)
        XCTAssertEqual(kill(pid, 0), -1, "process is gone")
        let stopped = await supervisor.state
        XCTAssertEqual(stopped, .stopped)
    }

    // (d) READY line parsing.
    func testParseReadyLine() {
        let parsed = BrainSupervisor.parseReadyLine(#"VOXOS_BRAIN_READY {"port": 51234, "pid": 4242}"#)
        XCTAssertEqual(parsed?.port, 51234)
        XCTAssertEqual(parsed?.pid, 4242)
        XCTAssertNotNil(BrainSupervisor.parseReadyLine(#"VOXOS_BRAIN_READY {"pid":1,"port":1,"extra":true}"#))
        XCTAssertNil(BrainSupervisor.parseReadyLine(#"VOXOS_BRAIN_READY {"port": 51234}"#))
        XCTAssertNil(BrainSupervisor.parseReadyLine(#"VOXOS_BRAIN_READY {"port": 70000, "pid": 1}"#))
        XCTAssertNil(BrainSupervisor.parseReadyLine(#"VOXOS_BRAIN_READY {"port": "1", "pid": 1}"#))
        XCTAssertNil(BrainSupervisor.parseReadyLine("VOXOS_BRAIN_READY not json"))
        XCTAssertNil(BrainSupervisor.parseReadyLine(#"READY {"port": 1, "pid": 1}"#))
        XCTAssertNil(BrainSupervisor.parseReadyLine(#"{"port": 1, "pid": 1}"#))
    }

    /// A release build carries its own brain: it wins over a development path, and runs isolated.
    func testStandardConfigPrefersTheBundledBrain() throws {
        let app = tempDir.appendingPathComponent("T.app")
        let python = app.appendingPathComponent("Contents/Resources/brain/bin/python3.12")
        let plist: NSDictionary = ["CFBundleIdentifier": "com.voxos.tests.bundled", "VoxOSBrainDir": "/dev/brain"]
        try FileManager.default.createDirectory(
            at: python.deletingLastPathComponent(), withIntermediateDirectories: true)
        try plist.write(to: app.appendingPathComponent("Contents/Info.plist"))
        FileManager.default.createFile(
            atPath: python.path, contents: Data(), attributes: [.posixPermissions: 0o755])
        let config = try BrainLaunchConfig.standard(environment: [:], bundle: try XCTUnwrap(Bundle(url: app)))
        XCTAssertEqual(config.executable.standardizedFileURL.path, python.standardizedFileURL.path)
        XCTAssertEqual(config.arguments, ["-I", "-B", "-u", "-m", "voxos_brain", "serve"])
    }

    func testStandardConfigFromEnvironment() throws {
        let config = try BrainLaunchConfig.standard(
            environment: ["VOXOS_BRAIN_PYTHON": "/opt/brain/.venv/bin/python"], bundle: Bundle(for: Self.self))
        XCTAssertEqual(config.executable.path, "/opt/brain/.venv/bin/python")
        XCTAssertEqual(config.arguments, ["-m", "voxos_brain", "serve"])
        XCTAssertThrowsError(try BrainLaunchConfig.standard(environment: [:], bundle: Bundle(for: Self.self)))
    }
}
