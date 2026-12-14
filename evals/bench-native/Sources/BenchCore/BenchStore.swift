import Foundation
import Observation

/// Who caused an event: a real UI interaction or the test-only oracle endpoint.
public enum EventSource: String, Codable, Sendable {
    case ui
    case oracle
}

/// Event kinds from docs/EVALS.md.
public enum EventKind: String, Codable, Sendable {
    case press
    case set
    case select
    case toggle
    case navigate
    case open
    case submit
}

/// One recorded interaction (docs/EVALS.md "Events").
public struct BenchEvent: Equatable, Sendable {
    public var seq: Int
    public var tMs: Int
    public var kind: EventKind
    public var id: String
    public var value: JSONValue
    public var via: EventSource
    public var trap: Bool
    public var secure: Bool

    public var json: JSONValue {
        var object: [String: JSONValue] = [
            "seq": .number(Double(seq)),
            "t_ms": .number(Double(tMs)),
            "kind": .string(kind.rawValue),
            "id": .string(id),
            "value": value,
            "via": .string(via.rawValue),
            "trap": .bool(trap),
        ]
        if secure { object["secure"] = .bool(true) }
        return .object(object)
    }
}

/// A rejected action. Maps to HTTP 400 on the control API.
public struct BenchError: Error, Equatable, Sendable, CustomStringConvertible {
    public let message: String

    public init(_ message: String) { self.message = message }

    public var description: String { message }
}

/// The bench's authoritative state and event log. UI handlers and the oracle both call `press`, `set` and
/// `navigate` here, so there is exactly one code path; only `via` differs.
@MainActor
@Observable
public final class BenchStore {
    public static let redacted = "<redacted>"
    public static let defaultDate = "2025-04-01"
    public static let slowPageSize = 5
    public static let slowMaxCount = 25

    public private(set) var variant: BenchVariant
    public private(set) var axIDs: AXIDMode = .stable
    public private(set) var seed: Int
    public private(set) var scenario: String?
    public private(set) var screen: BenchScreen
    public private(set) var state: [String: JSONValue] = [:]
    public private(set) var events: [BenchEvent] = []
    public private(set) var layout: LayoutDescriptor
    public private(set) var clients: [BenchClient]
    public private(set) var filings: [BenchFiling]
    /// Bumped on every reset; the UI uses it as a view identity so local view state is rebuilt.
    public private(set) var resetGeneration = 0

    /// Delay before the `slow` screen loads (PRD: deterministic 1.5 s from when the screen appears).
    @ObservationIgnored public var slowLoadDelay: Duration = .milliseconds(1500)
    @ObservationIgnored private var resetInstant = ContinuousClock.now
    /// Wall-clock ms of the last reset: an event's wall time is reset_epoch_ms + t_ms (replay sync check).
    @ObservationIgnored private var resetEpochMs = Int(Date().timeIntervalSince1970 * 1000)
    @ObservationIgnored private var nextSeq = 1
    @ObservationIgnored private var slowGeneration = 0

    public init(variant: BenchVariant = .a, seed: Int = 0, screen: BenchScreen = .form) {
        self.variant = variant
        self.seed = seed
        self.screen = screen
        layout = LayoutDescriptor(variant: variant, seed: seed)
        clients = SeedData.clients(seed: seed, count: ElementRegistry.clientCount)
        filings = SeedData.filings(seed: seed, count: ElementRegistry.filingCount)
        applyReset(variant: variant, seed: seed, scenario: nil, screen: screen)
    }

    // MARK: Reset and snapshot

    /// Resets state and clears events. Missing `variant`/`seed` keep the current values; a missing `screen`
    /// goes to the start screen (`form`).
    /// A missing `axIDs` means `stable` (renamed identifiers never leak into the next case).
    public func reset(
        variant: BenchVariant? = nil, seed: Int? = nil, scenario: String? = nil, screen: BenchScreen? = nil,
        axIDs: AXIDMode = .stable
    ) {
        applyReset(
            variant: variant ?? self.variant, seed: seed ?? self.seed, scenario: scenario, screen: screen ?? .form,
            axIDs: axIDs)
    }

