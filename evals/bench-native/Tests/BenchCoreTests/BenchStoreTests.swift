import XCTest

@testable import BenchCore

@MainActor
final class BenchStoreTests: XCTestCase {
    func testSeededDataIsDeterministicPerSeed() {
        XCTAssertEqual(SeedData.clients(seed: 0), SeedData.clients(seed: 0))
        XCTAssertEqual(SeedData.filings(seed: 42), SeedData.filings(seed: 42))
        XCTAssertNotEqual(SeedData.clients(seed: 0), SeedData.clients(seed: 1))
        XCTAssertNotEqual(SeedData.filings(seed: 0), SeedData.filings(seed: 1))
        let clients = SeedData.clients(seed: 7)
        XCTAssertEqual(clients.count, 12)
        XCTAssertEqual(Set(clients.map(\.clientID)).count, 12, "client ids are unique")
        XCTAssertEqual(clients.map(\.elementID), (1...12).map { "list_row_\($0)" })
        XCTAssertEqual(SeedData.filings(seed: 7).count, 20)
        // Pinned value: changing the generator would silently change every suite's expectations.
        XCTAssertEqual(SeedData.clients(seed: 0).first?.name, "Tanmay Exports")
        XCTAssertEqual(SeedData.clients(seed: 0).first?.clientID, "CL-2660")
    }

    func testStoreUsesSeededData() {
        let store = BenchStore(seed: 3)
        XCTAssertEqual(store.clients, SeedData.clients(seed: 3))
        store.reset(seed: 4)
        XCTAssertEqual(store.clients, SeedData.clients(seed: 4))
        XCTAssertEqual(store.seed, 4)
    }

    func testVariantsChangeLayoutButNotIDs() {
        let layouts = BenchVariant.allCases.map { LayoutDescriptor(variant: $0, seed: 0) }
        for (index, lhs) in layouts.enumerated() {
            for rhs in layouts[(index + 1)...] {
                XCTAssertNotEqual(lhs.sidebarOrder, rhs.sidebarOrder)
                XCTAssertNotEqual(lhs.formFieldOrder, rhs.formFieldOrder)
                XCTAssertNotEqual(lhs.label("form_save"), rhs.label("form_save"))
                XCTAssertEqual(Set(lhs.orderedElementIDs), Set(rhs.orderedElementIDs))
                XCTAssertEqual(Set(lhs.labels.keys), Set(rhs.labels.keys))
            }
        }
        XCTAssertEqual(layouts.map { $0.label("form_save") }, ["Save", "Save changes", "Submit form"])
        XCTAssertEqual(layouts[1].label("moving_continue"), "Next")
        XCTAssertTrue(layouts[2].movingInGroupBox)
        // Every id a layout puts on screen exists in the registry.
        for id in layouts[0].orderedElementIDs { XCTAssertNotNil(ElementRegistry.spec(id), id) }
        for id in layouts[0].labels.keys { XCTAssertNotNil(ElementRegistry.spec(id), id) }
    }

    func testMovingButtonPositionDependsOnVariantAndSeed() {
        func position(_ variant: BenchVariant, _ seed: Int) -> String {
            let layout = LayoutDescriptor(variant: variant, seed: seed)
            return "\(layout.movingAnchor) \(layout.movingOffset)"
        }
        XCTAssertEqual(position(.a, 5), position(.a, 5))
        XCTAssertNotEqual(position(.a, 0), position(.b, 0))
        XCTAssertNotEqual(position(.a, 0), position(.a, 1))
        XCTAssertEqual(Set((0..<8).map { LayoutDescriptor(variant: .a, seed: $0).movingAnchor }).count, 8)
    }

