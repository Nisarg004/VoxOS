import AVFoundation
import CoreMedia
import CoreVideo
import Foundation
import VoxCore

/// Writes the run recorder's frames into a movie (PRD §8, ADR-0019) and keeps the clock that ties the video to
/// the run's timeline: video offset 0 is the first frame, and `startedMs` is that frame's wall-clock time, so the
/// screen at wall time W is at offset W - startedMs. Frames carry their own presentation times (host clock), so
/// a quiet screen (no new frames) or a dropped frame never shifts later ones.
///
/// Blanking: while `blank` is given (secure input, a handoff), the real frames are dropped and one black frame
/// marks the start of the gap; the gap's span is kept for the replay ("not recorded: …").
///
/// Not thread-safe: use it from one serial queue.
public final class RecordingWriter {
    public let url: URL
    public let width: Int
    public let height: Int
    public private(set) var startedMs: Int64?
    public private(set) var lastMs: Int64?
    public private(set) var frames = 0
    public private(set) var dropped = 0
    public private(set) var gaps: [RecordGap] = []
    private var openGap: (from: Int64, reason: String)?
    private var lastPTS: CMTime?
    private let writer: AVAssetWriter
    private let input: AVAssetWriterInput
    private let adaptor: AVAssetWriterInputPixelBufferAdaptor
    private var black: CVPixelBuffer?

    public init(url: URL, width: Int, height: Int, fps: Int) throws {
        self.url = url
        // H.264 wants even dimensions.
        self.width = width & ~1
        self.height = height & ~1
        writer = try AVAssetWriter(outputURL: url, fileType: .mov)
        let bitrate = max(1_000_000, Int(Double(self.width * self.height) * 0.15 * Double(max(fps, 1))))
        input = AVAssetWriterInput(
            mediaType: .video,
            outputSettings: [
                AVVideoCodecKey: AVVideoCodecType.h264,
                AVVideoWidthKey: self.width,
                AVVideoHeightKey: self.height,
                AVVideoCompressionPropertiesKey: [
                    AVVideoAverageBitRateKey: bitrate,
                    AVVideoMaxKeyFrameIntervalKey: max(fps, 1) * 2,  // a key frame every 2 s: cheap seeking
                    AVVideoAllowFrameReorderingKey: false,
                ],
            ])
        input.expectsMediaDataInRealTime = true
        adaptor = AVAssetWriterInputPixelBufferAdaptor(
            assetWriterInput: input,
            sourcePixelBufferAttributes: [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
                kCVPixelBufferWidthKey as String: self.width,
                kCVPixelBufferHeightKey as String: self.height,
            ])
        guard writer.canAdd(input) else { throw VisionError("record.writer", "can't add the video input") }
        writer.add(input)
        guard writer.startWriting() else {
            throw VisionError("record.writer", writer.error?.localizedDescription ?? "can't start writing")
        }
    }

    public var isRecording: Bool { writer.status == .writing }

    /// One frame. `wallMs` is its wall-clock time (see `RecordingClock`); `blank` = why it must not be kept.
    public func append(_ pixels: CVPixelBuffer, pts: CMTime, wallMs: Int64, blank: String?) {
        guard writer.status == .writing else { return }
        if let last = lastPTS, CMTimeCompare(pts, last) <= 0 { return }  // never out of order
        if startedMs == nil {
            writer.startSession(atSourceTime: pts)
            startedMs = wallMs
        }
        if let reason = blank {
            // One gap per blank span; if a pause also has secure input, the first reason names it.
            if openGap == nil {
                openGap = (wallMs, reason)
                if let b = blackBuffer() { write(b, pts: pts, wallMs: wallMs) }
            }
            return
        }
        closeGap(at: wallMs)
        write(pixels, pts: pts, wallMs: wallMs)
    }

    /// Start a blank span now (pause), even when the screen sends no new frame.
    public func blankNow(pts: CMTime, wallMs: Int64, reason: String) {
        guard writer.status == .writing, startedMs != nil, openGap == nil else { return }
        if let last = lastPTS, CMTimeCompare(pts, last) <= 0 { return }
        openGap = (wallMs, reason)
        if let b = blackBuffer() { write(b, pts: pts, wallMs: wallMs) }
    }

