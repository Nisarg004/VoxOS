import AppKit
import SwiftUI
import VoxCore
import VoxGuard

/// The Console (PRD §11.2): Home, Runs, Skills, Needs you, Memory, Settings. Everything it shows comes from the
/// brain (runs.query, config.get) or the live face; nothing here is estimated (PRD: no invented metrics).
public struct ConsoleView: View {
    @Bindable var model: AppModel
    @State private var section: ConsoleSection = .home
    @State private var runs: RunsResult?
    @State private var loadError: String?

    public init(model: AppModel, section: ConsoleSection = .home) {
        self.model = model
        _section = State(initialValue: section)
    }

    public var body: some View {
        let _ = model.uiLanguage  // re-render on a language change
        NavigationSplitView {
            List(ConsoleSection.allCases, selection: $section) { s in
                HStack {
                    Label(s.title, systemImage: s.icon)
                    Spacer()
                    if s == .inbox, needsYouCount > 0 {
                        Text("\(needsYouCount)").font(Typo.mono(11)).padding(.horizontal, 6).padding(.vertical, 1)
                            .background(Theme.amber, in: Capsule()).foregroundStyle(Theme.onAmber)
                            .accessibilityLabel("\(needsYouCount)")
                    }
                }
                .tag(s)
            }
            .navigationSplitViewColumnWidth(min: 170, ideal: 190)
        } detail: {
            ScrollView {
                Group {
                    switch section {
                    case .home: HomePage(model: model, runs: runs, error: loadError, open: { section = $0 })
                    case .runs: RunsPage(model: model, runs: runs)
                    case .skills: EmptyPage(icon: "wand.and.stars", text: L10n.t("skills.empty"))
                    case .inbox: InboxPage(model: model, runs: runs, reload: reload)
                    case .memory: EmptyPage(icon: "person.2", text: L10n.t("memory.empty"))
                    case .settings: SettingsPage(model: model)
                    }
                }
                .padding(24)
                .frame(maxWidth: .infinity, alignment: .topLeading)
            }
            .background(Theme.graphite)
        }
        .frame(minWidth: 860, minHeight: 600)
        .foregroundStyle(Theme.text)
        .preferredColorScheme(.dark)
        .task(id: model.connection == .connected) { await reload() }
        .task(id: model.face.state.run?.endedAt) { await reload() }
    }

    private var needsYouCount: Int {
        model.face.state.prompts.count + (runs?.stats.needsYou ?? 0)
    }

    private func reload() async {
        guard model.connection == .connected else { return }
        do {
            runs = try await model.runs()
            loadError = nil
        } catch {
            loadError = "\(error)"
        }
    }
}

public enum ConsoleSection: String, CaseIterable, Identifiable, Sendable {
    case home, runs, skills, inbox, memory, settings
    public var id: String { rawValue }

    var title: String {
        switch self {
        case .home: L10n.t("console.home")
        case .runs: L10n.t("console.runs")
        case .skills: L10n.t("console.skills")
        case .inbox: L10n.t("console.needs_you")
        case .memory: L10n.t("console.memory")
        case .settings: L10n.t("console.settings")
        }
    }

    var icon: String {
        switch self {
        case .home: "house"
        case .runs: "list.bullet.rectangle"
        case .skills: "wand.and.stars"
        case .inbox: "hand.raised"
        case .memory: "person.2"
        case .settings: "gearshape"
        }
    }
}

// MARK: Building blocks

struct Card<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title).font(Typo.display(16, weight: .medium))
                .accessibilityAddTraits(.isHeader)
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
    }
}

struct Row: View {
    let label: String
    let value: String

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(label).foregroundStyle(Theme.muted).frame(width: 170, alignment: .leading)
            Text(value).font(Typo.mono(12.5)).textSelection(.enabled)
        }
        .font(Typo.ui(13))
        .accessibilityElement(children: .combine)
    }
}

struct EmptyPage: View {
    let icon: String
    let text: String

    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: icon).font(.system(size: 34)).foregroundStyle(Theme.muted).accessibilityHidden(true)
            Text(text).font(Typo.ui(15)).foregroundStyle(Theme.muted).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity, minHeight: 300)
    }
}

/// A status as a glyph *and* a word (never colour alone).
struct StatusBadge: View {
    let status: String

    var body: some View {
        Label(word, systemImage: glyph).font(Typo.ui(12)).foregroundStyle(color).labelStyle(.titleAndIcon)
    }

    private var word: String { L10n.t("status.\(status)") }

    private var glyph: String {
        switch status {
        case "done": "checkmark.circle.fill"
        case "paused", "waiting_user": "pause.circle.fill"
        case "running", "planning": "circle.inset.filled"
        default: "xmark.circle.fill"
        }
    }

    private var color: Color {
        switch status {
        case "done": Theme.verified
        case "paused", "waiting_user": Theme.amber
        case "running": Theme.ember
        case "planning": Theme.ion
        default: Theme.stop
        }
    }
}

