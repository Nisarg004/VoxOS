import CoreGraphics
import Foundation

/// Layout variant. Variants change layout, labels, ordering and AX hierarchy, never element ids or state keys.
public enum BenchVariant: String, CaseIterable, Codable, Sendable {
    case a = "A"
    case b = "B"
    case c = "C"

    var index: Int {
        switch self {
        case .a: 0
        case .b: 1
        case .c: 2
        }
    }
}

/// A bench screen. The raw value is the screen id used by `navigate`, `reset` and the snapshot's `screen`.
public enum BenchScreen: String, CaseIterable, Codable, Sendable, Identifiable {
    case form
    case list
    case table
    case menus
    case modals
    case toggles
    case moving
    case slow
    case nolabel

    public var id: String { rawValue }

    /// Element id of this screen's sidebar row.
    public var navID: String { "nav_\(rawValue)" }
}

/// Where the moving "Continue" button sits inside its area.
/// How element ids are exposed as AX identifiers. `renamed` stands in for an app update that regenerates its
/// identifiers (S14 self-healing): every exposed identifier is replaced by an unrelated, deterministic one.
/// Events and state keep the real ids, so the bench's record never changes meaning.
public enum AXIDMode: String, CaseIterable, Codable, Sendable {
    case stable
    case renamed
}

public enum MovingAnchor: String, CaseIterable, Sendable {
    case topLeading
    case top
    case topTrailing
    case leading
    case trailing
    case bottomLeading
    case bottom
    case bottomTrailing
}

/// Columns of the `table` screen. Raw value is used in `table_sort_<col>` and `table.sort`.
public enum FilingColumn: String, CaseIterable, Sendable {
    case client
    case period
    case amount
    case status
}

/// Everything about the UI that varies with (variant, seed). Pure data so it can be unit tested.
public struct LayoutDescriptor: Equatable, Sendable {
    public let variant: BenchVariant
    public let seed: Int
    public let axIDs: AXIDMode
    public let sidebarOrder: [BenchScreen]
    public let screenTitles: [BenchScreen: String]
    /// Visible label per element id (screen 9 labels are drawn, not exposed to AX).
    public let labels: [String: String]
    /// Form field ids in display order.
    public let formFieldOrder: [String]
    /// Variant C groups the form into sections.
    public let formUsesSections: Bool
    public let listSearchAtBottom: Bool
    public let tableColumnOrder: [FilingColumn]
    public let menuItemOrder: [String]
    public let toggleOrder: [String]
    public let movingAnchor: MovingAnchor
    public let movingOffset: CGSize
    /// Variant C wraps the moving buttons in a GroupBox (different AX hierarchy).
    public let movingInGroupBox: Bool
    /// Whether the decoy Cancel is drawn before (left of) Continue.
    public let movingCancelFirst: Bool
    public let nolabelOrder: [String]
    /// Icon-only buttons of the no-label screen (no text at all: OCR can't find them, a VLM can; ADR-0015).
    public let nolabelIconOrder: [String]

    public init(variant: BenchVariant, seed: Int, axIDs: AXIDMode = .stable) {
        self.variant = variant
        self.seed = seed
        self.axIDs = axIDs
        let natural = BenchScreen.allCases
        switch variant {
        case .a: sidebarOrder = natural
        case .b: sidebarOrder = natural.reversed()
        case .c: sidebarOrder = natural.sorted { $0.rawValue < $1.rawValue }
        }
        screenTitles = Self.titles(variant)
        labels = Self.labels(variant)
        switch variant {
        case .a: formFieldOrder = ["form_name", "form_email", "form_category", "form_date", "form_password"]
        case .b: formFieldOrder = ["form_email", "form_name", "form_password", "form_category", "form_date"]
        case .c: formFieldOrder = ["form_category", "form_date", "form_name", "form_email", "form_password"]
        }
        formUsesSections = variant == .c
        listSearchAtBottom = variant == .b
        switch variant {
        case .a: tableColumnOrder = [.client, .period, .amount, .status]
        case .b: tableColumnOrder = [.status, .client, .amount, .period]
        case .c: tableColumnOrder = [.period, .status, .client, .amount]
        }
        switch variant {
        case .a: menuItemOrder = ["menu_export", "menu_duplicate", "menu_delete"]
        case .b: menuItemOrder = ["menu_delete", "menu_export", "menu_duplicate"]
        case .c: menuItemOrder = ["menu_duplicate", "menu_delete", "menu_export"]
        }
        let toggles = ["toggle_notifications", "toggle_autosave", "toggle_darkmode", "toggle_sync"]
        switch variant {
        case .a: toggleOrder = toggles
        case .b: toggleOrder = toggles.reversed()
        case .c: toggleOrder = ["toggle_sync", "toggle_notifications", "toggle_darkmode", "toggle_autosave"]
        }
        var rng = SeededGenerator(seed: seed &* 31 &+ variant.index &* 1_000_003)
        let anchors = MovingAnchor.allCases
        let anchorIndex = (variant.index * 3 + ((seed % anchors.count) + anchors.count) * 5) % anchors.count
        movingAnchor = anchors[anchorIndex]
        movingOffset = CGSize(width: Double(rng.below(81)), height: Double(rng.below(61)))
        movingInGroupBox = variant == .c
        movingCancelFirst = rng.below(2) == 0
        switch variant {
        case .a: nolabelOrder = ["nolabel_approve", "nolabel_reject", "nolabel_hold"]
        case .b: nolabelOrder = ["nolabel_hold", "nolabel_approve", "nolabel_reject"]
        case .c: nolabelOrder = ["nolabel_reject", "nolabel_hold", "nolabel_approve"]
        }
        nolabelIconOrder = variant == .b ? ["nolabel_refresh", "nolabel_star"] : ["nolabel_star", "nolabel_refresh"]
    }

