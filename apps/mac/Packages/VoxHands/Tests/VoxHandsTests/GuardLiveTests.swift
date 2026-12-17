import AppKit
import ApplicationServices
import XCTest

@testable import VoxCore
@testable import VoxEyes
@testable import VoxGuard
@testable import VoxHands

/// Phase 1 gate checks on a live app (PRD §12): secure fields are never typed into; safe paste restores the
/// clipboard. Opt-in like the perception tests:
///   evals/bench-native/build.sh && VOXOS_LIVE_AX=1 swift test --package-path apps/mac --filter GuardLiveTests
///
/// The kill-switch and takeover latency gates are measured on the real app (NSEvent monitors need a running
/// NSApplication, which the XCTest host doesn't feed): brain/tests/test_guard_live.py.
@MainActor
final class GuardLiveTests: XCTestCase {
    static let port = 47851
    static let f19: CGKeyCode = 80
    nonisolated(unsafe) static var bench: NSRunningApplication?

    static var repo: URL {
        var url = URL(fileURLWithPath: #filePath)
        for _ in 0..<7 { url.deleteLastPathComponent() }
        return url
    }

    override func setUp() async throws {
        guard ProcessInfo.processInfo.environment["VOXOS_LIVE_AX"] == "1" else {
            throw XCTSkip("set VOXOS_LIVE_AX=1 to run live guard tests (opens the bench window, moves the pointer)")
        }
        guard AXIsProcessTrusted() else { throw XCTSkip("no Accessibility permission") }
        let app = Self.repo.appendingPathComponent("build/VoxBench.app")
        guard FileManager.default.fileExists(atPath: app.path) else { throw XCTSkip("build/VoxBench.app missing") }
        if Self.bench == nil || Self.bench?.isTerminated == true {
            let config = NSWorkspace.OpenConfiguration()
            config.arguments = ["--control-port", "\(Self.port)"]
            config.activates = false
            config.createsNewApplicationInstance = true
            Self.bench = try await NSWorkspace.shared.openApplication(at: app, configuration: config)
            let deadline = ContinuousClock.now + .seconds(15)
            while ContinuousClock.now < deadline, (try? await control("GET", "health")) == nil {
                try await Task.sleep(for: .milliseconds(100))
            }
            try await Task.sleep(for: .milliseconds(500))
        }
    }

    override class func tearDown() {
        bench?.terminate()
        bench = nil
        super.tearDown()
    }

    @discardableResult
    func control(_ method: String, _ path: String, _ body: [String: Any]? = nil) async throws -> [String: Any] {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(Self.port)/__bench/\(path)")!)
        request.httpMethod = method
        request.timeoutInterval = 3
        if let body { request.httpBody = try JSONSerialization.data(withJSONObject: body) }
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return (try JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
    }

    func state(_ key: String) async throws -> Any? {
        (try await control("GET", "state")["state"] as? [String: Any])?[key]
    }

    func events() async throws -> [[String: Any]] {
        (try await control("GET", "state")["events"] as? [[String: Any]]) ?? []
    }

    func reset(_ screen: String) async throws {
        try await control("POST", "reset", ["variant": "A", "seed": 0, "screen": screen])
        try await Task.sleep(for: .milliseconds(300))
    }

    func fp(_ id: String) -> ActionTarget {
        ActionTarget(
            candidateID: nil,
            fingerprint: Fingerprint(
                dom: nil, identifier: id, label: nil, nearText: nil, path: nil, role: nil, subrole: nil, title: nil))
    }

    struct Rig {
        let g: GuardState
        let input: InputGuard
        let exec: ActionExecutor
    }

    func rig() async -> Rig {
        let g = GuardState()
        let input = InputGuard(state: g, killKeyCode: Self.f19)
        input.start()
        let exec = ActionExecutor(
            guardState: g, store: SnapshotStore(), perceiver: Perceiver(ownBundleID: "com.voxos.app"), log: testLog)
        await exec.attachGuard()
        g.armUntilDisarmed()
        return Rig(g: g, input: input, exec: exec)
    }

    // MARK: Gate: secure fields are never typed into

    func testSecureFieldsAreNeverTypedInto() async throws {
        try await reset("form")
        let r = await rig()
        defer { r.input.stop() }
        var codes: [String: ActErrorCode?] = [:]

        await r.exec.preview(preview("s1", ms: 0))
        codes["set_value"] = await r.exec.execute(
            act(.setValue, id: "s1", target: fp("form_password"), value: "hunter2", bundleID: "com.voxos.bench")
        ).error?.code

        await r.exec.preview(preview("s2", ms: 0))
        codes["type_text"] = await r.exec.execute(
            act(.typeText, id: "s2", target: fp("form_password"), value: "hunter2", bundleID: "com.voxos.bench")
        ).error?.code

        // Focus the password field (allowed), then try untargeted keys: they would land in it.
        await r.exec.preview(preview("s3", ms: 0))
        let focus = await r.exec.execute(
            act(.focus, id: "s3", target: fp("form_password"), bundleID: "com.voxos.bench"))
        XCTAssertTrue(focus.ok, "focusing a secure field is fine; typing into it is not")
        await r.exec.preview(preview("s4", ms: 0))
        codes["type_text_focused"] = await r.exec.execute(
            act(.typeText, id: "s4", value: "hunter2", bundleID: "com.voxos.bench")
        ).error?.code
        await r.exec.preview(preview("s5", ms: 0))
        codes["paste_focused"] = await r.exec.execute(
            act(.keyCombo, id: "s5", keys: ["cmd", "v"], bundleID: "com.voxos.bench")
        ).error?.code
        await r.exec.preview(preview("s6", ms: 0))
        codes["select_option"] = await r.exec.execute(
            act(.selectOption, id: "s6", target: fp("form_password"), value: "x", bundleID: "com.voxos.bench")
        ).error?.code

        for (name, code) in codes {
            XCTAssertEqual(code, .handoffRequiredSecureField, name)
        }
        let passwordSet = try await state("form.password_set") as? Bool
        XCTAssertEqual(passwordSet, false)
        let secureEvents = try await events().filter { ($0["secure"] as? Bool) == true }
        XCTAssertTrue(secureEvents.isEmpty, "bench saw a secure event: \(secureEvents)")
        // Reading it back never returns the secret.
        let read = await r.exec.execute(act(.read, id: "s7", target: fp("form_password"), bundleID: "com.voxos.bench"))
        XCTAssertNil(read.value)
    }

    // MARK: Background mode: a real click puts the pointer back (ADR-0030)

    /// Like the executor's pointer fallback: the app is brought forward, the click goes through the HID stream and
    /// the pointer is put straight back where it was. Hands off the Mac while this runs (it reads the pointer).
    func testBackgroundClickPutsThePointerBack() async throws {
        try await reset("form")
        let perceiver = Perceiver(ownBundleID: "com.voxos.app")
        let snap = try await perceiver.perceive(
            PerceiveRequest(
                scope: .window, bundleID: "com.voxos.bench", locate: [ElementQuery(identifier: "form_save")]),
            screens: Screens.frames())
        let id = try XCTUnwrap(snap.result.located?.first?.candidateID)
        let frame = try XCTUnwrap(snap.candidates[id]?.node.frame)
        let pid = pid_t(try XCTUnwrap(snap.result.app.pid))
        let previous = NSWorkspace.shared.frontmostApplication
        defer { previous?.activate() }
        _ = NSRunningApplication(processIdentifier: pid)?.activate()
        try await Task.sleep(for: .milliseconds(400))
        let home = try XCTUnwrap(EventSynth.pointer())
        let saves = try await saveCount()

        EventSynth.click(at: CGPoint(x: frame.midX, y: frame.midY), route: .returning)
        let back = try XCTUnwrap(EventSynth.pointer())
        let after = try await saveCount(waitingFor: saves + 1)
        XCTAssertEqual(after, saves + 1, "the click reached the bench's Save button")
        XCTAssertEqual(back.x, home.x, accuracy: 1, "the pointer is back where it was")
        XCTAssertEqual(back.y, home.y, accuracy: 1, "the pointer is back where it was")
    }

    func saveCount(waitingFor target: Int? = nil) async throws -> Int {
        var n = try await events().filter { ($0["id"] as? String) == "form_save" }.count
        guard let target else { return n }
        for _ in 0..<20 where n < target {
            try await Task.sleep(for: .milliseconds(100))
            n = try await events().filter { ($0["id"] as? String) == "form_save" }.count
        }
        return n
    }

    // MARK: Safe paste restores the clipboard

    func testSafePasteRestoresTheClipboard() async throws {
        try await reset("list")
        let r = await rig()
        defer { r.input.stop() }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString("user's clipboard", forType: .string)
        // Force the paste path directly (set_value prefers AXValue).
        let perceiver = Perceiver(ownBundleID: "com.voxos.app")
        let snap = try await perceiver.perceive(
            PerceiveRequest(
                scope: .window, bundleID: "com.voxos.bench", locate: [ElementQuery(identifier: "list_search")]),
            screens: Screens.frames())
        let id = try XCTUnwrap(snap.result.located?.first?.candidateID)
        let node = try XCTUnwrap(snap.candidates[id])
        let target = ActionExecutor.Target(
            element: node.node.handle!.element, node: node.node, pid: pid_t(snap.result.app.pid!))
        try await r.exec.safePaste("मुंबई", into: target, pid: target.pid, replace: true)
        let query = try await state("list.query") as? String
        XCTAssertEqual(query, "मुंबई")
        try await Task.sleep(for: .milliseconds(500))
        XCTAssertEqual(NSPasteboard.general.string(forType: .string), "user's clipboard")
    }
}
