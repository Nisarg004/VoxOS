import Foundation
import VoxCore

/// T0 grammar for the S23b adapters (ADR-0027): System Settings panes, message drafts (WhatsApp, Messages) and new
/// documents (Word, Excel, Pages, Keynote). Like the S23 grammar: whole utterance, complete program or nil, never
/// a guess. A person's name is resolved by the caller from Contacts (`contacts`); before that the compiler asks for
/// it (`needContact`).
extension FastCompiler {
    // MARK: System Settings

    /// Spoken names → (extension id, window title). Titles as macOS 27 shows them (verification compares loosely).
    static let settingsPanes: [(names: [String], id: String, title: String)] = [
        // "wi5" / "why fi": Sarvam's spellings of a spoken "Wi-Fi" (S24).
        (
            ["wifi", "wi-fi", "wi fi", "wi5", "wi 5", "why fi", "wai fai", "वाईफाई", "वाई-फाई", "वाईफ़ाई"],
            "com.apple.wifi-settings-extension", "Wi-Fi"
        ),
        (["bluetooth", "ब्लूटूथ"], "com.apple.BluetoothSettings", "Bluetooth"),
        (["sound", "audio", "volume", "आवाज़"], "com.apple.Sound-Settings.extension", "Sound"),
        (["display", "displays", "screen", "brightness"], "com.apple.Displays-Settings.extension", "Displays"),
        (["battery", "power", "बैटरी"], "com.apple.Battery-Settings.extension", "Battery"),
        (["network", "internet"], "com.apple.Network-Settings.extension", "Network"),
        (["notification", "notifications"], "com.apple.Notifications-Settings.extension", "Notifications"),
        (["focus", "do not disturb"], "com.apple.Focus-Settings.extension", "Focus"),
        (["keyboard"], "com.apple.Keyboard-Settings.extension", "Keyboard"),
        (["trackpad"], "com.apple.Trackpad-Settings.extension", "Trackpad"),
        (["mouse"], "com.apple.Mouse-Settings.extension", "Mouse"),
        (["wallpaper", "background"], "com.apple.Wallpaper-Settings.extension", "Wallpaper"),
        (["appearance", "dark mode", "light mode", "theme"], "com.apple.Appearance-Settings.extension", "Appearance"),
        (
            ["privacy", "security", "privacy and security", "privacy & security"],
            "com.apple.settings.PrivacySecurity.extension", "Privacy & Security"
        ),
        (["general"], "com.apple.systempreferences.GeneralSettings", "General"),
        (["about", "about this mac"], "com.apple.SystemProfiler.AboutExtension", "About"),
        (["software update", "update", "updates"], "com.apple.Software-Update-Settings.extension", "Software Update"),
        (["storage"], "com.apple.settings.Storage", "Storage"),
        (
            ["users", "users and groups", "users & groups"], "com.apple.Users-Groups-Settings.extension",
            "Users & Groups"
        ),
        (["lock screen"], "com.apple.Lock-Screen-Settings.extension", "Lock Screen"),
        (["desktop and dock", "desktop & dock", "dock"], "com.apple.Desktop-Settings.extension", "Desktop & Dock"),
        (["accessibility"], "com.apple.Accessibility-Settings.extension", "Accessibility"),
        (["screen time"], "com.apple.Screen-Time-Settings.extension", "Screen Time"),
        (["control center", "control centre"], "com.apple.ControlCenter-Settings.extension", "Control Center"),
        (["date and time", "date & time", "time", "clock"], "com.apple.Date-Time-Settings.extension", "Date & Time"),
        (
            ["language", "language and region", "region"], "com.apple.Localization-Settings.extension",
            "Language & Region"
        ),
        (["sharing"], "com.apple.Sharing-Settings.extension", "Sharing"),
        (
            ["printers", "printer", "printers and scanners"], "com.apple.Print-Scan-Settings.extension",
            "Printers & Scanners"
        ),
        (["siri"], "com.apple.Siri-Settings.extension", "Siri"),
        (["spotlight"], "com.apple.Spotlight-Settings.extension", "Spotlight"),
        (
            ["touch id", "password", "touch id and password"], "com.apple.Touch-ID-Settings.extension",
            "Touch ID & Password"
        ),
        (["time machine", "backup"], "com.apple.Time-Machine-Settings.extension", "Time Machine"),
        (["login items"], "com.apple.LoginItems-Settings.extension", "Login Items & Extensions"),
    ]

