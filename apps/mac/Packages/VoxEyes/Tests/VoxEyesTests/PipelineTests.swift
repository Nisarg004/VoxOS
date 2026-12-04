import CoreGraphics
import XCTest

@testable import VoxCore
@testable import VoxEyes

/// A synthetic window: a form with labelled fields, a scrolled list and some buttons.
enum Fixture {
    static let window = CGRect(x: 100, y: 100, width: 800, height: 600)

    static func node(
        _ role: String, title: String? = nil, label: String? = nil, value: String? = nil, id: String? = nil,
        subrole: String? = nil, enabled: Bool = true, focused: Bool = false, frame: CGRect,
        children: [AXNode] = []
    ) -> AXNode {
        AXNode(
            role: role, subrole: subrole, title: title, label: label, value: value, identifier: id, enabled: enabled,
            focused: focused, frame: frame, children: children)
    }

    static func tree(nameValue: String = "", saveEnabled: Bool = true, passwordSet: Bool = false) -> AXNode {
        let rows = (0..<10).map { i in
            node(
                "AXRow", frame: CGRect(x: 120, y: 400 + CGFloat(i) * 30, width: 300, height: 30),
                children: [
                    node(
                        "AXStaticText", value: "Client \(i + 1)", id: "list_row_\(i + 1)",
                        frame: CGRect(x: 125, y: 405 + CGFloat(i) * 30, width: 200, height: 20))
                ])
        }
        return node(
            "AXWindow", title: "Bench", frame: window,
            children: [
                node("AXStaticText", value: "Name", frame: CGRect(x: 120, y: 150, width: 60, height: 20)),
                node(
                    "AXTextField", value: nameValue, id: "form_name", focused: true,
                    frame: CGRect(x: 190, y: 148, width: 200, height: 24)),
                node("AXStaticText", value: "Password", frame: CGRect(x: 120, y: 190, width: 60, height: 20)),
                node(
                    "AXTextField", value: passwordSet ? "••••" : "", id: "form_password", subrole: "AXSecureTextField",
                    frame: CGRect(x: 190, y: 188, width: 200, height: 24)),
                node("AXStaticText", value: "Period", frame: CGRect(x: 500, y: 150, width: 60, height: 20)),
                node(
                    "AXPopUpButton", value: "2026-09", id: "period",
                    frame: CGRect(x: 500, y: 175, width: 120, height: 24)),
                node(
                    "AXButton", title: "Save", id: "form_save", enabled: saveEnabled,
                    frame: CGRect(x: 780, y: 120, width: 80, height: 30)),
                node(
                    "AXButton", title: "Clear all", id: "form_clear",
                    frame: CGRect(x: 120, y: 650, width: 80, height: 30)),
                node("AXButton", title: "Export", frame: CGRect(x: 500, y: 215, width: 80, height: 30)),
                node("AXButton", title: "Hidden", frame: CGRect(x: 2000, y: 2000, width: 80, height: 30)),
                node(
                    "AXScrollArea", frame: CGRect(x: 110, y: 390, width: 320, height: 150),
                    children: [
                        node("AXOutline", frame: CGRect(x: 110, y: 390, width: 320, height: 300), children: rows)
                    ]),
            ])
    }

    static let screens = [CGRect(x: 0, y: 0, width: 1728, height: 1117)]

    static func pipeline(_ root: AXNode = tree(), goal: String?, textBearing: Bool = false, max: Int = 15)
        -> (flat: [FlatNode], out: Pruner.Output)
    {
        var flat = Flattener.flatten(root, rootPath: "AXWindow", screens: screens)
        Compressor.compress(&flat)
        NearbyText.fill(&flat)
        let out = Pruner(includeTextBearing: textBearing, maxCandidates: max).prune(flat, goal: goal, window: window)
        return (flat, out)
    }
}

final class FlattenTests: XCTestCase {
    func testPathsUseSameRoleSiblingIndices() {
        let flat = Flattener.flatten(Fixture.tree(), rootPath: "AXWindow", screens: [])
        let paths = Dictionary(flat.compactMap { n in n.node.identifier.map { ($0, n.path) } }) { a, _ in a }
        XCTAssertEqual(paths["form_name"], "AXWindow/AXTextField[0]")
        XCTAssertEqual(paths["form_password"], "AXWindow/AXTextField[1]")
        XCTAssertEqual(paths["form_save"], "AXWindow/AXButton[0]")
        XCTAssertEqual(paths["list_row_3"], "AXWindow/AXScrollArea[0]/AXOutline[0]/AXRow[2]/AXStaticText[0]")
    }