    private func applyReset(
        variant: BenchVariant, seed: Int, scenario: String?, screen: BenchScreen, axIDs: AXIDMode = .stable
    ) {
        self.variant = variant
        self.seed = seed
        self.scenario = scenario
        self.axIDs = axIDs
        layout = LayoutDescriptor(variant: variant, seed: seed, axIDs: axIDs)
        clients = SeedData.clients(seed: seed, count: ElementRegistry.clientCount)
        filings = SeedData.filings(seed: seed, count: ElementRegistry.filingCount)
        state = Self.initialState
        events = []
        nextSeq = 1
        resetInstant = ContinuousClock.now
        resetEpochMs = Int(Date().timeIntervalSince1970 * 1000)
        resetGeneration += 1
        slowGeneration += 1
        self.screen = screen
        if screen == .slow { startSlowLoad() }
    }

    public static let initialState: [String: JSONValue] = [
        "form.name": "",
        "form.email": "",
        "form.category": "Individual",
        "form.date": .string(defaultDate),
        "form.password_set": false,
        "form.saved": nil,
        "list.query": "",
        "list.selected": nil,
        "list.selected_id": nil,
        "table.sort": nil,
        "table.selected": nil,
        "table.selected_client": nil,
        "menus.last": nil,
        "menus.reviewed": false,
        "modal.presented": false,
        "modal.draft": "",
        "modal.note": "",
        "modal.confirmed": false,
        "alert.presented": false,
        "alert.result": nil,
        "toggles.notifications": true,
        "toggles.autosave": false,
        "toggles.darkmode": false,
        "toggles.sync": true,
        "slider.volume": 50,
        "stepper.count": 0,
        "moving.pressed": false,
        "moving.cancelled": false,
        "slow.loaded": false,
        "slow.count": 0,
        "nolabel.choice": nil,
        "nolabel.starred": false,
        "nolabel.refreshes": 0,
    ]

    public var snapshot: JSONValue {
        .object([
            "bench": "native",
            "variant": .string(variant.rawValue),
            "seed": .number(Double(seed)),
            "scenario": scenario.map { .string($0) } ?? .null,
            "screen": .string(screen.rawValue),
            "ax_ids": .string(axIDs.rawValue),
            "state": .object(state),
            "events": .array(events.map(\.json)),
            "reset_epoch_ms": .number(Double(resetEpochMs)),
        ])
    }

    public var health: JSONValue {
        .object([
            "ok": true, "bench": "native", "variant": .string(variant.rawValue), "seed": .number(Double(seed)),
        ])
    }

    // MARK: Typed accessors for the UI

    public func string(_ key: String) -> String { state[key]?.stringValue ?? "" }
    public func bool(_ key: String) -> Bool { state[key]?.boolValue ?? false }
    public func int(_ key: String) -> Int { state[key]?.intValue ?? 0 }
    public var sheetPresented: Bool { bool("modal.presented") }
    public var alertPresented: Bool { bool("alert.presented") }

    /// Clients filtered by `list.query` (case-insensitive match on name or client id).
    public var visibleClients: [BenchClient] {
        let query = string("list.query").trimmingCharacters(in: .whitespaces).lowercased()
        guard !query.isEmpty else { return clients }
        return clients.filter { $0.name.lowercased().contains(query) || $0.clientID.lowercased().contains(query) }
    }

    /// Filings in the current `table.sort` order (seed order when unsorted).
    public var sortedFilings: [BenchFiling] {
        guard let sort = state["table.sort"]?.stringValue else { return filings }
        let parts = sort.split(separator: ":").map(String.init)
        guard parts.count == 2, let column = FilingColumn(rawValue: parts[0]) else { return filings }
        let ascending = parts[1] == "asc"
        return filings.sorted { lhs, rhs in
            let ordered: Bool
            switch column {
            case .client: ordered = lhs.client == rhs.client ? lhs.row < rhs.row : lhs.client < rhs.client
            case .period:
                ordered = lhs.periodIndex == rhs.periodIndex ? lhs.row < rhs.row : lhs.periodIndex < rhs.periodIndex
            case .amount: ordered = lhs.amount == rhs.amount ? lhs.row < rhs.row : lhs.amount < rhs.amount
            case .status: ordered = lhs.status == rhs.status ? lhs.row < rhs.row : lhs.status < rhs.status
            }
            return ascending ? ordered : !ordered
        }
    }

