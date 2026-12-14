import AVFoundation
import CoreGraphics
import Foundation
import VoxCore

/// Reads a run recording back the way the replay player does (AVFoundation, seeking to a time) and OCRs the
/// frames: the replay sync check (ADR-0019) compares what the video shows at an offset with what the bench
/// recorded at that wall-clock time.
public enum ReplayFrames {
    public struct Frame: Codable, Sendable {
        public let offsetMs: Int
        /// The decoded frame's own time (the frame shown at offsetMs: the last one at or before it).
        public let actualMs: Int
        public let texts: [VoxCore.OcrText]
        /// Mean luminance 0…255 of the (cropped) frame: a blanked span is ~0.
        public let luma: Double

        enum CodingKeys: String, CodingKey {
            case offsetMs = "offset_ms"
            case actualMs = "actual_ms"
            case texts
            case luma
        }
    }

    /// `display` = the recorded display in global points (sidecar `display_frame`); `crop` (global points)
    /// limits OCR to a region, e.g. the bench window. Text boxes come back in global points.
    public static func read(
        movie: URL, offsetsMs: [Int], display: CGRect, crop: CGRect? = nil, languages: [String] = ["en-US"]
    ) async throws -> [Frame] {
        let asset = AVURLAsset(url: movie)
        let generator = AVAssetImageGenerator(asset: asset)
        generator.requestedTimeToleranceBefore = .zero
        generator.requestedTimeToleranceAfter = .zero
        generator.appliesPreferredTrackTransform = true
        // Like the player: a time past the end shows the last frame (AVFoundation refuses times outside the movie).
        let duration = try await durationMs(movie: movie)
        var out: [Frame] = []
        for offset in offsetsMs {
            let at = min(max(offset, 0), max(duration - 1, 0))
            let (image, actual) = try await generator.image(at: CMTime(value: CMTimeValue(at), timescale: 1000))
            var region = display
            var picture = image
            if let crop {
                let sx = CGFloat(image.width) / display.width
                let sy = CGFloat(image.height) / display.height
                let px = CGRect(
                    x: (crop.minX - display.minX) * sx, y: (crop.minY - display.minY) * sy,
                    width: crop.width * sx, height: crop.height * sy
                ).integral.intersection(CGRect(x: 0, y: 0, width: image.width, height: image.height))
                if !px.isNull, let cut = image.cropping(to: px) {
                    picture = cut
                    region = CGRect(
                        x: display.minX + px.minX / sx, y: display.minY + px.minY / sy, width: px.width / sx,
                        height: px.height / sy)
                }
            }
            let texts = try WindowVision.ocr(picture, languages: languages, frame: region)
            let thumb = WindowVision.thumbnail(picture, size: 16)
            let luma = Double(thumb.reduce(0) { $0 + Int($1) }) / Double(max(thumb.count, 1))
            out.append(
                Frame(
                    offsetMs: offset, actualMs: Int((CMTimeGetSeconds(actual) * 1000).rounded()), texts: texts,
                    luma: luma))
        }
        return out
    }

    /// Duration of the movie in ms (what the player's scrubber spans).
    public static func durationMs(movie: URL) async throws -> Int {
        let d = try await AVURLAsset(url: movie).load(.duration)
        return Int((CMTimeGetSeconds(d) * 1000).rounded())
    }
}
