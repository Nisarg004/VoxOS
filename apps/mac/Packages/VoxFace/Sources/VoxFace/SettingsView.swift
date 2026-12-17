import AppKit
import SwiftUI
import VoxCore
import VoxGuard

/// Settings (PRD §11.2): this Mac's preferences, providers (status, keys, check), the brain's settings (from
/// config.result, edited through config.set: the brain validates and writes config.toml), hotkeys, permissions
/// health, the brain process, data. Advanced values sit behind a toggle and are read-only where safety needs it.
struct SettingsPage: View {
    @Bindable var model: AppModel
    @State private var config: ConfigResult?
    @State private var error: String?
    @State private var restartNote: [String] = []
    @State private var showAdvanced = false

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            Card(title: L10n.t("settings.app")) {
                Picker(L10n.t("settings.ui_language"), selection: $model.uiLanguage) {
                    ForEach(UILanguage.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 360)
                Toggle(L10n.t("settings.show_idle_pulse"), isOn: $model.showIdlePulse)
                Toggle(L10n.t("settings.hide_capture"), isOn: $model.hideFromCapture)
            }
            ProvidersCard(model: model)
            if let error {
                Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(Theme.amber)
                    .font(Typo.ui(13))
            }
            if !restartNote.isEmpty {
                HStack {
                    Label(
                        "\(L10n.t("settings.restart")): \(restartNote.joined(separator: ", "))",
                        systemImage: "arrow.clockwise.circle")
                    Button(L10n.t("settings.restart_brain")) {
                        model.restartBrain()
                        restartNote = []
                    }
                }
                .font(Typo.ui(12.5)).foregroundStyle(Theme.ion)
            }
            if let config {
                ForEach(sections(config), id: \.self) { section in
                    Card(title: section) {
                        ForEach(config.settings.filter { $0.section == section }, id: \.key) { s in
                            SettingRow(setting: s) { change($0) }
                        }
                    }
                }
                Toggle(L10n.t("settings.advanced"), isOn: $showAdvanced)
                if showAdvanced {
                    Card(title: "Advanced") {
                        ForEach(config.settings.filter { $0.section == "Advanced" }, id: \.key) { s in
                            SettingRow(setting: s) { change($0) }
                        }
                    }
                }
            }
            Card(title: L10n.t("settings.hotkeys")) {
                Row(label: L10n.t("settings.ptt"), value: "⌥ Space")
                Row(label: L10n.t("settings.kill"), value: "Esc")
            }
            PermissionsSection(model: model)
            BrainSection(model: model)
            PrivacyCard(model: model)
        }
        .task(id: model.connection == .connected) { await load() }
        .task {
            // Re-check permissions every second while Settings is open.
            while !Task.isCancelled {
                model.refreshPermissions()
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func sections(_ c: ConfigResult) -> [String] {
        var seen: [String] = []
        for s in c.settings where s.section != "Advanced" && !seen.contains(s.section) { seen.append(s.section) }
        return seen
    }

    private func load() async {
        guard model.connection == .connected else { return }
        do {
            config = try await model.config()
            error = nil
        } catch {
            self.error = "\(error)"
        }
    }

    private func change(_ c: ConfigChange) {
        Task {
            do {
                let r = try await model.setConfig([c])
                config = r
                error = r.error
                restartNote = Array(Set(restartNote + (r.restartRequired ?? []))).sorted()
            } catch {
                self.error = "\(error)"
            }
        }
    }
}

/// One brain setting with the control its kind needs; read-only ones show their value.
struct SettingRow: View {
    let setting: Setting
    let onChange: (ConfigChange) -> Void
    @State private var text = ""

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(setting.label).font(Typo.ui(13))
                if let help = setting.help { Text(help).font(Typo.ui(11.5)).foregroundStyle(Theme.muted) }
            }
            .frame(width: 300, alignment: .leading)
            control
            if setting.restart == true {
                Image(systemName: "arrow.clockwise.circle").foregroundStyle(Theme.muted)
                    .help(L10n.t("settings.restart"))
                    .accessibilityLabel(L10n.t("settings.restart"))
            }
            Spacer(minLength: 0)
        }
        .onAppear { text = display(setting.value) }
        .onChange(of: setting.value) { _, v in text = display(v) }
    }

    @ViewBuilder private var control: some View {
        if !setting.editable {
            HStack(spacing: 6) {
                Text(display(setting.value)).font(Typo.mono(12.5)).textSelection(.enabled)
                Text(L10n.t("settings.read_only")).font(Typo.ui(11)).foregroundStyle(Theme.muted)
            }
            .accessibilityElement(children: .combine)
        } else {
            switch setting.kind {
            case .bool:
                Toggle(
                    setting.label,
                    isOn: Binding(
                        get: { setting.value.boolValue ?? false },
                        set: { onChange(ConfigChange(key: setting.key, value: .bool($0))) })
                )
                .labelsHidden()
                .accessibilityLabel(setting.label)
            case .choice:
                Picker(
                    setting.label,
                    selection: Binding(
                        get: { setting.value.stringValue ?? "" },
                        set: { onChange(ConfigChange(key: setting.key, value: .string($0))) })
                ) {
                    ForEach(setting.choices ?? [], id: \.self) { Text($0).tag($0) }
                }
                .labelsHidden()
                .frame(maxWidth: 220)
                .accessibilityLabel(setting.label)
            case .int, .number, .string:
                TextField(setting.label, text: $text)
                    .textFieldStyle(.roundedBorder)
                    .frame(maxWidth: 180)
                    .font(Typo.mono(12.5))
                    .onSubmit(commit)
                    .accessibilityLabel(setting.label)
                if let lo = setting.min, let hi = setting.max {
                    Text("\(fmt(lo))–\(fmt(hi))").font(Typo.ui(11)).foregroundStyle(Theme.muted)
                }
            }
        }
    }

    private func commit() {
        let t = text.trimmingCharacters(in: .whitespaces)
        switch setting.kind {
        case .int:
            if let v = Int(t) { onChange(ConfigChange(key: setting.key, value: .number(Double(v)))) }
        case .number:
            if let v = Double(t) { onChange(ConfigChange(key: setting.key, value: .number(v))) }
        default:
            if !t.isEmpty { onChange(ConfigChange(key: setting.key, value: .string(t))) }
        }
    }

    private func fmt(_ d: Double) -> String { d == d.rounded() ? String(Int(d)) : String(d) }

    private func display(_ v: JSONValue) -> String {
        if let b = v.boolValue { return b ? "on" : "off" }
        if let i = v.intValue { return String(i) }
        if let d = v.doubleValue { return String(d) }
        return v.stringValue ?? ""
    }
}

