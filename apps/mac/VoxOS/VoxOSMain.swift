import AppKit
import Foundation
import VoxCore
import VoxEyes
import VoxFace
import VoxGuard
import VoxHands

@main
enum VoxOSMain {
    static func main() {
        let arguments = CommandLine.arguments.dropFirst()
        if arguments.contains("--print-permissions") {
            exit(CLI.printPermissions())
        }
        if arguments.contains("--attach-brain") {
            // An NSApplication (no Dock icon, no menu) so the guard's event monitors and the preview overlay work.
            let app = NSApplication.shared
            app.setActivationPolicy(.prohibited)
            Task { @MainActor in
                let code = await CLI.attachBrain()
                exit(code)
            }
            app.run()
        }
        if arguments.contains("--face-selftest") {
            // A menu-bar app like the real one (no Dock icon, never activated by the overlays).
            let app = NSApplication.shared
            app.setActivationPolicy(.accessory)
            Task { @MainActor in
                let report = await FaceSelfTest.run()
                let encoder = JSONEncoder()
                encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
                if let data = try? encoder.encode(report) { print(String(decoding: data, as: UTF8.self)) }
                exit(report.pass ? 0 : 1)
            }
            app.run()
        }
        if arguments.contains("--a11y-audit") {
            let app = NSApplication.shared
            app.setActivationPolicy(.accessory)
            Task { @MainActor in
                let model = AppModel(log: Log.app(category: "a11y"), launchConfig: nil)
                let report = await AccessibilityAudit.run(app: model)
                let encoder = JSONEncoder()
                encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
                if let data = try? encoder.encode(report) { print(String(decoding: data, as: UTF8.self)) }
                exit(report.pass ? 0 : 1)
            }
            app.run()
        }
        if arguments.contains("--selftest-ipc") {
            Task.detached {
                let code = await CLI.selfTestIPC()
                exit(code)
            }
            dispatchMain()
        }

        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)  // menu bar only; Info.plist also sets LSUIElement
        app.run()
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var model: AppModel?
    private var statusItem: StatusItemController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let log = Log.app()
        let config: BrainLaunchConfig?
        do {
            config = try BrainLaunchConfig.standard()
        } catch {
            log.error("app.brain_config", ["error": "\(error)"])
            config = nil
        }
        let model = AppModel(log: log, launchConfig: config)
        self.model = model
        statusItem = StatusItemController(model: model)
        model.start()
        log.info("app.launched")
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let model else { return .terminateNow }
        Task {
            await model.shutdown()
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
}

/// Verification commands that run before (and instead of) the UI.
enum CLI {
    static func printPermissions() -> Int32 {
        var statuses: [String: String] = [:]
        for report in PermissionsChecker().reports() {
            statuses[report.permission.rawValue] = report.status.rawValue
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
        guard let data = try? encoder.encode(statuses) else { return 1 }
        print(String(decoding: data, as: UTF8.self))
        return 0
    }

    /// Launches the brain, connects, runs 200 pings. Exit 0 if p95 < 10 ms, 1 if slower, 2 on failure.
    static func selfTestIPC() async -> Int32 {
        let log = Log.app(category: "selftest")
        let config: BrainLaunchConfig
        do {
            config = try BrainLaunchConfig.standard()
        } catch {
            fail("\(error)")
            return 2
        }
        let supervisor = BrainSupervisor(config: config, log: log)
        let client = IPCClient(log: log)
        await supervisor.start()

        let endpoint = await waitForRunning(supervisor, timeout: .seconds(30))
        guard let endpoint else {
            fail("brain did not become ready (state: \(await supervisor.state))")
            await supervisor.stop()
            return 2
        }
        var code: Int32 = 2
        do {
            try await client.connect(to: endpoint)
            let stats = try await client.pingBenchmark(count: 200)
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.sortedKeys]
            print(String(decoding: try encoder.encode(stats), as: UTF8.self))
            code = stats.p95Ms < 10 ? 0 : 1
        } catch {
            fail("IPC failed: \(error)")
        }
        await client.disconnect()
        await supervisor.stop()
        return code
    }

    /// Dev/test mode (no UI, no supervisor): connect to an already running brain from `$VOXOS_HOME/ipc.json`,
    /// answer its requests, and exit when it goes away. Exit 0 after a clean session, 2 if it can't connect.
    @MainActor
    static func attachBrain() async -> Int32 {
        let arguments = CommandLine.arguments
        let log = Log.app(category: "attach")
        let paths = SupportPaths()
        guard let data = try? Data(contentsOf: paths.ipcFile),
            let info = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let port = info["port"] as? Int, let token = info["token"] as? String
        else {
            FileHandle.standardError.write(Data("VoxOS --attach-brain: no ipc.json in \(paths.home.path)\n".utf8))
            return 2
        }
        let client = IPCClient(log: log, reconnectBackoff: [0.1])
        // --face: the whole live-run face (Pulse, voice bar, Mission Control, trust cards) for demos and the
        // flow recordings; by default only the target preview, as before.
        let face = FaceModel(log: log)
        let overlays = OverlayController(model: face)
        let runtime = AppRuntime(
            log: log, presenter: arguments.contains("--no-preview-overlay") ? nil : overlays.target)
        var facing: Task<Void, Never>?
        // --face-only: the face and nothing else (no eyes/hands answer the brain): the Phase 4 flow recordings
        // drive a fake target app and record what the real face shows (--face-record <dir>, VOXOS_FACE_SCRIPT).
        let faceOnly = arguments.contains("--face-only")
        var recorder: FaceRecorder?
        var script: FaceScript?
        if arguments.contains("--face") || faceOnly {
            facing = face.attach(client: client, guardState: runtime.guardState, voice: runtime.voice)
            runtime.teach.onChange = { [weak face] active in face.map { $0.teaching = active } }
            overlays.start()
            if let i = arguments.firstIndex(of: "--face-record"), i + 1 < arguments.count {
                recorder = FaceRecorder(model: face, dir: URL(fileURLWithPath: arguments[i + 1]))
            }
            if let json = ProcessInfo.processInfo.environment["VOXOS_FACE_SCRIPT"] {
                script = FaceScript(json: json, model: face)
            }
            face.onEvent = { e in
                recorder?.record(e)
                script?.observe(e)
            }
        }
        let serving = faceOnly ? Task {} : runtime.start(client: client)
        do {
            try await client.connect(to: IPCEndpoint(port: port, token: token))
        } catch {
            FileHandle.standardError.write(Data("VoxOS --attach-brain: \(error)\n".utf8))
            return 2
        }
        for await state in await client.connectionStates() {
            if case .reconnecting = state { break }
            if state == .disconnected { break }
        }
        serving.cancel()
        facing?.cancel()
        overlays.stop()
        await client.disconnect()
        return 0
    }

    private static func waitForRunning(_ supervisor: BrainSupervisor, timeout: Duration) async -> IPCEndpoint? {
        let deadline = ContinuousClock.now + timeout
        while ContinuousClock.now < deadline {
            switch await supervisor.state {
            case .running:
                return await supervisor.endpoint
            case .crashLoop:
                return nil
            default:
                try? await Task.sleep(for: .milliseconds(20))
            }
        }
        return nil
    }

    private static func fail(_ message: String) {
        FileHandle.standardError.write(Data("VoxOS --selftest-ipc: \(message)\n".utf8))
    }
}