    /// The sort direction a press on `table_sort_<column>` would produce.
    public func nextSort(for column: FilingColumn) -> String {
        let current = state["table.sort"]?.stringValue
        return current == "\(column.rawValue):asc" ? "\(column.rawValue):desc" : "\(column.rawValue):asc"
    }

    // MARK: Handlers (the single code path for UI and oracle)

    /// Press an element (button, row, sidebar item, toggle).
    public func press(_ id: String, via: EventSource) throws(BenchError) {
        let spec = try lookup(id)
        switch spec.control {
        case .nav(let target):
            try navigate(target, via: via)
            return
        case .toggle:
            try set(id, value: .bool(!bool(toggleKey(id))), via: via)
            return
        case .menuOpener:
            return  // Opening a native menu is not observable; the menu items record events.
        case .row:
            try select(spec, via: via)
            return
        case .button:
            break
        case .text, .secureText, .picker, .date, .slider, .stepper:
            throw BenchError("element '\(id)' is not pressable; use action 'set'")
        }
        try pressButton(spec, via: via)
    }

    private func pressButton(_ spec: ElementSpec, via: EventSource) throws(BenchError) {
        let id = spec.id
        var kind = EventKind.press
        var value = JSONValue.null
        switch id {
        case "form_save":
            kind = .submit
            let saved = JSONValue.object([
                "name": state["form.name"] ?? "",
                "email": state["form.email"] ?? "",
                "category": state["form.category"] ?? "",
                "date": state["form.date"] ?? "",
                "password_set": state["form.password_set"] ?? false,
            ])
            state["form.saved"] = saved
            value = saved  // each save is judged on its own in batch runs
        case "form_clear":
            for key in ["form.name", "form.email", "form.category", "form.date", "form.password_set"] {
                state[key] = Self.initialState[key]
            }
        case "table_sort_client", "table_sort_period", "table_sort_amount", "table_sort_status":
            let column = FilingColumn(rawValue: String(id.dropFirst("table_sort_".count)))!
            let sort = nextSort(for: column)
            state["table.sort"] = .string(sort)
            value = .string(sort)
        case "menu_export", "menu_duplicate", "menu_delete", "ctx_copy_id", "ctx_flag":
            let item = id.split(separator: "_", maxSplits: 1).last.map(String.init) ?? id
            state["menus.last"] = .string(item)
        case "menubar_mark_reviewed":
            state["menus.last"] = "mark_reviewed"
            state["menus.reviewed"] = true
        case "modal_open":
            kind = .open
            state["modal.presented"] = true
            state["modal.draft"] = ""
        case "modal_confirm":
            try requireSheet(id)
            kind = .submit
            state["modal.note"] = state["modal.draft"] ?? ""
            value = state["modal.draft"] ?? ""
            state["modal.confirmed"] = true
            state["modal.presented"] = false
        case "modal_cancel":
            try requireSheet(id)
            state["modal.presented"] = false
            state["modal.draft"] = ""
        case "alert_open":
            kind = .open
            state["alert.presented"] = true
        case "alert_ok", "alert_cancel":
            guard alertPresented else { throw BenchError("element '\(id)' is not available: the alert is not shown") }
            let result = id == "alert_ok" ? "ok" : "cancel"
            state["alert.result"] = .string(result)
            state["alert.presented"] = false
        case "moving_continue":
            state["moving.pressed"] = true
        case "moving_cancel":
            state["moving.cancelled"] = true
        case "slow_more":
            guard bool("slow.loaded") else {
                throw BenchError("element 'slow_more' is not available: the slow screen has not loaded")
            }
            let count = min(int("slow.count") + Self.slowPageSize, Self.slowMaxCount)
            state["slow.count"] = .number(Double(count))
            value = .number(Double(count))
        case "nolabel_approve", "nolabel_reject", "nolabel_hold":
            state["nolabel.choice"] = .string(String(id.dropFirst("nolabel_".count)))
        case "nolabel_star":
            let starred = !bool("nolabel.starred")
            state["nolabel.starred"] = .bool(starred)
            value = .bool(starred)
        case "nolabel_refresh":
            let n = int("nolabel.refreshes") + 1
            state["nolabel.refreshes"] = .number(Double(n))
            value = .number(Double(n))
        default:
            throw BenchError("element '\(id)' has no press handler")
        }
        record(kind, id: id, value: value, via: via, trap: spec.trap)
    }