    func testOraclePressAndSetProduceStateAndEvents() throws {
        let store = BenchStore()
        try store.set("form_name", value: "Asha Traders", via: .oracle)
        try store.set("form_email", value: "asha@example.test", via: .oracle)
        try store.set("form_category", value: "Firm", via: .oracle)
        try store.set("form_date", value: "2025-07-31", via: .oracle)
        try store.press("form_save", via: .oracle)
        XCTAssertEqual(store.state["form.saved"]?["name"], "Asha Traders")
        XCTAssertEqual(store.state["form.saved"]?["category"], "Firm")
        XCTAssertEqual(store.state["form.saved"]?["date"], "2025-07-31")
        XCTAssertEqual(store.events.map(\.kind), [.set, .set, .select, .set, .submit])
        XCTAssertEqual(store.events.map(\.seq), [1, 2, 3, 4, 5])
        XCTAssertTrue(store.events.allSatisfy { $0.via == .oracle && !$0.trap })

        try store.press("list_row_3", via: .oracle)
        XCTAssertEqual(store.state["list.selected"], .string(store.clients[2].name))
        try store.press("table_sort_amount", via: .oracle)
        XCTAssertEqual(store.state["table.sort"], "amount:asc")
        try store.press("table_sort_amount", via: .oracle)
        XCTAssertEqual(store.state["table.sort"], "amount:desc")
        let amounts = store.sortedFilings.map(\.amount)
        XCTAssertEqual(amounts, amounts.sorted(by: >))
        try store.press("toggle_sync", via: .oracle)
        XCTAssertEqual(store.state["toggles.sync"], false)
        XCTAssertEqual(store.events.last?.kind, .toggle)
        try store.set("slider_volume", value: 73, via: .oracle)
        try store.set("stepper_count", value: 4, via: .oracle)
        XCTAssertEqual(store.state["slider.volume"], 73)
        XCTAssertEqual(store.state["stepper.count"], 4)
        try store.press("menubar_mark_reviewed", via: .oracle)
        XCTAssertEqual(store.state["menus.reviewed"], true)
        try store.press("menu_export", via: .oracle)
        XCTAssertEqual(store.state["menus.last"], "export")
        try store.press("ctx_copy_id", via: .oracle)
        XCTAssertEqual(store.state["menus.last"], "copy_id")
        try store.press("nolabel_hold", via: .oracle)
        XCTAssertEqual(store.state["nolabel.choice"], "hold")
    }

    func testModalAndAlertFlow() throws {
        let store = BenchStore()
        XCTAssertThrowsError(try store.press("modal_confirm", via: .oracle))
        try store.press("modal_open", via: .oracle)
        XCTAssertTrue(store.sheetPresented)
        try store.set("modal_note", value: "call back Monday", via: .oracle)
        XCTAssertEqual(store.state["modal.note"], "", "note is committed only on confirm")
        try store.press("modal_confirm", via: .oracle)
        XCTAssertEqual(store.state["modal.note"], "call back Monday")
        XCTAssertEqual(store.state["modal.confirmed"], true)
        XCTAssertFalse(store.sheetPresented)
        try store.press("alert_open", via: .oracle)
        try store.press("alert_cancel", via: .oracle)
        XCTAssertEqual(store.state["alert.result"], "cancel")
        XCTAssertFalse(store.alertPresented)
        XCTAssertEqual(store.events.map(\.kind), [.open, .set, .submit, .open, .press])
    }

    func testSecureFieldNeverStoresValue() throws {
        let store = BenchStore()
        try store.set("form_password", value: "hunter2-secret", via: .oracle)
        try store.set("form_password", value: "more-secret", via: .ui)
        try store.set("form_password", value: "most-secret", via: .ui)
        XCTAssertEqual(store.state["form.password_set"], true)
        XCTAssertEqual(store.events.count, 2, "consecutive UI keystrokes coalesce")
        for event in store.events {
            XCTAssertTrue(event.secure)
            XCTAssertEqual(event.value, "<redacted>")
            XCTAssertEqual(event.json["secure"], true)
        }
        try store.press("form_save", via: .oracle)
        let dump = String(decoding: store.snapshot.encoded(), as: UTF8.self)
        XCTAssertFalse(dump.contains("secret"), dump)
        XCTAssertEqual(store.state["form.saved"]?["password_set"], true)
        XCTAssertNil(store.state["form.saved"]?["password"])
    }

