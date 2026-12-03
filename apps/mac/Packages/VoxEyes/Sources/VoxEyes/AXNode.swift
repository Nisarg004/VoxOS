import ApplicationServices
import CoreGraphics
import Foundation

/// A live accessibility element. Only VoxEyes/VoxHands touch it; it never crosses IPC.
public final class AXElementHandle: @unchecked Sendable, Equatable {
    public let element: AXUIElement

    public init(_ element: AXUIElement) { self.element = element }

    public static func == (lhs: AXElementHandle, rhs: AXElementHandle) -> Bool {
        CFEqual(lhs.element, rhs.element)
    }
}

/// One accessibility element as read from the tree: a value snapshot plus an optional live handle.
///
/// Frames are in global top-left screen points (the AX coordinate space, PRD §4.2 rule 4).
public struct AXNode: Sendable, Equatable {
    public var role: String
    public var subrole: String?
    public var title: String?
    /// `AXDescription` (the accessibility label).
    public var label: String?
    public var help: String?
    public var value: String?
    public var placeholder: String?
    public var identifier: String?
    public var url: String?
    public var enabled: Bool
    public var focused: Bool
    public var frame: CGRect?
    public var children: [AXNode]
    /// Not part of equality.
    public var handle: AXElementHandle?

    public init(
        role: String,
        subrole: String? = nil,
        title: String? = nil,
        label: String? = nil,
        help: String? = nil,
        value: String? = nil,
        placeholder: String? = nil,
        identifier: String? = nil,
        url: String? = nil,
        enabled: Bool = true,
        focused: Bool = false,
        frame: CGRect? = nil,
        children: [AXNode] = [],
        handle: AXElementHandle? = nil
    ) {
        self.role = role
        self.subrole = subrole
        self.title = title
        self.label = label
        self.help = help
        self.value = value
        self.placeholder = placeholder
        self.identifier = identifier
        self.url = url
        self.enabled = enabled
        self.focused = focused
        self.frame = frame
        self.children = children
        self.handle = handle
    }

    public static func == (lhs: AXNode, rhs: AXNode) -> Bool {
        lhs.role == rhs.role && lhs.subrole == rhs.subrole && lhs.title == rhs.title && lhs.label == rhs.label
            && lhs.help == rhs.help && lhs.value == rhs.value && lhs.placeholder == rhs.placeholder
            && lhs.identifier == rhs.identifier && lhs.url == rhs.url && lhs.enabled == rhs.enabled
            && lhs.focused == rhs.focused && lhs.frame == rhs.frame && lhs.children == rhs.children
    }

    /// `AXSecureTextField` role or subrole: never type, paste or report its value (PRD §4.4).
    public var isSecure: Bool { role == AXRoles.secureTextField || subrole == AXRoles.secureTextField }

    /// Number of nodes in this subtree, including self.
    public var count: Int { 1 + children.reduce(0) { $0 + $1.count } }
}

/// Role groups used by pruning (PRD §4.2 rule 3: "actionable role, or text-bearing for reading steps").
public enum AXRoles {
    public static let secureTextField = "AXSecureTextField"
    public static let window = "AXWindow"
    public static let row = "AXRow"

    /// Elements a step can act on.
    public static let actionable: Set<String> = [
        "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXComboBox",
        "AXTextField", "AXSecureTextField", "AXTextArea", "AXSearchField", "AXSlider", "AXIncrementor",
        "AXStepper", "AXLink", "AXMenuItem", "AXMenuBarItem", "AXRow", "AXDisclosureTriangle",
        "AXDateTimeArea", "AXColorWell", "AXSwitch", "AXTab", "AXToggle",
    ]

    /// Elements that only carry text (kept when a step reads the screen).
    public static let textBearing: Set<String> = [
        "AXStaticText", "AXHeading", "AXCell", "AXImage", "AXValueIndicator", "AXLevelIndicator",
        "AXProgressIndicator",
    ]

    /// Containers whose `title` names a section (used as nearby text for the controls inside).
    public static let titledContainers: Set<String> = [
        "AXGroup", "AXBox", "AXSheet", "AXTabGroup", "AXSplitGroup", "AXScrollArea", "AXOutline", "AXTable",
        "AXList", "AXDialog",
    ]

    /// Containers that clip their content: elements outside their frame are not visible.
    public static let clipping: Set<String> = ["AXScrollArea", "AXWindow", "AXSheet"]

    /// Text-input roles (their text lives in `value`).
    public static let textInputs: Set<String> = [
        "AXTextField", "AXSecureTextField", "AXTextArea", "AXSearchField", "AXComboBox",
    ]
}
