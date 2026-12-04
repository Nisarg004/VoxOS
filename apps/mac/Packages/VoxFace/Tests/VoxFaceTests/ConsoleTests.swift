import AppKit
import SwiftUI
import Testing
import VoxCore

@testable import VoxFace

@Suite struct L10nTests {
    @Test func everyStringHasEnglishAndHindi() {
        let devanagari = { (s: String) in s.unicodeScalars.contains { (0x0900...0x097F).contains($0.value) } }
        let sameOnPurpose: Set<String> = ["onb.first.example", "mc.of"]  // a command as said; numbers only
        for (key, (en, hi)) in L10n.table {
            #expect(!en.isEmpty && !hi.isEmpty, "\(key)")
            if !sameOnPurpose.contains(key) { #expect(devanagari(hi), "\(key): \(hi)") }
            // Same format arguments in both, or String(format:) would misread them.
            let spec = { (s: String) in s.matches(of: /%[@d]/).map { String($0.output) } }
            #expect(spec(en) == spec(hi), "\(key)")
        }
    }

    @Test func formatsInBothLanguages() {
        #expect(L10n.t("mc.step_of", .en) == "Step %d of %d")
        #expect(String(format: L10n.t("mc.step_of", .hi), 2, 5) == "चरण 2 / 5")
        #expect(L10n.t("no.such.key") == "no.such.key")
    }
}

@Suite struct OnboardingTests {
    @Test func sevenStepsInOrder() {
        #expect(OnboardingStep.allCases.count == 7)
        #expect(OnboardingStep.welcome.next == .brain && OnboardingStep.firstCommand.next == nil)
        #expect(OnboardingStep.allCases.filter(\.isOptional) == [.browser])
    }

    @Test func hardwareCheckReadsThisMac() {
        let hw = HardwareInfo.current()
        #expect(hw.memoryGB > 0 && hw.os.hasPrefix("macOS"))
        #if arch(arm64)
            #expect(hw.appleSilicon)
        #endif
    }
}

@MainActor
@Suite struct ReduceMotionTests {
    /// PRD §11.1: every state drawn still under Reduce Motion (no running animation at all).
    @Test func pulseHasNoAnimationsUnderReduceMotion() {
        let v = PulseView(reduceMotion: true)
        for s in [PulseState.idle, .listening, .planning, .acting, .needsYou, .done, .stopped] {
            v.set(s)
            let animated = (v.layer?.sublayers ?? []).filter { !($0.animationKeys() ?? []).isEmpty }
            #expect(animated.isEmpty, "\(s)")
        }
        let moving = PulseView(reduceMotion: false)
        moving.set(.planning)
        #expect((moving.layer?.sublayers ?? []).contains { !($0.animationKeys() ?? []).isEmpty })
    }
}

// The accessibility audit runs in the real app (`VoxOS --a11y-audit`, AccessibilityAudit.swift): SwiftUI only
// builds its accessibility tree for a real AX client, which an in-process test can't be.
