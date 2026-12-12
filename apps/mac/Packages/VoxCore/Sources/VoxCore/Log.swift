import Foundation
import os

/// Structured JSON-lines logger: one JSON object per line in a file, mirrored to `os.Logger`.
/// Every message and field value passes through the `Redactor` first.
///
/// Never pass secrets (Keychain values, `secrets.provide` payloads, IPC tokens) to this logger.
public final class Log: Sendable {
    public enum Level: String, Sendable, Comparable {
        case debug, info, warning, error

        private var rank: Int {
            switch self {
            case .debug: 0
            case .info: 1
            case .warning: 2
            case .error: 3
            }
        }

        public static func < (lhs: Level, rhs: Level) -> Bool { lhs.rank < rhs.rank }
    }

    public let category: String
    public let redactor: any Redactor
    public let minimumLevel: Level
    private let osLog: Logger
    private let sink: LogSink?

    /// - Parameter fileURL: JSON-lines file to append to; `nil` logs to `os.Logger` only.
    public init(
        category: String,
        fileURL: URL? = nil,
        redactor: any Redactor = BasicRedactor(),
        minimumLevel: Level = .info
    ) {
        self.category = category
        self.redactor = redactor
        self.minimumLevel = minimumLevel
        osLog = Logger(subsystem: "com.voxos.app", category: category)
        sink = fileURL.flatMap { LogSink.shared(for: $0) }
    }

    private init(parent: Log, category: String) {
        self.category = category
        redactor = parent.redactor
        minimumLevel = parent.minimumLevel
        sink = parent.sink
        osLog = Logger(subsystem: "com.voxos.app", category: category)
    }

    /// The app-wide logger writing to `<logs>/voxos.jsonl`.
    public static func app(paths: SupportPaths = SupportPaths(), category: String = "app") -> Log {
        _ = try? paths.ensureDirectories()
        return Log(category: category, fileURL: paths.logs.appendingPathComponent("voxos.jsonl"))
    }

    /// A logger sharing this one's file and redactor under a different category.
    public func child(_ category: String) -> Log { Log(parent: self, category: category) }

    public func debug(_ event: String, _ fields: [String: String] = [:]) { log(.debug, event, fields) }
    public func info(_ event: String, _ fields: [String: String] = [:]) { log(.info, event, fields) }
    public func warning(_ event: String, _ fields: [String: String] = [:]) { log(.warning, event, fields) }
    public func error(_ event: String, _ fields: [String: String] = [:]) { log(.error, event, fields) }

    public func log(_ level: Level, _ event: String, _ fields: [String: String] = [:]) {
        guard level >= minimumLevel else { return }
        let line = formatLine(level: level, event: event, fields: fields)
        switch level {
        case .debug: osLog.debug("\(line, privacy: .public)")
        case .info: osLog.info("\(line, privacy: .public)")
        case .warning: osLog.warning("\(line, privacy: .public)")
        case .error: osLog.error("\(line, privacy: .public)")
        }
        sink?.write(line)
    }

    /// The redacted JSON line for an event (exposed for tests).
    public func formatLine(level: Level, event: String, fields: [String: String], date: Date = Date()) -> String {
        var object: [String: JSONValue] = [
            "ts": .number(Double(epochMilliseconds(date))),
            "level": .string(level.rawValue),
            "category": .string(category),
            "event": .string(redactor.redact(event)),
        ]
        for (key, value) in fields where object[key] == nil {
            object[key] = .string(redactor.redact(value))
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        guard let data = try? encoder.encode(JSONValue.object(object)) else { return "{}" }
        return String(decoding: data, as: UTF8.self)
    }
}

/// Serialized appends to one log file, shared by every `Log` pointing at it.
final class LogSink: Sendable {
    private static let registry = OSAllocatedUnfairLock(initialState: [URL: LogSink]())

    private let handle: OSAllocatedUnfairLock<FileHandle?>

    static func shared(for url: URL) -> LogSink {
        registry.withLock { sinks in
            if let sink = sinks[url] { return sink }
            let sink = LogSink(url: url)
            sinks[url] = sink
            return sink
        }
    }

    private init(url: URL) {
        let fileManager = FileManager.default
        try? fileManager.createDirectory(
            at: url.deletingLastPathComponent(),
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        if !fileManager.fileExists(atPath: url.path) {
            fileManager.createFile(atPath: url.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        // O_APPEND: every write lands at the current end, even after the brain's retention or "Delete all
        // local data" rewrote the file in place (ADR-0018); a plain offset would leave a hole.
        let fd = open(url.path, O_WRONLY | O_APPEND | O_CREAT, 0o600)
        let fileHandle = fd >= 0 ? FileHandle(fileDescriptor: fd, closeOnDealloc: true) : nil
        handle = OSAllocatedUnfairLock(uncheckedState: fileHandle)
    }

    func write(_ line: String) {
        handle.withLockUnchecked { fileHandle in
            try? fileHandle?.write(contentsOf: Data((line + "\n").utf8))
        }
    }
}
