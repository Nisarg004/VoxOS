import Foundation
import Security
import os

/// How to start the brain process. Injectable so tests can launch `/bin/sh -c ...` fakes.
public struct BrainLaunchConfig: Sendable, Equatable {
    public var executable: URL
    public var arguments: [String]
    /// Overrides merged onto the inherited environment (so `VOXOS_HOME` passes through).
    public var environment: [String: String]
    public var workingDirectory: URL?

    public init(executable: URL, arguments: [String], environment: [String: String] = [:], workingDirectory: URL? = nil)
    {
        self.executable = executable
        self.arguments = arguments
        self.environment = environment
        self.workingDirectory = workingDirectory
    }

    public enum ConfigError: Error, Equatable, CustomStringConvertible {
        case brainNotFound

        public var description: String {
            "Brain not found: set VOXOS_BRAIN_PYTHON or build the app with scripts/build_app.sh (Info.plist VoxOSBrainDir)."
        }
    }

    /// The Python inside a release build (scripts/build_release.sh), relative to the app's Resources.
    static let bundledPython = "brain/bin/python3.12"

    /// `$VOXOS_BRAIN_PYTHON`, else the brain inside the app (release), else
    /// `<Info.plist VoxOSBrainDir>/.venv/bin/python` (development); args `-m voxos_brain serve`.
    public static func standard(
        environment: [String: String] = ProcessInfo.processInfo.environment,
        bundle: Bundle = .main
    ) throws -> BrainLaunchConfig {
        let python: URL
        var workingDirectory: URL?
        if let override = environment["VOXOS_BRAIN_PYTHON"], !override.isEmpty {
            python = URL(fileURLWithPath: override)
            // <brain>/.venv/bin/python → <brain>
            let brainDir = python.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            if FileManager.default.fileExists(atPath: brainDir.appendingPathComponent("voxos_brain").path) {
                workingDirectory = brainDir
            }
        } else if let bundled = bundle.resourceURL?.appendingPathComponent(bundledPython),
            FileManager.default.isExecutableFile(atPath: bundled.path)
        {
            // -I: nothing from the user's Python setup (PYTHONPATH, user site, working directory) gets in.
            // -B: never write .pyc files into the signed app. -u: the READY line must not wait in a buffer.
            return BrainLaunchConfig(
                executable: bundled, arguments: ["-I", "-B", "-u", "-m", "voxos_brain", "serve"])
        } else if let brainDir = bundle.object(forInfoDictionaryKey: "VoxOSBrainDir") as? String, !brainDir.isEmpty {
            let dir = URL(fileURLWithPath: brainDir, isDirectory: true)
            python = dir.appendingPathComponent(".venv/bin/python")
            workingDirectory = dir
        } else {
            throw ConfigError.brainNotFound
        }
        return BrainLaunchConfig(
            executable: python,
            arguments: ["-m", "voxos_brain", "serve"],
            environment: ["PYTHONUNBUFFERED": "1"],
            workingDirectory: workingDirectory
        )
    }
}

public enum BrainState: Sendable, Equatable, CustomStringConvertible {
    case stopped
    case starting
    case running(port: Int, pid: Int32)
    /// Waiting `delay` seconds before restart number `attempt`.
    case restarting(attempt: Int, delay: Double)
    /// Too many unexpected exits; call `retry()`.
    case crashLoop

    public var description: String {
        switch self {
        case .stopped: "stopped"
        case .starting: "starting"
        case .running(let port, let pid): "running (port \(port), pid \(pid))"
        case .restarting(let attempt, let delay): "restarting (attempt \(attempt), in \(delay) s)"
        case .crashLoop: "crash loop"
        }
    }
}

