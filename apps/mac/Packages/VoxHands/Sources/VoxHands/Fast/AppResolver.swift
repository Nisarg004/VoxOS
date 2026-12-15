import Foundation

/// The app registry and name resolver of the fast path (ADR-0024, SPEED_PLAN §4.2).
///
/// Installed apps come from the standard application folders, running apps from the caller. Each app is matched by
/// its display and file names, built-in aliases (English, Hinglish, Devanagari), a Devanagari→Latin
/// transliteration and a phonetic key, with fuzzy matching last. When two different apps score close the resolver
/// never guesses: it returns both for a one-word question.
public struct AppEntry: Sendable, Equatable {
    public let bundleID: String
    public let name: String
    public let path: String
    /// Normalised names and aliases (Latin, lower case, single spaces).
    let keys: [String]
    let aliases: Set<String>
}

public struct AppMatch: Sendable, Equatable {
    public let entry: AppEntry
    public let score: Double
    public let how: String
}

public enum AppResolution: Sendable, Equatable {
    case app(AppMatch)
    case ambiguous([AppMatch])
    case none
}

public struct AppIndex: Sendable {
    public private(set) var entries: [AppEntry]

    public init(entries: [AppEntry]) { self.entries = entries }

    /// Folders scanned for `.app` bundles (one level of sub-folders too, e.g. /Applications/Utilities).
    public static let folders: [String] = [
        "/Applications", "/System/Applications", "/System/Applications/Utilities", "/Applications/Utilities",
        NSHomeDirectory() + "/Applications",
    ]
    /// Apps outside those folders that people open by name.
    public static let extraApps: [String] = ["/System/Library/CoreServices/Finder.app"]

    /// Scans the application folders, then adds running apps not found there.
    public static func scan(running: [(bundleID: String, name: String, path: String?)] = []) -> AppIndex {
        var seen: [String: AppEntry] = [:]
        let fm = FileManager.default
        func add(_ url: URL) {
            guard let bundle = Bundle(url: url), let id = bundle.bundleIdentifier, seen[id] == nil else { return }
            let info = bundle.infoDictionary ?? [:]
            let display = (info["CFBundleDisplayName"] as? String) ?? (info["CFBundleName"] as? String)
            let file = url.deletingPathExtension().lastPathComponent
            seen[id] = makeEntry(bundleID: id, names: [display, file].compactMap { $0 }, path: url.path)
        }
        for folder in folders {
            let base = URL(fileURLWithPath: folder).standardizedFileURL
            guard let items = try? fm.contentsOfDirectory(at: base, includingPropertiesForKeys: nil) else { continue }
            for item in items {
                if item.pathExtension == "app" {
                    add(item)
                } else if (try? item.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) == true,
                    let sub = try? fm.contentsOfDirectory(at: item, includingPropertiesForKeys: nil)
                {
                    for s in sub where s.pathExtension == "app" { add(s) }
                }
            }
        }
        for path in extraApps { add(URL(fileURLWithPath: path)) }
        for r in running where seen[r.bundleID] == nil {
            seen[r.bundleID] = makeEntry(bundleID: r.bundleID, names: [r.name], path: r.path ?? "")
        }
        return AppIndex(entries: seen.values.sorted { $0.bundleID < $1.bundleID })
    }

    public static func makeEntry(bundleID: String, names: [String], path: String) -> AppEntry {
        let aliases = Set((AppAliases.byBundle[bundleID] ?? []).map(NameNorm.normalize).filter { !$0.isEmpty })
        var keys: [String] = []
        for n in names {
            let k = NameNorm.normalize(n)
            if !k.isEmpty, !keys.contains(k) { keys.append(k) }
        }
        return AppEntry(bundleID: bundleID, name: names.first ?? bundleID, path: path, keys: keys, aliases: aliases)
    }

    // MARK: Resolve

    public static let accept = 0.80
    public static let askBelowGap = 0.06

