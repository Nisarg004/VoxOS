import CoreGraphics
import XCTest

@testable import VoxEyes

/// Password fields blacked out of vision frames (ADR-0030): geometry and pixels, no screen needed.
final class SecureMaskTests: XCTestCase {
    func testFrameMovesIntoTheImageWithScaleAndPad() {
        // A 200×100 pt window at (100, 50) captured at 2× = 400×200 px.
        let rects = SecureMask.pixelRects(
            [CGRect(x: 120, y: 60, width: 50, height: 20)], windowFrame: CGRect(x: 100, y: 50, width: 200, height: 100),
            imageWidth: 400, imageHeight: 200, pad: 3)
        XCTAssertEqual(rects, [CGRect(x: 34, y: 14, width: 112, height: 52)])
    }

    func testFramesOutsideTheWindowAreDroppedAndEdgesClipped() {
        let window = CGRect(x: 0, y: 0, width: 100, height: 100)
        XCTAssertEqual(
            SecureMask.pixelRects(
                [CGRect(x: 500, y: 500, width: 10, height: 10)], windowFrame: window, imageWidth: 100, imageHeight: 100),
            [])
        XCTAssertEqual(
            SecureMask.pixelRects(
                [CGRect(x: 90, y: -5, width: 30, height: 10)], windowFrame: window, imageWidth: 100, imageHeight: 100,
                pad: 0),
            [CGRect(x: 90, y: 0, width: 10, height: 5)])
    }

    func testApplyBlacksOutExactlyTheRect() throws {
        let image = try XCTUnwrap(Self.solid(width: 40, height: 20, gray: 255))
        // Top-left rect: x 10..20, y 0..5 (the top rows of the image).
        let masked = try XCTUnwrap(SecureMask.apply(image, pixelRects: [CGRect(x: 10, y: 0, width: 10, height: 5)]))
        let px = Self.pixels(masked)
        func at(_ x: Int, _ y: Int) -> UInt8 { px[(y * 40 + x) * 4] }  // red channel, top-left origin
        XCTAssertEqual(at(15, 2), 0, "inside the rect: black")
        XCTAssertEqual(at(15, 10), 255, "below it: untouched")
        XCTAssertEqual(at(5, 2), 255, "left of it: untouched")
    }

    func testAFocusedPasswordFieldWithNoFrameRefusesTheFrame() {
        XCTAssertNotNil(SecureMask.refusal(SecureMask.Found(frames: [], focusedUnknown: true)))
        XCTAssertNil(
            SecureMask.refusal(
                SecureMask.Found(frames: [CGRect(x: 0, y: 0, width: 9, height: 9)], focusedUnknown: false)))
    }

    func testNoRectsKeepsTheImage() throws {
        let image = try XCTUnwrap(Self.solid(width: 4, height: 4, gray: 128))
        XCTAssertTrue(SecureMask.apply(image, pixelRects: []) === image)
    }

    func testCollectFindsNestedSecureFieldsOnce() {
        func node(_ role: String, _ frame: CGRect?, _ children: [AXNode] = []) -> AXNode {
            var n = AXNode(role: role)
            n.frame = frame
            n.children = children
            return n
        }
        let f = CGRect(x: 1, y: 2, width: 30, height: 10)
        let tree = node(
            "AXWindow", nil,
            [
                node(
                    "AXGroup", nil,
                    [node("AXSecureTextField", f), node("AXTextField", CGRect(x: 0, y: 0, width: 5, height: 5))])
            ])
        var frames = [f]  // already found as the focused element
        SecureMask.collect(tree, into: &frames)
        XCTAssertEqual(frames, [f])
    }

    static func solid(width: Int, height: Int, gray: UInt8) -> CGImage? {
        let ctx = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        let v = CGFloat(gray) / 255
        ctx?.setFillColor(CGColor(red: v, green: v, blue: v, alpha: 1))
        ctx?.fill(CGRect(x: 0, y: 0, width: width, height: height))
        return ctx?.makeImage()
    }

    /// RGBA bytes, top-left origin.
    static func pixels(_ image: CGImage) -> [UInt8] {
        var buf = [UInt8](repeating: 0, count: image.width * image.height * 4)
        let ctx = CGContext(
            data: &buf, width: image.width, height: image.height, bitsPerComponent: 8, bytesPerRow: image.width * 4,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        ctx?.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        return buf
    }
}
