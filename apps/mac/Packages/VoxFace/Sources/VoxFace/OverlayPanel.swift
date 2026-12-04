import AppKit
import SwiftUI

/// The panel every overlay lives in (PRD §11.2 overlay rules): borderless, non-activating, on every Space and
/// over full-screen apps, never the main window, and never key unless it is an interactive card the user
/// clicked. Showing one never activates VoxOS or moves keyboard focus from the user's app.
/// VoxOS's own windows are invisible to its perception (the AX reader never reads its own process).
@MainActor
public final class OverlayPanel: NSPanel {
    /// Cards with buttons: a click may make the panel key (so Tab / Space / Esc work on it) without
    /// activating VoxOS. Click-through overlays (Pulse, target preview, voice bar) never become key.
    public let interactive: Bool

    public init(interactive: Bool, level: NSWindow.Level = .statusBar) {
        self.interactive = interactive
        super.init(
            contentRect: NSRect(x: 0, y: 0, width: 10, height: 10),
            styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        isFloatingPanel = true
        self.level = level
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        isOpaque = false
        backgroundColor = .clear
        hasShadow = interactive
        ignoresMouseEvents = !interactive
        hidesOnDeactivate = false
        isMovable = false
        isReleasedWhenClosed = false
        animationBehavior = .none
        becomesKeyOnlyIfNeeded = false
        worksWhenModal = true
        appearance = NSAppearance(named: .darkAqua)
    }

    public override var canBecomeKey: Bool { interactive }
    public override var canBecomeMain: Bool { false }

    /// Shows the panel without activating VoxOS or making it key.
    public func present() {
        guard !isVisible else { return }
        orderFrontRegardless()
    }

    public func dismiss() {
        guard isVisible else { return }
        orderOut(nil)
    }

    /// Privacy during screen share (PRD §11.2): excluded from screen capture when the user asks for it.
    public func setHiddenFromCapture(_ hidden: Bool) {
        sharingType = hidden ? .none : .readOnly
    }
}

/// An overlay panel showing a SwiftUI view, sized to fit it.
@MainActor
final class HostedPanel<Content: View> {
    let panel: OverlayPanel
    let host: NSHostingView<Content>

    init(interactive: Bool, level: NSWindow.Level = .statusBar, root: Content) {
        panel = OverlayPanel(interactive: interactive, level: level)
        host = NSHostingView(rootView: root)
        host.sizingOptions = [.intrinsicContentSize]
        panel.contentView = host
    }

    var fittingSize: NSSize { host.fittingSize }
}

/// Coordinate conversions. AX frames are global with a top-left origin at the primary display's top-left;
/// AppKit windows use a bottom-left origin at the primary display's bottom-left.
public enum ScreenGeometry {
    /// An AX (top-left) rect in AppKit (bottom-left) global coordinates.
    public static func appKitRect(fromAX r: CGRect, primaryHeight: CGFloat) -> CGRect {
        CGRect(x: r.minX, y: primaryHeight - r.maxY, width: r.width, height: r.height)
    }

    /// An AppKit global point in AX (top-left) coordinates.
    public static func axPoint(fromAppKit p: CGPoint, primaryHeight: CGFloat) -> CGPoint {
        CGPoint(x: p.x, y: primaryHeight - p.y)
    }

    /// An AX rect in the top-left local coordinates of a screen (AppKit frame), or nil when it is not on it.
    public static func local(_ ax: CGRect, screenFrame: CGRect, primaryHeight: CGFloat) -> CGRect? {
        let ak = appKitRect(fromAX: ax, primaryHeight: primaryHeight)
        guard ak.intersects(screenFrame) else { return nil }
        return CGRect(x: ak.minX - screenFrame.minX, y: screenFrame.maxY - ak.maxY, width: ak.width, height: ak.height)
    }

    /// An AppKit global point in a screen's top-left local coordinates.
    public static func local(_ p: CGPoint, screenFrame: CGRect) -> CGPoint {
        CGPoint(x: p.x - screenFrame.minX, y: screenFrame.maxY - p.y)
    }

    /// Places a panel of `size` beside `anchor` (AppKit global), below-right of it, kept inside `visible`.
    public static func place(size: CGSize, near anchor: CGPoint, in visible: CGRect, offset: CGFloat = 24)
        -> CGPoint
    {
        var x = anchor.x + offset
        var y = anchor.y - offset - size.height
        if x + size.width > visible.maxX { x = anchor.x - offset - size.width }
        if y < visible.minY { y = anchor.y + offset }
        x = min(max(x, visible.minX + 8), visible.maxX - size.width - 8)
        y = min(max(y, visible.minY + 8), visible.maxY - size.height - 8)
        return CGPoint(x: x, y: y)
    }

    /// The screen showing `point` (AppKit global), else the main screen.
    @MainActor public static func screen(containing point: CGPoint) -> NSScreen? {
        NSScreen.screens.first { NSMouseInRect(point, $0.frame, false) } ?? NSScreen.main
    }

    @MainActor public static var primaryHeight: CGFloat {
        NSScreen.screens.first?.frame.height ?? 0
    }
}