    /// "Wi-Fi settings kholo", "open Bluetooth settings", "settings mein sound kholo", "open display preferences".
    static func settingsPane(_ t: String) -> (id: String, title: String)? {
        let s = t.lowercased()
        let names = settingsPanes.flatMap(\.names).sorted { $0.count > $1.count }
            .map { NSRegularExpression.escapedPattern(for: $0) }.joined(separator: "|")
        let noun = "(?:settings?|preferences|setting\\s+page|सेटिंग्स?)"
        let verbs =
            "(?:kholo|khol\\s+do|dikhao|open\\s+karo|par\\s+jao|pe\\s+jao|खोलो|दिखाओ)"
        let forms = [
            "^(?:open|show|go\\s+to)\\s+(?:the\\s+|my\\s+)?(\(names))\\s+\(noun)$",
            "^(?:open|show|go\\s+to)\\s+\(noun)\\s+(?:for|of)\\s+(\(names))$",
            "^(\(names))\\s+\(noun)\\s+\(verbs)$",
            "^\(noun)\\s+(?:mein|me|में)\\s+(\(names))\\s+\(verbs)$",
            "^(\(names))\\s+\(noun)$",
        ]
        for f in forms {
            guard let g = groups(s, f) else { continue }
            let key = g[0].lowercased()
            if let p = settingsPanes.first(where: { $0.names.contains(key) }) { return (p.id, p.title) }
        }
        return nil
    }

    // MARK: Message drafts

    struct MessageCommand: Equatable {
        var app: String
        var name: String
        var text: String
        /// The command also said to send: the draft is made, sending is the user's (or a confirmed) step.
        var saidSend: Bool
    }

    static let whatsapp = "net.whatsapp.WhatsApp"
    static let messages = "com.apple.MobileSMS"

    /// "Ravi ko WhatsApp pe likho kal milte hain", "message Asha on WhatsApp saying I'm late", "WhatsApp Ravi: hi",
    /// "send a WhatsApp to Ravi saying hi", "iMessage Asha that I'm on my way", "Asha ko message karo …" needs the
    /// app named (WhatsApp / Messages / iMessage / SMS): no default messaging app is guessed.
    static func messageCommand(_ t: String) -> MessageCommand? {
        let appWord =
            "(whatsapp|whats\\s+app|व्हाट्सएप|imessage|i\\s+message|messages|sms|text\\s+message)"
        let say = "(?:likho|likh\\s+do|bhejo|bhej\\s+do|message\\s+karo|msg\\s+karo|bolo|bol\\s+do|send\\s+karo|लिखो|भेजो)"
        let forms: [(String, [Int])] = [  // groups: name, app, text
            ("^(.+?)\\s+ko\\s+\(appWord)\\s+(?:pe|par|पर)\\s+\(say)\\s+(?:ki\\s+)?(.+)$", [0, 1, 2]),
            ("^(.+?)\\s+ko\\s+\(appWord)\\s+(?:pe|par|पर)\\s+(.+?)\\s+\(say)$", [0, 1, 2]),
            (
                "^(?:message|text|tell|send\\s+a\\s+message\\s+to|send)\\s+(.+?)\\s+on\\s+\(appWord)\\s*(?:saying|that|:)?\\s+(.+)$",
                [0, 1, 2]
            ),
            ("^send\\s+an?\\s+\(appWord)(?:\\s+message)?\\s+to\\s+(.+?)\\s*(?:saying|that|:)\\s*(.+)$", [1, 0, 2]),
            ("^\(appWord)\\s+(.+?)\\s*(?:saying|that|:)\\s*(.+)$", [1, 0, 2]),
        ]
        for (pattern, order) in forms {
            guard let g = groups(t, pattern) else { continue }
            let name = g[order[0]].trimmingCharacters(in: .whitespaces)
            let appSaid = g[order[1]].lowercased().replacingOccurrences(of: " ", with: "")
            var text = g[order[2]].trimmingCharacters(in: CharacterSet(charactersIn: " ,.:"))
            var saidSend =
                t.range(
                    of: "(?:^send\\s|\\sbhejo|\\sbhej\\s+do|\\ssend\\s+karo|भेजो)",
                    options: [.regularExpression, .caseInsensitive]
                ) != nil
            // "… and send it" / "aur bhej do" at the end: the draft is made; sending stays the user's step.
            if let r = text.range(
                of:
                    "\\s*(?:,|\\s(?:and|then|aur|phir))\\s+(?:send|bhej\\s+do|bhejo|send\\s+karo)(?:\\s+(?:it|this|kar\\s+do))?$",
                options: [.regularExpression, .caseInsensitive])
            {
                text.removeSubrange(r)
                saidSend = true
            }
            let app = appSaid.contains("whats") || appSaid == "व्हाट्सएप" ? whatsapp : messages
            guard !name.isEmpty, name.split(separator: " ").count <= 3, !text.isEmpty, isPlainContent(text) else {
                return nil
            }
            return MessageCommand(app: app, name: name, text: text, saidSend: saidSend)
        }
        return nil
    }

