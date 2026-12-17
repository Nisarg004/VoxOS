import AppKit
import CoreGraphics
import CryptoKit
import Foundation
@preconcurrency import ScreenCaptureKit
import Vision
import VoxCore

/// Vision tier eyes (PRD §4.2 / §4.3 T4, ADR-0015): a ScreenCaptureKit screenshot of the target app's frontmost
/// window (one window, so VoxOS's own overlays are never in it) and on-device OCR (Apple Vision).
public struct VisionSnapshot: Sendable {
    public let result: VoxCore.VisionResult
    public let image: CGImage
    public let windowFrame: CGRect
    public let pid: pid_t
    public let windowID: CGWindowID
}

public struct VisionError: Error, Sendable {
    public let code: String
    public let message: String
    public init(_ code: String, _ message: String) {
        self.code = code
        self.message = message
    }
}

/// The last captures, so an action can name the one it was decided on (state hash) and be checked against it.
public final class VisionStore: @unchecked Sendable {
    private let lock = NSLock()
    private var entries: [(hash: String, snapshot: VisionSnapshot)] = []
    private let capacity: Int

    public init(capacity: Int = 8) { self.capacity = capacity }

    public func put(_ s: VisionSnapshot) {
        lock.lock()
        defer { lock.unlock() }
        entries.removeAll { $0.hash == s.result.stateHash }
        entries.append((s.result.stateHash, s))
        if entries.count > capacity { entries.removeFirst(entries.count - capacity) }
    }

    public func get(_ hash: String) -> VisionSnapshot? {
        lock.lock()
        defer { lock.unlock() }
        return entries.last { $0.hash == hash }?.snapshot
    }
}

public enum WindowVision {
    public static let ownBundleID = "com.voxos.app"

