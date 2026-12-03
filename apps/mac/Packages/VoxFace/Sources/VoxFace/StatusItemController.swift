import AppKit
import SwiftUI
import VoxCore

/// The menu bar item (PRD §11.2): status glyph + mode badge and the quick menu.
@MainActor
public final class StatusItemController: NSObject, NSWindowDelegate {
    private let model: AppModel
    private let statusItem: NSStatusItem
    private var consoleWindow: NSWindow?

    public init(model: AppModel) {
        self.model = model
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        super.init()
        statusItem.menu = makeMenu()
        updateButton()
        observe()
    }

    private func makeMenu() -> NSMenu {
        let menu = NSMenu()
        menu.autoenablesItems = false
        func disabled(_ title: String) -> NSMenuItem {
            let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            item.isEnabled = false
            return item
        }
        menu.addItem(disabled("Start listening (Phase 3)"))
        menu.addItem(disabled("Teach (Phase 6)"))
        let console = NSMenuItem(title: "Console…", action: #selector(openConsole), keyEquivalent: ",")
        console.target = self
        menu.addItem(console)
        menu.addItem(disabled("Pause all"))
        menu.addItem(.separator())
        let quit = NSMenuItem(title: "Quit VoxOS", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.addItem(quit)
        return menu
    }

    /// Re-renders the glyph whenever brain or connection state changes.
    private func observe() {
        withObservationTracking {
            _ = model.brainState
            _ = model.connection
        } onChange: { [weak self] in
            Task { @MainActor in
                self?.updateButton()
                self?.observe()
            }
        }
    }

    private func updateButton() {
        guard let button = statusItem.button else { return }
        let (symbol, description): (String, String) =
            switch (model.brainState, model.connection) {
            case (.running, .connected): ("waveform.circle.fill", "VoxOS: brain connected")
            case (.crashLoop, _): ("exclamationmark.triangle.fill", "VoxOS: brain crash loop")
            default: ("waveform.circle", "VoxOS: brain \(model.brainState.description)")
            }
        button.image = NSImage(systemSymbolName: symbol, accessibilityDescription: description)
        button.image?.isTemplate = true
        button.imagePosition = .imageLeading
        button.title = " \(model.modeBadge)"
        button.toolTip = description
    }

    @objc public func openConsole() {
        if consoleWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 620, height: 720),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered,
                defer: false
            )
            window.title = "VoxOS Console"
            window.isReleasedWhenClosed = false
            window.appearance = NSAppearance(named: .darkAqua)
            window.backgroundColor = NSColor(red: 0x0A / 255, green: 0x0B / 255, blue: 0x0D / 255, alpha: 1)
            window.contentViewController = NSHostingController(rootView: ConsoleView(model: model))
            window.delegate = self
            window.center()
            consoleWindow = window
        }
        NSApp.activate(ignoringOtherApps: true)
        consoleWindow?.makeKeyAndOrderFront(nil)
    }

    /// Tear the view down on close so its 1 s permission re-check stops.
    public func windowWillClose(_ notification: Notification) {
        consoleWindow?.contentViewController = nil
        consoleWindow?.delegate = nil
        consoleWindow = nil
    }
}
