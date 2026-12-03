import AppKit
import VoxCore

/// Minimal target outline (PRD §4.4 preview-before-act). Phase 4 replaces it with the designed Target preview.
/// A borderless, non-activating, click-through panel: it never takes focus and never receives input. It belongs
/// to VoxOS, so perception (which never reads our own process) can't see it.
@MainActor
public final class PreviewOverlay: PreviewPresenter {
    private var panel: NSPanel?
    private var hideTask: Task<Void, Never>?

    public init() {}

    public func show(frame: CGRect?, label: String, risk: Risk?, duration: Duration) {
        guard let frame, frame.width > 0, frame.height > 0, let primary = NSScreen.screens.first else { return }
        // AX frames are global top-left; AppKit is bottom-left of the primary display.
        let pad: CGFloat = 4
        let rect = NSRect(
            x: frame.minX - pad, y: primary.frame.height - frame.maxY - pad, width: frame.width + 2 * pad,
            height: frame.height + 2 * pad)
        let panel = self.panel ?? makePanel()
        self.panel = panel
        panel.setFrame(rect, display: true)
        let color: NSColor = (risk ?? .low) == .low ? .systemOrange : .systemRed
        panel.contentView?.layer?.borderColor = color.cgColor
        panel.contentView?.toolTip = label
        panel.orderFrontRegardless()
        hideTask?.cancel()
        hideTask = Task { [weak panel] in
            try? await Task.sleep(for: duration)
            if !Task.isCancelled { panel?.orderOut(nil) }
        }
    }

    private func makePanel() -> NSPanel {
        let p = NSPanel(
            contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.ignoresMouseEvents = true
        p.level = .statusBar
        p.collectionBehavior = [.canJoinAllSpaces, .transient, .ignoresCycle]
        p.isReleasedWhenClosed = false
        let v = NSView()
        v.wantsLayer = true
        v.layer?.borderWidth = 3
        v.layer?.cornerRadius = 6
        p.contentView = v
        return p
    }
}
