import Foundation

/// Where VoxOS keeps its files (docs/IPC.md "Support directory").
public struct SupportPaths: Sendable, Equatable {
    /// `$VOXOS_HOME`, or `~/Library/Application Support/VoxOS`.
    public let home: URL
    /// `$VOXOS_HOME/logs`, or `~/Library/Logs/VoxOS`.
    public let logs: URL

    public init(environment: [String: String] = ProcessInfo.processInfo.environment) {
        let fileManager = FileManager.default
        if let custom = environment["VOXOS_HOME"], !custom.isEmpty {
            home = URL(fileURLWithPath: (custom as NSString).expandingTildeInPath, isDirectory: true)
            logs = home.appendingPathComponent("logs", isDirectory: true)
        } else {
            let library = fileManager.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            home = library.appendingPathComponent("Application Support/VoxOS", isDirectory: true)
            logs = library.appendingPathComponent("Logs/VoxOS", isDirectory: true)
        }
    }

    /// `ipc.json`, written by the brain.
    public var ipcFile: URL { home.appendingPathComponent("ipc.json") }

    /// Creates the home and logs directories with mode 0700 (and tightens existing ones).
    @discardableResult
    public func ensureDirectories() throws -> SupportPaths {
        for url in [home, logs] {
            try FileManager.default.createDirectory(
                at: url,
                withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700]
            )
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: url.path)
        }
        return self
    }
}