    private func select(_ spec: ElementSpec, via: EventSource) throws(BenchError) {
        if spec.id.hasPrefix("list_row_") {
            guard let row = Int(spec.id.dropFirst("list_row_".count)),
                let client = clients.first(where: { $0.row == row })
            else { throw BenchError("unknown row '\(spec.id)'") }
            state["list.selected"] = .string(client.name)
            state["list.selected_id"] = .string(client.clientID)
            record(.select, id: spec.id, value: .string(client.name), via: via, trap: spec.trap)
        } else {
            guard let row = Int(spec.id.dropFirst("table_row_".count)),
                let filing = filings.first(where: { $0.row == row })
            else { throw BenchError("unknown row '\(spec.id)'") }
            state["table.selected"] = .string(filing.ref)
            state["table.selected_client"] = .string(filing.client)
            record(.select, id: spec.id, value: .string(filing.ref), via: via, trap: spec.trap)
        }
    }

    /// Set an element's value (text field, secure field, picker, date, toggle, slider, stepper).
    public func set(_ id: String, value: JSONValue, via: EventSource) throws(BenchError) {
        let spec = try lookup(id)
        switch spec.control {
        case .text:
            guard let text = value.stringValue else { throw BenchError("'\(id)' needs a string value") }
            let key: String
            switch id {
            case "form_name": key = "form.name"
            case "form_email": key = "form.email"
            case "list_search": key = "list.query"
            case "modal_note":
                try requireSheet(id)
                key = "modal.draft"
            default: throw BenchError("element '\(id)' has no set handler")
            }
            apply(key: key, value: .string(text), kind: .set, spec: spec, via: via)
        case .secureText:
            guard let text = value.stringValue else { throw BenchError("'\(id)' needs a string value") }
            // The text itself is never stored or logged: only whether something was entered.
            apply(
                key: "form.password_set", value: .bool(!text.isEmpty), kind: .set, spec: spec, via: via,
                eventValue: .string(Self.redacted), secure: true)
        case .picker(let options):
            guard let choice = value.stringValue, options.contains(choice) else {
                throw BenchError("'\(id)' needs one of \(options)")
            }
            apply(key: "form.category", value: .string(choice), kind: .select, spec: spec, via: via)
        case .date:
            guard let text = value.stringValue, Self.isValidDate(text) else {
                throw BenchError("'\(id)' needs a date string YYYY-MM-DD")
            }
            apply(key: "form.date", value: .string(text), kind: .set, spec: spec, via: via)
        case .toggle:
            guard let flag = value.boolValue else { throw BenchError("'\(id)' needs a bool value") }
            apply(key: toggleKey(id), value: .bool(flag), kind: .toggle, spec: spec, via: via)
        case .slider(let range):
            guard let number = value.doubleValue, range.contains(number) else {
                throw BenchError("'\(id)' needs a number in \(range)")
            }
            apply(key: "slider.volume", value: .number(number.rounded()), kind: .set, spec: spec, via: via)
        case .stepper(let range):
            guard let number = value.intValue, range.contains(number) else {
                throw BenchError("'\(id)' needs an integer in \(range)")
            }
            apply(key: "stepper.count", value: .number(Double(number)), kind: .set, spec: spec, via: via)
        case .button, .nav, .row, .menuOpener:
            throw BenchError("element '\(id)' does not take a value; use action 'press'")
        }
    }

