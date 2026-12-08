import CoreGraphics
import XCTest

@testable import VoxCore
@testable import VoxEyes
@testable import VoxHands

/// Teach recorder logic (ADR-0016) on synthetic trees: hit tests, after-state diffs, key meanings.
final class TeachLogicTests: XCTestCase {
    static let window = CGRect(x: 0, y: 0, width: 600, height: 400)

    static func node(
        _ role: String, title: String? = nil, value: String? = nil, id: String? = nil, subrole: String? = nil,
        focused: Bool = false, frame: CGRect, children: [AXNode] = []
    ) -> AXNode {
        AXNode(
            role: role, subrole: subrole, title: title, label: nil, value: value, identifier: id, enabled: true,
            focused: focused, frame: frame, children: children)
    }

    static func flat(saved: Bool = false, name: String = "", focusName: Bool = false) -> [FlatNode] {
        var children = [
            node(
                "AXButton", title: "Save", id: "form_save", frame: CGRect(x: 10, y: 10, width: 80, height: 24),
                children: [node("AXStaticText", value: "Save", frame: CGRect(x: 20, y: 14, width: 40, height: 16))]),
            node(
                "AXTextField", value: name, id: "form_name", focused: focusName,
                frame: CGRect(x: 10, y: 50, width: 200, height: 24)),
            node(
                "AXTextField", value: "secret", id: "pw", subrole: "AXSecureTextField",
                frame: CGRect(x: 10, y: 90, width: 200, height: 24)),
        ]
        if saved {
            children.append(
                node(
                    "AXStaticText", value: "Saved: \(name)", id: "summary",
                    frame: CGRect(x: 10, y: 130, width: 200, height: 20)))
        }
        var f = Flattener.flatten(
            node("AXWindow", title: "Bench", frame: window, children: children), rootPath: "AXWindow", screens: [])
        Compressor.compress(&f)
        NearbyText.fill(&f)
        return f
    }

    func testHitPrefersTheActionableElementOverItsLabel() throws {
        let f = Self.flat()
        let i = try XCTUnwrap(TeachLogic.hit(CGPoint(x: 30, y: 20), in: f))
        XCTAssertEqual(f[i].identifier, "form_save")
        XCTAssertNil(TeachLogic.hit(CGPoint(x: 900, y: 900), in: f))
    }

    func testSecureValuesNeverLeave() throws {
        let f = Self.flat()
        let i = try XCTUnwrap(TeachLogic.hit(CGPoint(x: 50, y: 100), in: f))
        XCTAssertTrue(f[i].node.isSecure)
        XCTAssertNil(TeachLogic.value(f[i]))
        let a = TeachLogic.after(
            before: f, after: f, target: f[i], stateHash: "h", windowTitle: "Bench", settle: "settled")
        XCTAssertNil(a.targetValue)
        XCTAssertFalse((a.appearedText ?? []).contains("secret"))
    }

    func testAfterReportsAppearedElementsTextsAndTheTargetValue() throws {
        let before = Self.flat(name: "Kiran")
        let after = Self.flat(saved: true, name: "Kiran")
        let save = try XCTUnwrap(before.first { $0.identifier == "form_save" })
        let a = TeachLogic.after(
            before: before, after: after, target: save, stateHash: "h2", windowTitle: "Bench", settle: "settled")
        XCTAssertEqual(a.appeared?.first?.identifier, "summary")
        XCTAssertEqual(a.appearedText, ["Saved: Kiran"])
        XCTAssertEqual(a.targetPresent, true)
        let name = try XCTUnwrap(before.first { $0.identifier == "form_name" })
        let b = TeachLogic.after(
            before: before, after: Self.flat(name: "Kiran Rao"), target: name, stateHash: nil, windowTitle: nil,
            settle: nil)
        XCTAssertEqual(b.targetValue, "Kiran Rao")
        let gone = TeachLogic.after(
            before: after, after: before, target: after.first { $0.identifier == "summary" }, stateHash: nil,
            windowTitle: nil, settle: nil)
        XCTAssertEqual(gone.targetPresent, false)
        XCTAssertEqual(gone.disappearedText, ["Saved: Kiran"])
    }

    func testTheLiveHitChainBeatsGeometry() throws {
        let f = Self.flat()
        // A stale overlapping element would win on geometry; the live chain names the real one.
        let chain = [
            TeachLogic.HitLink(role: "AXStaticText", frame: CGRect(x: 20, y: 14, width: 40, height: 16)),
            TeachLogic.HitLink(role: "AXButton", identifier: "form_save"),
        ]
        XCTAssertEqual(TeachLogic.hit(chain: chain, in: f).map { f[$0].identifier }, "form_save")
        let byFrame = [TeachLogic.HitLink(role: "AXTextField", frame: CGRect(x: 10, y: 50, width: 200, height: 24))]
        XCTAssertEqual(TeachLogic.hit(chain: byFrame, in: f).map { f[$0].identifier }, "form_name")
        XCTAssertNil(TeachLogic.hit(chain: [TeachLogic.HitLink(role: "AXButton", identifier: "gone")], in: f))
    }

    func testFocusedInput() {
        XCTAssertNil(TeachLogic.focusedInput(in: Self.flat()))
        let f = Self.flat(focusName: true)
        XCTAssertEqual(TeachLogic.focusedInput(in: f).map { f[$0].identifier }, "form_name")
    }

    func testKeyMeanings() {
        XCTAssertEqual(TeachLogic.meaning(names: ["k"], printable: true, inTextField: true), .typing)
        XCTAssertEqual(TeachLogic.meaning(names: ["shift", "k"], printable: true, inTextField: true), .typing)
        XCTAssertEqual(TeachLogic.meaning(names: ["delete"], printable: false, inTextField: true), .typing)
        XCTAssertEqual(TeachLogic.meaning(names: ["cmd", "v"], printable: true, inTextField: true), .typing)
        XCTAssertEqual(TeachLogic.meaning(names: ["tab"], printable: false, inTextField: true), .focusMove)
        XCTAssertEqual(TeachLogic.meaning(names: ["shift", "tab"], printable: false, inTextField: false), .focusMove)
        XCTAssertEqual(TeachLogic.meaning(names: ["return"], printable: false, inTextField: true), .combo(["return"]))
        XCTAssertEqual(
            TeachLogic.meaning(names: ["cmd", "s"], printable: true, inTextField: true), .combo(["cmd", "s"]))
        XCTAssertEqual(TeachLogic.meaning(names: ["cmd"], printable: false, inTextField: false), .ignore)
    }

    func testKeyNames() {
        XCTAssertEqual(TeachLogic.names(keyCode: 1, flags: .maskCommand), ["cmd", "s"])
        XCTAssertEqual(TeachLogic.names(keyCode: 36, flags: []), ["return"])
        XCTAssertEqual(TeachLogic.names(keyCode: 53, flags: []), ["escape"])
        XCTAssertNil(TeachLogic.names(keyCode: 999, flags: []))
        XCTAssertEqual(try KeyMap.parse(TeachLogic.names(keyCode: 1, flags: .maskCommand) ?? []).keyCode, 1)
    }
}