    func testInsertingAnUnrelatedSiblingKeepsPaths() {
        var root = Fixture.tree()
        root.children.insert(
            Fixture.node("AXImage", label: "logo", frame: CGRect(x: 0, y: 0, width: 10, height: 10)), at: 0)
        let flat = Flattener.flatten(root, rootPath: "AXWindow", screens: [])
        XCTAssertEqual(flat.first { $0.node.identifier == "form_save" }?.path, "AXWindow/AXButton[0]")
    }

    func testVisibilityClipsToScreensAndScrollAreas() {
        let flat = Flattener.flatten(Fixture.tree(), rootPath: "AXWindow", screens: Fixture.screens)
        func visible(_ title: String) -> Bool { flat.first { $0.node.title == title }!.isVisible }
        XCTAssertTrue(visible("Save"))
        XCTAssertFalse(visible("Hidden"), "off every screen")
        // Scroll area spans y 390..540: rows 0-4 (y 400..550) are visible (row 4 partially), rows 5+ are not.
        let rows = flat.filter { $0.node.role == "AXRow" }
        XCTAssertEqual(rows.map(\.isVisible), [true, true, true, true, true, false, false, false, false, false])
    }

    func testCompressionRedactsSecureValuesAndLiftsRowText() {
        var flat = Flattener.flatten(Fixture.tree(passwordSet: true), rootPath: "AXWindow", screens: [])
        Compressor.compress(&flat)
        let pw = flat.first { $0.node.identifier == "form_password" }!
        XCTAssertNil(pw.value)
        XCTAssertTrue(pw.valueRedacted)
        let row = flat.first { $0.node.role == "AXRow" }!
        XCTAssertEqual(row.label, "Client 1")
        XCTAssertEqual(row.identifier, "list_row_1")
    }

    func testCleanCollapsesAndTruncates() {
        XCTAssertNil(Compressor.clean("  \n "))
        XCTAssertEqual(Compressor.clean(" a \n  b "), "a b")
        let long = String(repeating: "x", count: 500)
        XCTAssertEqual(Compressor.clean(long)?.count, Compressor.maxTextLength)
    }
}

final class PrunerTests: XCTestCase {
    func testKeepsOnlyVisibleEnabledActionable() {
        let (_, out) = Fixture.pipeline(Fixture.tree(saveEnabled: false), goal: nil)
        let titles = out.kept.map { $0.node.title ?? $0.node.identifier ?? $0.node.label ?? "?" }
        XCTAssertFalse(titles.contains("Save"), "disabled")
        XCTAssertFalse(titles.contains("Hidden"), "off screen")
        XCTAssertFalse(out.kept.contains { $0.node.role == "AXStaticText" }, "text-bearing excluded by default")
        XCTAssertEqual(out.eligibleCount, out.kept.count)
    }

    func testTextBearingIncludedForReadingSteps() {
        let (_, out) = Fixture.pipeline(goal: "read the period", textBearing: true)
        XCTAssertTrue(out.kept.contains { $0.node.role == "AXStaticText" })
    }

    func testGoalRanksTheMatchingButtonFirst() {
        XCTAssertEqual(Fixture.pipeline(goal: "click Save").out.kept.first?.node.identifier, "form_save")
        XCTAssertEqual(Fixture.pipeline(goal: "Export the data").out.kept.first?.node.title, "Export")
    }

    func testNearbyLabelFindsUnlabelledField() {
        let (flat, out) = Fixture.pipeline(goal: "type in the Name field")
        XCTAssertEqual(out.kept.first?.node.identifier, "form_name")
        XCTAssertEqual(flat.first { $0.node.identifier == "form_name" }?.nearbyText.first, "Name")
    }

    func testTopNLimitAndFocusedAlwaysKept() {
        let (_, out) = Fixture.pipeline(goal: "Export", max: 2)
        XCTAssertEqual(out.kept.count, 2)
        XCTAssertEqual(out.kept.first?.node.title, "Export")
        XCTAssertTrue(out.kept.contains { $0.node.node.focused }, "focused form_name kept despite the cut")
        XCTAssertEqual(Pruner().maxCandidates, 15)
        XCTAssertEqual(Pruner(maxCandidates: 99).maxCandidates, Pruner.planningMaxCandidates)
    }