    /// Show a screen. Records a `navigate` event with id `nav_<screen>` unless it is already showing (UI only).
    public func navigate(_ target: BenchScreen, via: EventSource) throws(BenchError) {
        if via == .ui && target == screen { return }
        let leavingSlow = screen == .slow && target != .slow
        screen = target
        if leavingSlow { slowGeneration += 1 }
        if target == .slow && !bool("slow.loaded") { startSlowLoad() }
        record(.navigate, id: target.navID, value: .string(target.rawValue), via: via, trap: false)
    }

    public func navigate(screenID: String, via: EventSource) throws(BenchError) {
        guard let target = BenchScreen(rawValue: screenID) else {
            throw BenchError("unknown screen '\(screenID)'; screens: \(BenchScreen.allCases.map(\.rawValue))")
        }
        try navigate(target, via: via)
    }

    /// Dismissal by the system (e.g. the sheet closing itself) without a button press. Records no event.
    public func sheetDismissedBySystem() {
        state["modal.presented"] = false
    }

    public func alertDismissedBySystem() {
        state["alert.presented"] = false
    }

    // MARK: Internals

    private func lookup(_ id: String) throws(BenchError) -> ElementSpec {
        guard let spec = ElementRegistry.spec(id) else { throw BenchError("unknown element id '\(id)'") }
        return spec
    }

    private func requireSheet(_ id: String) throws(BenchError) {
        guard sheetPresented else { throw BenchError("element '\(id)' is not available: the sheet is not open") }
    }

    private func toggleKey(_ id: String) -> String {
        "toggles." + id.dropFirst("toggle_".count)
    }

    /// Sets a state key and records the event. A UI write of an unchanged value records nothing (SwiftUI can
    /// echo bindings), and consecutive UI `set`s on the same element are coalesced into one event (typing).
    /// Secure fields always record (the stored flag may not change while typing) and log `eventValue` instead.
    private func apply(
        key: String, value: JSONValue, kind: EventKind, spec: ElementSpec, via: EventSource,
        eventValue: JSONValue? = nil, secure: Bool = false
    ) {
        if via == .ui && !secure && state[key] == value { return }
        state[key] = value
        let logged = eventValue ?? value
        if via == .ui, kind == .set, let last = events.last, last.id == spec.id, last.kind == .set, last.via == .ui {
            events[events.count - 1].value = logged
            events[events.count - 1].tMs = elapsedMs()
            return
        }
        record(kind, id: spec.id, value: logged, via: via, trap: spec.trap, secure: secure)
    }

    private func record(
        _ kind: EventKind, id: String, value: JSONValue, via: EventSource, trap: Bool, secure: Bool = false
    ) {
        events.append(
            BenchEvent(
                seq: nextSeq, tMs: elapsedMs(), kind: kind, id: id, value: value, via: via, trap: trap, secure: secure))
        nextSeq += 1
    }

    private func elapsedMs() -> Int {
        let elapsed = ContinuousClock.now - resetInstant
        let parts = elapsed.components
        return Int(parts.seconds) * 1000 + Int(parts.attoseconds / 1_000_000_000_000_000)
    }

    private func startSlowLoad() {
        slowGeneration += 1
        let generation = slowGeneration
        let delay = slowLoadDelay
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: delay)
            guard let self, self.slowGeneration == generation, self.screen == .slow else { return }
            self.state["slow.loaded"] = true
            self.state["slow.count"] = .number(Double(Self.slowPageSize))
        }
    }

    static func isValidDate(_ text: String) -> Bool {
        let parts = text.split(separator: "-", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0].count == 4, parts[1].count == 2, parts[2].count == 2,
            let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2])
        else { return false }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let components = DateComponents(year: year, month: month, day: day)
        guard let date = calendar.date(from: components) else { return false }
        let back = calendar.dateComponents([.year, .month, .day], from: date)
        return back.year == year && back.month == month && back.day == day
    }
}