    /// The target app's frontmost normal window (layer 0, on screen), front-to-back order from the window server.
    public static func frontWindow(pid: pid_t) -> (id: CGWindowID, frame: CGRect, title: String?)? {
        guard
            let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]]
        else { return nil }
        for w in list {
            guard (w[kCGWindowOwnerPID as String] as? Int).map(pid_t.init) == pid,
                (w[kCGWindowLayer as String] as? Int) == 0,
                let bounds = w[kCGWindowBounds as String] as? NSDictionary,
                let rect = CGRect(dictionaryRepresentation: bounds as CFDictionary),
                rect.width > 50, rect.height > 50,
                let id = w[kCGWindowNumber as String] as? Int
            else { continue }
            return (CGWindowID(id), rect, w[kCGWindowName as String] as? String)
        }
        return nil
    }

    /// The app that would get a click at `point` (global points): the Accessibility hit test, which follows the
    /// window server's own routing (S12: the Dock keeps a transparent full-screen window above everything, so a
    /// plain window-list check always "found" it). When the hit is VoxOS itself (a non-activating overlay that
    /// ignores the mouse), fall back to the topmost normal (layer 0) window that isn't ours.
    public static func ownerAt(_ point: CGPoint, ownPID: pid_t) -> pid_t? {
        var element: AXUIElement?
        let system = AXUIElementCreateSystemWide()
        if AXUIElementCopyElementAtPosition(system, Float(point.x), Float(point.y), &element) == .success,
            let element
        {
            var pid: pid_t = 0
            if AXUIElementGetPid(element, &pid) == .success, pid != ownPID { return pid }
        }
        guard
            let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]]
        else { return nil }
        for w in list {
            guard (w[kCGWindowLayer as String] as? Int) == 0,
                let owner = (w[kCGWindowOwnerPID as String] as? Int).map(pid_t.init), owner != ownPID,
                let bounds = w[kCGWindowBounds as String] as? NSDictionary,
                let rect = CGRect(dictionaryRepresentation: bounds as CFDictionary), rect.contains(point)
            else { continue }
            return owner
        }
        return nil
    }

    public static func capture(_ request: VisionRequest) async throws -> VisionSnapshot {
        guard request.bundleID != ownBundleID else {
            throw VisionError("vision.own_app", "VoxOS never captures its own windows")
        }
        guard CGPreflightScreenCaptureAccess() else {
            throw VisionError("vision.permission_missing", "Screen Recording permission is needed for the vision tier")
        }
        guard
            let app = NSRunningApplication.runningApplications(withBundleIdentifier: request.bundleID)
                .first(where: { !$0.isTerminated })
        else { throw VisionError("vision.no_app", "\(request.bundleID) is not running") }
        let pid = app.processIdentifier
        guard let front = frontWindow(pid: pid) else {
            throw VisionError("vision.no_window", "\(request.bundleID) has no window on screen")
        }
        let t0 = ContinuousClock.now
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        guard let window = content.windows.first(where: { $0.windowID == front.id }) else {
            throw VisionError("vision.no_window", "window \(front.id) is not capturable")
        }
        let scale = await MainActor.run { Screens.scale(containing: front.frame) }
        let config = SCStreamConfiguration()
        config.width = Int(front.frame.width * scale)
        config.height = Int(front.frame.height * scale)
        config.showsCursor = false
        let raw = try await SCScreenshotManager.captureImage(
            contentFilter: SCContentFilter(desktopIndependentWindow: window), configuration: config)
        // Password fields are blacked out before OCR, hashing or encoding (ADR-0030): nothing below sees them.
        guard AXIsProcessTrusted() else {
            throw VisionError("vision.permission_missing", "Accessibility is needed to find password fields to hide")
        }
        let secure = SecureMask.find(pid: pid)
        if secure.focusedUnknown {
            throw VisionError("vision.secure_focus", "a password field has focus and can't be located: no frame made")
        }
        let rects = SecureMask.pixelRects(
            secure.frames, windowFrame: front.frame, imageWidth: raw.width, imageHeight: raw.height)
        guard let image = SecureMask.apply(raw, pixelRects: rects) else {
            throw VisionError("vision.secure_mask", "couldn't hide the password fields: no frame made")
        }
        let captureMs = (ContinuousClock.now - t0).milliseconds

        var texts: [VoxCore.OcrText] = []
        var ocrMs: Double?
        if request.ocr {
            let t1 = ContinuousClock.now
            texts = try ocr(image, languages: request.languages, frame: front.frame)
            ocrMs = (ContinuousClock.now - t1).milliseconds
        }
        var encoded: VoxCore.VisionImage?
        var encodeMs: Double?
        if request.includeImage {
            let t2 = ContinuousClock.now
            encoded = jpeg(image, maxWidth: request.maxImageWidth, frame: front.frame)
            encodeMs = (ContinuousClock.now - t2).milliseconds
        }
        let hash = stateHash(windowID: front.id, frame: front.frame, image: image)
        let result = VoxCore.VisionResult(
            bundleID: request.bundleID, image: encoded, ocr: texts, pid: Int(pid), stateHash: hash,
            stats: VoxCore.VisionStats(captureMS: captureMs, encodeMS: encodeMs, ocrMS: ocrMs),
            timestamp: Int(Date().timeIntervalSince1970 * 1000), windowFrame: Rect(cgRect: front.frame),
            windowTitle: front.title)
        return VisionSnapshot(result: result, image: image, windowFrame: front.frame, pid: pid, windowID: front.id)
    }

    /// Text boxes in global points (Vision's boxes are normalized, origin bottom-left).
    static func ocr(_ image: CGImage, languages: [String], frame: CGRect) throws -> [VoxCore.OcrText] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = languages
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: image).perform([request])
        return (request.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            let b = obs.boundingBox
            let r = CGRect(
                x: frame.minX + b.minX * frame.width, y: frame.minY + (1 - b.maxY) * frame.height,
                width: b.width * frame.width, height: b.height * frame.height)
            return VoxCore.OcrText(confidence: Double(top.confidence), frame: Rect(cgRect: r), text: top.string)
        }
    }

    static func jpeg(_ image: CGImage, maxWidth: Int, frame: CGRect) -> VoxCore.VisionImage? {
        let width = min(image.width, maxWidth)
        let height = Int((Double(image.height) * Double(width) / Double(image.width)).rounded())
        guard
            let ctx = CGContext(
                data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
        else { return nil }
        ctx.interpolationQuality = .high
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        guard let scaled = ctx.makeImage() else { return nil }
        let rep = NSBitmapImageRep(cgImage: scaled)
        guard let data = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.75]) else { return nil }
        return VoxCore.VisionImage(
            data: data.base64EncodedString(), format: .jpeg, height: height,
            pointsPerPixel: Double(frame.width) / Double(width), width: width)
    }

    /// Window identity + frame + a 32×32 grayscale thumbnail: changes when the window's content changes.
    static func stateHash(windowID: CGWindowID, frame: CGRect, image: CGImage) -> String {
        var hasher = SHA256()
        hasher.update(
            data: Data(
                "\(windowID)|\(Int(frame.minX)),\(Int(frame.minY)),\(Int(frame.width)),\(Int(frame.height))|".utf8))
        hasher.update(data: Data(thumbnail(image, size: 32)))
        return "sha256:" + hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    /// Grayscale pixels of `image` (or of `crop`, in image pixels) scaled to size×size.
    public static func thumbnail(_ image: CGImage, size: Int, crop: CGRect? = nil) -> [UInt8] {
        let source = crop.flatMap { image.cropping(to: $0) } ?? image
        var pixels = [UInt8](repeating: 0, count: size * size)
        pixels.withUnsafeMutableBytes { buf in
            guard
                let ctx = CGContext(
                    data: buf.baseAddress, width: size, height: size, bitsPerComponent: 8, bytesPerRow: size,
                    space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)
            else { return }
            ctx.interpolationQuality = .medium
            ctx.draw(source, in: CGRect(x: 0, y: 0, width: size, height: size))
        }
        return pixels
    }

    /// Mean absolute difference (0…255) between the same region (global points) of two captures of a window.
    public static func regionDifference(
        _ a: CGImage, frameA: CGRect, _ b: CGImage, frameB: CGRect, around point: CGPoint, radius: CGFloat = 40
    ) -> Double {
        func crop(_ img: CGImage, _ frame: CGRect) -> CGRect {
            let sx = CGFloat(img.width) / frame.width
            let sy = CGFloat(img.height) / frame.height
            return CGRect(
                x: (point.x - radius - frame.minX) * sx, y: (point.y - radius - frame.minY) * sy,
                width: radius * 2 * sx, height: radius * 2 * sy
            ).integral.intersection(CGRect(x: 0, y: 0, width: img.width, height: img.height))
        }
        let ta = thumbnail(a, size: 16, crop: crop(a, frameA))
        let tb = thumbnail(b, size: 16, crop: crop(b, frameB))
        let total = zip(ta, tb).reduce(0) { $0 + abs(Int($1.0) - Int($1.1)) }
        return Double(total) / Double(ta.count)
    }
}

/// `vision.capture` with defaults filled in.
public struct VisionRequest: Sendable {
    public var bundleID: String
    public var ocr: Bool
    public var languages: [String]
    public var includeImage: Bool
    public var maxImageWidth: Int

    public init(_ r: VoxCore.VisionCapture) {
        bundleID = r.bundleID
        ocr = r.ocr ?? true
        languages = r.ocrLanguages ?? ["en-US"]
        includeImage = r.includeImage ?? false
        maxImageWidth = r.maxImageWidth ?? 1600
    }

    public init(bundleID: String, ocr: Bool = true, languages: [String] = ["en-US"], includeImage: Bool = false) {
        self.bundleID = bundleID
        self.ocr = ocr
        self.languages = languages
        self.includeImage = includeImage
        maxImageWidth = 1600
    }
}