    /// End the blank span now (resume). The next real frame shows the screen again.
    public func closeGap(at wallMs: Int64) {
        if let open = openGap {
            gaps.append(RecordGap(fromMS: Int(open.from), reason: open.reason, toMS: Int(max(wallMs, open.from))))
            openGap = nil
        }
    }

    /// Finish the file. The video lasts until `endPTS` (the last frame is held), so the whole run is covered.
    public func finish(endPTS: CMTime, endWallMs: Int64) async -> Bool {
        guard writer.status == .writing else { return false }
        closeGap(at: endWallMs)
        input.markAsFinished()
        if startedMs != nil {
            if let last = lastPTS, CMTimeCompare(endPTS, last) > 0 {
                writer.endSession(atSourceTime: endPTS)
                lastMs = endWallMs
            }
            await writer.finishWriting()
        } else {
            writer.cancelWriting()  // no frame at all: no file
        }
        return writer.status == .completed
    }

    public var error: String? { writer.error?.localizedDescription }

    private func write(_ pixels: CVPixelBuffer, pts: CMTime, wallMs: Int64) {
        guard input.isReadyForMoreMediaData else {
            dropped += 1
            return
        }
        if adaptor.append(pixels, withPresentationTime: pts) {
            frames += 1
            lastPTS = pts
            lastMs = wallMs
        } else {
            dropped += 1
        }
    }

    private func blackBuffer() -> CVPixelBuffer? {
        if let black { return black }
        var buffer: CVPixelBuffer?
        let attrs: [String: Any] = [kCVPixelBufferIOSurfacePropertiesKey as String: [:]]
        guard
            CVPixelBufferCreate(
                kCFAllocatorDefault, width, height, kCVPixelFormatType_32BGRA, attrs as CFDictionary, &buffer)
                == kCVReturnSuccess, let buffer
        else { return nil }
        CVPixelBufferLockBaseAddress(buffer, [])
        if let base = CVPixelBufferGetBaseAddress(buffer) {
            memset(base, 0, CVPixelBufferGetBytesPerRow(buffer) * height)
        }
        CVPixelBufferUnlockBaseAddress(buffer, [])
        black = buffer
        return buffer
    }
}

/// Host-clock presentation times → wall-clock ms. ScreenCaptureKit stamps each frame with the host time it was
/// composed at; the wall time is "now" minus how long ago that was.
public enum RecordingClock {
    public static func hostNow() -> CMTime { CMClockGetTime(CMClockGetHostTimeClock()) }

    public static func wallNowMs() -> Int64 { Int64((Date().timeIntervalSince1970 * 1000).rounded()) }

    public static func wallMs(pts: CMTime, hostNow: CMTime, wallNowMs: Int64) -> Int64 {
        let ago = CMTimeGetSeconds(CMTimeSubtract(hostNow, pts))
        return wallNowMs - Int64((ago * 1000).rounded())
    }

    public static func wallMs(pts: CMTime) -> Int64 {
        wallMs(pts: pts, hostNow: hostNow(), wallNowMs: wallNowMs())
    }
}

/// Where the brain may ask the recorder to write: an absolute .mov path inside a folder named `recordings` that
/// doesn't exist yet. Anything else is refused (a recording never overwrites a file).
public enum RecordingPath {
    public static func validate(_ path: String) -> URL? {
        guard path.hasPrefix("/"), !path.contains("/../"), !path.hasSuffix("/..") else { return nil }
        let url = URL(fileURLWithPath: path).standardizedFileURL
        guard url.pathExtension == "mov", url.deletingLastPathComponent().lastPathComponent == "recordings",
            !FileManager.default.fileExists(atPath: url.path)
        else { return nil }
        return url
    }

    public static func sidecar(for movie: URL) -> URL { movie.deletingPathExtension().appendingPathExtension("json") }
}
