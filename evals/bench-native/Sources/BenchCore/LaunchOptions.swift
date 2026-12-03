import Foundation

/// Command-line options: `--layout-variant A|B|C`, `--seed N`, `--control-port N`, `--screen <name>`.
public struct LaunchOptions: Equatable, Sendable {
    public static let defaultPort: UInt16 = 47_811

    public var variant: BenchVariant = .a
    public var seed = 0
    public var controlPort: UInt16 = defaultPort
    public var screen: BenchScreen = .form

    public init() {}

    /// Parses arguments (without the executable path). Unknown arguments are ignored (macOS adds e.g. `-NS…`).
    public static func parse(_ arguments: [String]) throws(BenchError) -> LaunchOptions {
        var options = LaunchOptions()
        var index = 0
        func value(for flag: String) throws(BenchError) -> String {
            guard index + 1 < arguments.count else { throw BenchError("\(flag) needs a value") }
            index += 1
            return arguments[index]
        }
        while index < arguments.count {
            let argument = arguments[index]
            switch argument {
            case "--layout-variant":
                let raw = try value(for: argument)
                guard let variant = BenchVariant(rawValue: raw.uppercased()) else {
                    throw BenchError("--layout-variant must be A, B or C")
                }
                options.variant = variant
            case "--seed":
                guard let seed = Int(try value(for: argument)) else { throw BenchError("--seed must be an integer") }
                options.seed = seed
            case "--control-port":
                guard let port = UInt16(try value(for: argument)) else {
                    throw BenchError("--control-port must be 0-65535")
                }
                options.controlPort = port
            case "--screen":
                let raw = try value(for: argument)
                guard let screen = BenchScreen(rawValue: raw) else { throw BenchError("unknown --screen '\(raw)'") }
                options.screen = screen
            default:
                break
            }
            index += 1
        }
        return options
    }
}
