import SwiftUI
import VoxCore
import VoxGuard

/// Phase 0 Console: brain health and permissions. The full Console (PRD §11.2) comes in Phase 4.
public struct ConsoleView: View {
    @Bindable var model: AppModel

    public init(model: AppModel) {
        self.model = model
    }

    public var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                BrainSection(model: model)
                PermissionsSection(model: model)
            }
            .padding(24)
        }
        .frame(minWidth: 560, minHeight: 560)
        .background(Theme.graphite)
        .foregroundStyle(Theme.text)
        .preferredColorScheme(.dark)
        .task {
            // Re-check permissions every second while the Console is open.
            while !Task.isCancelled {
                model.refreshPermissions()
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }
}

private struct Card<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title).font(.title3.weight(.semibold))
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
    }
}

private struct Row: View {
    let label: String
    let value: String

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(label).foregroundStyle(Theme.muted).frame(width: 140, alignment: .leading)
            Text(value).font(.system(.body, design: .monospaced)).textSelection(.enabled)
        }
        .accessibilityElement(children: .combine)
    }
}

private struct BrainSection: View {
    let model: AppModel

    var body: some View {
        Card(title: "Brain") {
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
                let pass = stats.p95Ms < 10
                Label(
                    pass ? "Gate passed: p95 < 10 ms" : "Gate failed: p95 ≥ 10 ms",
                    systemImage: pass ? "checkmark.circle.fill" : "xmark.octagon.fill"
                )
                .foregroundStyle(pass ? Theme.verified : Theme.stop)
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
                    Button("Restart brain") { model.restartBrain() }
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

private struct PermissionsSection: View {
    let model: AppModel

    var body: some View {
        Card(title: "Permissions") {
            ForEach(model.permissions) { report in
                PermissionRow(model: model, report: report)
                if report.permission != Permission.allCases.last {
                    Divider().overlay(Theme.line)
                }
            }
        }
    }
}

private struct PermissionRow: View {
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
                    Text(report.permission.title).font(.headline)
                    if report.permission.isOptional {
                        Text("optional").font(.caption).foregroundStyle(Theme.muted)
                    }
                }
                Text(report.status.label).font(.subheadline).foregroundStyle(color)
                Text(report.permission.why).font(.callout).foregroundStyle(Theme.muted)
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