    public func resolve(_ spoken: String) -> AppResolution {
        let q = NameNorm.normalize(spoken)
        guard !q.isEmpty else { return .none }
        var best: [String: AppMatch] = [:]
        for e in entries {
            guard let m = Self.score(q, e) else { continue }
            if let old = best[e.bundleID], old.score >= m.score { continue }
            best[e.bundleID] = m
        }
        let ranked = best.values.sorted {
            $0.score != $1.score ? $0.score > $1.score : $0.entry.bundleID < $1.entry.bundleID
        }
        guard let top = ranked.first, top.score >= 0.70 else { return .none }
        let close = ranked.dropFirst().filter { top.score - $0.score < Self.askBelowGap && $0.score >= 0.70 }
        if !close.isEmpty { return .ambiguous([top] + close.prefix(2)) }
        return top.score >= Self.accept ? .app(top) : .ambiguous([top])
    }

    static func score(_ q: String, _ e: AppEntry) -> AppMatch? {
        if e.keys.contains(q) { return AppMatch(entry: e, score: 1.0, how: "name") }
        if e.aliases.contains(q) { return AppMatch(entry: e, score: 0.98, how: "alias") }
        let qp = NameNorm.phonetic(q)
        var best: AppMatch?
        func consider(_ s: Double, _ how: String) {
            if best == nil || s > best!.score { best = AppMatch(entry: e, score: s, how: how) }
        }
        for k in e.keys + Array(e.aliases) {
            // Same sound key: rank by spelling closeness, so "stcks" prefers Stocks to Stickies (0.78–0.98).
            if !qp.isEmpty, qp == NameNorm.phonetic(k) { consider(0.78 + 0.20 * NameNorm.similarity(q, k), "phonetic") }
            // "visual studio" → "visual studio code": the spoken words begin the name.
            if q.count >= 4, k.hasPrefix(q + " ") { consider(0.86, "prefix") }
            let sim = NameNorm.similarity(q, k)
            if sim >= 0.75 { consider(0.85 * sim, "fuzzy") }
        }
        return best
    }
}

/// Normalisation shared by the index and the queries.
enum NameNorm {
    static let filler: Set<String> = ["app", "application", "the", "ka", "ki", "ko", "wala", "wali", "a"]

    static func normalize(_ s: String) -> String {
        let latin = Devanagari.toLatin(s)
        let folded = latin.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: nil).lowercased()
        let cleaned = folded.unicodeScalars.map { CharacterSet.alphanumerics.contains($0) ? Character($0) : " " }
        let words = String(cleaned).split(separator: " ").map(String.init).filter { !filler.contains($0) }
        return words.joined(separator: " ")
    }

    /// A coarse sound key: similar spellings of the same spoken name collapse to one key.
    static func phonetic(_ s: String) -> String {
        // Doubled letters first ("pphotos", "texxtedit"): a recogniser's stutter must not split a digraph.
        var t = ""
        for c in s where c != " " && t.last != c { t.append(c) }
        for (a, b) in [
            ("ph", "f"), ("ck", "k"), ("kh", "k"), ("gh", "g"), ("bh", "b"), ("dh", "d"), ("th", "t"), ("sh", "s"),
            ("ch", "c"), ("q", "k"), ("z", "j"), ("w", "v"), ("x", "ks"), ("ee", "i"), ("oo", "u"),
        ] {
            t = t.replacingOccurrences(of: a, with: b)
        }
        guard let first = t.first else { return "" }
        var out = String(first)
        for c in t.dropFirst() where !"aeiouy".contains(c) {
            if out.last != c { out.append(c) }
        }
        return out
    }

    static func similarity(_ a: String, _ b: String) -> Double {
        let x = Array(a)
        let y = Array(b)
        if x.isEmpty || y.isEmpty { return 0 }
        var prev = Array(0...y.count)
        for i in 1...x.count {
            var cur = [i] + Array(repeating: 0, count: y.count)
            for j in 1...y.count {
                cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x[i - 1] == y[j - 1] ? 0 : 1))
            }
            prev = cur
        }
        return 1 - Double(prev[y.count]) / Double(max(x.count, y.count))
    }
}

/// Devanagari → a simple Latin spelling, good enough to match app names ("नोट्स" → "nots", "क्रोम" → "krom").
enum Devanagari {
    static let consonants: [Character: String] = [
        "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
        "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "f", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
        "ष": "sh", "स": "s", "ह": "h", "क़": "k", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f",
    ]
    static let vowels: [Character: String] = [
        "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o",
        "औ": "au", "ऑ": "o",
    ]
    static let signs: [Character: String] = [
        "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
        "ॉ": "o", "ं": "n", "ँ": "n", "ः": "h",
    ]
    static let virama: Character = "्"

