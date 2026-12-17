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

/// Acting modes (ADR-0030).
final class ModeStateTests: XCTestCase {
    func testDefaultIsBackground() {
        XCTAssertEqual(GuardState().mode, .background)
        XCTAssertFalse(GuardState().showOnly)
    }

    func testDriveNeedsTheOptIn() {
        let g = GuardState()
        XCTAssertEqual(g.setMode(.drive), .background)
        XCTAssertEqual(g.setMode(.drive, driveAllowed: true), .drive)
        // Taking the opt-in back while in Drive falls back to Background.
        XCTAssertEqual(g.setMode(g.mode, driveAllowed: false), .background)
    }

    func testObserversHearEveryChange() {
        let g = GuardState()
        let seen = Box()
        g.onModeChange { m, allowed in seen.append("\(m.rawValue):\(allowed)") }
        g.setMode(.guide)
        g.setMode(.guide)  // no change: not reported again
        g.setMode(.dryRun, driveAllowed: true)
        XCTAssertEqual(seen.values, ["guide:false", "dry_run:true"])
    }

    func testSwitchingToShowOnlyStopsARunningTask() {
        let g = GuardState()
        g.armUntilDisarmed()
        g.setMode(.guide)
        XCTAssertNotNil(g.paused, "an action in flight must not keep going in Guide mode")
        let idle = GuardState()
        idle.setMode(.dryRun)
        XCTAssertNil(idle.paused, "nothing running: nothing to stop")
    }

    func testARunningTaskNeverArmsTakeoverInShowOnlyModes() {
        for mode in [ActingMode.dryRun, .guide] {
            let g = GuardState(mode: mode)
            g.taskRunning()
            XCTAssertFalse(g.isArmed(), "\(mode): moving the mouse while being shown is not a takeover")
        }
        let g = GuardState(mode: .background)
        g.trip(.esc)
        g.taskRunning()
        XCTAssertTrue(g.isArmed())
        XCTAssertNil(g.paused, "a running task clears an old pause")
    }

    func testSwitchingBetweenShowOnlyModesStopsNothing() {
        let g = GuardState(mode: .dryRun)
        g.arm()  // e.g. a read during the show
        g.setMode(.guide)
        XCTAssertNil(g.paused)
    }

    func testActingLockFailsClosedWithoutItsFile() {
        let lock = ActingLock(path: URL(fileURLWithPath: "/dev/null/voxos/acting.lock"))
        XCTAssertFalse(lock.tryClaim(), "no lock file: can't know whether another copy acts")
    }

    func testSettingsRoundTripAndEnvOverride() {
        let d = UserDefaults(suiteName: "voxos.test.\(UUID())")!
        XCTAssertEqual(ModeSettings.load(d, env: [:]), ModeSettings())
        ModeSettings(mode: .guide, driveAllowed: true).save(d)
        XCTAssertEqual(ModeSettings.load(d, env: [:]), ModeSettings(mode: .guide, driveAllowed: true))
        ModeSettings(mode: .drive, driveAllowed: false).save(d)
        XCTAssertEqual(ModeSettings.load(d, env: [:]).mode, .background, "saved Drive without the opt-in")
        XCTAssertEqual(
            ModeSettings.load(d, env: ["VOXOS_ACTING_MODE": "drive"]), ModeSettings(mode: .drive, driveAllowed: true))
    }

    func testActingLockIsExclusiveAcrossHolders() {
        let path = FileManager.default.temporaryDirectory.appendingPathComponent("voxos-lock-\(UUID()).lock")
        let a = ActingLock(path: path)
        let b = ActingLock(path: path)
        XCTAssertTrue(a.tryClaim())
        XCTAssertTrue(a.tryClaim(), "idempotent while held")
        XCTAssertFalse(b.tryClaim())
        a.release()
        XCTAssertTrue(b.tryClaim())
        b.release()
    }
}

private final class Box: @unchecked Sendable {
    private let lock = NSLock()
    private var _values: [String] = []
    var values: [String] { lock.withLock { _values } }
    func append(_ s: String) { lock.withLock { _values.append(s) } }
}

/// What the app tells `voxos_brain doctor` (ADR-0031): its own grants, names and statuses only, 0600.
final class ReadinessTests: XCTestCase {
    func testReadinessFileIsPrivateAndPlain() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("vx-ready-\(UUID())")
        let url = dir.appendingPathComponent("readiness.json")
        let reports = [
            PermissionReport(permission: .accessibility, status: .granted),
            PermissionReport(permission: .screenRecording, status: .denied),
        ]
        Readiness(reports: reports, actingMode: .guide, now: Date(timeIntervalSince1970: 0)).write(to: url)
        let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
        XCTAssertEqual((attrs[.posixPermissions] as? NSNumber)?.intValue, 0o600)
        let json = try XCTUnwrap(
            JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        XCTAssertEqual(json["acting_mode"] as? String, "guide")
        XCTAssertEqual(
            json["permissions"] as? [String: String], ["accessibility": "granted", "screen_recording": "denied"])
        XCTAssertEqual(json["written_at"] as? String, "1970-01-01T00:00:00Z")
    }
}