    func testOrderingIsDeterministic() {
        let a = Fixture.pipeline(goal: "client").out.kept.map(\.node.path)
        let b = Fixture.pipeline(goal: "client").out.kept.map(\.node.path)
        XCTAssertEqual(a, b)
        // Equal scores keep document order.
        let rows = a.filter { $0.contains("AXRow") }
        XCTAssertEqual(rows, rows.sorted())
    }

    func testSpatialAbsoluteHint() {
        // "button at the bottom left" → Clear all (bottom-left of the window) beats Save (top right).
        XCTAssertEqual(Fixture.pipeline(goal: "button at the bottom left").out.kept.first?.node.title, "Clear all")
        XCTAssertEqual(Fixture.pipeline(goal: "button top right").out.kept.first?.node.title, "Save")
    }

    func testSpatialRelativeHint() {
        // The pop-up sits right below the "Period" label; Export is further below.
        let q = GoalQuery("the dropdown below Period")
        XCTAssertEqual(q.relation, GoalQuery.Relation(kind: .below, anchor: ["period"]))
        XCTAssertEqual(Fixture.pipeline(goal: "the dropdown below Period").out.kept.first?.node.identifier, "period")
    }

    func testGoalQueryParsing() {
        let q = GoalQuery("Click the button to the right of Name, top")
        XCTAssertEqual(q.relation?.kind, .rightOf)
        XCTAssertEqual(q.relation?.anchor, ["name", "top"])
        XCTAssertEqual(GoalQuery("top right Save").positions, [.top, .right])
        XCTAssertEqual(GoalQuery("top right Save").terms, ["save"])
    }

    func testLexicalSimilarity() {
        XCTAssertEqual(Lexical.similarity(["save"], "Save"), 1, accuracy: 1e-9)
        XCTAssertGreaterThan(
            Lexical.similarity(["save", "changes"], "Save changes"), Lexical.similarity(["save"], "Save changes") - 0.31
        )
        XCTAssertEqual(Lexical.similarity(["delete"], "Save"), 0)
        XCTAssertGreaterThan(Lexical.similarity(["filter"], "Filters"), 0.5, "prefix match")
        XCTAssertEqual(Lexical.similarity(["क्लाइंट"], "क्लाइंट सूची"), 0.85, accuracy: 1e-9, "Devanagari tokens")
    }
}

final class StateHashTests: XCTestCase {
    func hash(_ root: AXNode) -> String {
        var flat = Flattener.flatten(root, rootPath: "AXWindow", screens: Fixture.screens)
        Compressor.compress(&flat)
        return StateHash.compute(bundleID: "b", windowTitle: "Bench", nodes: flat)
    }

    func testStableForIdenticalState() {
        XCTAssertEqual(hash(Fixture.tree()), hash(Fixture.tree()))
        XCTAssertTrue(hash(Fixture.tree()).hasPrefix("sha256:"))
        XCTAssertEqual(hash(Fixture.tree()).count, 7 + 64)
    }

    func testChangesWithValueEnabledAndPosition() {
        let base = hash(Fixture.tree())
        XCTAssertNotEqual(base, hash(Fixture.tree(nameValue: "Asha")))
        XCTAssertNotEqual(base, hash(Fixture.tree(saveEnabled: false)))
        var moved = Fixture.tree()
        moved.children[6].frame!.origin.x += 40
        XCTAssertNotEqual(base, hash(moved))
    }

    func testSubPixelJitterIgnoredAndOffscreenIgnored() {
        let base = hash(Fixture.tree())
        var jitter = Fixture.tree()
        jitter.children[6].frame!.origin.x += 0.2
        XCTAssertEqual(base, hash(jitter))
        var offscreen = Fixture.tree()
        offscreen.children[9].title = "Still hidden"
        XCTAssertEqual(base, hash(offscreen), "invisible nodes don't affect the hash")
    }