    static func toLatin(_ s: String) -> String {
        guard s.unicodeScalars.contains(where: { (0x0900...0x097F).contains($0.value) }) else { return s }
        var out = ""
        let chars = Array(s.precomposedStringWithCanonicalMapping)
        for (i, c) in chars.enumerated() {
            if let base = consonants[c] {
                out += base
                let next: Character? = i + 1 < chars.count ? chars[i + 1] : nil
                let atWordEnd = next == nil || next == " " || !(next.map { isDevanagari($0) } ?? false)
                if let n = next, n == virama || signs[n] != nil && n != "ं" && n != "ँ" && n != "ः" {
                    continue  // the sign supplies the vowel (or none)
                }
                if !atWordEnd { out += "a" }
            } else if let v = vowels[c] {
                out += v
            } else if let v = signs[c] {
                out += v
            } else if c == virama {
                continue
            } else {
                out.append(c)
            }
        }
        return out
    }

    static func isDevanagari(_ c: Character) -> Bool {
        c.unicodeScalars.allSatisfy { (0x0900...0x097F).contains($0.value) }
    }
}

/// Built-in aliases: what people say for common apps (English, Hinglish, Devanagari, STT spellings).
public enum AppAliases {
    public static let byBundle: [String: [String]] = [
        "net.whatsapp.WhatsApp": ["whats app", "watsapp", "whatsap", "wa", "व्हाट्सएप", "वॉट्सऐप", "व्हाट्सऐप"],
        "com.google.Chrome": ["chrome", "google chrome", "krom", "क्रोम", "गूगल क्रोम"],
        "com.apple.Safari": ["safari", "सफारी"],
        "com.apple.Notes": ["notes", "note", "nots", "नोट्स", "नोट"],
        "com.apple.calculator": ["calculator", "calc", "calci", "कैलकुलेटर", "केलकुलेटर"],
        "com.apple.reminders": ["reminders", "reminder", "रिमाइंडर", "रिमाइंडर्स"],
        "com.apple.iCal": ["calendar", "cal", "कैलेंडर"],
        "com.apple.mail": ["mail", "email", "e mail", "मेल", "ईमेल"],
        "com.apple.finder": ["finder", "files", "फाइंडर"],
        "com.apple.systempreferences": ["settings", "system settings", "system preferences", "सेटिंग्स", "सेटिंग"],
        "com.apple.Music": ["music", "apple music", "म्यूज़िक", "म्यूजिक"],
        "com.apple.Terminal": ["terminal", "टर्मिनल"],
        "com.apple.TextEdit": ["textedit", "text edit", "टेक्स्ट एडिट"],
        "com.apple.Preview": ["preview", "प्रीव्यू"],
        "com.apple.MobileSMS": ["messages", "imessage", "मैसेज", "मैसेजेस"],
        "com.apple.FaceTime": ["facetime", "face time", "फेसटाइम"],
        "com.apple.Photos": ["photos", "फोटोज", "फ़ोटोज़"],
        "com.apple.AppStore": ["app store", "appstore", "ऐप स्टोर"],
        "com.apple.ActivityMonitor": ["activity monitor", "task manager"],
        "com.microsoft.VSCode": ["vs code", "vscode", "visual studio code", "code"],
        "com.spotify.client": ["spotify", "स्पॉटिफाई"],
        "com.tinyspeck.slackmacgap": ["slack", "स्लैक"],
        "us.zoom.xos": ["zoom", "ज़ूम", "जूम"],
        "com.microsoft.Word": ["word", "ms word", "microsoft word", "वर्ड"],
        "com.microsoft.Excel": ["excel", "ms excel", "microsoft excel", "एक्सेल"],
        "com.microsoft.Powerpoint": ["powerpoint", "power point", "ppt", "पावरपॉइंट"],
        "com.apple.iWork.Pages": ["pages"],
        "com.apple.iWork.Numbers": ["numbers"],
        "com.apple.iWork.Keynote": ["keynote"],
    ]
}
