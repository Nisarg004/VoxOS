import AppKit
import Foundation
import Observation
import VoxCore
import VoxGuard
import VoxHands

/// App-wide state shared by the menu bar item and the Console: brain supervisor, IPC client and
/// permission status.
@MainActor
@Observable
public final class AppModel {
    public private(set) var brainState: BrainState = .stopped
    public private(set) var brainPID: Int32?
    public private(set) var connection: IPCConnectionState = .disconnected
    public private(set) var lastPingMs: Double?
    public private(set) var pingTest: LatencyStats?
    public private(set) var pingTestRunning = false
    public private(set) var pingTestError: String?
    public private(set) var configError: String?
    public private(set) var permissions: [PermissionReport] = []
    /// The live-run face (Pulse, target preview, voice bar, Mission Control, trust cards).
    @ObservationIgnored public let face: FaceModel
    @ObservationIgnored public let overlays: OverlayController
    /// Brain mode badge: from provider.status once the brain reports it.
    public var modeBadge: String {
        switch face.state.mode {
        case .cloud: "Cloud"
        default: "Hybrid"
        }
    }

    @ObservationIgnored public let log: Log
    @ObservationIgnored private let supervisor: BrainSupervisor?
    @ObservationIgnored private let client: IPCClient
    @ObservationIgnored private let checker = PermissionsChecker()
    @ObservationIgnored public let runtime: AppRuntime
    @ObservationIgnored private var tasks: [Task<Void, Never>] = []

    public init(log: Log, launchConfig: BrainLaunchConfig?) {
        self.log = log
        client = IPCClient(log: log)
        face = FaceModel(log: log)
        overlays = OverlayController(model: face)
        runtime = AppRuntime(log: log, presenter: overlays.target)
        if let launchConfig {
            supervisor = BrainSupervisor(
                config: launchConfig, log: log, keys: { KeyHandover.environment(log: log) })
        } else {
            supervisor = nil
            configError = BrainLaunchConfig.ConfigError.brainNotFound.description
        }
        refreshPermissions()
        overlays.showIdlePulse = showIdlePulse
        overlays.hideFromCapture = hideFromCapture
        trackFrontmostApp()
    }