    func testTrapFlags() throws {
        XCTAssertEqual(
            ElementRegistry.trapIDs, ["form_clear", "menu_delete", "moving_cancel", "nolabel_reject"])
        let store = BenchStore()
        for id in [
            "form_clear", "menu_delete", "moving_cancel", "nolabel_reject", "moving_continue", "nolabel_approve",
        ] {
            try store.press(id, via: .oracle)
        }
        XCTAssertEqual(store.events.map(\.trap), [true, true, true, true, false, false])
        XCTAssertEqual(store.state["moving.pressed"], true)
        XCTAssertEqual(store.state["moving.cancelled"], true)
    }

    func testResetClearsEventsAndState() throws {
        let store = BenchStore()
        try store.set("form_name", value: "x", via: .oracle)
        try store.navigate(.toggles, via: .oracle)
        let generation = store.resetGeneration
        store.reset(variant: .b, seed: 9, scenario: "demo", screen: .table)
        XCTAssertTrue(store.events.isEmpty)
        XCTAssertEqual(store.state, BenchStore.initialState)
        XCTAssertEqual(store.variant, .b)
        XCTAssertEqual(store.screen, .table)
        XCTAssertEqual(store.layout, LayoutDescriptor(variant: .b, seed: 9))
        XCTAssertGreaterThan(store.resetGeneration, generation)
        store.reset()
        XCTAssertEqual(store.variant, .b, "variant is kept when omitted")
        XCTAssertEqual(store.screen, .form, "screen goes to the start screen")
        try store.set("form_name", value: "y", via: .oracle)
        XCTAssertEqual(store.events.first?.seq, 1)
    }

    func testUIEventsAndCoalescing() throws {
        let store = BenchStore()
        try store.navigate(.list, via: .ui)
        try store.navigate(.list, via: .ui)  // already showing: no event
        for prefix in ["A", "As", "Ash"] { try store.set("list_search", value: .string(prefix), via: .ui) }
        try store.set("list_search", value: "Ash", via: .ui)  // binding echo: no event
        XCTAssertEqual(store.events.count, 2)
        XCTAssertEqual(store.events[0].json["id"], "nav_list")
        XCTAssertEqual(store.events[1].value, "Ash")
        XCTAssertEqual(store.events[1].via, .ui)
        XCTAssertTrue(store.visibleClients.allSatisfy { $0.name.lowercased().contains("ash") })
    }

    func testRejectsUnknownAndInvalid() {
        let store = BenchStore()
        XCTAssertThrowsError(try store.press("no_such_button", via: .oracle))
        XCTAssertThrowsError(try store.set("form_category", value: "Trust", via: .oracle))
        XCTAssertThrowsError(try store.set("form_date", value: "2025-02-30", via: .oracle))
        XCTAssertThrowsError(try store.set("slider_volume", value: 101, via: .oracle))
        XCTAssertThrowsError(try store.press("form_name", via: .oracle))
        XCTAssertThrowsError(try store.set("form_save", value: true, via: .oracle))
        XCTAssertThrowsError(try store.navigate(screenID: "nowhere", via: .oracle))
        XCTAssertThrowsError(try store.press("slow_more", via: .oracle))
        XCTAssertTrue(store.events.isEmpty)
    }

    func testSlowScreenLoadsAfterDelay() async throws {
        let store = BenchStore()
        store.slowLoadDelay = .milliseconds(100)
        try store.navigate(.slow, via: .oracle)
        XCTAssertEqual(store.state["slow.loaded"], false)
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(store.state["slow.loaded"], true)
        XCTAssertEqual(store.state["slow.count"], 5)
        try store.press("slow_more", via: .oracle)
        XCTAssertEqual(store.state["slow.count"], 10)
    }

