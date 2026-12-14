import XCTest

@testable import VoxCore
@testable import VoxFace

/// The replay player's timeline logic (ADR-0019): offsets, which step is on screen, gaps, seeking.
final class ReplayTimelineTests: XCTestCase {
    let t0 = 1_765_000_000_000

    func event(_ ts: Int, _ kind: String, _ label: String, end: Int? = nil, status: String? = nil, seq: Int)
        -> TimelineEvent
    {
        TimelineEvent(endMS: end, kind: kind, label: label, seq: seq, status: status, tier: nil, tsMS: ts)
    }

    func recording(started: Int, ended: Int, gaps: [RecordGap] = []) -> RunRecording {
        RunRecording(
            bytes: 1, endedMS: ended, gaps: gaps, height: 800, intact: true, path: "/x/recordings/t.mov",
            startedMS: started, width: 1280)
    }

    var events: [TimelineEvent] {
        [
            event(t0 - 400, "command", "Fill name", seq: 1),  // before the first frame
            event(t0 + 1_000, "plan", "Plan: 2 steps", seq: 2),
            event(t0 + 2_000, "step", "Type name", end: t0 + 3_500, status: "verified", seq: 3),
            event(t0 + 3_600, "step", "Click Save", end: t0 + 4_800, status: "verified", seq: 4),
            event(t0 + 5_000, "end", "Done.", status: "done", seq: 6),
        ]
    }

    func testOffsetsAreWallClockMinusStart() {
        let tl = ReplayTimeline(timeline: events, recording: recording(started: t0, ended: t0 + 5_200))
        XCTAssertEqual(tl.durationMs, 5_200)
        let type = tl.entries.first { $0.label == "Type name" }!
        XCTAssertEqual(tl.offset(of: type), 2_000)
        XCTAssertEqual(tl.seekOffset(for: type), 1_700, "a little before, so the target preview is in view")
        let cmd = tl.entries.first!
        XCTAssertEqual(tl.offset(of: cmd), 0, "clamped into the video")
        XCTAssertFalse(tl.isInVideo(cmd), "said before the recording started")
        XCTAssertTrue(tl.isInVideo(type))
    }

    func testActiveEntryFollowsThePlayer() {
        let tl = ReplayTimeline(timeline: events, recording: recording(started: t0, ended: t0 + 5_200))
        func active(_ ms: Int) -> String? { tl.activeIndex(atOffsetMs: ms).map { tl.entries[$0].label } }
        XCTAssertEqual(active(500), "Fill name")
        XCTAssertEqual(active(1_999), "Plan: 2 steps")
        XCTAssertEqual(active(2_000), "Type name")
        XCTAssertEqual(active(3_550), "Type name")
        XCTAssertEqual(active(3_600), "Click Save")
        XCTAssertEqual(active(5_100), "Done.")
    }

    func testGapsAreListedAndShownOverTheVideo() {
        let gap = RecordGap(fromMS: t0 + 2_200, reason: "secure_input", toMS: t0 + 3_000)
        let tl = ReplayTimeline(timeline: events, recording: recording(started: t0, ended: t0 + 5_200, gaps: [gap]))
        XCTAssertEqual(tl.entries.filter(\.isGap).count, 1)
        XCTAssertEqual(tl.gap(atOffsetMs: 2_500)?.label, "secure_input")
        XCTAssertNil(tl.gap(atOffsetMs: 3_000))
        XCTAssertEqual(
            tl.activeIndex(atOffsetMs: 2_500).map { tl.entries[$0].label }, "Type name", "a gap is never the step")
    }

    func testWithoutRecordingTheTimelineStillLists() {
        let tl = ReplayTimeline(timeline: events, recording: nil)
        XCTAssertFalse(tl.hasVideo)
        XCTAssertEqual(tl.entries.count, 5)
        XCTAssertNil(tl.offset(of: tl.entries[2]))
        XCTAssertNil(tl.activeIndex(atOffsetMs: 100))
    }

    func testFormat() {
        XCTAssertEqual(ReplayTimeline.format(0), "0:00.0")
        XCTAssertEqual(ReplayTimeline.format(61_250), "1:01.2")
    }

    func testReplayStringsExistInBothLanguages() {
        for key in [
            "runs.replay", "runs.not_recorded", "runs.recording_intact", "runs.recording_changed",
            "runs.gap.secure_input", "runs.gap.handoff", "runs.gap.paused", "runs.seek_hint", "status.verified",
        ] {
            XCTAssertNotEqual(L10n.t(key, .en), key)
            XCTAssertNotEqual(L10n.t(key, .hi), key)
        }
    }
}