/// Provider health (provider.status) and key entry; used by Settings and Onboarding.
struct ProvidersCard: View {
    let model: AppModel
    @State private var status: ProviderStatus?
    @State private var checking = false
    @State private var error: String?
    @State private var openrouter = ""
    @State private var sarvam = ""
    @State private var saved: String?

    var body: some View {
        Card(title: L10n.t("settings.providers")) {
            if let status {
                ForEach(status.components, id: \.component) { c in
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Image(systemName: c.healthy ? "checkmark.circle.fill" : "xmark.octagon.fill")
                            .foregroundStyle(c.healthy ? Theme.verified : Theme.stop).accessibilityHidden(true)
                        Text(c.component.rawValue.replacingOccurrences(of: "_", with: " ")).font(Typo.ui(13))
                            .frame(width: 120, alignment: .leading)
                        Text("\(c.provider) · \(c.location.rawValue)").font(Typo.mono(12)).foregroundStyle(Theme.muted)
                        Text(c.detail ?? "").font(Typo.ui(12)).foregroundStyle(c.healthy ? Theme.muted : Theme.amber)
                            .lineLimit(2)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(
                        "\(c.component.rawValue): \(c.healthy ? "OK" : "not working"). \(c.detail ?? "")")
                }
            }
            if let error { Text(error).font(Typo.ui(12)).foregroundStyle(Theme.amber) }
            Text(L10n.t("onb.prov.help")).font(Typo.ui(12)).foregroundStyle(Theme.muted)
            KeyField(label: L10n.t("onb.prov.openrouter"), value: $openrouter) { save($0, "openrouter_api_key") }
            KeyField(label: L10n.t("onb.prov.sarvam"), value: $sarvam) { save($0, "sarvam_api_key") }
            HStack {
                Button(checking ? "…" : L10n.t("settings.check")) { Task { await check() } }
                    .disabled(checking || model.connection != .connected)
                if let saved { Text(saved).font(Typo.ui(12)).foregroundStyle(Theme.verified) }
            }
        }
        .task(id: model.connection == .connected) { await check() }
    }

