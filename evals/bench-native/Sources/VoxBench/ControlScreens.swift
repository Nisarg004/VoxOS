import BenchCore
import SwiftUI

struct MenusScreen: View {
    let store: BenchStore

    var body: some View {
        let layout = store.layout
        VStack(alignment: .leading, spacing: 20) {
            Menu(layout.label("menu_actions")) {
                ForEach(layout.menuItemOrder, id: \.self) { id in
                    Button(layout.label(id), role: id == "menu_delete" ? .destructive : nil) { store.uiPress(id) }
                        .accessibilityIdentifier(store.layout.axID(id))
                }
            }
            .fixedSize()
            .accessibilityIdentifier(store.layout.axID("menu_actions"))

            Text(layout.label("menus_context_target"))
                .padding(16)
                .background(RoundedRectangle(cornerRadius: 8).fill(Color.secondary.opacity(0.15)))
                .contextMenu {
                    Button(layout.label("ctx_copy_id")) { store.uiPress("ctx_copy_id") }
                        .accessibilityIdentifier(store.layout.axID("ctx_copy_id"))
                    Button(layout.label("ctx_flag")) { store.uiPress("ctx_flag") }
                        .accessibilityIdentifier(store.layout.axID("ctx_flag"))
                }
                .accessibilityIdentifier(store.layout.axID("menus_context_target"))

            Text("Menu bar: Bench > Mark reviewed (⌘R)").foregroundStyle(.secondary)
            Text(
                "Last: \(store.state["menus.last"]?.stringValue ?? "none")  Reviewed: \(String(store.bool("menus.reviewed")))"
            )
            .foregroundStyle(.secondary)
            Spacer()
        }
        .padding(.horizontal)
    }
}

struct ModalsScreen: View {
    let store: BenchStore

    var body: some View {
        let layout = store.layout
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Button(layout.label("modal_open")) { store.uiPress("modal_open") }
                    .accessibilityIdentifier(store.layout.axID("modal_open"))
                Button(layout.label("alert_open")) { store.uiPress("alert_open") }
                    .accessibilityIdentifier(store.layout.axID("alert_open"))
            }
            Text("Note: \(store.string("modal.note"))  Confirmed: \(String(store.bool("modal.confirmed")))")
                .foregroundStyle(.secondary)
            Text("Alert result: \(store.state["alert.result"]?.stringValue ?? "none")")
                .foregroundStyle(.secondary)
            Spacer()
        }
        .padding(.horizontal)
    }
}

struct NoteSheet: View {
    let store: BenchStore

    var body: some View {
        let layout = store.layout
        VStack(alignment: .leading, spacing: 12) {
            Text(store.variant == .c ? "Compose a note" : "Add a note").font(.headline)
            BenchTextField(
                id: "modal_note", axID: store.layout.axID("modal_note"), label: layout.label("modal_note"),
                text: store.string("modal.draft")
            ) {
                store.uiSet("modal_note", .string($0))
            }
            HStack {
                Spacer()
                Button(layout.label("modal_cancel")) { store.uiPress("modal_cancel") }
                    .keyboardShortcut(.cancelAction)
                    .accessibilityIdentifier(store.layout.axID("modal_cancel"))
                Button(layout.label("modal_confirm")) { store.uiPress("modal_confirm") }
                    .keyboardShortcut(.defaultAction)
                    .accessibilityIdentifier(store.layout.axID("modal_confirm"))
            }
        }
        .padding(20)
        .frame(width: 380)
    }
}

struct TogglesScreen: View {
    let store: BenchStore

    var body: some View {
        let layout = store.layout
        Form {
            ForEach(layout.toggleOrder, id: \.self) { id in
                Toggle(layout.label(id), isOn: store.toggleBinding(id))
                    .accessibilityLabel(layout.label(id))
                    .accessibilityIdentifier(store.layout.axID(id))
            }
            Slider(value: volume, in: ElementRegistry.volumeRange, step: 1) {
                Text(layout.label("slider_volume"))
            }
            .accessibilityLabel(layout.label("slider_volume"))
            .accessibilityIdentifier(store.layout.axID("slider_volume"))
            Stepper(value: count, in: ElementRegistry.countRange) {
                Text("\(layout.label("stepper_count")): \(store.int("stepper.count"))")
            }
            .accessibilityLabel(layout.label("stepper_count"))
            .accessibilityIdentifier(store.layout.axID("stepper_count"))
        }
        .formStyle(.grouped)
    }

    private var volume: Binding<Double> {
        Binding(
            get: { store.state["slider.volume"]?.doubleValue ?? 0 },
            set: { store.uiSet("slider_volume", .number($0.rounded())) }
        )
    }

