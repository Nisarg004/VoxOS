import AppKit
import SwiftUI
import VoxCore
import VoxGuard

/// Onboarding, flow A (PRD §11.4): Welcome → Choose brain (+ hardware check) → Permissions → Providers → Voice →
/// Browser (optional) → First command. Shown once on first launch and from the menu ("Set up VoxOS…").
public enum OnboardingStep: Int, CaseIterable, Sendable {
    case welcome, brain, permissions, providers, voice, browser, firstCommand

    var title: String {
        switch self {
        case .welcome: L10n.t("onb.welcome.title")
        case .brain: L10n.t("onb.brain.title")
        case .permissions: L10n.t("onb.perm.title")
        case .providers: L10n.t("onb.prov.title")
        case .voice: L10n.t("onb.voice.title")
        case .browser: L10n.t("onb.browser.title")
        case .firstCommand: L10n.t("onb.first.title")
        }
    }

    var next: OnboardingStep? { OnboardingStep(rawValue: rawValue + 1) }
    var previous: OnboardingStep? { OnboardingStep(rawValue: rawValue - 1) }
    var isOptional: Bool { self == .browser }
}

/// What this Mac is (PRD §3.3 hardware check, §14: Apple silicon, macOS 14+). Facts only, read from sysctl.
public struct HardwareInfo: Equatable, Sendable {
    public var model: String
    public var chip: String
    public var memoryGB: Int
    public var os: String
    public var appleSilicon: Bool
    public var osSupported: Bool
    public var supported: Bool { appleSilicon && osSupported }

    public static func current() -> HardwareInfo {
        func sysctl(_ name: String) -> String? {
            var size = 0
            guard sysctlbyname(name, nil, &size, nil, 0) == 0, size > 0 else { return nil }
            var buf = [CChar](repeating: 0, count: size)
            guard sysctlbyname(name, &buf, &size, nil, 0) == 0 else { return nil }
            return String(decoding: buf.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
        }
        var arm: Int32 = 0
        var size = MemoryLayout<Int32>.size
        sysctlbyname("hw.optional.arm64", &arm, &size, nil, 0)
        let v = ProcessInfo.processInfo.operatingSystemVersion
        return HardwareInfo(
            model: sysctl("hw.model") ?? "Mac",
            chip: sysctl("machdep.cpu.brand_string") ?? "unknown",
            memoryGB: Int(ProcessInfo.processInfo.physicalMemory / 1_073_741_824),
            os: "macOS \(v.majorVersion).\(v.minorVersion).\(v.patchVersion)",
            appleSilicon: arm == 1,
            osSupported: v.majorVersion >= 14)
    }
}

public struct OnboardingView: View {
    @Bindable var model: AppModel
    @State var step: OnboardingStep
    let finish: () -> Void
    /// Snapshots (ImageRenderer can't draw ScrollView contents).
    var scrollable = true
    @State private var mode = "hybrid"
    @State private var language = "hi-IN"
    @State private var command = ""
    private let hardware = HardwareInfo.current()

    public init(
        model: AppModel, step: OnboardingStep = .welcome, scrollable: Bool = true, finish: @escaping () -> Void
    ) {
        self.model = model
        _step = State(initialValue: step)
        self.scrollable = scrollable
        self.finish = finish
    }

