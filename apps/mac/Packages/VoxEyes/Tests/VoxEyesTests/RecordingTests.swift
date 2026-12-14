import AVFoundation
import CoreMedia
import CoreVideo
import XCTest

@testable import VoxCore
@testable import VoxEyes

/// The run recorder's file and clock (ADR-0019), without a screen: synthetic frames with known colours at known
/// presentation times go through `RecordingWriter`, and AVFoundation (what the replay player uses) must show the
/// right frame at each offset. This is the offline half of "replay plays in sync with its timeline".
final class RecordingTests: XCTestCase {
    private var dir: URL!

    override func setUp() async throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("rec-\(UUID().uuidString)")
            .appendingPathComponent("recordings")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: dir.deletingLastPathComponent())
    }

    private func frame(_ gray: UInt8, width: Int = 64, height: Int = 48) -> CVPixelBuffer {
        var buffer: CVPixelBuffer?
        let attrs: [String: Any] = [kCVPixelBufferIOSurfacePropertiesKey as String: [:]]
        CVPixelBufferCreate(
            kCFAllocatorDefault, width, height, kCVPixelFormatType_32BGRA, attrs as CFDictionary, &buffer)
        let b = buffer!
        CVPixelBufferLockBaseAddress(b, [])
        let base = CVPixelBufferGetBaseAddress(b)!.assumingMemoryBound(to: UInt8.self)
        let row = CVPixelBufferGetBytesPerRow(b)
        for y in 0..<height {
            for x in 0..<width {
                let p = base + y * row + x * 4
                p[0] = gray
                p[1] = gray
                p[2] = gray
                p[3] = 255
            }
        }
        CVPixelBufferUnlockBaseAddress(b, [])
        return b
    }

    private func luma(_ movie: URL, atMs ms: Int) async throws -> Double {
        let gen = AVAssetImageGenerator(asset: AVURLAsset(url: movie))
        gen.requestedTimeToleranceBefore = .zero
        gen.requestedTimeToleranceAfter = .zero
        let (image, _) = try await gen.image(at: CMTime(value: CMTimeValue(ms), timescale: 1000))
        let t = WindowVision.thumbnail(image, size: 8)
        return Double(t.reduce(0) { $0 + Int($1) }) / Double(t.count)
    }

    private func pts(_ ms: Int64) -> CMTime { CMTime(value: 1_000_000 + ms, timescale: 1000) }

    func testFramesLandAtTheirWallClockOffsets() async throws {
        let url = dir.appendingPathComponent("t-sync.mov")
        let w = try RecordingWriter(url: url, width: 64, height: 48, fps: 10)
        let wall0: Int64 = 1_765_000_000_000
        // A quiet screen sends no frames: 0 ms dark, 1500 ms bright, 1700 ms mid, then nothing until 4000 ms.
        w.append(frame(20), pts: pts(0), wallMs: wall0, blank: nil)
        w.append(frame(230), pts: pts(1500), wallMs: wall0 + 1500, blank: nil)
        w.append(frame(120), pts: pts(1700), wallMs: wall0 + 1700, blank: nil)
        let ok = await w.finish(endPTS: pts(4000), endWallMs: wall0 + 4000)
        XCTAssertTrue(ok)
        XCTAssertEqual(w.startedMs, wall0)
        XCTAssertEqual(w.frames, 3)
        let duration = try await ReplayFrames.durationMs(movie: url)
        XCTAssertEqual(duration, 4000, accuracy: 1, "the last frame is held to the stop time")
        // Offsets are wall-clock minus startedMs: the bright frame shows from 1500 to 1700 ms.
        let a = try await luma(url, atMs: 1400)
        let b = try await luma(url, atMs: 1550)
        let c = try await luma(url, atMs: 1750)
        let d = try await luma(url, atMs: 3900)
        XCTAssertLessThan(a, 50)
        XCTAssertGreaterThan(b, 200)
        XCTAssertEqual(c, 120, accuracy: 25)
        XCTAssertEqual(d, 120, accuracy: 25)
    }

    func testBlankSpansDropFramesAndAreReported() async throws {
        let url = dir.appendingPathComponent("t-gap.mov")
        let w = try RecordingWriter(url: url, width: 64, height: 48, fps: 10)
        let wall0: Int64 = 1_765_000_000_000
        w.append(frame(200), pts: pts(0), wallMs: wall0, blank: nil)
        w.append(frame(210), pts: pts(500), wallMs: wall0 + 500, blank: "secure_input")  // a password field
        w.append(frame(220), pts: pts(700), wallMs: wall0 + 700, blank: "secure_input")  // dropped
        w.append(frame(180), pts: pts(1200), wallMs: wall0 + 1200, blank: nil)
        let finished = await w.finish(endPTS: pts(2000), endWallMs: wall0 + 2000)
        XCTAssertTrue(finished)
        XCTAssertEqual(w.gaps, [RecordGap(fromMS: Int(wall0 + 500), reason: "secure_input", toMS: Int(wall0 + 1200))])
        XCTAssertEqual(w.frames, 3, "first, one black marker, the frame after the gap")
        let inGap = try await luma(url, atMs: 900)
        let after = try await luma(url, atMs: 1300)
        XCTAssertLessThan(inGap, 5, "the screen during secure input is never in the file")
        XCTAssertEqual(after, 180, accuracy: 25)
    }

    func testPauseBlanksAtOnceAndResumeClosesTheGap() async throws {
        let url = dir.appendingPathComponent("t-pause.mov")
        let w = try RecordingWriter(url: url, width: 64, height: 48, fps: 10)
        let wall0: Int64 = 1_765_000_000_000
        w.append(frame(200), pts: pts(0), wallMs: wall0, blank: nil)
        w.blankNow(pts: pts(300), wallMs: wall0 + 300, reason: "handoff")  // no new frame needed
        w.append(frame(210), pts: pts(400), wallMs: wall0 + 400, blank: "handoff")
        w.closeGap(at: wall0 + 1000)
        w.append(frame(150), pts: pts(1100), wallMs: wall0 + 1100, blank: nil)
        let finished = await w.finish(endPTS: pts(1500), endWallMs: wall0 + 1500)
        XCTAssertTrue(finished)
        XCTAssertEqual(w.gaps.map(\.reason), ["handoff"])
        XCTAssertEqual(w.gaps.first?.fromMS, Int(wall0 + 300))
        XCTAssertEqual(w.gaps.first?.toMS, Int(wall0 + 1000))
        let paused = try await luma(url, atMs: 600)
        XCTAssertLessThan(paused, 5)
    }

    func testOutOfOrderFramesAreIgnored() async throws {
        let url = dir.appendingPathComponent("t-order.mov")
        let w = try RecordingWriter(url: url, width: 64, height: 48, fps: 10)
        w.append(frame(10), pts: pts(100), wallMs: 100, blank: nil)
        w.append(frame(10), pts: pts(50), wallMs: 50, blank: nil)
        w.append(frame(10), pts: pts(100), wallMs: 100, blank: nil)
        XCTAssertEqual(w.frames, 1)
        let finished = await w.finish(endPTS: pts(500), endWallMs: 500)
        XCTAssertTrue(finished)
    }

    func testNoFrameMeansNoFile() async throws {
        let url = dir.appendingPathComponent("t-empty.mov")
        let w = try RecordingWriter(url: url, width: 64, height: 48, fps: 10)
        let ok = await w.finish(endPTS: pts(500), endWallMs: 500)
        XCTAssertFalse(ok)
        XCTAssertNil(w.startedMs)
    }

    func testClockMapsHostTimeToWallTime() {
        let now = CMTime(value: 50_000, timescale: 1000)  // host 50 s
        let pts = CMTime(value: 49_750, timescale: 1000)  // composed 250 ms ago
        XCTAssertEqual(RecordingClock.wallMs(pts: pts, hostNow: now, wallNowMs: 1_000_000), 999_750)
    }

    func testRecordingPathRules() throws {
        let ok = dir.appendingPathComponent("t-1.mov").path
        XCTAssertNotNil(RecordingPath.validate(ok))
        XCTAssertNil(RecordingPath.validate("relative/recordings/t.mov"))
        XCTAssertNil(RecordingPath.validate(dir.deletingLastPathComponent().appendingPathComponent("t.mov").path))
        XCTAssertNil(RecordingPath.validate(dir.appendingPathComponent("t.mp4").path))
        XCTAssertNil(RecordingPath.validate(dir.path + "/../recordings/t.mov"))
        FileManager.default.createFile(atPath: ok, contents: Data())
        XCTAssertNil(RecordingPath.validate(ok), "never overwrite a file")
        XCTAssertEqual(
            RecordingPath.sidecar(for: URL(fileURLWithPath: "/x/recordings/t-1.mov")).path, "/x/recordings/t-1.json")
    }

    func testResponderRefusesABadPathWithoutRecording() async throws {
        let responder = RecorderResponder(log: Log(category: "rec"))
        let status = await responder.apply(
            RecordControl(
                action: .start, bundleID: nil, fps: nil, maxSeconds: nil, maxWidth: nil, path: "/tmp/evil.mov",
                reason: nil, runID: "t-x"))
        XCTAssertEqual(status.state, .failed)
        let stop = await responder.apply(
            RecordControl(
                action: .stop, bundleID: nil, fps: nil, maxSeconds: nil, maxWidth: nil, path: nil, reason: nil,
                runID: "t-x"))
        XCTAssertEqual(stop.state, .failed)
    }
}
