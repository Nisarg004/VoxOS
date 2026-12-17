import AppKit
import CoreGraphics
import Foundation
import VoxCore
import VoxEyes

/// Vision tier hands (PRD §4.3 T4, ADR-0015): act at a screen point found by OCR or VLM grounding in a
/// `vision.result`. Runs after the guard admitted the action (same checks as every action). Before acting:
/// the app named by the action is running and owns the capture, its window hasn't moved, the topmost window at the
/// point is that app's, and the pixels around the point still look like the capture (else `stale_state`).
extension ActionExecutor {
    /// Mean grayscale difference (0…255) around the point above which the capture counts as stale.
    static let pointStaleThreshold = 12.0

    func performAtPoint(_ request: ActExecute, point p: Point) async throws -> (method: String, value: String?) {
        let action = request.action
        guard let hash = request.stateHash else {
            throw ActFailure(.staleState, "a point target needs the vision state_hash it came from")
        }
        guard let snap = vision.get(hash) else { throw ActFailure(.staleState, "unknown capture; capture again") }
        guard let bundleID = action.bundleID, bundleID == snap.result.bundleID else {
            throw ActFailure(.notFound, "a point target must name the captured app (bundle_id)")
        }
        let point = CGPoint(x: p.x, y: p.y)
        guard snap.windowFrame.insetBy(dx: 1, dy: 1).contains(point) else {
            throw ActFailure(.notFound, "the point is outside the captured window")
        }
        guard let app = NSRunningApplication(processIdentifier: snap.pid), !app.isTerminated else {
            throw ActFailure(.notFound, "\(bundleID) is no longer running")
        }
        switch action.type {
        case .click, .doubleClick, .rightClick, .focus, .setValue, .typeText, .keyCombo: break
        default: throw ActFailure(.unsupported, "\(action.type.rawValue) has no vision-tier form")
        }
        // Many apps ignore the first click while inactive: bring the app forward first, then check what is there.
        try await activate(snap.pid)
        try Task.checkCancellation()
        guard let front = WindowVision.frontWindow(pid: snap.pid), front.id == snap.windowID,
            front.frame.integral == snap.windowFrame.integral
        else { throw ActFailure(.staleState, "the window moved or changed since the capture") }
        let own = ProcessInfo.processInfo.processIdentifier
        guard WindowVision.ownerAt(point, ownPID: own) == snap.pid else {
            throw ActFailure(.staleState, "another window covers the point")
        }
        let now = try await WindowVision.capture(VisionRequest(bundleID: bundleID, ocr: false))
        let diff = WindowVision.regionDifference(
            snap.image, frameA: snap.windowFrame, now.image, frameB: now.windowFrame, around: point)
        guard diff <= Self.pointStaleThreshold else {
            throw ActFailure(.staleState, String(format: "the screen at the point changed (Δ %.1f)", diff))
        }
        try Task.checkCancellation()
        let route = mouseRoute(snap.pid)
        let suffix = route.methodSuffix
        switch action.type {
        case .doubleClick:
            EventSynth.click(at: point, count: 2, route: route)
            return ("vision_double_click" + suffix, nil)
        case .rightClick:
            EventSynth.click(at: point, button: .right, route: route)
            return ("vision_right_click" + suffix, nil)
        case .click, .focus:
            EventSynth.click(at: point, route: route)
            return ("vision_click" + suffix, nil)
        default: break
        }
        // Text entry: click to focus, then refuse if the focus landed in a secure field (when AX tells).
        EventSynth.click(at: point, route: route)
        try await Task.sleep(for: .milliseconds(120))
        try secureGuard(action, target: nil, pid: snap.pid)
        try Task.checkCancellation()
        if action.type == .keyCombo {
            let combo: KeyMap.Combo
            do { combo = try KeyMap.parse(action.keys ?? []) } catch {
                throw ActFailure(.failed, "bad key_combo \(action.keys ?? []): \(error)")
            }
            EventSynth.key(combo, pid: snap.pid)
            return ("vision_key", nil)
        }
        let text = action.value ?? ""
        if action.type == .setValue { EventSynth.key(try KeyMap.parse(["cmd", "a"]), pid: snap.pid) }
        if text.allSatisfy({ $0.isASCII }) {
            for ch in text {
                try Task.checkCancellation()
                if guardState.paused != nil { throw CancellationError() }
                EventSynth.type(String(ch), pid: snap.pid)
                try await Task.sleep(for: options.keystrokeDelay)
            }
            return ("vision_type", nil)
        }
        // Never type non-ASCII through key events (PRD §4.4): paste it, restoring the clipboard afterwards.
        let saved = await MainActor.run { ClipboardSnapshot.take() }
        await MainActor.run { ClipboardSnapshot.setString(text) }
        defer {
            Task {
                try? await Task.sleep(for: .milliseconds(250))
                await MainActor.run { saved.restore() }
            }
        }
        EventSynth.key(try KeyMap.parse(["cmd", "v"]), pid: snap.pid)
        try await Task.sleep(for: .milliseconds(60))
        return ("vision_paste", nil)
    }
}