    // MARK: New documents

    static let documentAppIDs: [(names: [String], id: String, name: String)] = [
        (["word", "microsoft word", "ms word", "वर्ड"], "com.microsoft.Word", "Microsoft Word"),
        (["excel", "microsoft excel", "ms excel", "एक्सेल"], "com.microsoft.Excel", "Microsoft Excel"),
        (["pages"], "com.apple.iWork.Pages", "Pages"),
        (["keynote"], "com.apple.iWork.Keynote", "Keynote"),
    ]

    /// "Word mein naya document kholo", "new Excel sheet", "open a new Pages document and write X", "Word mein likho
    /// X" (a new document with the text), "create a new Keynote presentation".
    static func documentCommand(_ t: String) -> (id: String, name: String, text: String)? {
        let names = documentAppIDs.flatMap(\.names).sorted { $0.count > $1.count }
            .map { NSRegularExpression.escapedPattern(for: $0) }.joined(separator: "|")
        let doc = "(?:document|doc|file|sheet|spreadsheet|workbook|presentation|deck|page)"
        let new = "(?:new|naya|nayi|naye|ek\\s+naya|ek\\s+nayi|a\\s+new|blank)"
        let make = "(?:kholo|khol\\s+do|banao|bana\\s+do|open\\s+karo|create\\s+karo|खोलो|बनाओ)"
        let write = "(?:(?:,\\s*|\\s+)(?:and\\s+|aur\\s+)?(?:write|type|likho|with|saying)\\s+(.+?))?"
        let forms: [(String, Int, Int?)] = [  // app group, text group
            ("^(?:open\\s+|create\\s+|make\\s+|start\\s+)?(?:a\\s+)?\(new)\\s+(\(names))\\s+\(doc)\(write)$", 0, 1),
            ("^(?:open|create|make|start)\\s+(?:a\\s+)?\(new)\\s+\(doc)\\s+in\\s+(\(names))\(write)$", 0, 1),
            ("^(\(names))\\s+(?:mein|me|में|par|pe)\\s+\(new)\\s+\(doc)(?:\\s+\(make))?\(write)$", 0, 1),
            ("^(\(names))\\s+(?:mein|me|में)\\s+(?:likho|write|type)\\s+(.+)$", 0, 1),
            ("^(\(names))\\s+(?:mein|me|में)\\s+(.+?)\\s+(?:likho|likh\\s+do|लिखो)$", 0, 1),
            ("^(?:write|type)\\s+(.+?)\\s+in\\s+(?:a\\s+new\\s+)?(\(names))(?:\\s+\(doc))?$", 1, 0),
        ]
        for (pattern, appGroup, textGroup) in forms {
            guard let g = groups(t, pattern) else { continue }
            let key = g[appGroup].lowercased()
            guard let app = documentAppIDs.first(where: { $0.names.contains(key) }) else { continue }
            let text = textGroup.map { g[$0].trimmingCharacters(in: CharacterSet(charactersIn: " ,.:")) } ?? ""
            if !text.isEmpty, !isPlainContent(text) || text.contains(where: \.isNewline) { return nil }
            if app.id == "com.apple.iWork.Keynote", !text.isEmpty { return nil }  // no body text in a deck
            return (app.id, app.name, text)
        }
        return nil
    }
}

/// A contact found for a spoken name (from the user's Contacts, read in the app).
public struct ContactMatch: Sendable, Equatable {
    public let name: String
    /// Phone (digits with country code, e.g. "919876543210") or email.
    public let handle: String
    public let label: String

    public init(name: String, handle: String, label: String) {
        self.name = name
        self.handle = handle
        self.label = label
    }
}
