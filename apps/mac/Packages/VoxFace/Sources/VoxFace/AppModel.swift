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
            supervisor = BrainSupervisor(config: launchConfig, log: log)
        } else {
            supervisor = nil
            configError = BrainLaunchConfig.ConfigError.brainNotFound.description
        }
        refreshPermissions()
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

    // MARK: Permissions

    public func refreshPermissions() {
        let fresh = checker.reports()
        if fresh != permissions { permissions = fresh }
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