    func testSecureValueNeverHashedVerbatim() {
        var a = Fixture.tree(passwordSet: true)
        var b = Fixture.tree(passwordSet: true)
        a.children[3].value = "hunter2"
        b.children[3].value = "different"
        XCTAssertEqual(hash(a), hash(b))
        XCTAssertNotEqual(hash(a), hash(Fixture.tree(passwordSet: false)), "set vs empty still differs")
        var flat = Flattener.flatten(Fixture.tree(), rootPath: "AXWindow", screens: [])
        Compressor.compress(&flat)
        XCTAssertTrue(flat.first { $0.node.isSecure }!.valueRedacted, "always withheld, even when empty")
    }

    func testSubtreeHashScopesToTheElement() {
        var flat = Flattener.flatten(Fixture.tree(), rootPath: "AXWindow", screens: Fixture.screens)
        let save = StateHash.subtree("AXWindow/AXButton[0]", in: flat)
        flat[flat.firstIndex { $0.node.identifier == "form_name" }!].node.value = "changed"
        XCTAssertEqual(save, StateHash.subtree("AXWindow/AXButton[0]", in: flat), "other elements don't matter")
        XCTAssertTrue(PathFingerprint.isInside("AXWindow/AXButton[0]", "AXWindow/AXButton[0]"))
        XCTAssertFalse(PathFingerprint.isInside("AXWindow/AXButton[10]", "AXWindow/AXButton[1]"))
    }
}

final class SettleTrackerTests: XCTestCase {
    func testQuietAfter150msWithoutNotifications() {
        let t0 = ContinuousClock.now
        let t = SettleTracker(start: t0)
        XCTAssertNil(t.evaluate(at: t0 + .milliseconds(149)))
        XCTAssertEqual(t.evaluate(at: t0 + .milliseconds(150)), .quiet)
    }

    func testEachNotificationRestartsTheQuietWindow() {
        let t0 = ContinuousClock.now
        var t = SettleTracker(start: t0)
        t.note(at: t0 + .milliseconds(100))
        XCTAssertNil(t.evaluate(at: t0 + .milliseconds(200)))
        XCTAssertEqual(t.evaluate(at: t0 + .milliseconds(250)), .quiet)
        XCTAssertEqual(t.notifications, 1)
        XCTAssertEqual(t.nextDeadline(), t0 + .milliseconds(250))
    }

    func testTimesOutAfter2sOfConstantChange() {
        let t0 = ContinuousClock.now
        var t = SettleTracker(start: t0)
        var now = t0
        while now < t0 + .milliseconds(2100) {
            now += .milliseconds(50)
            t.note(at: now)
            if let outcome = t.evaluate(at: now) {
                XCTAssertEqual(outcome, .timeout)
                XCTAssertGreaterThanOrEqual(now - t0, .seconds(2))
                return
            }
        }
        XCTFail("never timed out")
    }
}

final class UnlockTests: XCTestCase {
    func testDecision() {
        XCTAssertEqual(UnlockKind.decide(bundleID: "com.google.Chrome", hasElectronFramework: false), .chromium)
        XCTAssertEqual(UnlockKind.decide(bundleID: "com.tinyspeck.slackmacgap", hasElectronFramework: true), .electron)
        XCTAssertEqual(UnlockKind.decide(bundleID: "com.apple.TextEdit", hasElectronFramework: false), UnlockKind.none)
        XCTAssertEqual(UnlockKind.electron.attribute, "AXManualAccessibility")
        XCTAssertEqual(UnlockKind.chromium.attribute, "AXEnhancedUserInterface")
    }

    func testElectronFrameworkDetection() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("Fake-\(UUID().uuidString).app")
        XCTAssertFalse(UnlockKind.hasElectronFramework(bundleURL: dir))
        try FileManager.default.createDirectory(
            at: dir.appendingPathComponent("Contents/Frameworks/Electron Framework.framework"),
            withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        XCTAssertTrue(UnlockKind.hasElectronFramework(bundleURL: dir))
    }
}

final class OwnWindowExclusionTests: XCTestCase {
    func testRefusesOwnPIDAndBundle() throws {
        let p = Perceiver(ownPID: getpid(), ownBundleID: "com.voxos.app")
        XCTAssertThrowsError(try p.resolveTarget(bundleID: nil, pid: getpid())) {
            XCTAssertEqual($0 as? PerceptionError, .refusedOwnApp)
        }
        XCTAssertThrowsError(try p.resolveTarget(bundleID: "com.voxos.app")) {
            XCTAssertEqual($0 as? PerceptionError, .refusedOwnApp)
        }
        let missing = "com.example.not-running-\(UUID().uuidString)"
        XCTAssertThrowsError(try p.resolveTarget(bundleID: missing)) {
            XCTAssertEqual($0 as? PerceptionError, .appNotRunning(missing))
        }
    }

