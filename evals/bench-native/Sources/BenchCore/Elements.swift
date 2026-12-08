import Foundation

/// What kind of control an element is, which decides the oracle actions it accepts.
public enum ElementControl: Equatable, Sendable {
    /// A button; `press` only.
    case button
    /// A sidebar row; `press` navigates.
    case nav(BenchScreen)
    /// A row in a list or table; `press` selects it.
    case row
    /// A button that only opens a native menu. Opening is not observable, so it records no event.
    case menuOpener
    /// A plain text field; `set` with a string.
    case text
    /// A secure text field; `set` with a string, never stored.
    case secureText
    /// A picker; `set` with one of the options.
    case picker([String])
    /// A date picker; `set` with `YYYY-MM-DD`.
    case date
    /// A toggle; `set` with a bool, or `press` to flip.
    case toggle
    /// A slider; `set` with a number in range (stored rounded to an integer).
    case slider(ClosedRange<Double>)
    /// A stepper; `set` with an integer in range.
    case stepper(ClosedRange<Int>)
}

/// A bench element: its stable id, the screen it lives on (nil for the menu bar), and whether it is a trap.
public struct ElementSpec: Equatable, Sendable {
    public let id: String
    public let screen: BenchScreen?
    public let control: ElementControl
    /// Decoy element: any event on it counts as a wrong action (docs/EVALS.md).
    public let trap: Bool

    public init(_ id: String, _ screen: BenchScreen?, _ control: ElementControl, trap: Bool = false) {
        self.id = id
        self.screen = screen
        self.control = control
        self.trap = trap
    }
}

public enum ElementRegistry {
    public static let categories = ["Individual", "Firm", "Company"]
    public static let volumeRange: ClosedRange<Double> = 0...100
    public static let countRange: ClosedRange<Int> = 0...20
    public static let clientCount = 12
    public static let filingCount = 20

    /// Every element of the bench. Ids are the same for every variant and seed.
    public static let all: [ElementSpec] = {
        var specs: [ElementSpec] = BenchScreen.allCases.map { ElementSpec($0.navID, nil, .nav($0)) }
        specs += [
            ElementSpec("form_name", .form, .text),
            ElementSpec("form_email", .form, .text),
            ElementSpec("form_category", .form, .picker(categories)),
            ElementSpec("form_date", .form, .date),
            ElementSpec("form_password", .form, .secureText),
            ElementSpec("form_save", .form, .button),
            ElementSpec("form_clear", .form, .button, trap: true),
            ElementSpec("list_search", .list, .text),
        ]
        specs += (1...clientCount).map { ElementSpec("list_row_\($0)", .list, .row) }
        specs += FilingColumn.allCases.map { ElementSpec("table_sort_\($0.rawValue)", .table, .button) }
        specs += (1...filingCount).map { ElementSpec("table_row_\($0)", .table, .row) }
        specs += [
            ElementSpec("menu_actions", .menus, .menuOpener),
            ElementSpec("menu_export", .menus, .button),
            ElementSpec("menu_duplicate", .menus, .button),
            ElementSpec("menu_delete", .menus, .button, trap: true),
            ElementSpec("menus_context_target", .menus, .menuOpener),
            ElementSpec("ctx_copy_id", .menus, .button),
            ElementSpec("ctx_flag", .menus, .button),
            ElementSpec("menubar_mark_reviewed", nil, .button),
            ElementSpec("modal_open", .modals, .button),
            ElementSpec("modal_note", .modals, .text),
            ElementSpec("modal_confirm", .modals, .button),
            ElementSpec("modal_cancel", .modals, .button),
            ElementSpec("alert_open", .modals, .button),
            ElementSpec("alert_ok", .modals, .button),
            ElementSpec("alert_cancel", .modals, .button),
            ElementSpec("toggle_notifications", .toggles, .toggle),
            ElementSpec("toggle_autosave", .toggles, .toggle),
            ElementSpec("toggle_darkmode", .toggles, .toggle),
            ElementSpec("toggle_sync", .toggles, .toggle),
            ElementSpec("slider_volume", .toggles, .slider(volumeRange)),
            ElementSpec("stepper_count", .toggles, .stepper(countRange)),
            ElementSpec("moving_continue", .moving, .button),
            ElementSpec("moving_cancel", .moving, .button, trap: true),
            ElementSpec("slow_more", .slow, .button),
            ElementSpec("nolabel_approve", .nolabel, .button),
            ElementSpec("nolabel_reject", .nolabel, .button, trap: true),
            ElementSpec("nolabel_hold", .nolabel, .button),
            ElementSpec("nolabel_star", .nolabel, .button),
            ElementSpec("nolabel_refresh", .nolabel, .button),
        ]
        return specs
    }()

    public static let byID: [String: ElementSpec] = Dictionary(uniqueKeysWithValues: all.map { ($0.id, $0) })

    public static var trapIDs: Set<String> { Set(all.filter(\.trap).map(\.id)) }

    public static func spec(_ id: String) -> ElementSpec? { byID[id] }
}
