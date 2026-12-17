import AppKit
import SwiftUI
import VoxCore
import VoxGuard

/// The menu bar item (PRD §11.2): Pulse glyph + mode badge, and the quick menu (Start listening, Type a
/// command, Teach, Console, Pause all / Resume, Stop, Quit).
@MainActor
public final class StatusItemController: NSObject, NSWindowDelegate, NSMenuDelegate {
    private let model: AppModel
    private let statusItem: NSStatusItem
    private var consoleWindow: NSWindow?
    private var commandWindow: NSWindow?
    private var onboardingWindow: NSWindow?
    private var lastGlyph: String?

    public init(model: AppModel) {
        self.model = model
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        super.init()
        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.delegate = self
        statusItem.menu = menu
        updateButton()
        observe()
        if !model.onboardingDone {
            // First launch: flow A (PRD §11.4), once the brain had a moment to connect.
            Task { @MainActor [weak self] in
                try? await Task.sleep(for: .seconds(1.5))
                self?.openOnboarding()
            }
        }
    }

    @objc public func openOnboarding() {
        if onboardingWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 720, height: 560), styleMask: [.titled, .closable],
                backing: .buffered, defer: false)
            window.title = L10n.t("onb.title")
            window.isReleasedWhenClosed = false
            window.appearance = NSAppearance(named: .darkAqua)
            window.backgroundColor = Theme.NS.graphite
            window.contentViewController = NSHostingController(
                rootView: OnboardingView(model: model) { [weak self] in
                    self?.onboardingWindow?.close()
                    self?.onboardingWindow = nil
                })
            window.center()
            onboardingWindow = window
        }
        NSApp.activate(ignoringOtherApps: true)
        onboardingWindow?.makeKeyAndOrderFront(nil)
    }

    // MARK: Menu (rebuilt each time it opens, so it reflects the run)

    public func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let face = model.face.state
        func item(_ title: String, _ action: Selector?, key: String = "", enabled: Bool = true) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
            i.target = self
            i.isEnabled = enabled && action != nil
            return i
        }
        let connected = model.connection == .connected
        menu.addItem(item(L10n.t("menu.listen"), #selector(startListening), enabled: connected))
        menu.addItem(item(L10n.t("menu.type"), #selector(typeCommand), key: "k", enabled: connected))
        if model.face.teaching != nil {
            menu.addItem(item(L10n.t("menu.teach_stop"), #selector(teachStop), enabled: connected))
        } else {
            menu.addItem(item(L10n.t("menu.teach"), #selector(teachStart), enabled: connected))
        }
        menu.addItem(modeItem())
        menu.addItem(item(L10n.t("menu.console"), #selector(openConsole), key: ","))
        menu.addItem(item(L10n.t("menu.setup"), #selector(openOnboarding)))
        menu.addItem(.separator())
        if face.run?.isPaused == true {
            menu.addItem(item(L10n.t("menu.resume"), #selector(resume), enabled: connected))
            menu.addItem(item(L10n.t("menu.stop"), #selector(stop), enabled: connected))
        } else {
            let active = face.run?.isActive == true
            menu.addItem(item(L10n.t("menu.pause"), #selector(pause), enabled: active))
            menu.addItem(item(L10n.t("menu.stop"), #selector(stop), enabled: active))
        }
        if let run = face.run {
            menu.addItem(.separator())
            let status = item("\(run.title) — \(run.status.rawValue)", nil)
            status.toolTip = "Trace \(run.traceID)"
            menu.addItem(status)
        }
        menu.addItem(.separator())
        menu.addItem(
            NSMenuItem(title: L10n.t("menu.quit"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
    }

    // MARK: Acting mode (ADR-0030)

    /// The Mode submenu: the four modes (checked = in force) and the Drive opt-in. The app enforces the mode.
    func modeItem() -> NSMenuItem {
        let guardState = model.runtime.guardState
        let current = guardState.mode
        let sub = NSMenu()
        for m in ModeChoice.all {
            let i = NSMenuItem(title: L10n.t(m.key), action: #selector(pickMode(_:)), keyEquivalent: "")
            i.target = self
            i.representedObject = m.mode.rawValue
            i.state = m.mode == current ? .on : .off
            i.isEnabled = m.mode != .drive || guardState.driveAllowed
            sub.addItem(i)
        }
        sub.addItem(.separator())
        let allow = NSMenuItem(title: L10n.t("mode.allow_drive"), action: #selector(toggleDrive), keyEquivalent: "")
        allow.target = self
        allow.state = guardState.driveAllowed ? .on : .off
        sub.addItem(allow)
        let top = NSMenuItem(
            title: "\(L10n.t("menu.mode")): \(L10n.t(ModeChoice.key(current)))", action: nil, keyEquivalent: "")
        top.submenu = sub
        return top
    }

    @objc func pickMode(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String, let m = ActingMode(rawValue: raw) else { return }
        let g = model.runtime.guardState
        let now = g.setMode(m)
        ModeSettings(mode: now, driveAllowed: g.driveAllowed).save()
        model.refreshPermissions()  // readiness.json carries the mode for `doctor`
    }

    @objc func toggleDrive() {
        let g = model.runtime.guardState
        let allowed = !g.driveAllowed
        // Taking the opt-in back while in Drive falls back to Background.
        let now = g.setMode(g.mode, driveAllowed: allowed)
        ModeSettings(mode: now, driveAllowed: allowed).save()
        model.refreshPermissions()
    }

    @objc func startListening() { model.runtime.voice.tapToTalk() }
    /// Teaches the app that was in front before the menu opened (the recorder picks the frontmost non-VoxOS app).
    @objc func teachStart() { model.face.teach(.start) }
    @objc func teachStop() { model.face.teach(.stop) }
    @objc func pause() { model.face.pause() }
    @objc func resume() { model.face.resume() }
    @objc func stop() { model.face.stop() }

    // MARK: Glyph

    /// Re-renders the glyph when the brain, the connection or the Pulse changes.
    private func observe() {
        withObservationTracking {
            _ = model.brainState
            _ = model.connection
            _ = model.face.state.run?.status
            _ = model.face.state.prompts.count
            _ = model.face.state.flash
            _ = model.face.state.mode
            _ = model.face.state.degraded
            _ = model.face.state.listening
        } onChange: { [weak self] in
            Task { @MainActor in
                self?.updateButton()
                self?.observe()
            }
        }
    }

    private func updateButton() {
        guard let button = statusItem.button else { return }
        let pulse = model.face.pulse
        let (color, shape, description): (NSColor?, Glyph.Shape, String) = {
            switch (model.brainState, model.connection) {
            case (.crashLoop, _): return (Theme.NS.stop, .warning, "VoxOS: brain crash loop")
            case (.running, .connected): break
            default: return (nil, .ring, "VoxOS: brain \(model.brainState.description)")
            }
            if !model.face.state.degraded.isEmpty {
                return (
                    Theme.NS.amber, .warning, "VoxOS: \(model.face.state.degraded.joined(separator: ", ")) unavailable"
                )
            }
            switch pulse {
            case .idle: return (nil, .dot, "VoxOS: ready")
            case .listening: return (Theme.NS.ion, .ring, "VoxOS: listening")
            case .planning: return (Theme.NS.ion, .dot, "VoxOS: planning")
            case .acting: return (Theme.NS.ember, .dot, "VoxOS: acting")
            case .needsYou: return (Theme.NS.amber, .double, "VoxOS: needs you")
            case .done: return (Theme.NS.verified, .check, "VoxOS: done")
            case .stopped: return (Theme.NS.stop, .square, "VoxOS: stopped")
            }
        }()
        let key = "\(color?.description ?? "t")|\(shape)|\(model.modeBadge)"
        if key != lastGlyph {
            button.image = Glyph.image(shape: shape, color: color)
            button.imagePosition = .imageLeading
            button.title = " \(model.modeBadge)"
            lastGlyph = key
        }
        button.toolTip = description
        button.setAccessibilityLabel(description)
    }

    // MARK: Windows

    @objc public func openConsole() {
        if consoleWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 980, height: 720),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered,
                defer: false
            )
            window.title = "VoxOS Console"
            window.isReleasedWhenClosed = false
            window.appearance = NSAppearance(named: .darkAqua)
            window.backgroundColor = Theme.NS.graphite
            window.contentViewController = NSHostingController(rootView: ConsoleView(model: model))
            window.delegate = self
            window.center()
            consoleWindow = window
        }
        NSApp.activate(ignoringOtherApps: true)
        consoleWindow?.makeKeyAndOrderFront(nil)
    }

    /// A small window to type a command. The app the user was in is remembered first: the task acts there
    /// (VoxOS is frontmost while typing, and never acts on itself).
    @objc public func typeCommand() {
        let target = NSWorkspace.shared.frontmostApplication
        let bundleID = target?.bundleIdentifier == Bundle.main.bundleIdentifier ? nil : target?.bundleIdentifier
        commandWindow?.close()
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 560, height: 150), styleMask: [.titled, .closable],
            backing: .buffered, defer: false)
        window.title = "Type a command"
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = Theme.NS.graphite
        let appName = target?.localizedName
        window.contentViewController = NSHostingController(
            rootView: CommandEntryView(appName: bundleID == nil ? nil : appName) { [weak self, weak window] text in
                window?.close()
                guard let text else { return }
                target?.activate()
                self?.model.face.command(text, bundleID: bundleID)
            })
        window.center()
        commandWindow = window
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }

    /// Tear the view down on close so its 1 s permission re-check stops.
    public func windowWillClose(_ notification: Notification) {
        guard (notification.object as? NSWindow) === consoleWindow else { return }
        consoleWindow?.contentViewController = nil
        consoleWindow?.delegate = nil
        consoleWindow = nil
    }
}

struct CommandEntryView: View {
    let appName: String?
    let done: (String?) -> Void
    @State private var text = ""
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            TextField("e.g. Category ko Company kar do", text: $text)
                .textFieldStyle(.roundedBorder)
                .font(Typo.ui(15))
                .focused($focused)
                .onSubmit { done(text) }
                .accessibilityLabel("Command")
            HStack {
                Text(appName.map { "Acts in \($0)" } ?? "Acts in the app in front")
                    .font(Typo.ui(12)).foregroundStyle(Theme.muted)
                Spacer()
                Button("Cancel") { done(nil) }.keyboardShortcut(.cancelAction)
                Button("Run") { done(text) }.keyboardShortcut(.defaultAction)
                    .disabled(text.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20)
        .frame(width: 560)
        .background(Theme.graphite)
        .preferredColorScheme(.dark)
        .onAppear { focused = true }
    }
}

/// Menu bar glyphs: shape and colour both carry the state (never colour alone, PRD §11.1).
enum Glyph {
    enum Shape { case dot, ring, double, check, square, warning }

    static func image(shape: Shape, color: NSColor?) -> NSImage {
        let size = NSSize(width: 16, height: 16)
        let img = NSImage(size: size, flipped: false) { rect in
            let c = color ?? .black
            c.setFill()
            c.setStroke()
            let mid = NSPoint(x: rect.midX, y: rect.midY)
            switch shape {
            case .dot:
                NSBezierPath(ovalIn: NSRect(x: mid.x - 4, y: mid.y - 4, width: 8, height: 8)).fill()
                let ring = NSBezierPath(ovalIn: NSRect(x: mid.x - 6.5, y: mid.y - 6.5, width: 13, height: 13))
                ring.lineWidth = 1
                ring.stroke()
            case .ring:
                let p = NSBezierPath(ovalIn: NSRect(x: mid.x - 6, y: mid.y - 6, width: 12, height: 12))
                p.lineWidth = 1.5
                p.stroke()
                NSBezierPath(ovalIn: NSRect(x: mid.x - 2.5, y: mid.y - 2.5, width: 5, height: 5)).fill()
            case .double:
                NSBezierPath(ovalIn: NSRect(x: mid.x - 3.5, y: mid.y - 3.5, width: 7, height: 7)).fill()
                for r in [5.5, 7.5] {
                    let p = NSBezierPath(ovalIn: NSRect(x: mid.x - r, y: mid.y - r, width: 2 * r, height: 2 * r))
                    p.lineWidth = 1
                    p.stroke()
                }
            case .check:
                let p = NSBezierPath()
                p.move(to: NSPoint(x: mid.x - 5, y: mid.y))
                p.line(to: NSPoint(x: mid.x - 1.5, y: mid.y - 4))
                p.line(to: NSPoint(x: mid.x + 5.5, y: mid.y + 4.5))
                p.lineWidth = 2
                p.lineCapStyle = .round
                p.stroke()
            case .square:
                NSBezierPath(
                    roundedRect: NSRect(x: mid.x - 5, y: mid.y - 5, width: 10, height: 10), xRadius: 2, yRadius: 2
                )
                .fill()
            case .warning:
                let p = NSBezierPath()
                p.move(to: NSPoint(x: mid.x, y: mid.y + 6.5))
                p.line(to: NSPoint(x: mid.x + 7, y: mid.y - 5.5))
                p.line(to: NSPoint(x: mid.x - 7, y: mid.y - 5.5))
                p.close()
                p.fill()
            }
            return true
        }
        img.isTemplate = color == nil
        return img
    }
}
