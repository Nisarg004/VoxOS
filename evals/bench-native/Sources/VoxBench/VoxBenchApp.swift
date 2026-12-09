import AppKit
import BenchCore
import SwiftUI

@main
struct VoxBenchApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var store: BenchStore

    init() {
        let options: LaunchOptions
        do {
            options = try LaunchOptions.parse(Array(CommandLine.arguments.dropFirst()))
        } catch {
            FileHandle.standardError.write(Data("VoxBench: \(error.message)\n".utf8))
            exit(2)
        }
        let store = BenchStore(variant: options.variant, seed: options.seed, screen: options.screen)
        _store = State(initialValue: store)
        Runtime.startServer(store: store, port: options.controlPort)
    }

    var body: some Scene {
        Window("VoxOS Test Bench", id: "main") {
            RootView(store: store)
                .frame(minWidth: 860, minHeight: 560)
        }
        .defaultSize(width: 980, height: 660)
        .commands {
            CommandMenu("Bench") {
                Button(store.layout.label("menubar_mark_reviewed")) {
                    store.uiPress("menubar_mark_reviewed")
                }
                .keyboardShortcut("r", modifiers: .command)
                .accessibilityIdentifier(store.layout.axID("menubar_mark_reviewed"))
            }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        // Also correct when run as a bare binary (outside the .app bundle).
        NSApp.setActivationPolicy(.regular)
        NSApp.activate()
        if let store = Runtime.store { Runtime.menuTagger = MenuTagger(store: store) }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

/// Keeps the control server alive for the life of the app.
@MainActor
enum Runtime {
    static var server: ControlServer?
    static var store: BenchStore?
    static var menuTagger: MenuTagger?

    static func startServer(store: BenchStore, port: UInt16) {
        Self.store = store
        let controller = BenchController(store: store)
        let server = ControlServer(port: port) { request in
            await MainActor.run { controller.handle(request) }
        }
        Self.server = server
        Task {
            do {
                let bound = try await server.start()
                FileHandle.standardOutput.write(
                    Data("VoxBench control API on http://127.0.0.1:\(bound)/__bench/health\n".utf8))
            } catch {
                FileHandle.standardError.write(Data("VoxBench: control server failed on port \(port): \(error)\n".utf8))
                exit(3)
            }
        }
    }
}

extension BenchStore {
    /// UI entry points: same handlers as the oracle, recorded with `via: "ui"`.
    func uiPress(_ id: String) {
        do { try press(id, via: .ui) } catch { report(error) }
    }

    func uiSet(_ id: String, _ value: JSONValue) {
        do { try set(id, value: value, via: .ui) } catch { report(error) }
    }

    func uiNavigate(_ screen: BenchScreen) {
        do { try navigate(screen, via: .ui) } catch { report(error) }
    }

    private func report(_ error: BenchError) {
        FileHandle.standardError.write(Data("VoxBench: UI action rejected: \(error.message)\n".utf8))
    }
}