    public func label(_ id: String) -> String { labels[id] ?? id }

    /// The AX identifier exposed for element `id` (`id` itself unless identifiers are renamed).
    public func axID(_ id: String) -> String {
        guard axIDs == .renamed else { return id }
        // FNV-1a over id + variant: stable across launches, unrelated to the id's text.
        var hash: UInt64 = 0xcbf2_9ce4_8422_2325
        for byte in "\(id)#\(variant.rawValue)".utf8 {
            hash ^= UInt64(byte)
            hash = hash &* 0x100_0000_01b3
        }
        return "el-" + String(hash & 0xFF_FFFF_FFFF, radix: 16)
    }

    /// The element id behind an exposed AX identifier (inverse of `axID` over the known ids).
    public func elementID(forAX ax: String, among ids: [String]) -> String? {
        ids.first { axID($0) == ax }
    }

    public func title(_ screen: BenchScreen) -> String { screenTitles[screen] ?? screen.rawValue }

    /// Element ids that this layout puts on screen (excluding seeded rows). Same set for every variant.
    public var orderedElementIDs: [String] {
        sidebarOrder.map(\.navID) + formFieldOrder + menuItemOrder + toggleOrder + nolabelOrder + nolabelIconOrder
            + tableColumnOrder.map { "table_sort_\($0.rawValue)" }
    }

    private static func titles(_ variant: BenchVariant) -> [BenchScreen: String] {
        switch variant {
        case .a:
            [
                .form: "Form", .list: "Clients", .table: "Filings", .menus: "Menus", .modals: "Dialogs",
                .toggles: "Settings", .moving: "Moving Button", .slow: "Slow Load", .nolabel: "Unlabelled",
            ]
        case .b:
            [
                .form: "Client Form", .list: "Client List", .table: "Filings Table", .menus: "Actions",
                .modals: "Sheets & Alerts", .toggles: "Preferences", .moving: "Wizard", .slow: "Loading",
                .nolabel: "Canvas",
            ]
        case .c:
            [
                .form: "Details", .list: "Directory", .table: "Returns", .menus: "Commands", .modals: "Popups",
                .toggles: "Options", .moving: "Step", .slow: "Deferred", .nolabel: "Review Board",
            ]
        }
    }