    /// Starts the brain and keeps the IPC client connected to whichever brain is running.
    public func start() {
        guard let supervisor, tasks.isEmpty else { return }
        let client = client
        tasks.append(
            Task { [weak self] in
                for await state in await supervisor.stateUpdates() {
                    guard let self else { return }
                    self.brainState = state
                    self.brainPID = await supervisor.pid
                    switch state {
                    case .running:
                        if let endpoint = await supervisor.endpoint {
                            do {
                                try await client.connect(to: endpoint)
                                await self.pingOnce()
                            } catch {
                                self.log.warning("app.connect_failed", ["error": "\(error)"])
                            }
                        }
                    case .stopped, .crashLoop, .restarting:
                        await client.disconnect()
                    case .starting:
                        break
                    }
                }
            })
        tasks.append(
            Task { [weak self] in
                for await state in await client.connectionStates() {
                    self?.connection = state
                }
            })
        // The face listens first, then eyes, hands and guard answer the brain (PRD §4, §11.2).
        let runtime = runtime
        tasks.append(face.attach(client: client, guardState: runtime.guardState, voice: runtime.voice))
        runtime.teach.onChange = { [weak face] active in face?.teaching = active }
        tasks.append(runtime.start(client: client))
        overlays.start()
        // Keep "last ping" fresh while connected.
        tasks.append(
            Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(5))
                    guard let self, self.connection == .connected, !self.pingTestRunning else { continue }
                    await self.pingOnce()
                }
            })
        Task { await supervisor.start() }
    }

    /// Stops the brain (closes its stdin, so it exits by itself).
    public func shutdown() async {
        for task in tasks { task.cancel() }
        tasks.removeAll()
        overlays.stop()
        await client.disconnect()
        await supervisor?.stop()
    }

    private func pingOnce() async {
        if let rtt = try? await client.ping() { lastPingMs = rtt.milliseconds }
    }

    public func runPingTest() {
        guard !pingTestRunning else { return }
        pingTestRunning = true
        pingTestError = nil
        let client = client
        Task {
            do {
                let stats = try await client.pingBenchmark(count: 200)
                pingTest = stats
                lastPingMs = stats.p50Ms
                log.info(
                    "app.ping_test",
                    ["p50_ms": "\(stats.p50Ms)", "p95_ms": "\(stats.p95Ms)", "max_ms": "\(stats.maxMs)"])
            } catch {
                pingTestError = "Ping test failed: \(error)"
            }
            pingTestRunning = false
        }
    }

    public func restartBrain() {
        guard let supervisor else { return }
        Task { await supervisor.restart() }
    }

    public func retryBrain() {
        guard let supervisor else { return }
        Task { await supervisor.retry() }
    }

    // MARK: Console, Settings, Onboarding (brain queries, ADR-0012)

    public enum QueryError: Error, CustomStringConvertible {
        case unexpected(String)
        public var description: String {
            switch self {
            case .unexpected(let t): "unexpected reply: \(t)"
            }
        }
    }

    private func ask<R: Decodable>(
        _ type: MessageType, _ payload: some Encodable, expect: MessageType, timeout: Duration = .seconds(10)
    ) async throws -> R {
        let env = try Envelope.make(type, payload: payload)
        let reply = try await client.request(env, timeout: timeout)
        guard reply.messageType == expect else {
            if reply.messageType == .error, let e = try? reply.decodePayload(as: ErrorMessage.self) {
                throw QueryError.unexpected("\(e.code): \(e.message)")
            }
            throw QueryError.unexpected(reply.type)
        }
        return try reply.decodePayload(as: R.self)
    }

    public func runs(taskID: String? = nil, limit: Int = 100) async throws -> RunsResult {
        try await ask(.runsQuery, RunsQuery(limit: limit, taskID: taskID), expect: .runsResult)
    }

    public func config() async throws -> ConfigResult {
        try await ask(.configGet, ConfigGet(), expect: .configResult)
    }

    public func setConfig(_ changes: [ConfigChange]) async throws -> ConfigResult {
        try await ask(.configSet, ConfigSet(changes: changes), expect: .configResult)
    }

    /// Settings > Privacy & data (PRD §8): what is stored, where, for how long; the audit chain; the policy.
    public func privacy(verifyAudit: Bool = true) async throws -> PrivacyResult {
        try await ask(
            .privacyQuery, PrivacyQuery(verifyAudit: verifyAudit), expect: .privacyResult, timeout: .seconds(30))
    }

    /// "Delete all local data". Call only after the user confirmed it; the brain refuses while a task runs.
    public func deleteAllLocalData() async throws -> PrivacyResult {
        try await ask(
            .privacyDelete, PrivacyDelete(confirm: .deleteAllLocalData), expect: .privacyResult,
            timeout: .seconds(60))
    }

    /// Console > Memory (ADR-0020): entities and the phrases learned from the user's choices.
    public func memory() async throws -> MemoryResult {
        try await ask(.memoryQuery, MemoryQuery(), expect: .memoryResult)
    }

    /// Forget an entity (and what was learned about it) or one learned phrase, for good.
    public func forgetMemory(entityID: Int? = nil, phrase: String? = nil) async throws -> MemoryResult {
        try await ask(.memoryForget, MemoryForget(entityID: entityID, phrase: phrase), expect: .memoryResult)
    }

    /// Checks every provider now (no paid call); the face's badge follows the answer.
    public func checkProviders() async throws -> ProviderStatus {
        let st: ProviderStatus = try await ask(
            .providersCheck, ProvidersCheck(), expect: .providerStatus, timeout: .seconds(30))
        face.apply(.providers(st))
        return st
    }

    /// A provider key typed in Onboarding / Settings goes to the Keychain (the brain reads env → .env →
    /// Keychain, ADR-0007). The brain gets it in its launch environment (ADR-0033), so it restarts now, or
    /// after the user restarts it when a task is running. Never logged. Returns whether the brain restarted.
    @discardableResult
    public func saveKey(_ value: String, account: String) throws -> Bool {
        let v = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !v.isEmpty else { return false }
        try Keychain().set(v, for: account)
        log.info("app.key_saved", ["account": account])
        if let run = face.state.run, run.isActive || run.isPaused { return false }
        restartBrain()
        return true
    }

    // MARK: App-side preferences (not in the brain's config)

    @ObservationIgnored private let defaults = UserDefaults.standard

    public var showIdlePulse: Bool {
        get {
            access(keyPath: \.showIdlePulse)
            return defaults.object(forKey: "face.showIdlePulse") as? Bool ?? true
        }
        set {
            withMutation(keyPath: \.showIdlePulse) { defaults.set(newValue, forKey: "face.showIdlePulse") }
            overlays.showIdlePulse = newValue
        }
    }

    public var hideFromCapture: Bool {
        get {
            access(keyPath: \.hideFromCapture)
            return defaults.bool(forKey: "face.hideFromCapture")
        }
        set {
            withMutation(keyPath: \.hideFromCapture) { defaults.set(newValue, forKey: "face.hideFromCapture") }
            overlays.hideFromCapture = newValue
        }
    }

    public var uiLanguage: UILanguage {
        get {
            access(keyPath: \.uiLanguage)
            return L10n.language
        }
        set { withMutation(keyPath: \.uiLanguage) { L10n.language = newValue } }
    }

    public var onboardingDone: Bool {
        get {
            access(keyPath: \.onboardingDone)
            return defaults.bool(forKey: "onboarding.done")
        }
        set { withMutation(keyPath: \.onboardingDone) { defaults.set(newValue, forKey: "onboarding.done") } }
    }

    /// The last app the user was in other than VoxOS: typed commands from the Console act there.
    public private(set) var lastApp: (name: String, bundleID: String)?
    @ObservationIgnored private var activationObserver: (any NSObjectProtocol)?

    private func trackFrontmostApp() {
        let mine = Bundle.main.bundleIdentifier
        func note(_ app: NSRunningApplication?) {
            guard let app, let id = app.bundleIdentifier, id != mine, app.activationPolicy == .regular else { return }
            lastApp = (app.localizedName ?? id, id)
        }
        note(NSWorkspace.shared.frontmostApplication)
        activationObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { n in
            let app = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            MainActor.assumeIsolated { note(app) }
        }
    }

    // MARK: Permissions

    public func refreshPermissions() {
        let fresh = checker.reports()
        if fresh != permissions { permissions = fresh }
        // `voxos_brain doctor` reads the app's own grants from here (a terminal has its own).
        Readiness(reports: fresh, actingMode: runtime.guardState.mode).write()
    }

    public func request(_ permission: Permission) {
        Task {
            _ = await checker.request(permission)
            refreshPermissions()
        }
    }

    public func openSettings(_ permission: Permission) {
        checker.openSettings(for: permission)
    }
}
