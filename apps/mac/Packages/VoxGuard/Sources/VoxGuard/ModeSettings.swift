import Foundation
import VoxCore

/// The user's acting mode and Drive opt-in, kept in the app's own defaults (ADR-0030): the app enforces the mode,
/// so the app owns it; the brain is told with `mode.state`. `VOXOS_ACTING_MODE` overrides both for evals and live
/// tests (`drive` then counts as allowed).
public struct ModeSettings: Equatable, Sendable {
    public var mode: ActingMode
    public var driveAllowed: Bool

    public static let modeKey = "acting.mode"
    public static let driveKey = "acting.driveAllowed"
    public static let envKey = "VOXOS_ACTING_MODE"

    public init(mode: ActingMode = .background, driveAllowed: Bool = false) {
        self.mode = mode
        self.driveAllowed = driveAllowed
    }

    public static func load(
        _ defaults: UserDefaults = .standard, env: [String: String] = ProcessInfo.processInfo.environment
    ) -> ModeSettings {
        if let raw = env[envKey], let m = ActingMode(rawValue: raw) {
            return ModeSettings(mode: m, driveAllowed: m == .drive)
        }
        let allowed = defaults.bool(forKey: driveKey)
        let m = defaults.string(forKey: modeKey).flatMap(ActingMode.init(rawValue:)) ?? .background
        return ModeSettings(mode: m == .drive && !allowed ? .background : m, driveAllowed: allowed)
    }

    public func save(_ defaults: UserDefaults = .standard) {
        defaults.set(mode.rawValue, forKey: Self.modeKey)
        defaults.set(driveAllowed, forKey: Self.driveKey)
    }
}