    private func save(_ value: String, _ account: String) {
        do {
            guard !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
            // The check runs again by itself when the restarted brain connects (`task(id:)` above).
            let restarted = try model.saveKey(value, account: account)
            saved = L10n.t(restarted ? "settings.key_saved" : "settings.key_saved_later")
            openrouter = ""
            sarvam = ""
        } catch {
            self.error = "\(error)"
        }
    }

    private func check() async {
        guard model.connection == .connected else { return }
        checking = true
        defer { checking = false }
        do {
            status = try await model.checkProviders()
            error = nil
        } catch {
            self.error = "\(error)"
        }
    }
}

struct KeyField: View {
    let label: String
    @Binding var value: String
    let save: (String) -> Void

    var body: some View {
        HStack {
            SecureField(label, text: $value).textFieldStyle(.roundedBorder).frame(maxWidth: 360)
                .accessibilityLabel(label)
                .onSubmit { save(value) }
            Button(L10n.t("onb.prov.save")) { save(value) }.disabled(value.isEmpty)
        }
    }
}

struct BrainSection: View {
    let model: AppModel

    var body: some View {
        Card(title: L10n.t("settings.brain")) {
            if let error = model.configError {
                Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(Theme.amber)
            }
            Row(label: "Supervisor", value: supervisorText)
            Row(label: "PID", value: model.brainPID.map(String.init) ?? "—")
            Row(label: "Port", value: portText)
            Row(label: "Connection", value: connectionText)
            Row(label: "Last ping", value: model.lastPingMs.map { String(format: "%.2f ms", $0) } ?? "—")
            if let stats = model.pingTest {
                Row(
                    label: "Ping test (n=\(stats.n))",
                    value: String(
                        format: "p50 %.2f ms · p95 %.2f ms · max %.2f ms", stats.p50Ms, stats.p95Ms, stats.maxMs)
                )
            }
            if let error = model.pingTestError {
                Label(error, systemImage: "xmark.octagon.fill").foregroundStyle(Theme.stop)
            }
            HStack {
                Button(model.pingTestRunning ? "Running…" : "Run ping test") { model.runPingTest() }
                    .disabled(model.pingTestRunning || model.connection != .connected)
                if model.brainState == .crashLoop {
                    Button("Retry") { model.retryBrain() }
                } else {
                    Button(L10n.t("settings.restart_brain")) { model.restartBrain() }
                        .disabled(model.configError != nil)
                }
            }
        }
    }

    private var supervisorText: String {
        switch model.brainState {
        case .running: "running"
        case .crashLoop: "crash loop — stopped restarting"
        default: model.brainState.description
        }
    }

    private var portText: String {
        if case .running(let port, _) = model.brainState { return String(port) }
        return "—"
    }

    private var connectionText: String {
        switch model.connection {
        case .disconnected: "disconnected"
        case .connecting: "connecting"
        case .connected: "connected"
        case .reconnecting(let attempt): "reconnecting (attempt \(attempt))"
        }
    }
}

struct PermissionsSection: View {
    let model: AppModel

    var body: some View {
        Card(title: L10n.t("settings.permissions")) {
            ForEach(model.permissions) { report in
                PermissionRow(model: model, report: report)
                if report.permission != Permission.allCases.last {
                    Divider().overlay(Theme.line)
                }
            }
        }
    }
}

struct PermissionRow: View {
    let model: AppModel
    let report: PermissionReport

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon)
                .foregroundStyle(color)
                .font(.title2)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(report.permission.title).font(Typo.ui(14, weight: .medium))
                    if report.permission.isOptional {
                        Text("optional").font(Typo.ui(11)).foregroundStyle(Theme.muted)
                    }
                }
                Text(report.status.label).font(Typo.ui(12.5)).foregroundStyle(color)
                Text(report.permission.why).font(Typo.ui(12)).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer()
            VStack(alignment: .trailing) {
                Button("Open Settings") { model.openSettings(report.permission) }
                if report.permission.canRequest && report.status != .granted {
                    Button("Request") { model.request(report.permission) }
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("\(report.permission.title): \(report.status.label)")
    }

    private var icon: String {
        switch report.status {
        case .granted: "checkmark.circle.fill"
        case .denied: "xmark.octagon.fill"
        case .notDetermined: "questionmark.circle.fill"
        case .perApp: "info.circle.fill"
        }
    }

    private var color: Color {
        switch report.status {
        case .granted: Theme.verified
        case .denied: Theme.stop
        case .notDetermined: Theme.amber
        case .perApp: Theme.ion
        }
    }
}