    func testFrontmostFallbackNeverReturnsSelf() throws {
        let p = Perceiver(ownPID: getpid(), ownBundleID: Bundle.main.bundleIdentifier)
        if let target = try? p.resolveTarget(bundleID: nil) {
            XCTAssertNotEqual(target.pid, getpid())
        }
    }

    func testNotTrustedIsReported() async {
        let p = Perceiver(isTrusted: { false })
        do {
            _ = try await p.perceive(PerceiveRequest(scope: .window), screens: [])
            XCTFail("expected an error")
        } catch {
            XCTAssertEqual(error as? PerceptionError, .accessibilityNotGranted)
        }
    }
}

final class LocatorTests: XCTestCase {
    func flat() -> [FlatNode] {
        var f = Flattener.flatten(Fixture.tree(), rootPath: "AXWindow", screens: Fixture.screens)
        Compressor.compress(&f)
        NearbyText.fill(&f)
        return f
    }

    func q(_ fp: Fingerprint? = nil, role: String? = nil, title: String? = nil, contains: String? = nil) -> ElementQuery
    {
        ElementQuery(
            candidateID: nil, fingerprint: fp, labelContains: nil, role: role, subrole: nil, title: title,
            titleContains: contains)
    }

    func testIdentifierFingerprint() {
        let f = flat()
        let r = Locator.locate(ElementQuery(identifier: "form_save"), in: f)
        XCTAssertEqual(r.count, 1)
        XCTAssertEqual(f[r.best!].node.identifier, "form_save")
        XCTAssertEqual(Locator.locate(ElementQuery(identifier: "nope"), in: f).count, 0)
    }

    func testRoleAndTitleQueries() {
        let f = flat()
        XCTAssertEqual(Locator.locate(q(role: "AXButton", title: "save"), in: f).count, 1, "title is case-insensitive")
        XCTAssertEqual(Locator.locate(q(role: "AXButton"), in: f).count, 3, "Hidden is off screen")
        XCTAssertEqual(
            Locator.locate(q(contains: "Client "), in: f).count, 10, "5 visible rows (lifted label) + their 5 texts")
    }

    func testFingerprintWithoutIdentifierNeedsMatchingText() {
        let f = flat()
        let fp = Fingerprint(
            dom: nil, identifier: nil, label: nil, nearText: nil, path: nil, role: "AXButton", subrole: nil,
            title: "Export")
        XCTAssertEqual(f[Locator.locate(q(fp), in: f).best!].node.title, "Export")
        let wrong = Fingerprint(
            dom: nil, identifier: nil, label: nil, nearText: nil, path: nil, role: "AXButton", subrole: nil,
            title: "Delete")
        XCTAssertEqual(Locator.locate(q(wrong), in: f).count, 0)
    }

    func testPinnedElementsAreKeptFirstEvenIfNotActionable() {
        let f = flat()
        let label = Locator.locate(q(contains: "Period"), in: f).best!
        let out = Pruner(maxCandidates: 3).prune(f, goal: "Save", window: Fixture.window, pinned: [label])
        XCTAssertEqual(out.kept.first?.node.node.value, "Period")
        XCTAssertEqual(out.kept.count, 3)
    }

    func testCandidateIDsAreStablePerPath() {
        XCTAssertEqual(CandidateID.make(path: "AXWindow/AXButton[0]"), CandidateID.make(path: "AXWindow/AXButton[0]"))
        XCTAssertNotEqual(
            CandidateID.make(path: "AXWindow/AXButton[0]"), CandidateID.make(path: "AXWindow/AXButton[1]"))
        XCTAssertEqual(CandidateID.make(path: "x").count, 7)
    }

    func testElementHashIgnoresFocusButNotValue() {
        var n = Fixture.node("AXTextField", value: "a", frame: CGRect(x: 0, y: 0, width: 10, height: 10))
        let h = StateHash.element(n)
        n.focused = true
        XCTAssertEqual(StateHash.element(n), h)
        n.value = "b"
        XCTAssertNotEqual(StateHash.element(n), h)
    }
}