/// Launches and supervises the Python brain (docs/IPC.md "Launch handshake" and "Lifetime").
public actor BrainSupervisor {
    public static let defaultBackoff: [Double] = [0.5, 1, 2, 4, 8, 10]

    public struct Policy: Sendable {
        public var backoff: [Double]
        /// `crashLoopLimit` unexpected exits within `crashLoopWindow` seconds ⇒ `.crashLoop`.
        public var crashLoopLimit: Int
        public var crashLoopWindow: Double
        /// Kill and restart a brain that hasn't printed its READY line by then.
        public var readyTimeout: Double
        /// Running this long resets the backoff.
        public var stableAfter: Double
        /// `stop()`: wait this long after closing stdin before SIGTERM (and again before SIGKILL).
        public var stopGrace: Double

        public init(
            backoff: [Double] = BrainSupervisor.defaultBackoff,
            crashLoopLimit: Int = 5,
            crashLoopWindow: Double = 60,
            readyTimeout: Double = 30,
            stableAfter: Double = 60,
            stopGrace: Double = 2
        ) {
            self.backoff = backoff.isEmpty ? BrainSupervisor.defaultBackoff : backoff
            self.crashLoopLimit = crashLoopLimit
            self.crashLoopWindow = crashLoopWindow
            self.readyTimeout = readyTimeout
            self.stableAfter = stableAfter
            self.stopGrace = stopGrace
        }
    }

    private struct Running {
        let process: Process
        let stdin: FileHandle
        let token: String
        let launchedAt: ContinuousClock.Instant
        let generation: Int
    }

    private let config: BrainLaunchConfig
    private let policy: Policy
    /// Read again at every launch, so a key saved in Settings applies after a restart.
    private let keys: @Sendable () -> [String: String]
    private let log: Log
    private let brainLog: Log
    private let broadcaster = Broadcaster<BrainState>()
    private let clock = ContinuousClock()

    public private(set) var state: BrainState = .stopped {
        didSet {
            if state != oldValue {
                log.info("brain.state", ["state": state.description])
                broadcaster.yield(state)
            }
        }
    }

    private var running: Running?
    private var generation = 0
    private var consecutiveFailures = 0
    private var recentExits: [ContinuousClock.Instant] = []
    private var restartTask: Task<Void, Never>?
    private var readyTimeoutTask: Task<Void, Never>?
    private var readyEndpoint: IPCEndpoint?
    /// Total launches since init (diagnostics/tests).
    public private(set) var launchCount = 0

    public init(
        config: BrainLaunchConfig, log: Log, policy: Policy = Policy(),
        keys: @escaping @Sendable () -> [String: String] = { [:] }
    ) {
        self.config = config
        self.policy = policy
        self.keys = keys
        self.log = log.child("supervisor")
        brainLog = log.child("brain")
        // Writing the token to a brain that already died must fail with EPIPE, not kill the app.
        signal(SIGPIPE, SIG_IGN)
    }

    /// State changes, starting with the current state.
    public func stateUpdates() -> AsyncStream<BrainState> {
        broadcaster.subscribe(initial: state)
    }

    /// Port and token of the running brain (only in `.running`).
    public var endpoint: IPCEndpoint? {
        if case .running = state { return readyEndpoint }
        return nil
    }

    public var pid: Int32? { running?.process.processIdentifier }

    /// Starts the brain if it is stopped. No-op while starting/running/restarting or in a crash loop.
    public func start() {
        guard state == .stopped else { return }
        launch()
    }

    /// Leaves the crash loop: resets counters and starts again.
    public func retry() {
        guard state == .crashLoop || state == .stopped else { return }
        consecutiveFailures = 0
        recentExits.removeAll()
        state = .stopped
        launch()
    }

    /// Stops and starts again with a fresh token and reset counters.
    public func restart() async {
        await stop()
        consecutiveFailures = 0
        recentExits.removeAll()
        launch()
    }

    /// Closes the brain's stdin (it then exits by itself), SIGTERM after `stopGrace`, SIGKILL after another.
    public func stop() async {
        restartTask?.cancel()
        restartTask = nil
        readyTimeoutTask?.cancel()
        readyTimeoutTask = nil
        generation += 1  // late exit callbacks from this process are now ignored
        readyEndpoint = nil
        guard let current = running else {
            state = .stopped
            return
        }
        running = nil
        try? current.stdin.close()
        if await !waitForExit(current.process, seconds: policy.stopGrace) {
            log.warning("brain.stop_sigterm", ["pid": String(current.process.processIdentifier)])
            current.process.terminate()
            if await !waitForExit(current.process, seconds: policy.stopGrace) {
                log.error("brain.stop_sigkill", ["pid": String(current.process.processIdentifier)])
                kill(current.process.processIdentifier, SIGKILL)
                _ = await waitForExit(current.process, seconds: policy.stopGrace)
            }
        }
        state = .stopped
    }

    private func waitForExit(_ process: Process, seconds: Double) async -> Bool {
        let deadline = clock.now + .seconds(seconds)
        while process.isRunning {
            if clock.now >= deadline { return false }
            try? await Task.sleep(for: .milliseconds(10))
        }
        return true
    }

    // MARK: Launch

    private func launch() {
        generation += 1
        let myGeneration = generation
        launchCount += 1
        readyEndpoint = nil
        state = .starting

        let token = Self.makeToken()
        let process = Process()
        process.executableURL = config.executable
        process.arguments = config.arguments
        process.environment = ProcessInfo.processInfo.environment.merging(config.environment) { _, new in new }
            .merging(keys()) { _, new in new }
        if let workingDirectory = config.workingDirectory { process.currentDirectoryURL = workingDirectory }
        let stdinPipe = Pipe()
        let stdoutPipe = Pipe()
        let stderrPipe = Pipe()
        process.standardInput = stdinPipe
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe
        process.terminationHandler = { [weak self] finished in
            let status = finished.terminationStatus
            let reason = finished.terminationReason
            Task { await self?.processExited(generation: myGeneration, status: status, reason: reason) }
        }

        do {
            try process.run()
        } catch {
            log.error("brain.launch_failed", ["executable": config.executable.path, "error": "\(error)"])
            unexpectedExit(launchedAt: clock.now)
            return
        }
        // These ends now belong to the child.
        try? stdinPipe.fileHandleForReading.close()
        try? stdoutPipe.fileHandleForWriting.close()
        try? stderrPipe.fileHandleForWriting.close()

        let stdin = stdinPipe.fileHandleForWriting
        running = Running(
            process: process,
            stdin: stdin,
            token: token,
            launchedAt: clock.now,
            generation: myGeneration
        )
        log.info("brain.launched", ["pid": String(process.processIdentifier)])

        // Token on stdin line 1; stdin stays open for the brain's lifetime.
        do {
            try stdin.write(contentsOf: Data((token + "\n").utf8))
        } catch {
            log.warning("brain.token_write_failed", ["error": "\(error)"])
        }

        readLines(stdoutPipe.fileHandleForReading) { [weak self] line in
            await self?.stdoutLine(line, generation: myGeneration)
        }
        readLines(stderrPipe.fileHandleForReading) { [weak self] line in
            await self?.stderrLine(line)
        }

        readyTimeoutTask?.cancel()
        let timeout = policy.readyTimeout
        readyTimeoutTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(timeout))
            guard !Task.isCancelled else { return }
            await self?.readyTimedOut(generation: myGeneration)
        }
    }

    /// Delivers each line of `handle` to `onLine`, in order. Uses `readabilityHandler` (a dispatch
    /// source) rather than `FileHandle.bytes`, so no thread blocks on the pipe.
    private nonisolated func readLines(_ handle: FileHandle, _ onLine: @escaping @Sendable (String) async -> Void) {
        let (lines, continuation) = AsyncStream<String>.makeStream()
        let buffer = OSAllocatedUnfairLock(initialState: Data())
        handle.readabilityHandler = { handle in
            let chunk = handle.availableData
            if chunk.isEmpty {  // EOF
                handle.readabilityHandler = nil
                let rest = buffer.withLock { data -> Data in
                    defer { data.removeAll() }
                    return data
                }
                if !rest.isEmpty { continuation.yield(String(decoding: rest, as: UTF8.self)) }
                continuation.finish()
                return
            }
            let complete = buffer.withLock { data -> [String] in
                data.append(chunk)
                var out: [String] = []
                while let newline = data.firstIndex(of: UInt8(ascii: "\n")) {
                    var line = data[data.startIndex..<newline]
                    if line.last == UInt8(ascii: "\r") { line = line.dropLast() }
                    out.append(String(decoding: line, as: UTF8.self))
                    data.removeSubrange(data.startIndex...newline)
                }
                return out
            }
            for line in complete { continuation.yield(line) }
        }
        Task.detached {
            for await line in lines { await onLine(line) }
        }
    }

    private func stdoutLine(_ line: String, generation myGeneration: Int) {
        guard myGeneration == generation, let current = running else { return }
        if let ready = Self.parseReadyLine(line) {
            guard state == .starting else { return }
            readyTimeoutTask?.cancel()
            readyTimeoutTask = nil
            readyEndpoint = IPCEndpoint(port: ready.port, token: current.token)
            state = .running(port: ready.port, pid: ready.pid)
        } else {
            log.warning("brain.unexpected_stdout", ["line": String(line.prefix(500))])
        }
    }

    private func stderrLine(_ line: String) {
        brainLog.info("brain.stderr", ["line": String(line.prefix(4000))])
    }

    private func readyTimedOut(generation myGeneration: Int) {
        guard myGeneration == generation, state == .starting, let current = running else { return }
        log.error("brain.ready_timeout", ["seconds": String(policy.readyTimeout)])
        current.process.terminate()  // its exit is handled as a crash
    }

    private func processExited(generation myGeneration: Int, status: Int32, reason: Process.TerminationReason) {
        guard myGeneration == generation, let current = running else { return }
        running = nil
        readyEndpoint = nil
        readyTimeoutTask?.cancel()
        readyTimeoutTask = nil
        try? current.stdin.close()
        log.warning(
            "brain.exited_unexpectedly",
            ["status": String(status), "reason": reason == .uncaughtSignal ? "signal" : "exit"]
        )
        unexpectedExit(launchedAt: current.launchedAt)
    }

    private func unexpectedExit(launchedAt: ContinuousClock.Instant) {
        let now = clock.now
        if now - launchedAt >= .seconds(policy.stableAfter) { consecutiveFailures = 0 }
        consecutiveFailures += 1
        recentExits.append(now)
        recentExits.removeAll { now - $0 > .seconds(policy.crashLoopWindow) }
        if recentExits.count >= policy.crashLoopLimit {
            log.error(
                "brain.crash_loop", ["exits": String(recentExits.count), "window_s": String(policy.crashLoopWindow)])
            state = .crashLoop
            return
        }
        let delay = policy.backoff[min(consecutiveFailures - 1, policy.backoff.count - 1)]
        state = .restarting(attempt: consecutiveFailures, delay: delay)
        let myGeneration = generation
        restartTask?.cancel()
        restartTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled else { return }
            await self?.restartAfterBackoff(generation: myGeneration)
        }
    }

    private func restartAfterBackoff(generation myGeneration: Int) {
        guard myGeneration == generation, case .restarting = state else { return }
        restartTask = nil
        launch()
    }

    // MARK: Helpers

    /// Parses `VOXOS_BRAIN_READY {"port": 51234, "pid": 4242}`.
    public static func parseReadyLine(_ line: String) -> (port: Int, pid: Int32)? {
        let prefix = "VOXOS_BRAIN_READY "
        guard line.hasPrefix(prefix) else { return nil }
        let json = Data(line.dropFirst(prefix.count).utf8)
        guard let object = try? JSONDecoder().decode([String: JSONValue].self, from: json),
            let port = object["port"]?.intValue, (1...65535).contains(port),
            let pid = object["pid"]?.intValue, pid > 0, pid <= Int(Int32.max)
        else { return nil }
        return (port, Int32(pid))
    }

    /// 256-bit random token as 64 lowercase hex characters.
    public static func makeToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        precondition(status == errSecSuccess, "SecRandomCopyBytes failed")
        return bytes.map { String(format: "%02x", $0) }.joined()
    }
}