/// Privacy & data (PRD §8 data controls, ADR-0018): every store with its size, location and retention; the
/// audit chain's verification; the per-app risk policy (read-only, edited in app_policy.toml); and "Delete all
/// local data" behind a confirmation. Retention days are edited with the other brain settings above.
struct PrivacyCard: View {
    let model: AppModel
    @State private var result: PrivacyResult?
    @State private var error: String?
    @State private var confirming = false
    @State private var deleting = false
    @State private var showPolicy = false

    var body: some View {
        Card(title: L10n.t("settings.data")) {
            if let result {
                ForEach(result.stores, id: \.key) { store in
                    StoreRow(store: store)
                }
                auditRow(result.audit)
                DisclosureGroup(L10n.t("privacy.policy"), isExpanded: $showPolicy) {
                    ForEach(Array(result.appPolicy.enumerated()), id: \.offset) { _, rule in
                        Row(label: rule.bundleID, value: "\(rule.verb) → \(rule.risk.rawValue)")
                    }
                    if let file = result.policyFile {
                        Text("\(L10n.t("privacy.policy_file")): \(file)")
                            .font(Typo.ui(11)).foregroundStyle(Theme.muted).textSelection(.enabled)
                    }
                }
                .font(Typo.ui(13))
                if let deleted = result.deleted {
                    Label(
                        "\(L10n.t("privacy.deleted")): \(deleted.values.reduce(0, +))",
                        systemImage: "checkmark.circle"
                    )
                    .font(Typo.ui(12.5)).foregroundStyle(Theme.ion)
                }
                if let e = result.error {
                    Label(e, systemImage: "exclamationmark.triangle.fill").foregroundStyle(Theme.amber)
                        .font(Typo.ui(12.5))
                }
            } else if let error {
                Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(Theme.amber)
                    .font(Typo.ui(12.5))
            } else {
                ProgressView().controlSize(.small)
            }
            HStack {
                let dir = SupportPaths().home
                Button(L10n.t("settings.open_folder")) { NSWorkspace.shared.activateFileViewerSelecting([dir]) }
                Spacer()
                Button(role: .destructive) {
                    confirming = true
                } label: {
                    Text(deleting ? "…" : L10n.t("privacy.delete_all"))
                }
                .disabled(deleting || model.connection != .connected)
                .accessibilityHint(L10n.t("privacy.delete_confirm_body"))
            }
        }
        .task(id: model.connection == .connected) { await load() }
        .confirmationDialog(L10n.t("privacy.delete_confirm_title"), isPresented: $confirming) {
            Button(L10n.t("privacy.delete_all"), role: .destructive) { Task { await deleteAll() } }
            Button(L10n.t("card.cancel"), role: .cancel) {}
        } message: {
            Text(L10n.t("privacy.delete_confirm_body"))
        }
    }

    @ViewBuilder private func auditRow(_ a: AuditStatus) -> some View {
        let text: String = {
            guard a.verified else { return "\(a.records)" }
            return a.ok == true
                ? "\(L10n.t("privacy.audit_ok")) (\(a.records))"
                : "\(L10n.t("privacy.audit_broken")): \(a.reason ?? "")"
        }()
        Row(label: L10n.t("privacy.audit_chain"), value: text)
            .foregroundStyle(a.verified && a.ok != true ? Theme.amber : Theme.text)
    }

    private func load() async {
        guard model.connection == .connected else { return }
        do {
            result = try await model.privacy()
            error = nil
        } catch {
            self.error = "\(error)"
        }
    }

    private func deleteAll() async {
        deleting = true
        defer { deleting = false }
        do {
            result = try await model.deleteAllLocalData()
        } catch {
            self.error = "\(error)"
        }
    }
}

private struct StoreRow: View {
    let store: DataStore

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline) {
                Text(store.label).frame(width: 220, alignment: .leading)
                Text(ByteCountFormatter.string(fromByteCount: Int64(store.sizeBytes), countStyle: .file))
                    .monospacedDigit().frame(width: 80, alignment: .trailing)
                Text(retention).foregroundStyle(Theme.muted)
            }
            Text(store.location).font(Typo.ui(11)).foregroundStyle(Theme.muted).lineLimit(1)
                .truncationMode(.middle).textSelection(.enabled)
        }
        .font(Typo.ui(13))
        .accessibilityElement(children: .combine)
    }

    private var retention: String {
        if let d = store.retentionDays { return String(format: L10n.t("privacy.kept_days"), d) }
        return L10n.t("privacy.kept_until_deleted")
    }
}
