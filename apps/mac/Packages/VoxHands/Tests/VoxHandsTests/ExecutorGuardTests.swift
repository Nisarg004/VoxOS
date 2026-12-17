import XCTest

@testable import VoxCore
@testable import VoxEyes
@testable import VoxGuard
@testable import VoxHands

let testLog = Log(category: "test", minimumLevel: .error)

func act(
    _ type: ActionType, id: String = "a1", target: ActionTarget? = nil, value: String? = nil, keys: [String]? = nil,
    bundleID: String? = nil, stateHash: String? = nil, risk: Risk? = .low
) -> ActExecute {
    ActExecute(
        action: Action(
            amount: nil, bundleID: bundleID, condition: nil, direction: nil, keys: keys, path: nil, script: nil,
            target: target, timeoutMS: nil, type: type, url: nil, value: value),
        actionID: id, risk: risk, stateHash: stateHash, tier: .t2)
}

func preview(_ id: String, ms: Int, risk: Risk? = .low) -> ActPreview {
    ActPreview(actionID: id, label: "test", previewMS: ms, risk: risk, stepCount: nil, stepIndex: nil, targetFrame: nil)
}

/// The app-side guards that run before any AX call (PRD §4.4, §4.5). No permissions needed.
final class ExecutorGuardTests: XCTestCase {
    func makeExecutor(_ g: GuardState = GuardState()) -> ActionExecutor {
        ActionExecutor(
            guardState: g, store: SnapshotStore(), perceiver: Perceiver(isTrusted: { true }), log: testLog)
    }

    func testSideEffectNeedsAPreview() async {
        let r = await makeExecutor().execute(act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil)))
        XCTAssertEqual(r.error?.code, .noPreview)
        XCTAssertFalse(r.ok)
    }

    func testPreviewMustBeShownForItsDuration() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 400))
        let early = await e.execute(act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil)))
        XCTAssertEqual(early.error?.code, .noPreview, "executed before the preview time elapsed")
    }

    func testRiskyStepNeedsANonZeroPreview() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0, risk: .high))
        let r = await e.execute(act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil), risk: .high))
        XCTAssertEqual(r.error?.code, .noPreview)
    }

    func testPreviewIsSingleUse() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0))
        _ = await e.execute(
            act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil), stateHash: "sha256:x"))
        let again = await e.execute(act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil)))
        XCTAssertEqual(again.error?.code, .noPreview)
    }

    func testUnknownStateIsStale() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0))
        let r = await e.execute(
            act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil), stateHash: "sha256:unknown"))
        XCTAssertEqual(r.error?.code, .staleState)
    }

    func testPausedRefusesEverything() async {
        let g = GuardState()
        g.trip(.takeover)
        let e = makeExecutor(g)
        await e.preview(preview("a1", ms: 0))
        let r = await e.execute(act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil)))
        XCTAssertEqual(r.error?.code, .paused)
        let read = await e.execute(act(.read, value: "clipboard"))
        XCTAssertEqual(read.error?.code, .paused)
        g.resume()
        let after = await e.execute(act(.read, value: "clipboard"))
        XCTAssertTrue(after.ok)
    }

    func testRateLimit() async {
        let e = makeExecutor()
        var codes: [ActErrorCode?] = []
        for i in 0..<10 {
            await e.preview(preview("a\(i)", ms: 0))
            // Untargeted keys without an app are refused *after* the rate check, so every call counts.
            let r = await e.execute(act(.keyCombo, id: "a\(i)", keys: ["cmd", "a"]))
            codes.append(r.error?.code)
        }
        XCTAssertEqual(codes.prefix(8).allSatisfy { $0 == .notFound }, true, "\(codes)")
        XCTAssertEqual(codes.suffix(2), [.rateLimited, .rateLimited])
    }

    func testKeysNeverGoToAnUnnamedApp() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0))
        let r = await e.execute(act(.typeText, value: "hello"))
        XCTAssertEqual(r.error?.code, .notFound)
        XCTAssertTrue(r.error?.message?.contains("bundle_id") == true)
    }

    func testFingerprintTargetsMustNameTheirApp() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0))
        let fp = Fingerprint(
            dom: nil, identifier: "x", label: nil, nearText: nil, path: nil, role: nil, subrole: nil, title: nil)
        let r = await e.execute(act(.click, target: ActionTarget(candidateID: nil, fingerprint: fp)))
        XCTAssertEqual(r.error?.code, .notFound)
        XCTAssertTrue(r.error?.message?.contains("bundle_id") == true)
    }

    func testWaitForIsTheBrainsJob() async {
        let r = await makeExecutor().execute(act(.waitFor))
        XCTAssertEqual(r.error?.code, .unsupported)
    }
}

