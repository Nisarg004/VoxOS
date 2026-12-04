import AppKit
import CoreText
import SwiftUI

/// "Ember on Graphite" design tokens (PRD §11.1), in one place for SwiftUI and AppKit.
public enum Theme {
    public static let graphite = Color(hex: 0x0A0B0D)
    public static let surface = Color(hex: 0x121419)
    public static let surface2 = Color(hex: 0x1A1D23)
    public static let line = Color.white.opacity(0.08)
    public static let lineStrong = Color.white.opacity(0.14)
    public static let text = Color(hex: 0xECEDEF)
    public static let muted = Color(hex: 0x9AA0A8)
    /// Taking in: listening, planning.
    public static let ion = Color(hex: 0x5CE1E6)
    /// Acting on the screen.
    public static let ember = Color(hex: 0xFF7A1A)
    /// Needs you.
    public static let amber = Color(hex: 0xFFB020)
    public static let verified = Color(hex: 0x3DD68C)
    public static let stop = Color(hex: 0xFF5A5F)
    /// Text on an Amber button (contrast 10.9:1).
    public static let onAmber = Color(hex: 0x2A1A00)
    /// Overlay panels: always dark, slightly translucent, for legibility over any app.
    public static let overlay = Color(hex: 0x0E1014).opacity(0.96)

    /// The same tokens for AppKit / Core Animation.
    public enum NS {
        public static let graphite = NSColor(hex: 0x0A0B0D)
        public static let surface = NSColor(hex: 0x121419)
        public static let text = NSColor(hex: 0xECEDEF)
        public static let muted = NSColor(hex: 0x9AA0A8)
        public static let ion = NSColor(hex: 0x5CE1E6)
        public static let ember = NSColor(hex: 0xFF7A1A)
        public static let amber = NSColor(hex: 0xFFB020)
        public static let verified = NSColor(hex: 0x3DD68C)
        public static let stop = NSColor(hex: 0xFF5A5F)
    }

    /// Raw sRGB values, for the contrast check in tests and the accessibility audit.
    public static let hex: [String: UInt32] = [
        "graphite": 0x0A0B0D, "surface": 0x121419, "surface2": 0x1A1D23, "text": 0xECEDEF, "muted": 0x9AA0A8,
        "ion": 0x5CE1E6, "ember": 0xFF7A1A, "amber": 0xFFB020, "verified": 0x3DD68C, "stop": 0xFF5A5F,
        "onAmber": 0x2A1A00,
    ]
}

/// Motion tokens (PRD §11.1): 120 / 180 / 240 / 400 ms; ease-out to enter, ease-in to exit. Springs only for
/// the Pulse. Every animation checks `reduceMotion` first.
public enum Motion {
    public static let fast: Double = 0.12
    public static let base: Double = 0.18
    public static let slow: Double = 0.24
    public static let slower: Double = 0.40

    @MainActor public static var reduceMotion: Bool {
        NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    }

    @MainActor public static func enter(_ duration: Double = base) -> Animation? {
        reduceMotion ? nil : .easeOut(duration: duration)
    }

    @MainActor public static func exit(_ duration: Double = fast) -> Animation? {
        reduceMotion ? nil : .easeIn(duration: duration)
    }
}

public enum Radius {
    public static let card: CGFloat = 18
    public static let bar: CGFloat = 22
    public static let control: CGFloat = 10
    public static let chip: CGFloat = 8
    public static let target: CGFloat = 9
}

/// Type (PRD §11.1): Space Grotesk display, Inter UI, JetBrains Mono traces and numbers, Noto Sans Devanagari
/// for Hindi captions. Bundled (OFL); if a font failed to register, the system font stands in.
public enum Typo {
    public static func display(_ size: CGFloat, weight: Font.Weight = .medium) -> Font {
        family(Fonts.display, size, weight, fallback: .system(size: size, weight: weight, design: .default))
    }

    public static func ui(_ size: CGFloat, weight: Font.Weight = .regular) -> Font {
        family(Fonts.ui, size, weight, fallback: .system(size: size, weight: weight))
    }

    public static func mono(_ size: CGFloat, weight: Font.Weight = .regular) -> Font {
        family(Fonts.mono, size, weight, fallback: .system(size: size, weight: weight, design: .monospaced))
    }