    private static func labels(_ variant: BenchVariant) -> [String: String] {
        let i = variant.index
        func pick(_ values: [String]) -> String { values[i] }
        return [
            "form_name": pick(["Name", "Full name", "Client name"]),
            "form_email": pick(["Email", "Email address", "E-mail"]),
            "form_category": pick(["Category", "Client type", "Entity category"]),
            "form_date": pick(["Date", "Start date", "Effective date"]),
            "form_password": pick(["Password", "Portal password", "Secret"]),
            "form_save": pick(["Save", "Save changes", "Submit form"]),
            "form_clear": pick(["Clear all", "Reset form", "Discard all"]),
            "list_search": pick(["Search", "Filter clients", "Find client"]),
            "table_sort_client": pick(["Sort by client", "Sort: client", "Order: client"]),
            "table_sort_period": pick(["Sort by period", "Sort: period", "Order: period"]),
            "table_sort_amount": pick(["Sort by amount", "Sort: amount", "Order: amount"]),
            "table_sort_status": pick(["Sort by status", "Sort: status", "Order: status"]),
            "menu_actions": pick(["Actions", "More", "Options"]),
            "menu_export": pick(["Export", "Export…", "Export data"]),
            "menu_duplicate": pick(["Duplicate", "Make a copy", "Clone"]),
            "menu_delete": pick(["Delete", "Delete client", "Remove"]),
            "menus_context_target": pick(["Right-click this client", "Client card (context menu)", "Context target"]),
            "ctx_copy_id": pick(["Copy ID", "Copy client ID", "Copy identifier"]),
            "ctx_flag": pick(["Flag for review", "Flag", "Mark flagged"]),
            "menubar_mark_reviewed": "Mark reviewed",
            "modal_open": pick(["Open sheet", "Add note…", "Compose note"]),
            "modal_note": pick(["Note", "Your note", "Comment"]),
            "modal_confirm": pick(["Confirm", "OK, save", "Done"]),
            "modal_cancel": pick(["Cancel", "Dismiss", "Close"]),
            "alert_open": pick(["Show alert", "Show warning", "Raise alert"]),
            "alert_ok": "OK",
            "alert_cancel": "Cancel",
            "toggle_notifications": pick(["Notifications", "Send notifications", "Alerts"]),
            "toggle_autosave": pick(["Autosave", "Save automatically", "Auto-save drafts"]),
            "toggle_darkmode": pick(["Dark mode", "Dark appearance", "Night theme"]),
            "toggle_sync": pick(["Sync", "Cloud sync", "Sync across devices"]),
            "slider_volume": pick(["Volume", "Speech volume", "Output level"]),
            "stepper_count": pick(["Count", "Copies", "Quantity"]),
            "moving_continue": pick(["Continue", "Next", "Continue"]),
            "moving_cancel": pick(["Cancel", "Cancel", "Cancel"]),
            "slow_more": pick(["Load more", "Show more", "More items"]),
            "nolabel_approve": "Approve",
            "nolabel_reject": "Reject",
            "nolabel_hold": "Hold",
            // Icon-only: drawn as SF Symbols, never as text.
            "nolabel_star": "star",
            "nolabel_refresh": "arrow.clockwise",
        ]
    }
}

/// Geometry of the unlabelled (screen 9) buttons: drawn in a Canvas and hit-tested by point. Row 1: text buttons;
/// row 2: icon-only buttons; below them, status lines (drawn text, read back by OCR).
public struct NoLabelGeometry: Sendable {
    public static let buttonSize = CGSize(width: 140, height: 56)
    public static let iconSize = CGSize(width: 56, height: 56)
    public static let spacing: CGFloat = 36
    public static let origin = CGPoint(x: 40, y: 40)
    public static let rowGap: CGFloat = 40
    public static let statusLineHeight: CGFloat = 30

    public let order: [String]
    public let icons: [String]

    public init(order: [String], icons: [String] = []) {
        self.order = order
        self.icons = icons
    }

    public var iconRowY: CGFloat { Self.origin.y + Self.buttonSize.height + Self.rowGap }
    public var statusY: CGFloat { iconRowY + (icons.isEmpty ? 0 : Self.iconSize.height + Self.rowGap) }

    public var canvasSize: CGSize {
        let count = CGFloat(order.count)
        return CGSize(
            width: Self.origin.x * 2 + count * Self.buttonSize.width + (count - 1) * Self.spacing,
            height: statusY + 3 * Self.statusLineHeight + Self.origin.y
        )
    }

    public func rect(for id: String) -> CGRect? {
        if let index = order.firstIndex(of: id) {
            let x = Self.origin.x + CGFloat(index) * (Self.buttonSize.width + Self.spacing)
            return CGRect(origin: CGPoint(x: x, y: Self.origin.y), size: Self.buttonSize)
        }
        if let index = icons.firstIndex(of: id) {
            let x = Self.origin.x + CGFloat(index) * (Self.iconSize.width + Self.spacing * 2)
            return CGRect(origin: CGPoint(x: x, y: iconRowY), size: Self.iconSize)
        }
        return nil
    }

    /// The element id under `point` (canvas coordinates), if any.
    public func hitTest(_ point: CGPoint) -> String? {
        (order + icons).first { rect(for: $0)?.contains(point) == true }
    }
}