final class KeyMapTests: XCTestCase {
    /// ANSI positions (no layout data): deterministic on any Mac.
    func testParse() throws {
        let c = try KeyMap.parse(["cmd", "shift", "S"], layout: nil)
        XCTAssertEqual(c.keyCode, 1)
        XCTAssertTrue(c.flags.contains(.maskCommand) && c.flags.contains(.maskShift))
        XCTAssertEqual(try KeyMap.parse(["escape"], layout: nil).keyCode, 53)
        XCTAssertEqual(try KeyMap.parse(["cmd", "["], layout: nil).keyCode, 33)
        XCTAssertEqual(try KeyMap.parse(["f12"], layout: nil).keyCode, 111)
        XCTAssertThrowsError(try KeyMap.parse(["cmd"], layout: nil)) {
            XCTAssertEqual($0 as? KeyMap.ParseError, .noKey)
        }
        XCTAssertThrowsError(try KeyMap.parse(["a", "b"], layout: nil)) {
            XCTAssertEqual($0 as? KeyMap.ParseError, .twoKeys)
        }
        XCTAssertThrowsError(try KeyMap.parse(["hyper"], layout: nil))
    }

    /// AZERTY's top-left letters and its shifted digits (ADR-0030): ANSI positions there are other letters.
    static let azerty = KeyboardLayout.build(id: "test.azerty") { code, shift in
        let plain: [CGKeyCode: String] = [0: "q", 12: "a", 13: "z", 6: "w", 46: ",", 18: "&", 19: "é", 41: "m"]
        let shifted: [CGKeyCode: String] = [18: "1", 19: "2", 0: "Q", 12: "A"]
        return (shift ? shifted : plain)[code]
    }

    func testAzertyLettersGoToTheirOwnKeys() throws {
        // cmd+a on ANSI code 0 would be cmd+q on AZERTY: the layout must win.
        let selectAll = try KeyMap.parse(["cmd", "a"], layout: Self.azerty)
        XCTAssertEqual(selectAll.keyCode, 12)
        XCTAssertFalse(selectAll.flags.contains(.maskShift))
        XCTAssertEqual(try KeyMap.parse(["cmd", "q"], layout: Self.azerty).keyCode, 0)
        XCTAssertEqual(try KeyMap.parse(["cmd", "z"], layout: Self.azerty).keyCode, 13)
        XCTAssertEqual(try KeyMap.parse(["cmd", "m"], layout: Self.azerty).keyCode, 41)
    }

    func testShiftedCharactersAddShift() throws {
        let one = try KeyMap.parse(["cmd", "1"], layout: Self.azerty)
        XCTAssertEqual(one.keyCode, 18)
        XCTAssertTrue(one.flags.contains(.maskShift) && one.flags.contains(.maskCommand))
    }

    func testCharactersTheLayoutLacksFallBackToAnsi() throws {
        XCTAssertEqual(try KeyMap.parse(["cmd", "["], layout: Self.azerty).keyCode, 33)
        XCTAssertEqual(try KeyMap.parse(["return"], layout: Self.azerty).keyCode, 36)
    }

    func testBuildSkipsKeypadAndPrefersUnshifted() {
        let l = KeyboardLayout.build(id: "t") { code, shift in
            if code == 83 { return "1" }  // keypad 1 never counts
            if code == 18 { return shift ? "!" : "1" }
            return nil
        }
        XCTAssertEqual(l.key(for: "1"), KeyboardLayout.Key(code: 18, shift: false))
        XCTAssertEqual(l.key(for: "!"), KeyboardLayout.Key(code: 18, shift: true))
    }

    /// The real current layout always maps a..z somewhere (smoke test; any Mac).
    func testCurrentLayoutReadable() throws {
        guard let l = KeyboardLayout.current() else { throw XCTSkip("no Unicode layout data for this input source") }
        XCTAssertFalse(l.keys.isEmpty)
    }
}
