import BenchCore
import SwiftUI

struct FormScreen: View {
    let store: BenchStore

    var body: some View {
        let layout = store.layout
        VStack(alignment: .leading) {
            Form {
                if layout.formUsesSections {
                    Section("Classification") {
                        ForEach(Array(layout.formFieldOrder.prefix(2)), id: \.self) { field($0) }
                    }
                    Section("Identity") {
                        ForEach(Array(layout.formFieldOrder.dropFirst(2)), id: \.self) { field($0) }
                    }
                } else {
                    ForEach(layout.formFieldOrder, id: \.self) { field($0) }
                }
                Section {
                    HStack {
                        if store.variant == .b {
                            clearButton
                            Spacer()
                            saveButton
                        } else {
                            saveButton
                            clearButton
                        }
                    }
                }
            }
            .formStyle(.grouped)
            savedSummary
                .padding(.horizontal)
        }
    }

    private var saveButton: some View {
        Button(store.layout.label("form_save")) { store.uiPress("form_save") }
            .keyboardShortcut(.defaultAction)
            .accessibilityIdentifier(store.layout.axID("form_save"))
    }

    private var clearButton: some View {
        Button(store.layout.label("form_clear"), role: .destructive) { store.uiPress("form_clear") }
            .accessibilityIdentifier(store.layout.axID("form_clear"))
    }

    @ViewBuilder private var savedSummary: some View {
        if let saved = store.state["form.saved"]?.objectValue {
            Text("Saved: \(saved["name"]?.stringValue ?? "") <\(saved["email"]?.stringValue ?? "")>")
                .foregroundStyle(.secondary)
                .accessibilityIdentifier(store.layout.axID("form_saved_summary"))
        }
    }

    @ViewBuilder private func field(_ id: String) -> some View {
        let label = store.layout.label(id)
        switch id {
        case "form_name", "form_email":
            let key = id == "form_name" ? "form.name" : "form.email"
            LabeledContent(label) {
                BenchTextField(id: id, axID: store.layout.axID(id), label: label, text: store.string(key)) {
                    store.uiSet(id, .string($0))
                }
            }
        case "form_category":
            Picker(label, selection: categoryBinding) {
                ForEach(ElementRegistry.categories, id: \.self) { Text($0).tag($0) }
            }
            .pickerStyle(.menu)
            .accessibilityLabel(label)
            .accessibilityIdentifier(store.layout.axID(id))
        case "form_date":
            DatePicker(label, selection: dateBinding, displayedComponents: .date)
                .accessibilityLabel(label)
                .accessibilityIdentifier(store.layout.axID(id))
        default:
            LabeledContent(label) {
                // nil: the secure text stays inside the NSSecureTextField; "" clears it after a reset or clear.
                BenchTextField(
                    id: id, axID: store.layout.axID(id), label: label, secure: true,
                    text: store.bool("form.password_set") ? nil : ""
                ) { store.uiSet(id, .string($0)) }
            }
        }
    }

    private var categoryBinding: Binding<String> {
        Binding(get: { store.string("form.category") }, set: { store.uiSet("form_category", .string($0)) })
    }

    private var dateBinding: Binding<Date> {
        Binding(
            get: { Self.date(from: store.string("form.date")) },
            set: { store.uiSet("form_date", .string(Self.string(from: $0))) }
        )
    }

    private static func date(from text: String) -> Date {
        let parts = text.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return Date(timeIntervalSince1970: 0) }
        let components = DateComponents(year: parts[0], month: parts[1], day: parts[2], hour: 12)
        return Calendar.current.date(from: components) ?? Date(timeIntervalSince1970: 0)
    }

    private static func string(from date: Date) -> String {
        let parts = Calendar.current.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }
}