    public var body: some View {
        let _ = model.uiLanguage
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 6) {
                ForEach(OnboardingStep.allCases, id: \.self) { s in
                    Capsule().fill(s.rawValue <= step.rawValue ? Theme.ember : Theme.surface2)
                        .frame(height: 4)
                }
            }
            .accessibilityElement()
            .accessibilityLabel("Step \(step.rawValue + 1) of \(OnboardingStep.allCases.count)")
            .padding(.bottom, 24)
            Text(step.title).font(Typo.display(28)).accessibilityAddTraits(.isHeader).padding(.bottom, 16)
            if scrollable {
                ScrollView { page.frame(maxWidth: .infinity, alignment: .leading) }
            } else {
                page.frame(maxWidth: .infinity, alignment: .leading)
                Spacer(minLength: 0)
            }
            HStack {
                if let prev = step.previous {
                    Button(L10n.t("onb.back")) { step = prev }
                }
                Spacer()
                if step.isOptional, let next = step.next {
                    Button(L10n.t("onb.skip")) { step = next }
                }
                if let next = step.next {
                    Button(L10n.t("onb.next")) { advance(to: next) }.keyboardShortcut(.defaultAction)
                } else {
                    Button(L10n.t("onb.finish")) {
                        model.onboardingDone = true
                        finish()
                    }
                    .keyboardShortcut(.defaultAction)
                }
            }
            .padding(.top, 16)
        }
        .padding(32)
        .frame(width: 720, height: 560)
        .background(Theme.graphite)
        .foregroundStyle(Theme.text)
        .preferredColorScheme(.dark)
        .task { await loadCurrent() }
    }

    @ViewBuilder private var page: some View {
        switch step {
        case .welcome:
            VStack(alignment: .leading, spacing: 14) {
                ForEach(["onb.welcome.1", "onb.welcome.2", "onb.welcome.3"], id: \.self) { k in
                    Label(L10n.t(k), systemImage: "checkmark.circle").font(Typo.ui(16))
                }
                Picker(L10n.t("settings.ui_language"), selection: $model.uiLanguage) {
                    ForEach(UILanguage.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented).frame(maxWidth: 320).padding(.top, 12)
            }
        case .brain:
            VStack(alignment: .leading, spacing: 14) {
                Picker(L10n.t("onb.brain.title"), selection: $mode) {
                    Text(L10n.t("onb.brain.hybrid")).tag("hybrid")
                    Text(L10n.t("onb.brain.cloud")).tag("cloud")
                }
                .pickerStyle(.radioGroup)
                .labelsHidden()
                Text(L10n.t(mode == "hybrid" ? "onb.brain.hybrid_help" : "onb.brain.cloud_help"))
                    .font(Typo.ui(13)).foregroundStyle(Theme.muted)
                Label(L10n.t("onb.brain.local"), systemImage: "xmark.circle").foregroundStyle(Theme.muted)
                    .font(Typo.ui(13))
                Text(L10n.t("onb.brain.local_help")).font(Typo.ui(12)).foregroundStyle(Theme.muted)
                Text(L10n.t("onb.brain.privacy")).font(Typo.ui(12.5)).fixedSize(horizontal: false, vertical: true)
                Card(title: L10n.t("onb.hw")) {
                    Row(label: "Model", value: hardware.model)
                    Row(label: "Chip", value: hardware.chip)
                    Row(label: "Memory", value: "\(hardware.memoryGB) GB")
                    Row(label: "System", value: hardware.os)
                    Label(
                        L10n.t(hardware.supported ? "onb.hw.ok" : "onb.hw.no"),
                        systemImage: hardware.supported ? "checkmark.circle.fill" : "xmark.octagon.fill"
                    )
                    .foregroundStyle(hardware.supported ? Theme.verified : Theme.stop)
                }
            }
        case .permissions:
            VStack(alignment: .leading, spacing: 12) {
                Text(L10n.t("onb.perm.help")).font(Typo.ui(13)).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                PermissionsSection(model: model)
            }
            .task {
                while !Task.isCancelled {
                    model.refreshPermissions()
                    try? await Task.sleep(for: .seconds(1))
                }
            }
        case .providers:
            ProvidersCard(model: model)
        case .voice:
            VStack(alignment: .leading, spacing: 14) {
                Picker(L10n.t("onb.voice.language"), selection: $language) {
                    Text("हिन्दी / Hinglish (hi-IN)").tag("hi-IN")
                    Text("English (en-IN)").tag("en-IN")
                    Text("Auto").tag("auto")
                }
                .frame(maxWidth: 380)
                .accessibilityLabel(L10n.t("onb.voice.language"))
                Text(L10n.t("onb.voice.hotkey")).font(Typo.ui(13))
                Button(L10n.t("onb.voice.test")) { model.runtime.voice.tapToTalk() }
                    .disabled(model.connection != .connected)
                let s = model.face.state
                Text(
                    s.listening ? L10n.t("voice.listening") : (s.caption.isEmpty ? L10n.t("onb.voice.say") : s.caption)
                )
                .font(Typo.caption(s.caption, size: 18))
                .foregroundStyle(s.caption.isEmpty ? Theme.muted : Theme.text)
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
                .accessibilityLabel("Caption: \(s.caption)")
            }
        case .browser:
            Text(L10n.t("onb.browser.help")).font(Typo.ui(14)).foregroundStyle(Theme.muted)
        case .firstCommand:
            VStack(alignment: .leading, spacing: 14) {
                Text(L10n.t("onb.first.help")).font(Typo.ui(14)).fixedSize(horizontal: false, vertical: true)
                Text(L10n.t("onb.first.example")).font(Typo.mono(14)).foregroundStyle(Theme.ion)
                CommandBar(model: model, text: $command)
                if let run = model.face.state.run {
                    HStack {
                        StatusBadge(status: run.status.rawValue)
                        Text(run.title).font(Typo.ui(13))
                    }
                }
            }
        }
    }

    /// Choices are saved when leaving their step (the brain validates and writes them).
    private func advance(to next: OnboardingStep) {
        let changes: [ConfigChange]
        switch step {
        case .brain: changes = [ConfigChange(key: "mode", value: .string(mode))]
        case .voice: changes = [ConfigChange(key: "voice.language", value: .string(language))]
        default: changes = []
        }
        if !changes.isEmpty, model.connection == .connected {
            Task { _ = try? await model.setConfig(changes) }
        }
        step = next
    }

    private func loadCurrent() async {
        guard model.connection == .connected, let c = try? await model.config() else { return }
        for s in c.settings {
            if s.key == "mode", let v = s.value.stringValue { mode = v }
            if s.key == "voice.language", let v = s.value.stringValue { language = v }
        }
    }
}
