import AppKit
import Testing
import VoxHands

@testable import VoxFace

@MainActor
@Suite struct TargetPreviewFrameTests {
    /// The preview panel covers the whole display it draws on (the outline is placed in screen coordinates).
    @Test func previewPanelCoversTheScreen() async throws {
        _ = NSApplication.shared
        let p = TargetPreview()
        p.show(
            PreviewRequest(frame: CGRect(x: 300, y: 200, width: 120, height: 30), label: "Click", duration: .seconds(2))
        )
        try await Task.sleep(for: .milliseconds(200))
        let panel = try #require(p.visiblePanels.first)
        let screen = try #require(NSScreen.screens.first)
        #expect(panel.frame == screen.frame, "panel \(panel.frame) screen \(screen.frame)")
        // That the outline itself is drawn at the target is shown by the screen recordings (PHASE_4.md):
        // cacheDisplay doesn't capture SwiftUI's layer-hosted drawing, so a pixel check here would be unreliable.
        p.hide()
    }
}
