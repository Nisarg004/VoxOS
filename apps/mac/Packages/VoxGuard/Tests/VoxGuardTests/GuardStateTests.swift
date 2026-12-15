import XCTest

@testable import VoxCore
@testable import VoxGuard

final class RateLimiterTests: XCTestCase {
    func testAllowsEightPerSecond() {
        var r = RateLimiter()
        let t0 = ContinuousClock.now
        for i in 0..<8 { XCTAssertTrue(r.allow(at: t0 + .milliseconds(i)), "action \(i)") }
        XCTAssertFalse(r.allow(at: t0 + .milliseconds(10)), "9th within a second")
        XCTAssertFalse(r.allow(at: t0 + .milliseconds(999)))
        XCTAssertTrue(r.allow(at: t0 + .milliseconds(1000)), "the first one left the window")
    }

    func testRefusalsAreNotCounted() {
        var r = RateLimiter(limit: 1, window: .seconds(1))
        let t0 = ContinuousClock.now
        XCTAssertTrue(r.allow(at: t0))
        for i in 1..<20 { XCTAssertFalse(r.allow(at: t0 + .milliseconds(i * 10))) }
        XCTAssertTrue(r.allow(at: t0 + .seconds(1)))
    }
}

final class GuardStateTests: XCTestCase {
    func testTripPausesUntilResumedAndFirstReasonWins() {
        let g = GuardState()
        let seen = OSAllocatedUnfairLockBox()
        g.onStop { seen.append($0.reason) }
        g.armUntilDisarmed()
        XCTAssertTrue(g.isArmed())
        XCTAssertTrue(g.trip(.esc))
        XCTAssertFalse(g.trip(.takeover), "already paused")
        XCTAssertEqual(g.paused?.reason, .esc)
        XCTAssertFalse(g.isArmed(), "a stop disarms")
        XCTAssertEqual(seen.values, [.esc])
        g.resume()
        XCTAssertNil(g.paused)
    }

    func testArmWindowExpires() {
        let g = GuardState()
        let t0 = ContinuousClock.now
        g.arm(at: t0)
        XCTAssertTrue(g.isArmed(at: t0 + .seconds(9)))
        XCTAssertFalse(g.isArmed(at: t0 + GuardState.armWindow + .milliseconds(1)))
        g.armUntilDisarmed()
        g.arm(at: t0)  // a short re-arm never shortens a task-long arm
        XCTAssertTrue(g.isArmed(at: .now + .seconds(60)))
        g.disarm()
        XCTAssertFalse(g.isArmed())
    }

    func testStopReasonsMapToInterruptReasons() {
        XCTAssertEqual(StopReason.esc.interrupt, .esc)
        XCTAssertEqual(StopReason.takeover.interrupt, .takeover)
        XCTAssertEqual(StopReason.stopButton.interrupt, .stopButton)
        XCTAssertEqual(StopReason.screenLocked.interrupt, .screenLocked)
    }
}

/// Tiny thread-safe collector for callbacks.
final class OSAllocatedUnfairLockBox: @unchecked Sendable {
    private let lock = NSLock()
    private var _values: [StopReason] = []
    func append(_ r: StopReason) { lock.withLock { _values.append(r) } }
    var values: [StopReason] { lock.withLock { _values } }
}

// MARK: hold (ADR-0010)

extension GuardStateTests {
    func testHoldNeedsAnArmedRunAndReleases() async {
        let g = GuardState()
        XCTAssertFalse(g.startHold(utteranceID: "h1"))  // not armed: no hold
        g.armUntilDisarmed()
        XCTAssertTrue(g.startHold(utteranceID: "h1"))
        XCTAssertEqual(g.hold?.utteranceID, "h1")
        g.releaseHold(utteranceID: "other")
        XCTAssertNotNil(g.hold)  // only its own release ends it
        let waiter = Task { await g.waitWhileHeld(poll: .milliseconds(2)) }
        try? await Task.sleep(for: .milliseconds(30))
        g.releaseHold(utteranceID: "h1")
        await waiter.value
        XCTAssertNil(g.hold)
        XCTAssertNil(g.paused)
    }

    func testPauseEndsTheHoldAndAStaleHoldBecomesAPause() async {
        let g = GuardState()
        g.armUntilDisarmed()
        XCTAssertTrue(g.startHold(utteranceID: "h1"))
        g.trip(.voice)
        XCTAssertNil(g.hold)
        XCTAssertEqual(g.paused?.reason, .voice)

        let g2 = GuardState()
        g2.armUntilDisarmed()
        XCTAssertTrue(g2.startHold(utteranceID: "h2", at: .now - GuardState.maxHold))
        await g2.waitWhileHeld(poll: .milliseconds(1))
        XCTAssertEqual(g2.paused?.reason, .voice)  // never resolved → safe direction
    }
}

/// The fast path's "a new command clears a stale pause" (ADR-0025, S22 gate review): only stops from before the
/// command; never the kill switch or a stop the user made after giving it.
final class ResumeBeforeCommandTests: XCTestCase {
    func testAStopBeforeTheCommandIsCleared() {
        let g = GuardState()
        let t0 = ContinuousClock.now
        g.trip(.takeover, at: t0)
        XCTAssertTrue(g.resume(ifStoppedBefore: t0 + .milliseconds(500)))
        XCTAssertNil(g.paused)
    }

    func testAKillSwitchAfterTheCommandStays() {
        for reason in [StopReason.esc, .stopButton, .takeover, .screenLocked, .rateLimit, .voice] {
            let g = GuardState()
            let command = ContinuousClock.now
            g.trip(reason, at: command + .milliseconds(200))  // e.g. Esc while the words were being recognised
            XCTAssertFalse(g.resume(ifStoppedBefore: command), "\(reason)")
            XCTAssertEqual(g.paused?.reason, reason)
        }
    }

    func testNothingPausedIsFree() {
        XCTAssertTrue(GuardState().resume(ifStoppedBefore: .now))
    }
}