func relative(_ ms: Int) -> String {
    let f = RelativeDateTimeFormatter()
    f.locale = Locale(identifier: L10n.language == .hi ? "hi_IN" : "en_IN")
    return f.localizedString(for: Date(timeIntervalSince1970: Double(ms) / 1000), relativeTo: Date())
}

// MARK: Home

struct HomePage: View {
    let model: AppModel
    let runs: RunsResult?
    let error: String?
    let open: (ConsoleSection) -> Void
    @State private var text = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            Text(L10n.t("home.hint")).font(Typo.display(26)).accessibilityAddTraits(.isHeader)
            CommandBar(model: model, text: $text)
            if let error {
                Label(error, systemImage: "exclamationmark.triangle.fill").foregroundStyle(Theme.amber)
                    .font(Typo.ui(12))
            }
            let s = runs?.stats
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 4), spacing: 12) {
                Tile(label: L10n.t("home.week_runs"), value: s.map { "\($0.weekTotal)" } ?? "—")
                Tile(
                    label: L10n.t("home.success"),
                    value: s?.weekSuccessRate.map { String(format: "%.0f %%", $0 * 100) } ?? "—")
                Tile(
                    label: L10n.t("home.median"),
                    value: s?.weekMedianDoneS.map { RunTimer.format($0) } ?? "—")
                Tile(label: L10n.t("home.hours_saved"), value: L10n.t("home.not_measured"), muted: true)
            }
            HStack(alignment: .top, spacing: 16) {
                Card(title: L10n.t("home.recent")) {
                    if let rows = runs?.runs, !rows.isEmpty {
                        ForEach(rows.prefix(6), id: \.taskID) { r in RunLine(run: r) }
                        Button(L10n.t("console.runs") + " →") { open(.runs) }.buttonStyle(.link)
                    } else {
                        Text(L10n.t("home.no_runs")).foregroundStyle(Theme.muted).font(Typo.ui(13))
                    }
                }
                Card(title: L10n.t("console.needs_you")) {
                    let n = model.face.state.prompts.count + (s?.needsYou ?? 0)
                    if n == 0 {
                        Text(L10n.t("inbox.empty")).foregroundStyle(Theme.muted).font(Typo.ui(13))
                    } else {
                        Text("\(n)").font(Typo.display(28)).foregroundStyle(Theme.amber)
                        Button(L10n.t("console.needs_you") + " →") { open(.inbox) }.buttonStyle(.link)
                    }
                }
                .frame(width: 260)
            }
        }
    }
}

struct Tile: View {
    let label: String
    let value: String
    var muted = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label).font(Typo.ui(12)).foregroundStyle(Theme.muted)
            Text(value).font(muted ? Typo.ui(14) : Typo.display(24)).foregroundStyle(muted ? Theme.muted : Theme.text)
        }
        .padding(14)
        .frame(maxWidth: .infinity, minHeight: 78, alignment: .topLeading)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
        .accessibilityElement(children: .combine)
    }
}

/// Type a command; it acts in the app the user was last in (never VoxOS itself).
struct CommandBar: View {
    let model: AppModel
    @Binding var text: String

    var body: some View {
        HStack(spacing: 10) {
            TextField(L10n.t("home.type"), text: $text)
                .textFieldStyle(.roundedBorder)
                .font(Typo.ui(14))
                .onSubmit(run)
                .accessibilityLabel(L10n.t("home.type"))
            Text("\(L10n.t("home.acts_in")): \(model.lastApp?.name ?? "—")")
                .font(Typo.ui(12)).foregroundStyle(Theme.muted).lineLimit(1)
            Button(L10n.t("home.run"), action: run)
                .disabled(text.trimmingCharacters(in: .whitespaces).isEmpty || model.connection != .connected)
        }
    }

    private func run() {
        let t = text
        text = ""
        let target = model.lastApp
        if let id = target?.bundleID {
            NSRunningApplication.runningApplications(withBundleIdentifier: id).first?.activate()
        }
        model.face.command(t, bundleID: target?.bundleID)
    }
}

struct RunLine: View {
    let run: RunRow

    var body: some View {
        HStack {
            StatusBadge(status: run.status).frame(width: 110, alignment: .leading)
            Text(run.title).font(Typo.ui(13)).lineLimit(1)
            Spacer()
            Text(relative(run.updatedMS)).font(Typo.ui(12)).foregroundStyle(Theme.muted)
        }
        .accessibilityElement(children: .combine)
    }
}

// MARK: Runs

struct RunsPage: View {
    let model: AppModel
    let runs: RunsResult?
    @State private var selected: String?
    @State private var detail: RunDetail?

