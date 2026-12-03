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
    func testParse() throws {
        let c = try KeyMap.parse(["cmd", "shift", "S"])
        XCTAssertEqual(c.keyCode, 1)
        XCTAssertTrue(c.flags.contains(.maskCommand) && c.flags.contains(.maskShift))
        XCTAssertEqual(try KeyMap.parse(["escape"]).keyCode, 53)
        XCTAssertEqual(try KeyMap.parse(["cmd", "["]).keyCode, 33)
        XCTAssertEqual(try KeyMap.parse(["f12"]).keyCode, 111)
        XCTAssertThrowsError(try KeyMap.parse(["cmd"])) { XCTAssertEqual($0 as? KeyMap.ParseError, .noKey) }
        XCTAssertThrowsError(try KeyMap.parse(["a", "b"])) { XCTAssertEqual($0 as? KeyMap.ParseError, .twoKeys) }
        XCTAssertThrowsError(try KeyMap.parse(["hyper"]))
    }
}
