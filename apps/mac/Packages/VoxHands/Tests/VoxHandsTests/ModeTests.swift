import XCTest

@testable import VoxCore
@testable import VoxEyes
@testable import VoxGuard
@testable import VoxHands

/// Acting modes (ADR-0030): enforced in the app's executor whatever the brain sends.
final class ModeTests: XCTestCase {
    func makeExecutor(_ g: GuardState, lock: ActingLock? = nil) -> ActionExecutor {
        ActionExecutor(
            guardState: g, store: SnapshotStore(), perceiver: Perceiver(isTrusted: { true }), log: testLog,
            actingLock: lock)
    }

    let click = act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil), stateHash: "sha256:unknown")

    func testGuideRefusesEveryActionWithAnEffect() async {
        let e = makeExecutor(GuardState(mode: .guide))
        for type in [ActionType.click, .typeText, .keyCombo, .setValue, .scroll, .actionTypeOpen, .quitApp, .adapter] {
            await e.preview(preview("a1", ms: 0))
            let r = await e.execute(act(type, keys: ["cmd", "a"], bundleID: "com.voxos.bench"))
            XCTAssertEqual(r.error?.code, .modeRefused, "\(type) must be refused in Guide mode")
            XCTAssertFalse(r.ok)
        }
    }

    func testGuideStillReads() async {
        let r = await makeExecutor(GuardState(mode: .guide)).execute(act(.read, value: "clipboard"))
        XCTAssertTrue(r.ok, "reading has no effect: allowed in every mode")
    }

    func testGuideRefusesBrowserActionsToo() async {
        let e = makeExecutor(GuardState(mode: .guide))
        let base = act(.click, target: ActionTarget(candidateID: "c1", fingerprint: nil))
        let request = ActExecute(action: base.action, actionID: "a1", risk: .low, stateHash: nil, tier: .t3)
        await e.preview(preview("a1", ms: 0))
        let r = await e.authorize(request)
        XCTAssertEqual(r.error?.code, .modeRefused)
    }

    func testDryRunChecksEverythingThenDoesNothing() async {
        let e = makeExecutor(GuardState(mode: .dryRun))
        let noPreview = await e.execute(click)
        XCTAssertEqual(noPreview.error?.code, .noPreview, "dry run still needs the preview, like a real action")
        await e.preview(preview("a1", ms: 0))
        let r = await e.execute(click)
        XCTAssertEqual(r.error?.code, .dryRun, "shown, not done (the unknown state would otherwise be stale)")
        XCTAssertNil(r.method)
    }

    func testShowOnlyModesNeverArmTakeover() async {
        for mode in [ActingMode.dryRun, .guide] {
            let g = GuardState(mode: mode)
            let e = makeExecutor(g)
            await e.preview(preview("a1", ms: 0))
            _ = await e.execute(click)
            XCTAssertFalse(g.isArmed(), "\(mode): the user moves the mouse while being shown")
        }
        let g = GuardState(mode: .background)
        await makeExecutor(g).preview(preview("a1", ms: 0))
        XCTAssertTrue(g.isArmed())
    }

    func testOnlyDriveLeavesThePointerAtTheTarget() async {
        let bg = makeExecutor(GuardState(mode: .background))
        let routeBG = await bg.mouseRoute(42)
        XCTAssertEqual(routeBG, .returning)
        XCTAssertEqual(routeBG.methodSuffix, "_returned")
        let drive = makeExecutor(GuardState(mode: .drive, driveAllowed: true))
        let routeDrive = await drive.mouseRoute(42)
        XCTAssertEqual(routeDrive, .stays)
        XCTAssertEqual(routeDrive.methodSuffix, "")
    }

    func testDriveWithoutOptInIsBackground() async {
        let g = GuardState(mode: .drive, driveAllowed: false)
        XCTAssertEqual(g.mode, .background)
        let route = await makeExecutor(g).mouseRoute(7)
        XCTAssertEqual(route, .returning)
    }

    func testAnotherActingCopyMakesActionsBusy() async throws {
        let path = FileManager.default.temporaryDirectory.appendingPathComponent("voxos-acting-\(UUID()).lock")
        let other = ActingLock(path: path)
        XCTAssertTrue(other.tryClaim())
        let e = makeExecutor(GuardState(), lock: ActingLock(path: path))
        await e.preview(preview("a1", ms: 0))
        let r = await e.execute(click)
        XCTAssertEqual(r.error?.code, .busy)
        other.release()
        await e.preview(preview("a2", ms: 0))
        let again = ActExecute(action: click.action, actionID: "a2", risk: .low, stateHash: click.stateHash, tier: .t2)
        let r2 = await e.execute(again)
        XCTAssertEqual(r2.error?.code, .staleState, "lock free: the action goes on to its own checks")
    }
}