    var body: some View {
        HStack(alignment: .top, spacing: 16) {
            Card(title: L10n.t("console.runs")) {
                if let rows = runs?.runs, !rows.isEmpty {
                    ForEach(rows, id: \.taskID) { r in
                        Button {
                            selected = r.taskID
                        } label: {
                            RunLine(run: r).padding(6)
                                .background(
                                    selected == r.taskID ? Theme.surface2 : .clear,
                                    in: RoundedRectangle(cornerRadius: 8)
                                )
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                } else {
                    Text(L10n.t("home.no_runs")).foregroundStyle(Theme.muted)
                }
            }
            .frame(minWidth: 380)
            Card(title: detail?.goal ?? " ") {
                if let d = detail {
                    StatusBadge(status: d.status)
                    if let m = d.message { Text(m).font(Typo.ui(13)).fixedSize(horizontal: false, vertical: true) }
                    Text(L10n.t("runs.steps")).font(Typo.ui(12, weight: .medium)).foregroundStyle(Theme.muted)
                    ForEach(Array(d.steps.enumerated()), id: \.offset) { i, s in
                        Text("\(i + 1). \(s)").font(Typo.ui(12.5)).fixedSize(horizontal: false, vertical: true)
                    }
                    if !(d.notes ?? []).isEmpty {
                        Text(L10n.t("runs.notes")).font(Typo.ui(12, weight: .medium)).foregroundStyle(Theme.muted)
                        ForEach(Array((d.notes ?? []).enumerated()), id: \.offset) { _, n in
                            Text(n).font(Typo.ui(12)).foregroundStyle(Theme.muted)
                        }
                    }
                    Text(L10n.t("runs.usage")).font(Typo.ui(12, weight: .medium)).foregroundStyle(Theme.muted)
                    Row(label: "Steps / retries", value: "\(d.stepsUsed ?? 0) / \(d.retriesUsed ?? 0)")
                    Row(label: "Time", value: d.elapsedS.map { RunTimer.format($0) } ?? "—")
                    Row(label: "Cloud cost", value: d.costUsedUsd.map { String(format: "$%.4f", $0) } ?? "—")
                    Row(label: "App", value: d.bundleID ?? "—")
                    Row(label: "Trace", value: d.taskID)
                    Text(L10n.t("runs.replay_later")).font(Typo.ui(12)).foregroundStyle(Theme.muted)
                } else {
                    Text(L10n.t("runs.detail_hint")).foregroundStyle(Theme.muted)
                }
            }
        }
        .task(id: selected) {
            guard let selected else { return }
            detail = try? await model.runs(taskID: selected, limit: 1).detail
        }
    }
}

// MARK: Needs you

struct InboxPage: View {
    let model: AppModel
    let runs: RunsResult?
    let reload: () async -> Void

    var body: some View {
        let prompts = model.face.state.prompts
        let parked = (runs?.runs ?? []).filter { ["paused", "waiting_user"].contains($0.status) }
        VStack(alignment: .leading, spacing: 16) {
            if prompts.isEmpty && parked.isEmpty {
                EmptyPage(icon: "hand.raised", text: L10n.t("inbox.empty"))
            }
            if !prompts.isEmpty {
                Card(title: L10n.t("inbox.open")) {
                    ForEach(prompts, id: \.requestID) { p in PromptRow(model: model, prompt: p) }
                }
            }
            if !parked.isEmpty {
                Card(title: L10n.t("inbox.paused")) {
                    ForEach(parked, id: \.taskID) { r in
                        HStack {
                            RunLine(run: r)
                            Button(L10n.t("mc.resume")) {
                                model.face.resume(taskID: r.taskID)
                            }
                            Button(L10n.t("mc.stop_short")) {
                                model.face.stop(taskID: r.taskID)
                                Task {
                                    try? await Task.sleep(for: .milliseconds(400))
                                    await reload()
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

/// An open question answered from the Console: the same responses as its trust card.
struct PromptRow: View {
    let model: AppModel
    let prompt: FaceState.Prompt

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            switch prompt {
            case .confirm(let r, _):
                Text(r.title).font(Typo.ui(14, weight: .medium))
                ForEach(Array(r.readback.enumerated()), id: \.offset) { _, f in Row(label: f.label, value: f.value) }
                HStack {
                    Button(TrustCopy.yes(r.kind)) { model.face.respond(.confirm, requestID: r.requestID) }
                    Button(L10n.t("card.cancel")) { model.face.respond(.cancel, requestID: r.requestID) }
                }
            case .choice(let r, _):
                Text(r.question).font(Typo.ui(14, weight: .medium))
                HStack {
                    ForEach(r.options, id: \.id) { o in
                        Button(o.label) {
                            if o.id == "none" {
                                model.face.respond(.rejectChoice, requestID: r.requestID)
                            } else {
                                model.face.respond(.choice, requestID: r.requestID, choiceID: o.id)
                            }
                        }
                    }
                    Button(L10n.t("card.cancel")) { model.face.respond(.cancel, requestID: r.requestID) }
                }
            case .handoff(let r, _):
                Text(TrustCopy.handoffTitle(r.reason)).font(Typo.ui(14, weight: .medium)).foregroundStyle(Theme.amber)
                Text(r.message).font(Typo.ui(13))
                HStack {
                    Button(L10n.t("card.handoff_done")) { model.face.respond(.handoffDone, requestID: r.requestID) }
                    Button(L10n.t("card.cancel")) { model.face.respond(.cancel, requestID: r.requestID) }
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.graphite, in: RoundedRectangle(cornerRadius: 10))
    }
}
