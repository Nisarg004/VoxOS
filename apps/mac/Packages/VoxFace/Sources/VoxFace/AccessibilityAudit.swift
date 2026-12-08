import AppKit
import ApplicationServices
import SwiftUI
import VoxCore

/// `VoxOS --a11y-audit` (PRD Phase 4 gate: accessibility audit of VoxOS's own UI). Every surface — each Console
/// section, each Onboarding step, Mission Control, the voice bar and every trust card — is put in a window and
/// read through the real Accessibility API, the way VoiceOver reads it (SwiftUI only builds its tree for an AX
/// client). Checks, per interactive element (button, toggle, picker, text field, link…):
/// - it has a label (AXTitle or AXDescription; text fields may use a placeholder);
/// - it can take keyboard focus (AXFocused settable), so every control is reachable from the keyboard.
/// Colour contrast is checked separately (ThemeTests), Reduce Motion in ReduceMotionTests.
@MainActor
public enum AccessibilityAudit {
    public struct Finding: Codable, Sendable {
        public let surface: String
        public let role: String
        public let problem: String
        public let detail: String
    }

    public struct Surface: Codable, Sendable {
        public let surface: String
        public let elements: Int
        public let interactive: Int
        public let focusable: Int
        public var disabled: Int = 0
        public let findings: [Finding]
    }

    public struct Report: Codable, Sendable {
        public let trusted: Bool
        /// System Settings › Keyboard › Keyboard navigation. Off: macOS gives buttons no keyboard focus at all
        /// (system controls included), so focusability is only judged when it is on.
        public let fullKeyboardAccess: Bool
        public let surfaces: [Surface]
        public let interactive: Int
        public let findings: Int
        public let pass: Bool
    }

    nonisolated static let interactiveRoles: Set<String> = [
        "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXTextField", "AXSlider", "AXMenuButton",
        "AXComboBox", "AXLink", "AXIncrementor", "AXDisclosureTriangle", "AXSecureTextField",
    ]

    public static func run(app: AppModel) async -> Report {
        Fonts.register()
        let trusted = AXIsProcessTrusted()
        let fka = NSApplication.shared.isFullKeyboardAccessEnabled
        var surfaces: [Surface] = []
        for s in ConsoleSection.allCases {
            surfaces.append(await audit("console.\(s.rawValue)", ConsoleView(model: app, section: s)))
        }
        for s in OnboardingStep.allCases {
            surfaces.append(
                await audit(
                    "onboarding.\(s.rawValue)", OnboardingView(model: app, step: s) {},
                    size: NSSize(width: 720, height: 560)))
        }
        let face = app.face
        let step = TaskStepView(
            confidence: 0.9, goal: "Click Save", id: "s1", latencyMS: 120, note: nil, status: .running, tier: .t2)
        face.apply(
            .task(
                TaskUpdate(
                    batch: BatchProgress(done: 3, failed: 0, parked: 1, total: 10), currentStepID: "s1", outcome: nil,
                    startedAtMS: nil, status: .running, steps: [step], summary: nil, title: "Audit run", traceID: "t-a")
            )
        )
        let small = NSSize(width: 420, height: 460)
        surfaces.append(
            await audit("mission_control", MissionControlView(model: face), size: NSSize(width: 360, height: 600)))
        face.apply(.toggleMission)
        surfaces.append(
            await audit("mission_control.pill", MissionControlView(model: face), size: NSSize(width: 360, height: 80)))
        face.apply(.toggleMission)
        face.apply(.voicePressed)
        surfaces.append(await audit("voice_bar", VoiceBarView(model: face), size: NSSize(width: 760, height: 120)))
        face.apply(.voiceReleased(cancelled: false))
        face.apply(
            .confirm(
                ConfirmRequest(
                    kind: .risk, readback: [ReadbackField(label: "Amount", spoken: "one two", value: "₹12")],
                    requestID: "c",
                    risk: .high, timeoutMS: 30_000, title: "Pay?")))
        surfaces.append(await audit("card.confirm", TrustCardView(model: face), size: small))
        face.apply(.answered(requestID: "c"))
        face.apply(
            .choice(
                ChoiceRequest(
                    options: [
                        ChoiceOption(detail: "Pune", id: "a", label: "Rahul"),
                        ChoiceOption(detail: nil, id: "none", label: "None of these"),
                    ], question: "Which Rahul?", requestID: "q")))
        surfaces.append(await audit("card.choice", TrustCardView(model: face), size: small))
        face.apply(.answered(requestID: "q"))
        face.apply(.handoff(HandoffRequest(checkpointID: nil, message: "Enter the OTP.", reason: .otp, requestID: "h")))
        surfaces.append(await audit("card.handoff", TrustCardView(model: face), size: small))
        surfaces.append(
            await audit(
                "mission_control.handoff", MissionControlView(model: face), size: NSSize(width: 360, height: 700)))
        face.apply(.answered(requestID: "h"))
        face.apply(
            .task(
                TaskUpdate(
                    batch: nil, currentStepID: nil, outcome: "done", startedAtMS: nil, status: .done, steps: [],
                    summary: "Done.", title: "Audit run", traceID: "t-a")))
        surfaces.append(await audit("card.done", TrustCardView(model: face), size: small))

        let interactive = surfaces.reduce(0) { $0 + $1.interactive }
        // The audit must have seen the controls (an empty tree would pass vacuously).
        let sawControls = (surfaces.first { $0.surface == "card.confirm" }?.interactive ?? 0) >= 2
        surfaces = surfaces.map { s in
            Surface(
                surface: s.surface, elements: s.elements, interactive: s.interactive, focusable: s.focusable,
                disabled: s.disabled, findings: s.findings.filter { fka || $0.problem != "not keyboard-focusable" })
        }
        let findingsCount = surfaces.reduce(0) { $0 + $1.findings.count }
        return Report(
            trusted: trusted, fullKeyboardAccess: fka, surfaces: surfaces, interactive: interactive,
            findings: findingsCount,
            pass: trusted && sawControls && findingsCount == 0)
    }

