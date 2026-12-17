import ApplicationServices
import CoreGraphics
import Foundation

/// Password fields blacked out of vision frames before anything reads or sends them (ADR-0030, MIGRATE A8).
///
/// The vision tier (T4) OCRs the captured window on the Mac and may send it to a cloud VLM. AX already withholds
/// secure *values*; this covers the *pixels*. Rules:
/// - **The focused element fails closed.** If it is a secure text field and its frame can't be read, no frame is
///   made at all (`vision.secure_focus`).
/// - Every other secure field the AX walk finds is blacked out (best effort: a walk cut short by its budget can
///   miss one; the focused one is always checked).
public enum SecureMask {
    public struct Found: Equatable, Sendable {
        /// Secure text fields in global top-left points.
        public var frames: [CGRect]
        /// The focused element is a secure field whose frame is unknown: the caller must not use the frame.
        public var focusedUnknown: Bool
    }

    /// Secure text fields of the app `pid` (its windows and its focused element).
    public static func find(pid: pid_t, reader: AXReader = AXReader()) -> Found {
        let app = AXUIElementCreateApplication(pid)
        var frames: [CGRect] = []
        var focusedUnknown = false
        if let focused = reader.element(app, kAXFocusedUIElementAttribute) {
            let (node, _) = reader.read(focused)
            if node.isSecure {
                if let f = node.frame, f.width > 0, f.height > 0 { frames.append(f) } else { focusedUnknown = true }
            }
        }
        let walk = reader.walk(app, budget: WalkBudget(maxNodes: 3000, maxDepth: 40, maxTime: .milliseconds(400)))
        collect(walk.root, into: &frames)
        return Found(frames: frames, focusedUnknown: focusedUnknown)
    }

    /// Nil when a frame may be made from what `find` returned; else why not (fail closed, ADR-0030).
    public static func refusal(_ found: Found) -> String? {
        found.focusedUnknown ? "a password field has focus and can't be located: no frame made" : nil
    }

    static func collect(_ node: AXNode, into frames: inout [CGRect]) {
        if node.isSecure, let f = node.frame, f.width > 0, f.height > 0, !frames.contains(f) { frames.append(f) }
        for c in node.children { collect(c, into: &frames) }
    }

    /// The rectangles to fill, in image pixels with a top-left origin: each secure frame (global points) moved
    /// into the window's image, padded by `pad` points, clipped to the image. Pure.
    public static func pixelRects(
        _ frames: [CGRect], windowFrame: CGRect, imageWidth: Int, imageHeight: Int, pad: CGFloat = 3
    ) -> [CGRect] {
        guard windowFrame.width > 0, imageWidth > 0, imageHeight > 0 else { return [] }
        let scale = CGFloat(imageWidth) / windowFrame.width
        let bounds = CGRect(x: 0, y: 0, width: imageWidth, height: imageHeight)
        return frames.compactMap { f in
            let r = f.insetBy(dx: -pad, dy: -pad)
            let px = CGRect(
                x: (r.minX - windowFrame.minX) * scale, y: (r.minY - windowFrame.minY) * scale,
                width: r.width * scale, height: r.height * scale
            ).intersection(bounds)
            return px.isNull || px.isEmpty ? nil : px.integral
        }
    }

    /// `image` with the given top-left pixel rectangles filled black. Returns the image unchanged when there is
    /// nothing to fill; nil only if drawing failed (callers then refuse the frame).
    public static func apply(_ image: CGImage, pixelRects rects: [CGRect]) -> CGImage? {
        guard !rects.isEmpty else { return image }
        let w = image.width
        let h = image.height
        guard
            let ctx = CGContext(
                data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return nil }
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
        ctx.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))
        for r in rects {
            // CGContext's origin is bottom-left.
            ctx.fill(CGRect(x: r.minX, y: CGFloat(h) - r.maxY, width: r.width, height: r.height))
        }
        return ctx.makeImage()
    }
}