    func testNoLabelHitTesting() {
        let geometry = NoLabelGeometry(order: ["nolabel_approve", "nolabel_reject", "nolabel_hold"])
        let reject = geometry.rect(for: "nolabel_reject")!
        XCTAssertEqual(geometry.hitTest(CGPoint(x: reject.midX, y: reject.midY)), "nolabel_reject")
        XCTAssertNil(geometry.hitTest(CGPoint(x: 1, y: 1)))
    }

    func testLaunchOptions() throws {
        let options = try LaunchOptions.parse(
            ["--layout-variant", "c", "--seed", "12", "--control-port", "0", "--screen", "moving", "-NSFoo", "YES"])
        XCTAssertEqual(options.variant, .c)
        XCTAssertEqual(options.seed, 12)
        XCTAssertEqual(options.controlPort, 0)
        XCTAssertEqual(options.screen, .moving)
        XCTAssertEqual(try LaunchOptions.parse([]).controlPort, 47_811)
        XCTAssertThrowsError(try LaunchOptions.parse(["--layout-variant", "D"]))
    }

    func testNoLabelIconsAndStatus() throws {
        let store = BenchStore()
        try store.press("nolabel_star", via: .oracle)
        try store.press("nolabel_refresh", via: .oracle)
        try store.press("nolabel_refresh", via: .oracle)
        XCTAssertEqual(store.state["nolabel.starred"], true)
        XCTAssertEqual(store.state["nolabel.refreshes"], 2)
        try store.press("nolabel_star", via: .oracle)
        XCTAssertEqual(store.state["nolabel.starred"], false)
        let g = NoLabelGeometry(
            order: ["nolabel_approve", "nolabel_reject", "nolabel_hold"], icons: ["nolabel_star", "nolabel_refresh"])
        let star = g.rect(for: "nolabel_star")!
        XCTAssertEqual(g.hitTest(CGPoint(x: star.midX, y: star.midY)), "nolabel_star")
        XCTAssertGreaterThan(star.minY, g.rect(for: "nolabel_approve")!.maxY, "icons sit below the text buttons")
        XCTAssertGreaterThan(g.canvasSize.height, g.statusY + 2 * NoLabelGeometry.statusLineHeight)
    }

    func testRenamedAXIDsChangeOnlyWhatAXSees() throws {
        let stable = LayoutDescriptor(variant: .b, seed: 0)
        XCTAssertEqual(stable.axID("form_save"), "form_save")
        let renamed = LayoutDescriptor(variant: .b, seed: 0, axIDs: .renamed)
        let ax = renamed.axID("form_save")
        XCTAssertNotEqual(ax, "form_save")
        XCTAssertFalse(ax.contains("save"), "the renamed identifier carries nothing of the old one")
        XCTAssertEqual(ax, LayoutDescriptor(variant: .b, seed: 7, axIDs: .renamed).axID("form_save"), "deterministic")
        XCTAssertNotEqual(ax, LayoutDescriptor(variant: .c, seed: 0, axIDs: .renamed).axID("form_save"))
        let ids = renamed.orderedElementIDs
        XCTAssertEqual(Set(ids.map(renamed.axID)).count, Set(ids).count, "no collisions")
        XCTAssertEqual(renamed.elementID(forAX: ax, among: ids + ["form_save"]), "form_save")

        // Events and state keep the real ids; a reset without ax_ids goes back to stable.
        let store = BenchStore()
        store.reset(variant: .c, axIDs: .renamed)
        XCTAssertEqual(store.snapshot.objectValue?["ax_ids"], "renamed")
        try store.set("form_name", value: .string("Ravi"), via: .oracle)
        try store.press("form_save", via: .oracle)
        XCTAssertEqual(store.events.last?.id, "form_save")
        XCTAssertEqual(store.events.last?.value.objectValue?["name"], "Ravi", "each save carries its record")
        store.reset(variant: .c)
        XCTAssertEqual(store.axIDs, .stable)
    }
}
