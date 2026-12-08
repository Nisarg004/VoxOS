import XCTest

@testable import VoxCore
@testable import VoxEyes
@testable import VoxGuard
@testable import VoxHands

/// `act.authorize` (ADR-0014): browser (T3) actions run in the brain over CDP, but only after the app's guard admits
/// them with the same checks as `act.execute`.
final class AuthorizeTests: XCTestCase {
    func makeExecutor(_ g: GuardState = GuardState()) -> ActionExecutor {
        ActionExecutor(guardState: g, store: SnapshotStore(), perceiver: Perceiver(isTrusted: { true }), log: testLog)
    }

    func t3(_ type: ActionType, id: String = "a1", risk: Risk? = .low) -> ActExecute {
        let r = act(type, id: id, target: ActionTarget(candidateID: "d1", fingerprint: nil), risk: risk)
        return ActExecute(action: r.action, actionID: r.actionID, risk: r.risk, stateHash: "sha256:d", tier: .t3)
    }

    func testAdmittedAfterThePreview() async throws {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 30))
        try await Task.sleep(for: .milliseconds(40))
        let r = await e.authorize(t3(.click))
        XCTAssertTrue(r.ok, "\(String(describing: r.error))")
        XCTAssertEqual(r.method, "authorized")
    }

    func testNeedsAPreviewShownForItsDuration() async {
        let e = makeExecutor()
        let none = await e.authorize(t3(.click))
        XCTAssertEqual(none.error?.code, .noPreview)
        await e.preview(preview("a1", ms: 400))
        let early = await e.authorize(t3(.click))
        XCTAssertEqual(early.error?.code, .noPreview)
    }

    func testPreviewIsSingleUse() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0))
        let first = await e.authorize(t3(.setValue))
        XCTAssertTrue(first.ok)
        let again = await e.authorize(t3(.setValue))
        XCTAssertEqual(again.error?.code, .noPreview)
    }

    func testRiskyNeedsANonZeroPreview() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0, risk: .high))
        let r = await e.authorize(t3(.click, risk: .high))
        XCTAssertEqual(r.error?.code, .noPreview)
    }

    func testPausedRefuses() async {
        let g = GuardState()
        g.trip(.esc)
        let e = makeExecutor(g)
        await e.preview(preview("a1", ms: 0))
        let r = await e.authorize(t3(.click))
        XCTAssertEqual(r.error?.code, .paused)
    }

    func testRateLimit() async {
        let e = makeExecutor()
        var oks = 0
        var limited = 0
        for i in 0..<10 {
            await e.preview(preview("a\(i)", ms: 0))
            let r = await e.authorize(t3(.click, id: "a\(i)"))
            if r.ok { oks += 1 } else if r.error?.code == .rateLimited { limited += 1 }
        }
        XCTAssertEqual(oks, 8)
        XCTAssertEqual(limited, 2)
    }

    func testOnlyTierT3() async {
        let e = makeExecutor()
        await e.preview(preview("a1", ms: 0))
        let r = await e.authorize(act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil)))
        XCTAssertEqual(r.error?.code, .unsupported)
    }
}
