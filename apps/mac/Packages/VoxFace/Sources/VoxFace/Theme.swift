import SwiftUI

/// "Ember on Graphite" colour tokens (PRD §11.1).
public enum Theme {
    public static let graphite = Color(hex: 0x0A0B0D)
    public static let surface = Color(hex: 0x121419)
    public static let surface2 = Color(hex: 0x1A1D23)
    public static let line = Color.white.opacity(0.08)
    public static let text = Color(hex: 0xECEDEF)
    public static let muted = Color(hex: 0x9AA0A8)
    public static let ion = Color(hex: 0x5CE1E6)
    public static let ember = Color(hex: 0xFF7A1A)
    public static let amber = Color(hex: 0xFFB020)
    public static let verified = Color(hex: 0x3DD68C)
    public static let stop = Color(hex: 0xFF5A5F)
}

extension Color {
    init(hex: UInt32) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: 1
        )
    }
}
