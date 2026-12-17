import VoxCore

/// The acting modes as the face lists them (ADR-0030), in menu order, with their L10n keys.
public struct ModeChoice: Sendable, Equatable {
    public let mode: ActingMode
    public let key: String

    public static let all: [ModeChoice] = [.background, .dryRun, .guide, .drive].map {
        ModeChoice(mode: $0, key: key($0))
    }

    public static func key(_ m: ActingMode) -> String { "mode.\(m.rawValue)" }
}