    static func audit<V: View>(_ surface: String, _ view: V, size: NSSize = NSSize(width: 980, height: 720)) async
        -> Surface
    {
        let window = NSWindow(
            contentRect: NSRect(origin: CGPoint(x: 40, y: 40), size: size), styleMask: [.titled],
            backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.title = "VoxOS audit: \(surface)"
        window.contentView = NSHostingView(rootView: view.environment(\.colorScheme, .dark))
        window.orderFrontRegardless()
        try? await Task.sleep(for: .milliseconds(400))
        let number = window.windowNumber
        // AX requests are served by our main run loop: walk from another thread while it spins.
        let result = await Task.detached { Self.walk(surface: surface, windowNumber: number) }.value
        window.orderOut(nil)
        return result
    }

    nonisolated static func walk(surface: String, windowNumber: Int) -> Surface {
        let app = AXUIElementCreateApplication(getpid())
        AXUIElementSetMessagingTimeout(app, 3)
        func attr(_ e: AXUIElement, _ name: String) -> AnyObject? {
            var v: AnyObject?
            return AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success ? v : nil
        }
        func str(_ e: AXUIElement, _ name: String) -> String? {
            (attr(e, name) as? String).flatMap { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 }
        }
        let windows = (attr(app, kAXWindowsAttribute) as? [AXUIElement]) ?? []
        let title = "VoxOS audit: \(surface)"
        guard let root = windows.first(where: { str($0, kAXTitleAttribute) == title }) else {
            return Surface(
                surface: surface, elements: 0, interactive: 0, focusable: 0,
                findings: [Finding(surface: surface, role: "AXWindow", problem: "window not found", detail: "")])
        }
        var elements = 0
        var interactive = 0
        var focusable = 0
        var disabled = 0
        var findings: [Finding] = []
        func visit(_ e: AXUIElement, depth: Int) {
            guard depth < 80, elements < 5000 else { return }
            elements += 1
            let role = str(e, kAXRoleAttribute) ?? "?"
            // Scroll-bar arrows and page areas are parts of an AXScrollBar, which VoiceOver announces itself.
            let part =
                (str(e, kAXSubroleAttribute) ?? "").hasPrefix("AXIncrement")
                || (str(e, kAXSubroleAttribute) ?? "").hasPrefix("AXDecrement")
            if interactiveRoles.contains(role), !part {
                interactive += 1
                let label =
                    str(e, kAXTitleAttribute) ?? str(e, kAXDescriptionAttribute)
                    ?? (role.contains("TextField") ? str(e, kAXPlaceholderValueAttribute) : nil)
                if label == nil {
                    let kids = ((attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? []).map {
                        "\(str($0, kAXRoleAttribute) ?? "?"):\(str($0, kAXValueAttribute) ?? str($0, kAXDescriptionAttribute) ?? "")"
                    }
                    let value =
                        "\(str(e, kAXSubroleAttribute) ?? "-") value=\(str(e, kAXValueAttribute) ?? "") help=\(str(e, kAXHelpAttribute) ?? "") kids=\(kids)"
                    findings.append(Finding(surface: surface, role: role, problem: "no label", detail: value))
                }
                // A disabled control can't take focus anywhere in macOS; its label is still checked above.
                let enabled = (attr(e, kAXEnabledAttribute) as? Bool) ?? true
                var settable: DarwinBoolean = false
                if !enabled {
                    disabled += 1
                } else if AXUIElementIsAttributeSettable(e, kAXFocusedAttribute as CFString, &settable) == .success,
                    settable.boolValue
                {
                    focusable += 1
                } else {
                    findings.append(
                        Finding(surface: surface, role: role, problem: "not keyboard-focusable", detail: label ?? ""))
                }
            }
            for c in (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] { visit(c, depth: depth + 1) }
        }
        visit(root, depth: 0)
        return Surface(
            surface: surface, elements: elements, interactive: interactive, focusable: focusable, disabled: disabled,
            findings: findings)
    }
}