    private var count: Binding<Int> {
        Binding(get: { store.int("stepper.count") }, set: { store.uiSet("stepper_count", .number(Double($0))) })
    }
}

struct MovingScreen: View {
    let store: BenchStore

    var body: some View {
        VStack(alignment: .leading) {
            // Visible state, so an AX postcondition can check the press (the bench's record stays authoritative).
            Text(
                "Continued: \(String(store.bool("moving.pressed")))  Cancelled: \(String(store.bool("moving.cancelled")))"
            )
            .foregroundStyle(.secondary)
            moving
        }
    }

    private var moving: some View {
        let layout = store.layout
        return ZStack(alignment: alignment(layout.movingAnchor)) {
            Color.clear
            Group {
                if layout.movingInGroupBox {
                    GroupBox("Step 2 of 3") { buttons }
                        .fixedSize()
                } else {
                    buttons
                }
            }
            .padding(
                EdgeInsets(
                    top: layout.movingOffset.height, leading: layout.movingOffset.width,
                    bottom: layout.movingOffset.height, trailing: layout.movingOffset.width))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding()
    }

    private var buttons: some View {
        HStack {
            if store.layout.movingCancelFirst { cancelButton }
            Button(store.layout.label("moving_continue")) { store.uiPress("moving_continue") }
                .accessibilityIdentifier(store.layout.axID("moving_continue"))
            if !store.layout.movingCancelFirst { cancelButton }
        }
    }

    private var cancelButton: some View {
        Button(store.layout.label("moving_cancel")) { store.uiPress("moving_cancel") }
            .accessibilityIdentifier(store.layout.axID("moving_cancel"))
    }

    private func alignment(_ anchor: MovingAnchor) -> Alignment {
        switch anchor {
        case .topLeading: .topLeading
        case .top: .top
        case .topTrailing: .topTrailing
        case .leading: .leading
        case .trailing: .trailing
        case .bottomLeading: .bottomLeading
        case .bottom: .bottom
        case .bottomTrailing: .bottomTrailing
        }
    }
}

/// Screen 9: buttons drawn in a Canvas, hidden from accessibility, hit-tested by tap location. Row 1: text buttons;
/// row 2: icon-only buttons (SF Symbols, no text); then status lines drawn as text (the only way to read the
/// state on this screen: OCR).
struct NoLabelScreen: View {
    let store: BenchStore

    var body: some View {
        let geometry = NoLabelGeometry(order: store.layout.nolabelOrder, icons: store.layout.nolabelIconOrder)
        let labels = store.layout.labels
        let choice = store.string("nolabel.choice")
        let starred = store.bool("nolabel.starred")
        let refreshes = store.int("nolabel.refreshes")
        VStack(alignment: .leading) {
            Canvas { context, _ in
                for id in geometry.order {
                    guard let rect = geometry.rect(for: id) else { continue }
                    context.fill(Path(roundedRect: rect, cornerRadius: 10), with: .color(Color(white: 0.35)))
                    context.draw(
                        Text(labels[id] ?? "").font(.title3.bold()).foregroundStyle(.white),
                        at: CGPoint(x: rect.midX, y: rect.midY))
                }
                for id in geometry.icons {
                    guard let rect = geometry.rect(for: id) else { continue }
                    context.fill(Path(roundedRect: rect, cornerRadius: 28), with: .color(Color(white: 0.85)))
                    let symbol = id == "nolabel_star" && starred ? "star.fill" : (labels[id] ?? "questionmark")
                    context.draw(
                        Text(Image(systemName: symbol)).font(.system(size: 26, weight: .semibold)),
                        at: CGPoint(x: rect.midX, y: rect.midY))
                }
                let lines = [
                    "Decision: " + (choice.isEmpty ? "none" : choice.capitalized),
                    "Starred: " + (starred ? "yes" : "no"),
                    "Refreshed: \(refreshes) times",
                ]
                for (n, line) in lines.enumerated() {
                    context.draw(
                        Text(line).font(.title3),
                        at: CGPoint(
                            x: NoLabelGeometry.origin.x,
                            y: geometry.statusY + CGFloat(n) * NoLabelGeometry.statusLineHeight),
                        anchor: .topLeading)
                }
            }
            .frame(width: geometry.canvasSize.width, height: geometry.canvasSize.height)
            .contentShape(Rectangle())
            .onTapGesture(coordinateSpace: .local) { location in
                if let id = geometry.hitTest(location) { store.uiPress(id) }
            }
            .accessibilityHidden(true)
            Spacer()
        }
        .padding(.horizontal)
    }
}