    /// Captions: Noto Sans Devanagari when the text has Devanagari, else Inter.
    public static func caption(_ text: String, size: CGFloat, weight: Font.Weight = .regular) -> Font {
        if text.unicodeScalars.contains(where: { (0x0900...0x097F).contains($0.value) }) {
            return family(Fonts.devanagari, size, weight, fallback: .system(size: size, weight: weight))
        }
        return ui(size, weight: weight)
    }

    private static func family(_ name: String, _ size: CGFloat, _ weight: Font.Weight, fallback: Font) -> Font {
        Fonts.isAvailable(name) ? .custom(name, size: size).weight(weight) : fallback
    }
}

private final class BundleToken {}

/// Registers the bundled fonts for this process (once).
public enum Fonts {
    public static let display = "Space Grotesk"
    public static let ui = "Inter"
    public static let mono = "JetBrains Mono"
    public static let devanagari = "Noto Sans Devanagari"
    static let files = ["SpaceGrotesk.ttf", "Inter.ttf", "JetBrainsMono.ttf", "NotoSansDevanagari.ttf"]

    nonisolated(unsafe) private static var registered: Set<String> = []
    private static let lock = NSLock()

    /// The folder holding the font files: the app's Resources/Fonts, else the SwiftPM resource bundle
    /// (tests, `swift run`).
    public static var directory: URL? {
        if let main = Bundle.main.resourceURL?.appendingPathComponent("Fonts"),
            FileManager.default.fileExists(atPath: main.appendingPathComponent(files[0]).path)
        {
            return main
        }
        // The SwiftPM resource bundle (Contents/Resources/Fonts): next to the executable, the app, or the
        // test bundle. (Bundle.module would crash a stripped-down app instead of falling back.)
        let bundleName = "VoxOSMac_VoxFace.bundle"
        let candidates =
            [
                Bundle.main.resourceURL, Bundle.main.bundleURL, Bundle.main.bundleURL.deletingLastPathComponent(),
                Bundle.main.executableURL?.deletingLastPathComponent(),
                Bundle(for: BundleToken.self).bundleURL.deletingLastPathComponent(),
            ] + Bundle.allBundles.map { $0.bundleURL.deletingLastPathComponent() }
        for base in candidates.compactMap({ $0 }) {
            let url = base.appendingPathComponent(bundleName)
            guard
                let res = Bundle(url: url)?.resourceURL?.appendingPathComponent("Fonts")
                    ?? Optional(url.appendingPathComponent("Fonts"))
            else { continue }
            if FileManager.default.fileExists(atPath: res.appendingPathComponent(files[0]).path) { return res }
        }
        return nil
    }

    /// Registers every bundled font; returns the family names that are available afterwards.
    @discardableResult
    public static func register() -> Set<String> {
        lock.lock()
        defer { lock.unlock() }
        if !registered.isEmpty { return registered }
        if let dir = directory {
            for f in files {
                let url = dir.appendingPathComponent(f) as CFURL
                var error: Unmanaged<CFError>?
                // Already registered (a second process start in tests) counts as success.
                _ = CTFontManagerRegisterFontsForURL(url, .process, &error)
            }
        }
        let families = Set(NSFontManager.shared.availableFontFamilies)
        registered = Set([display, ui, mono, devanagari].filter { families.contains($0) })
        return registered
    }

    public static func isAvailable(_ family: String) -> Bool {
        lock.withLock { registered.contains(family) }
    }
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

extension NSColor {
    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(
            srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }
}

/// WCAG 2.x contrast ratio between two sRGB colours (PRD §11.1: ≥ 4.5:1 for text).
public enum Contrast {
    public static func ratio(_ a: UInt32, _ b: UInt32) -> Double {
        let la = luminance(a)
        let lb = luminance(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    }

    static func luminance(_ hex: UInt32) -> Double {
        func ch(_ v: UInt32) -> Double {
            let c = Double(v) / 255
            return c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * ch((hex >> 16) & 0xFF) + 0.7152 * ch((hex >> 8) & 0xFF) + 0.0722 * ch(hex & 0xFF)
    }
}
