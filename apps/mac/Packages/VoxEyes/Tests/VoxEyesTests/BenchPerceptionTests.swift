import AppKit
import ApplicationServices
import XCTest

@testable import VoxCore
@testable import VoxEyes

/// Live perception against bench-native (PRD §12 Phase 1, S3 exit: "perception unit tests on bench-native").
///
/// Opt-in, because they open a window and need the Accessibility permission for the process running the tests:
///   evals/bench-native/build.sh && VOXOS_LIVE_AX=1 swift test --package-path apps/mac --filter BenchPerceptionTests
/// (or `make test-perception`). Skipped in CI and in `make check`.
final class BenchPerceptionTests: XCTestCase {
    static let port = 47831
    nonisolated(unsafe) static var bench: NSRunningApplication?

    static var repo: URL {
        var url = URL(fileURLWithPath: #filePath)
        for _ in 0..<7 { url.deleteLastPathComponent() }
        return url
    }

    override func setUp() async throws {
        guard ProcessInfo.processInfo.environment["VOXOS_LIVE_AX"] == "1" else {
            throw XCTSkip("set VOXOS_LIVE_AX=1 to run live AX tests (opens the bench window)")
        }
        guard AXIsProcessTrusted() else { throw XCTSkip("this process has no Accessibility permission") }
        let app = Self.repo.appendingPathComponent("build/VoxBench.app")
        guard FileManager.default.fileExists(atPath: app.path) else {
            throw XCTSkip("build/VoxBench.app missing: run evals/bench-native/build.sh")
        }
        if Self.bench == nil || Self.bench?.isTerminated == true {
            let config = NSWorkspace.OpenConfiguration()
            config.arguments = ["--control-port", "\(Self.port)"]
            config.activates = false
            config.createsNewApplicationInstance = true
            Self.bench = try await NSWorkspace.shared.openApplication(at: app, configuration: config)
            try await waitForHealth()
        }
    }

    override class func tearDown() {
        bench?.terminate()
        bench = nil
        super.tearDown()
    }

    // MARK: Bench control

    func waitForHealth() async throws {
        let deadline = ContinuousClock.now + .seconds(15)
        while ContinuousClock.now < deadline {
            if (try? await control("GET", "health")) != nil {
                // Give the window a moment to appear in the AX tree.
                try await Task.sleep(for: .milliseconds(500))
                return
            }
            try await Task.sleep(for: .milliseconds(100))
        }
        XCTFail("bench did not become healthy")
    }

    @discardableResult
    func control(_ method: String, _ path: String, _ body: [String: Any]? = nil) async throws -> [String: Any] {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(Self.port)/__bench/\(path)")!)
        request.httpMethod = method
        request.timeoutInterval = 3
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw NSError(
                domain: "bench", code: 1, userInfo: [NSLocalizedDescriptionKey: String(decoding: data, as: UTF8.self)])
        }
        return (try JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
    }

    func reset(variant: String = "A", screen: String = "form") async throws {
        try await control("POST", "reset", ["variant": variant, "seed": 0, "screen": screen])
        try await Task.sleep(for: .milliseconds(300))
    }

    func perceive(
        goal: String? = nil, scope: PerceiveScope = .window, textBearing: Bool = false, settle: Bool = false,
        region: Rect? = nil
    ) async throws -> PerceptionSnapshot {
        let perceiver = Perceiver(ownPID: getpid(), ownBundleID: "com.voxos.app")
        let screens = await MainActor.run { Screens.frames() }
        let request = PerceiveRequest(
            scope: scope, goal: goal, textBearing: textBearing, settle: settle, region: region)
        return try await perceiver.perceive(request, pid: Self.bench!.processIdentifier, screens: screens)
    }

    func ids(_ s: PerceptionSnapshot) -> [String] { s.result.candidates.compactMap(\.identifier) }

    // MARK: Tests

    func testFormScreenCandidatesAndSecureField() async throws {
        try await reset()
        let s = try await perceive(goal: "click Save")
        let r = s.result
        XCTAssertEqual(r.app.bundleID, "com.voxos.bench")
        XCTAssertEqual(r.window?.title, "VoxOS Test Bench")
        XCTAssertEqual(r.candidates.first?.identifier, "form_save", "candidates: \(ids(s))")
        XCTAssertLessThanOrEqual(r.candidates.count, 15)
        XCTAssertTrue(r.secureFieldsPresent)
        XCTAssertEqual(r.treeEmpty, false)
        XCTAssertEqual(Set(r.candidates.map(\.id)).count, r.candidates.count, "unique ids")
        for c in r.candidates {
            XCTAssertEqual(c.source, .ax)
            XCTAssertTrue(c.enabled)
            XCTAssertGreaterThan(c.frame.w, 0)
            XCTAssertNotNil(c.pathFingerprint)
        }
        // The envelope validates against the shared schema registry.
        let envelope = try Envelope.make(.perceiveResult, payload: r)
        XCTAssertNoThrow(try envelope.validate())
        print(
            "[S3] form perceive: \(r.stats.map { "nodes=\($0.nodes) visible=\($0.visible) eligible=\($0.eligible) elapsed_ms=\($0.elapsedMS)" } ?? "-")"
        )
    }

    func testSecureValueNeverLeaves() async throws {
        try await reset()
        try await control("POST", "oracle", ["action": "set", "id": "form_password", "value": "hunter2-secret"])
        let s = try await perceive(goal: "password field")
        let pw = try XCTUnwrap(s.result.candidates.first { $0.identifier == "form_password" }, "\(ids(s))")
        XCTAssertNil(pw.value)
        XCTAssertEqual(pw.valueRedacted, true)
        let json = try String(decoding: JSONEncoder().encode(s.result), as: UTF8.self)
        XCTAssertFalse(json.contains("hunter2"), "secret must never appear in perceive.result")
    }

    func testStateHashStableThenChangesWithValue() async throws {
        try await reset()
        let a = try await perceive(goal: "Save")
        let b = try await perceive(goal: "Save")
        XCTAssertEqual(a.result.stateHash, b.result.stateHash, "no change → same hash")
        try await control("POST", "oracle", ["action": "set", "id": "form_name", "value": "Asha Rao"])
        try await Task.sleep(for: .milliseconds(200))
        let c = try await perceive(goal: "Save")
        XCTAssertNotEqual(a.result.stateHash, c.result.stateHash)
        let name = try await perceive(goal: "name")
        XCTAssertEqual(name.result.candidates.first { $0.identifier == "form_name" }?.value, "Asha Rao")
        // The subtree hash of an untouched element is unchanged.
        let saveA = try XCTUnwrap(a.candidates.first { $0.value.identifier == "form_save" })
        let saveC = try XCTUnwrap(c.candidates.first { $0.value.identifier == "form_save" })
        XCTAssertEqual(a.candidateHashes[saveA.key], c.candidateHashes[saveC.key])
    }

    func testSaveButtonFoundInEveryVariant() async throws {
        let labels = ["A": "Save", "B": "Save changes", "C": "Submit form"]
        var paths: [String: String] = [:]
        for (variant, label) in labels.sorted(by: { $0.key < $1.key }) {
            try await reset(variant: variant)
            let s = try await perceive(goal: "press \(label)")
            let top = try XCTUnwrap(s.result.candidates.first)
            XCTAssertEqual(top.identifier, "form_save", "variant \(variant): \(ids(s))")
            XCTAssertEqual(top.title ?? top.label, label)
            paths[variant] = top.pathFingerprint
        }
        print("[S3] form_save path per variant: \(paths)")
    }

    func testListRowsCarryTheirTextAndIdentifier() async throws {
        try await reset(screen: "list")
        let state = try await control("GET", "state")
        _ = state
        let s = try await perceive(goal: "Tanmay Exports")
        let top = try XCTUnwrap(s.result.candidates.first)
        XCTAssertEqual(top.role, "AXRow")
        XCTAssertEqual(top.identifier, "list_row_1", "\(ids(s))")
        XCTAssertTrue((top.label ?? "").contains("Tanmay Exports"))
    }

    func testSpatialHintBelowLabel() async throws {
        try await reset(screen: "form")
        // The sidebar is on the left, the form on the right; "left" pulls sidebar rows up.
        let s = try await perceive(goal: "left")
        XCTAssertTrue(ids(s).prefix(3).allSatisfy { $0.hasPrefix("nav_") }, "\(ids(s))")
    }

    func testNoLabelScreenExposesNoTargets() async throws {
        try await reset(screen: "nolabel")
        let s = try await perceive(goal: "approve")
        XCTAssertFalse(ids(s).contains { $0.hasPrefix("nolabel_") }, "drawn in a Canvas, no AX elements")
        XCTAssertEqual(s.result.treeEmpty, false, "the sidebar is still there")
    }

    func testSettleWaitsForNavigation() async throws {
        try await reset(screen: "form")
        try await control("POST", "oracle", ["action": "navigate", "screen": "table"])
        let s = try await perceive(goal: "sort by amount", settle: true)
        let settle = try XCTUnwrap(s.result.settle)
        XCTAssertNotEqual(settle.outcome, .skipped)
        XCTAssertGreaterThanOrEqual(settle.waitedMS, 150)
        XCTAssertLessThanOrEqual(settle.waitedMS, 2200)
        XCTAssertTrue(ids(s).contains("table_sort_amount"), "\(ids(s))")
        print(
            "[S3] settle after navigate: \(settle.outcome.rawValue) waited_ms=\(settle.waitedMS) notifications=\(settle.notifications ?? 0)"
        )
    }

    func testSettleObservesChangesDuringTheWait() async throws {
        try await reset(screen: "form")
        try await Task.sleep(for: .milliseconds(400))
        let pid = Self.bench!.processIdentifier
        async let settled = AXSettleObserver().waitForSettle(pid: pid)
        try await Task.sleep(for: .milliseconds(60))
        try await control("POST", "oracle", ["action": "navigate", "screen": "list"])
        let info = await settled
        XCTAssertGreaterThan(info.notifications ?? 0, 0, "AXObserver delivered no notification")
        XCTAssertEqual(info.outcome, .quiet)
        XCTAssertGreaterThanOrEqual(info.waitedMS, 60 + 150)
        print("[S3] settle with a change mid-wait: waited_ms=\(info.waitedMS) notifications=\(info.notifications ?? 0)")
    }

    func testSettleQuietOnIdleUI() async throws {
        try await reset(screen: "toggles")
        try await Task.sleep(for: .milliseconds(500))
        let s = try await perceive(settle: true)
        let settle = try XCTUnwrap(s.result.settle)
        XCTAssertEqual(settle.outcome, .quiet)
        XCTAssertLessThan(settle.waitedMS, 600)
    }

    func testSlowScreenAppearsAfterLoading() async throws {
        try await reset(screen: "slow")
        let early = try await perceive(goal: "load more")
        XCTAssertFalse(ids(early).contains("slow_more"))
        try await Task.sleep(for: .milliseconds(1800))
        let late = try await perceive(goal: "load more", settle: true)
        XCTAssertEqual(late.result.candidates.first?.identifier, "slow_more", "\(ids(late))")
    }

    func testRegionScopeOnlyReturnsElementsInside() async throws {
        try await reset()
        let full = try await perceive()
        let window = try XCTUnwrap(full.result.window?.frame)
        // Left 200 pt of the window: the sidebar.
        let region = Rect(h: window.h, w: 200, x: window.x, y: window.y)
        let s = try await perceive(scope: .region, region: region)
        XCTAssertFalse(s.result.candidates.isEmpty)
        for c in s.result.candidates {
            XCTAssertLessThan(c.frame.x, window.x + 200, "\(c.identifier ?? c.role)")
        }
    }

    func testTextBearingForReadingSteps() async throws {
        try await reset(screen: "table")
        let s = try await perceive(goal: "amount for Uma Traders", textBearing: true)
        let texts = s.result.candidates.map { $0.title ?? $0.label ?? $0.value ?? "" }
        XCTAssertTrue(s.result.candidates.contains { $0.role == "AXStaticText" }, "\(texts)")
        XCTAssertTrue(texts.first?.contains("Uma Traders") == true, "\(texts)")
        let plain = try await perceive(goal: "amount for Uma Traders")
        XCTAssertFalse(plain.result.candidates.contains { $0.role == "AXStaticText" }, "text only when asked")
    }

    func testPerceptionLatency() async throws {
        try await reset(screen: "table")
        var samples: [Double] = []
        for _ in 0..<20 {
            let t0 = ContinuousClock.now
            _ = try await perceive(goal: "amount")
            samples.append((ContinuousClock.now - t0).milliseconds)
        }
        samples.sort()
        let p50 = samples[samples.count / 2]
        let p95 = samples[Int(Double(samples.count) * 0.95) - 1]
        print("[S3] perceive latency (table screen, 20 runs): p50=\(p50) ms p95=\(p95) ms max=\(samples.last!) ms")
        XCTAssertLessThan(p95, 1000)
    }
}
