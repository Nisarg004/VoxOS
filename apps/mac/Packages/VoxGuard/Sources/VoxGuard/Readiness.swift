import Foundation
import VoxCore

/// What the app itself is granted, for `python -m voxos_brain doctor` (MIGRATE §4 P0). A terminal running the brain
/// has its own TCC grants, so the brain can't check the app's; the app writes them here (0600) at launch and
/// whenever it re-checks. Names and statuses only.
public struct Readiness: Codable, Equatable, Sendable {
    public var writtenAt: Date
    public var appPath: String
    public var version: String?
    public var permissions: [String: String]
    public var actingMode: String

    enum CodingKeys: String, CodingKey {
        case writtenAt = "written_at"
        case appPath = "app_path"
        case version
        case permissions
        case actingMode = "acting_mode"
    }

    public init(reports: [PermissionReport], actingMode: ActingMode, bundle: Bundle = .main, now: Date = Date()) {
        writtenAt = now
        appPath = bundle.bundlePath
        version = bundle.infoDictionary?["CFBundleShortVersionString"] as? String
        permissions = Dictionary(uniqueKeysWithValues: reports.map { ($0.permission.rawValue, $0.status.rawValue) })
        self.actingMode = actingMode.rawValue
    }

    public static func url(_ paths: SupportPaths = SupportPaths()) -> URL {
        paths.home.appendingPathComponent("readiness.json")
    }

    /// Best effort: a failure here never stops the app.
    public func write(to url: URL = Readiness.url()) {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard let data = try? encoder.encode(self) else { return }
        try? FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700])
        guard FileManager.default.createFile(atPath: url.path, contents: data, attributes: [.posixPermissions: 0o600])
        else { return }
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }
}
