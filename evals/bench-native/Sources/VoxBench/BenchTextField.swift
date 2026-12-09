import AppKit
import SwiftUI

/// A text field that reports every change, including values written through the Accessibility API
/// (`AXValue`), to the bench. SwiftUI's own `TextField`/`SecureField` update the visible text on an AX write but
/// never call their binding, so the bench's record would silently miss VoxOS's `set_value` (or, worse, a secure
/// field being typed into).
struct BenchTextField: NSViewRepresentable {
    let id: String
    /// The identifier exposed to AX (`layout.axID(id)`; differs from `id` when identifiers are renamed).
    var axID: String? = nil
    let label: String
    var secure = false
    /// The value to show; nil leaves the field alone (secure fields: the store never holds the text).
    let text: String?
    let onChange: (String) -> Void

    func makeNSView(context: Context) -> NSTextField {
        let field: NSTextField = secure ? ReportingSecureTextField() : ReportingTextField()
        field.identifier = NSUserInterfaceItemIdentifier(axID ?? id)
        field.delegate = context.coordinator
        field.bezelStyle = .roundedBezel
        field.lineBreakMode = .byTruncatingTail
        field.usesSingleLineMode = true
        (field as? ReportingTextField)?.coordinator = context.coordinator
        (field as? ReportingSecureTextField)?.coordinator = context.coordinator
        return field
    }

    func updateNSView(_ field: NSTextField, context: Context) {
        context.coordinator.onChange = onChange
        let exposed = axID ?? id
        if field.identifier?.rawValue != exposed { field.identifier = NSUserInterfaceItemIdentifier(exposed) }
        field.placeholderString = label
        field.setAccessibilityLabel(label)
        // Programmatic writes do not call the delegate, so this never echoes back into the store.
        if let text, field.stringValue != text { field.stringValue = text }
    }

    func makeCoordinator() -> Coordinator { Coordinator(onChange: onChange) }

    @MainActor
    final class Coordinator: NSObject, NSTextFieldDelegate {
        var onChange: (String) -> Void

        init(onChange: @escaping (String) -> Void) { self.onChange = onChange }

        func controlTextDidChange(_ notification: Notification) {
            guard let field = notification.object as? NSTextField else { return }
            onChange(field.stringValue)
        }
    }
}

private final class ReportingTextField: NSTextField {
    weak var coordinator: BenchTextField.Coordinator?

    override func setAccessibilityValue(_ value: Any?) {
        super.setAccessibilityValue(value)
        if let text = value as? String {
            stringValue = text
            coordinator?.onChange(text)
        }
    }
}

private final class ReportingSecureTextField: NSSecureTextField {
    weak var coordinator: BenchTextField.Coordinator?

    override func setAccessibilityValue(_ value: Any?) {
        super.setAccessibilityValue(value)
        if let text = value as? String {
            stringValue = text
            coordinator?.onChange(text)
        }
    }
}
