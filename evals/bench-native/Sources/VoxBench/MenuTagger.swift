import AppKit
import BenchCore

/// SwiftUI does not carry `.accessibilityIdentifier` over to the `NSMenuItem`s it builds for `Menu`,
/// `.contextMenu` and `CommandMenu`. This sets the item identifiers (exposed as `AXIdentifier`) by matching the
/// current layout's labels, whenever a menu is built or opened.
@MainActor
final class MenuTagger: NSObject {
    static let popupIDs = ["menu_export", "menu_duplicate", "menu_delete", "ctx_copy_id", "ctx_flag"]
    static let menuBarIDs = ["menubar_mark_reviewed"]

    private let store: BenchStore
    init(store: BenchStore) {
        self.store = store
        super.init()
        // Menus are built and tracked on the main thread.
        for name in [NSMenu.didBeginTrackingNotification, NSMenu.didAddItemNotification] {
            NotificationCenter.default.addObserver(self, selector: #selector(menuChanged(_:)), name: name, object: nil)
        }
        tagMenuBar()
        // SwiftUI rebuilds or updates the menu-bar items at times we cannot observe (launch, reset, key-window
        // changes) and drops the identifier, so re-check the one Bench menu a few times a second.
        let timer = Timer(timeInterval: 0.25, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tagMenuBar() }
        }
        RunLoop.main.add(timer, forMode: .common)
    }

    @objc private func menuChanged(_ notification: Notification) {
        tag(notification.object as? NSMenu)
    }

    /// Tags the "Bench" menu-bar menu (only that one: the Edit menu has its own "Delete").
    func tagMenuBar() {
        guard let bench = NSApp.mainMenu?.items.first(where: { $0.title == "Bench" })?.submenu else { return }
        apply(Self.menuBarIDs, to: bench)
    }

    private func tag(_ menu: NSMenu?) {
        guard let menu else { return }
        if isInMainMenu(menu) {
            tagMenuBar()
        } else {
            apply(Self.popupIDs, to: menu)
        }
    }

    private func apply(_ ids: [String], to menu: NSMenu) {
        let layout = store.layout
        for item in menu.items {
            if let id = ids.first(where: { layout.label($0) == item.title }),
                item.identifier?.rawValue != layout.axID(id)
            {
                item.identifier = NSUserInterfaceItemIdentifier(layout.axID(id))
            }
        }
    }

    private func isInMainMenu(_ menu: NSMenu) -> Bool {
        var current: NSMenu? = menu
        while let candidate = current {
            if candidate === NSApp.mainMenu { return true }
            current = candidate.supermenu
        }
        return false
    }
}
