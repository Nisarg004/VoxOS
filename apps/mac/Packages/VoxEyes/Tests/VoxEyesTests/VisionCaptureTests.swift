import AppKit
import CoreGraphics
import XCTest

@testable import VoxCore
@testable import VoxEyes

/// Vision tier (T4, ADR-0015) pieces that need no Screen Recording permission: OCR box → global points, the
/// pixel freshness check, the state hash.
final class VisionCaptureTests: XCTestCase {
    /// A white 800×400 image (2 px per point of a 400×200 pt window) with `text` drawn at `at` (points, top-left).
    func image(text: String, at: CGPoint, size: CGSize = CGSize(width: 800, height: 400)) -> CGImage {
        let ctx = CGContext(
            data: nil, width: Int(size.width), height: Int(size.height), bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(origin: .zero, size: size))
        let ns = NSGraphicsContext(cgContext: ctx, flipped: false)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = ns
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.boldSystemFont(ofSize: 48), .foregroundColor: NSColor.black,
        ]
        // AppKit draws bottom-up: convert the top-left point (in points) to pixels from the bottom.
        let s = NSAttributedString(string: text, attributes: attrs)
        let h = s.size().height
        s.draw(at: CGPoint(x: at.x * 2, y: size.height - at.y * 2 - h))
        NSGraphicsContext.restoreGraphicsState()
        return ctx.makeImage()!
    }

    func testOCRBoxesAreInGlobalPoints() throws {
        let window = CGRect(x: 100, y: 50, width: 400, height: 200)
        let img = image(text: "Approve", at: CGPoint(x: 60, y: 80))
        let texts = try WindowVision.ocr(img, languages: ["en-US"], frame: window)
        let approve = try XCTUnwrap(texts.first { $0.text == "Approve" }, "\(texts.map(\.text))")
        // Drawn at (60, 80) pt inside the window → about (160, 130) globally.
        XCTAssertEqual(approve.frame.x, 160, accuracy: 8)
        XCTAssertEqual(approve.frame.y, 130, accuracy: 10)
        XCTAssertGreaterThan(approve.frame.w, 60)
    }

    func testRegionDifferenceSeesOnlyChangesNearThePoint() {
        let frame = CGRect(x: 0, y: 0, width: 400, height: 200)
        let a = image(text: "Approve", at: CGPoint(x: 20, y: 20))
        let same = image(text: "Approve", at: CGPoint(x: 20, y: 20))
        let elsewhere = image(text: "Approve        X", at: CGPoint(x: 20, y: 20))
        let moved = image(text: "Approve", at: CGPoint(x: 220, y: 120))
        let p = CGPoint(x: 60, y: 35)
        XCTAssertEqual(WindowVision.regionDifference(a, frameA: frame, same, frameB: frame, around: p), 0)
        XCTAssertLessThanOrEqual(
            WindowVision.regionDifference(a, frameA: frame, elsewhere, frameB: frame, around: p),
            ActionExecutorThreshold.stale)
        XCTAssertGreaterThan(
            WindowVision.regionDifference(a, frameA: frame, moved, frameB: frame, around: p),
            ActionExecutorThreshold.stale, "the button left the point: stale")
    }

    func testStateHashFollowsContent() {
        let frame = CGRect(x: 0, y: 0, width: 400, height: 200)
        let a = WindowVision.stateHash(windowID: 7, frame: frame, image: image(text: "Hold", at: CGPoint(x: 20, y: 20)))
        let b = WindowVision.stateHash(windowID: 7, frame: frame, image: image(text: "Hold", at: CGPoint(x: 20, y: 20)))
        let c = WindowVision.stateHash(
            windowID: 7, frame: frame, image: image(text: "Approve", at: CGPoint(x: 20, y: 20)))
        let moved = WindowVision.stateHash(
            windowID: 7, frame: frame.offsetBy(dx: 5, dy: 0), image: image(text: "Hold", at: CGPoint(x: 20, y: 20)))
        XCTAssertEqual(a, b)
        XCTAssertNotEqual(a, c)
        XCTAssertNotEqual(a, moved)
    }

    func testNeverCapturesVoxOS() async {
        do {
            _ = try await WindowVision.capture(VisionRequest(bundleID: WindowVision.ownBundleID))
            XCTFail("captured VoxOS")
        } catch let e as VisionError {
            XCTAssertEqual(e.code, "vision.own_app")
        } catch {
            XCTFail("\(error)")
        }
    }
}

/// Mirrors `ActionExecutor.pointStaleThreshold` (VoxHands) without depending on it.
enum ActionExecutorThreshold {
    static let stale = 12.0
}
