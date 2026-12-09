import BenchCore
import SwiftUI

struct RootView: View {
    let store: BenchStore

    var body: some View {
        NavigationSplitView {
            List(selection: navigation) {
                ForEach(store.layout.sidebarOrder) { screen in
                    Text(store.layout.title(screen))
                        .tag(screen)
                        .accessibilityIdentifier(store.layout.axID(screen.navID))
                }
            }
            .accessibilityIdentifier(store.layout.axID("sidebar"))
            .navigationSplitViewColumnWidth(min: 180, ideal: 200)
        } detail: {
            ScreenView(store: store, screen: store.screen)
                .id(ViewIdentity(generation: store.resetGeneration, screen: store.screen))
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .sheet(isPresented: sheetBinding) {
            NoteSheet(store: store)
        }
        .alert(Text(alertTitle), isPresented: alertBinding) {
            Button(store.layout.label("alert_ok")) { store.uiPress("alert_ok") }
                .accessibilityIdentifier(store.layout.axID("alert_ok"))
            Button(store.layout.label("alert_cancel"), role: .cancel) { store.uiPress("alert_cancel") }
                .accessibilityIdentifier(store.layout.axID("alert_cancel"))
        } message: {
            Text("This is a bench alert. Choose OK or Cancel.")
        }
    }

    private var alertTitle: String {
        switch store.variant {
        case .a: "Bench alert"
        case .b: "Warning"
        case .c: "Please confirm"
        }
    }

    private var navigation: Binding<BenchScreen?> {
        Binding(
            get: { store.screen },
            set: { if let screen = $0 { store.uiNavigate(screen) } }
        )
    }

    private var sheetBinding: Binding<Bool> {
        Binding(
            get: { store.sheetPresented },
            set: { if !$0 && store.sheetPresented { store.sheetDismissedBySystem() } }
        )
    }

    private var alertBinding: Binding<Bool> {
        Binding(
            get: { store.alertPresented },
            set: { if !$0 && store.alertPresented { store.alertDismissedBySystem() } }
        )
    }
}

private struct ViewIdentity: Hashable {
    let generation: Int
    let screen: BenchScreen
}

struct ScreenView: View {
    let store: BenchStore
    let screen: BenchScreen

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(store.layout.title(screen))
                .font(.title2.bold())
                .accessibilityIdentifier(store.layout.axID("screen_title"))
                .padding([.top, .horizontal])
            content
        }
    }

    @ViewBuilder private var content: some View {
        switch screen {
        case .form: FormScreen(store: store)
        case .list: ListScreen(store: store)
        case .table: TableScreen(store: store)
        case .menus: MenusScreen(store: store)
        case .modals: ModalsScreen(store: store)
        case .toggles: TogglesScreen(store: store)
        case .moving: MovingScreen(store: store)
        case .slow: SlowScreen(store: store)
        case .nolabel: NoLabelScreen(store: store)
        }
    }
}

extension BenchStore {
    func toggleBinding(_ id: String) -> Binding<Bool> {
        let key = "toggles." + id.dropFirst("toggle_".count)
        return Binding(get: { self.bool(key) }, set: { self.uiSet(id, .bool($0)) })
    }
}
