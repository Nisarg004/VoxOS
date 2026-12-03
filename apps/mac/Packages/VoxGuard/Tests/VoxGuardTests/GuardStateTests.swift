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
