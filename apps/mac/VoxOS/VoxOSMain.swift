import AppKit
import Foundation
import VoxCore
import VoxFace
import VoxGuard

@main
enum VoxOSMain {
    static func main() {
        let arguments = CommandLine.arguments.dropFirst()
        if arguments.contains("--print-permissions") {
            exit(CLI.printPermissions())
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
