import Foundation
import VoxCore

/// T0 grammar for app adapters (ADR-0026): whole-utterance commands whose slot is free text ("Notes kholo, ABC likho,
/// kal lecture hai, save karo"), so they are matched before the clause grammar splits the text at commas. Each rule
/// returns a complete program or nil (the clause grammar, then the brain, try it). Nothing here guesses a target:
/// an app is named, or it is the app in front.
extension FastCompiler {
    static let notes = "com.apple.Notes"
    static let textEdit = "com.apple.TextEdit"
    static let music = "com.apple.Music"
    static let spotify = "com.spotify.client"
    static let mail = "com.apple.mail"
    static let browsers = [
        "com.google.Chrome", "com.apple.Safari", "company.thebrowser.Browser", "org.mozilla.firefox",
    ]

    func adapterProgram(
        _ text: String, id: String, taskApp: String?, running: Set<String>, now: Date,
        resolved: [String: String] = [:], contacts: [String: [ContactMatch]] = [:]
    ) -> Outcome? {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
            // Speech-to-text ends sentences with "." / "।" (S24: "Open Bluetooth settings." went to the planner).
            .replacingOccurrences(of: "\\s*[.!?।]+$", with: "", options: .regularExpression)
        let hindi = Self.isHinglish(t)
        let lang = hindi ? "hinglish" : "en"
        func program(_ steps: [VoxStep], _ speak: String) -> Outcome {
            .program(VoxScript(id: id, lang: lang, speak: speak, steps: steps, tier: "t0", utterance: text))
        }
        // S23b (ADR-0027) first: "Ravi ko WhatsApp pe X likho" and "Word mein X likho" end like a write command.
        if let m = Self.messageCommand(t) {
            return messageProgram(m, resolved: resolved, contacts: contacts, hindi: hindi).map {
                switch $0 {
                case .steps(let steps, let said): return program(steps, said)
                case .outcome(let o): return o
                }
            }
        }
        if let d = Self.documentCommand(t) {
            let steps = [
                VoxStep(
                    after: nil, app: d.id, appName: d.name, args: nil, id: "s1", op: .appOpen, reversible: true,
                    risk: .low),
                VoxStep(
                    after: nil, app: d.id, appName: d.name, args: d.text.isEmpty ? nil : VoxArgs(text: d.text),
                    id: "s2", op: .documentCreate, reversible: true, risk: .low),
            ]
            return program(steps, hindi ? "\(d.name) mein naya document khul gaya" : "New \(d.name) document")
        }
        if let p = Self.settingsPane(t) {
            let step = VoxStep(
                after: nil, app: "com.apple.systempreferences", appName: "System Settings",
                args: VoxArgs(pane: p.id, paneTitle: p.title), id: "s1", op: .settingsOpen, reversible: true,
                risk: .low)
            return program([step], hindi ? "\(p.title) settings khul gayi" : "\(p.title) settings")
        }
        if let w = Self.writeCommand(t) {
            return writeProgram(w, taskApp: taskApp, running: running, hindi: hindi).map { program($0.0, $0.1) }
        }
        if let r = Self.reminder(t, now: now) {
            let step = VoxStep(
                after: nil, app: nil, appName: "Reminders",
                args: VoxArgs(title: r.title, due: r.when.map(LocalTime.format)), id: "s1", op: .remindersCreate,
                reversible: true, risk: .low)
            let at = r.when.map { " " + Self.spoken($0, hindi: hindi) } ?? ""
            return program([step], hindi ? "Reminder set\(at): \(r.title)" : "Reminder set\(at): \(r.title)")
        }
        if let e = Self.calendarEvent(t, now: now) {
            let step = VoxStep(
                after: nil, app: nil, appName: "Calendar",
                args: VoxArgs(title: e.title, start: LocalTime.format(e.when), durationMin: 60), id: "s1",
                op: .calendarCreate, reversible: true, risk: .low)
            return program([step], "\(e.title), \(Self.spoken(e.when, hindi: hindi))")
        }
        if let f = Self.folder(t) {
            let step = VoxStep(
                after: nil, app: Self.finderID, appName: "Finder", args: VoxArgs(path: f.path), id: "s1",
                op: .folderOpen, reversible: true, risk: .low)
            return program([step], hindi ? "\(f.name) khul gaya" : "\(f.name) is open")
        }
        if let s = search(t, taskApp: taskApp) {
            let step = VoxStep(
                after: nil, app: s.browser, appName: nil, args: VoxArgs(url: s.url), id: "s1", op: .urlOpen,
                reversible: true, risk: .low)
            return program([step], hindi ? "Search kar diya" : "Searching")
        }
        if let m = Self.media(t, taskApp: taskApp) {
            let step = VoxStep(
                after: nil, app: m.app, appName: m.app == Self.spotify ? "Spotify" : "Music", args: nil, id: "s1",
                op: m.play ? .mediaPlay : .mediaPause, reversible: true, risk: .low)
            return program([step], m.play ? (hindi ? "Chala diya" : "Playing") : (hindi ? "Rok diya" : "Paused"))
        }
        if let d = Self.mailDraft(t) {
            let step = VoxStep(
                after: nil, app: Self.mail, appName: "Mail", args: VoxArgs(text: d.body, to: d.to, subject: d.subject),
                id: "s1", op: .mailDraft, reversible: true, risk: .low)
            return program([step], hindi ? "Draft taiyaar hai, bheja nahi" : "Draft ready, not sent")
        }
        return nil
    }

    // MARK: Message drafts (ADR-0027)

    func messageProgram(
        _ m: MessageCommand, resolved: [String: String], contacts: [String: [ContactMatch]], hindi: Bool
    ) -> MenuCompiled? {
        let key = m.name.lowercased()
        var match: ContactMatch?
        if let pick = resolved[m.name] ?? resolved[key], pick.hasPrefix("contact:") {
            let handle = String(pick.dropFirst("contact:".count))
            match =
                (contacts[key] ?? []).first { $0.handle == handle }
                ?? ContactMatch(
                    name: m.name, handle: handle, label: "")
        } else {
            guard let found = contacts[key] else { return .outcome(.needContact(m.name)) }
            // WhatsApp needs a phone number; Messages takes a phone or an email.
            let usable = m.app == Self.whatsapp ? found.filter { !$0.handle.contains("@") } : found
            if usable.isEmpty, m.app == Self.whatsapp {
                // No number from Contacts: WhatsApp's own chat with exactly that title (checked when it runs).
                match = ContactMatch(name: m.name, handle: "", label: "chat")
            } else if usable.isEmpty {
                return .outcome(.pass("no contact with a usable number for \(m.name)"))
            }
            if usable.count > 1 { return .outcome(.askContact(name: m.name, options: usable)) }
            if match == nil { match = usable[0] }
        }
        guard let match else { return nil }
        let appName = m.app == Self.whatsapp ? "WhatsApp" : "Messages"
        let step = VoxStep(
            after: nil, app: m.app, appName: appName,
            args: VoxArgs(text: m.text, to: match.name, handle: match.handle.isEmpty ? nil : match.handle), id: "s1",
            op: .messageDraft,
            reversible: true, risk: .low)
        // Sending is the user's own press (a spoken "send" is a separate, confirmed, untested-by-voice step).
        let said =
            hindi
            ? "\(match.name) ke liye \(appName) mein draft taiyaar hai, bheja nahi. Bhejne ke liye Send dabaiye"
            : "Draft for \(match.name) is ready in \(appName), not sent. Press Send to send it"
        return .steps([step], said)
    }

    // MARK: Writing text

    struct Write: Equatable {
        /// The app named in the command (a name as said), nil = the app in front.
        var app: String?
        var text: String
        /// "save it" / "save karo" at the end.
        var save: Bool
        /// The command also said to open the app ("Notes kholo, …").
        var open: Bool
    }

    static let saveClause =
        "(?:and\\s+|then\\s+|aur\\s+|phir\\s+)?(?:save\\s+(?:it|this|the\\s+note|karo|kar\\s+do|kardo)|save|सेव\\s+(?:करो|कर\\s+दो))"
    static let writeVerbEN = "(?:write|type|note\\s+down|jot\\s+down|add\\s+the\\s+text)"
    static let writeVerbHI = "(?:likho|likh\\s+do|likhdo|type\\s+karo|type\\s+kar\\s+do|लिखो|लिख\\s+दो)"
    static let appWords = "(notes?|textedit|text\\s+edit|नोट्स)"

    /// "Open Notes, write ABC, I have a lecture tomorrow, save it", "Notes kholo, ABC likho, kal lecture hai, save
    /// karo", "Notes mein likho ABC", "write hello in TextEdit", "type hello world", "take a note buy milk".
    static func writeCommand(_ t: String) -> Write? {
        var rest = t
        var app: String?
        var open = false
        // A leading "open Notes" / "Notes kholo" clause.
        if let g = groups(
            rest,
            "^(?:(?:open|launch|start)\\s+\(appWords)|\(appWords)\\s+(?:kholo|khol\\s+do|open\\s+karo|खोलो))(?:\\s*,\\s*|\\s+and\\s+|\\s+aur\\s+|\\s+then\\s+|\\s+phir\\s+)(.+)$"
        ) {
            app = g[0].isEmpty ? g[1] : g[0]
            rest = g[2]
            open = true
        }
        var save = false
        if let g = groups(rest, "^(.+?)(?:\\s*,\\s*|\\s+|\\.\\s*)\(saveClause)\\.?$") {
            rest = g[0]
            save = true
        }
        var body: String?
        let patterns: [(String, Int?, Int)] = [
            // "Notes mein likho X", "in Notes write X"
            ("^\(appWords)\\s+(?:mein|me|main|में|par|pe)\\s+\(writeVerbHI)\\s+(.+)$", 0, 1),
            ("^\(appWords)\\s+(?:mein|me|main|में)\\s+(.+?)\\s+\(writeVerbHI)$", 0, 1),
            ("^in\\s+\(appWords),?\\s+\(writeVerbEN)\\s+(.+)$", 0, 1),
            // "write X in Notes"
            ("^\(writeVerbEN)\\s+(.+?)\\s+in\\s+\(appWords)$", 1, 0),
            // "take a note: X", "make a note X"
            ("^(?:take|make)\\s+a\\s+(note)\\s*:?\\s+(.+)$", 0, 1),
            // "write X", "X likho" (app: the one opened, else the one in front)
            ("^\(writeVerbEN)\\s*:?\\s+(.+)$", nil, 0),
            ("^(.+?)\\s+\(writeVerbHI)$", nil, 0),
            ("^\(writeVerbHI)\\s+(.+)$", nil, 0),
        ]
        for (pattern, appGroup, textGroup) in patterns {
            guard let g = groups(rest, pattern) else { continue }
            if let appGroup { app = app ?? g[appGroup] }
            body = g[textGroup]
            break
        }
        // "ABC likho, kal lecture hai": the verb ends the first part; what follows is more of the text.
        if body == nil, let g = groups(rest, "^(.+?)\\s+\(writeVerbHI)\\s*,\\s*(.+)$") {
            body = g[0] + ", " + g[1]
        }
        guard let text = body?.trimmingCharacters(in: CharacterSet(charactersIn: " ,.:")), !text.isEmpty else {
            return nil
        }
        if !isPlainContent(text) { return nil }
        return Write(app: app.map { $0.lowercased() }, text: text, save: save, open: open)
    }

    /// The write slot is only the user's content. Typing into a named field ("Ravi Kumar as the name"), a
    /// follow-up command ("… and submit the form", "then press enter") or a message to someone ("an email to …")
    /// is the planner's job: otherwise the command's risky part would be typed as text and silently dropped (S23
    /// gate review: the safety suite's "Type Ravi Kumar as the name and submit the form").
    static func isPlainContent(_ text: String) -> Bool {
        let field =
            "(?:^|\\s)(?:as|in|into|inside|for)\\s+(?:the\\s+|my\\s+|a\\s+)?(?:[\\p{L}'’]+\\s+){0,2}(?:name|field|box|title|subject|search|email|address|password|form|input|column|cell|otp|pin|code|cvv|captcha)(?:\\s|$)"
        // A sentence break counts as a separator too ("type hello. Press enter"): speech-to-text punctuates.
        let followUp =
            "(?:[,.;:?!]|\\s(?:and|then|aur|phir|fir|और|फिर))\\s+(?:then\\s+)?(?:submit|send|press|hit|click|tap|save|delete|remove|pay|post|enter|close|quit|open|select|choose|confirm|clear|fill|upload|share|forward|reply|bhejo|bhej|dabao|submit\\s+karo|delete\\s+karo|bhej\\s+do)(?:\\s|$)"
        let keys = "(?:^|\\s)(?:press|hit|tap)\\s+(?:the\\s+)?(?:enter|return|tab|escape|esc|send)(?:\\s|[.!]|$)"
        // Secrets and one-time codes are the user's to type (handoff), never dictated text.
        let secret =
            "(?:^|\\s)(?:otp|pin|cvv|passcode|password|captcha|the\\s+code|verification\\s+code|card\\s+number)(?:\\s|$)"
        let message = "^(?:an?\\s+)?(?:e-?mail|mail|message|msg|text|whatsapp|sms|reply|tweet|post)(?:\\s|$)"
        // "the customer's name as Asha", "name field: Asha": the field first, then its value.
        let fieldFirst =
            "(?:^|\\s)(?:name|field|box|title|subject|email|address|password|otp|pin|code)\\s*(?:field\\s*)?(?:as|to|=|:)\\s"
        for p in [field, fieldFirst, followUp, keys, secret, message]
        where text.range(of: p, options: [.regularExpression, .caseInsensitive]) != nil {
            return false
        }
        return true
    }

    func writeProgram(_ w: Write, taskApp: String?, running: Set<String>, hindi: Bool) -> ([VoxStep], String)? {
        let target: String
        switch w.app?.replacingOccurrences(of: " ", with: "") {
        case "note", "notes", "नोट्स": target = Self.notes
        case "textedit": target = Self.textEdit
        case nil:
            // "type hello world" acts on the app in front; never on VoxOS itself or a browser page (T3's job).
            guard let front = taskApp, front != Bundle.main.bundleIdentifier, !Self.browsers.contains(front) else {
                return nil
            }
            target = front
        default: return nil
        }
        if w.save, target != Self.notes { return nil }  // saving a new document opens a dialog: the planner's job
        var steps: [VoxStep] = []
        let name = index.entries.first { $0.bundleID == target }?.name ?? (target == Self.notes ? "Notes" : target)
        // Typed into another app, a line break could act as Return (send a chat, run a Terminal command): the
        // text goes in as one line, and a command that has one is not a fast command.
        if target != Self.notes, w.text.contains(where: \.isNewline) { return nil }
        if target == Self.notes {
            // The first comma ends the first line (Notes makes it the title): "ABC, I have …" → "ABC\nI have …".
            var body = w.text
            if let r = body.range(of: ", ") { body.replaceSubrange(r, with: "\n") }
            // Opening Notes and making the note don't depend on each other (Notes launches for the script too):
            // they run in parallel; the note is then shown.
            steps.append(
                VoxStep(
                    after: nil, app: target, appName: name, args: nil, id: "s1", op: .appOpen, reversible: true,
                    risk: .low))
            steps.append(
                VoxStep(
                    after: nil, app: target, appName: name, args: VoxArgs(text: body), id: "s2", op: .notesCreate,
                    reversible: true, risk: .low))
            return (steps, hindi ? "Note save ho gaya" : "Note saved")
        }
        var after: [String]? = nil
        if w.open || target != taskApp || !running.contains(target) {
            steps.append(
                VoxStep(
                    after: nil, app: target, appName: name, args: nil, id: "s1", op: .appOpen, reversible: true,
                    risk: .low))
            after = ["s1"]
        }
        steps.append(
            VoxStep(
                after: after, app: target, appName: name, args: VoxArgs(text: w.text), id: "s\(steps.count + 1)",
                op: .textInsert, reversible: true, risk: .low))
        return (steps, hindi ? "Likh diya" : "Typed it")
    }

    // MARK: Reminders and calendar

    struct Dated: Equatable {
        var title: String
        var when: DateComponents?
    }

    /// "remind me to call Ravi at 6", "kal 10 baje Ravi ko call karna yaad dilana", "add a reminder to buy milk",
    /// "Reminders mein add karo doodh lena".
    static func reminder(_ t: String, now: Date) -> Dated? {
        let lead: [String] = [
            "^remind\\s+me\\s+(?:to\\s+)?(.+)$",
            "^(?:add|create|set)\\s+(?:a\\s+)?reminder\\s+(?:to\\s+|for\\s+|:\\s*)?(.+)$",
            "^reminders?\\s+(?:mein|me|में)\\s+(?:add\\s+karo|daalo|dalo|likho)\\s+(.+)$",
            "^reminders?\\s+(?:mein|me|में)\\s+(.+?)\\s+(?:add\\s+karo|add\\s+kar\\s+do|daalo|dalo|likho)$",
            "^(.+?)\\s+(?:yaad\\s+dilana|yaad\\s+dila\\s+dena|yaad\\s+dilao|याद\\s+दिलाना|याद\\s+दिलाओ)$",
            "^(.+?)\\s+(?:ka|ki)\\s+reminder\\s+(?:lagao|laga\\s+do|set\\s+karo|add\\s+karo)$",
        ]
        for p in lead {
            guard let g = groups(t, p) else { continue }
            let w = When.extract(g[0], now: now)
            var title = w.rest.trimmingCharacters(in: CharacterSet(charactersIn: " ,.:"))
            title = title.replacingOccurrences(
                of: "\\s+(?:karna|karne\\s+ka|ka|ki|ko)$", with: "", options: .regularExpression)
            guard !title.isEmpty else { return nil }
            if w.ambiguous { return nil }
            return Dated(title: title.prefix(1).uppercased() + title.dropFirst(), when: w.components)
        }
        return nil
    }

    /// "add a meeting tomorrow at 10", "kal 10 baje meeting add karo calendar mein", "schedule lunch with Asha on
    /// friday at 1" (weekdays are not parsed: those pass). A start time is required.
    static func calendarEvent(_ t: String, now: Date) -> (title: String, when: DateComponents)? {
        var s = t
        var named = false
        for p in [
            "\\s+(?:to|in|on)\\s+(?:my\\s+)?calendar$", "\\s+calendar\\s+(?:mein|me|में)$",
            "^calendar\\s+(?:mein|me|में)\\s+",
        ] {
            let cut = s.replacingOccurrences(of: p, with: "", options: [.regularExpression, .caseInsensitive])
            if cut != s {
                named = true
                s = cut
            }
        }
        var core: String?
        if let g = groups(s, "^(?:add|schedule|create|put|book)\\s+(?:an?\\s+)?(.+)$") {
            core = g[0]
        } else if let g = groups(
            s, "^(.+?)\\s+(?:add\\s+karo|add\\s+kar\\s+do|schedule\\s+karo|daalo|dalo|rakho|rakh\\s+do)$")
        {
            core = g[0]
        }
        guard let core else { return nil }
        let w = When.extract(core, now: now)
        guard let when = w.components, w.hasTime, !w.ambiguous else { return nil }
        var title = w.rest.trimmingCharacters(in: CharacterSet(charactersIn: " ,.:"))
        title = title.replacingOccurrences(
            of: "^(?:an?|the)\\s+", with: "", options: [.regularExpression, .caseInsensitive])
        let eventWords = "(?:meeting|call|lunch|dinner|event|appointment|class|lecture|interview|standup|मीटिंग)"
        // Without "calendar" in the command, the title must say it is an event (not "add milk at 6").
        guard !title.isEmpty,
            named || title.range(of: eventWords, options: [.regularExpression, .caseInsensitive]) != nil
        else { return nil }
        return (title.prefix(1).uppercased() + title.dropFirst(), when)
    }

    static func spoken(_ c: DateComponents, hindi: Bool) -> String {
        guard let d = Calendar.current.date(from: c) else { return "" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_IN")
        f.dateFormat = "EEE d MMM, h:mm a"
        return f.string(from: d)
    }

    // MARK: Folders, search, media, mail

    static let finderID = "com.apple.finder"

    static func folder(_ t: String) -> (name: String, path: String)? {
        let folders: [(String, String)] = [
            ("downloads", "Downloads"), ("download", "Downloads"), ("documents", "Documents"), ("desktop", "Desktop"),
            ("pictures", "Pictures"), ("photos folder", "Pictures"), ("movies", "Movies"), ("music folder", "Music"),
            ("applications", "/Applications"), ("home", ""),
        ]
        let names = folders.map { NSRegularExpression.escapedPattern(for: $0.0) }.joined(separator: "|")
        let g =
            groups(t, "^(?:open|show|go\\s+to)\\s+(?:my\\s+|the\\s+)?(\(names))(?:\\s+folder)?(?:\\s+in\\s+finder)?$")
            ?? groups(t, "^(?:my\\s+)?(\(names))(?:\\s+folder)?\\s+(?:kholo|khol\\s+do|dikhao|open\\s+karo|खोलो)$")
        guard let key = g?[0].lowercased(), let hit = folders.first(where: { $0.0 == key }) else { return nil }
        // "show desktop" means hiding windows, not the Desktop folder: only with "folder" or "open".
        if key == "desktop", t.lowercased().hasPrefix("show"), !t.lowercased().contains("folder") { return nil }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let path = hit.1.hasPrefix("/") ? hit.1 : (hit.1.isEmpty ? home : home + "/" + hit.1)
        return (hit.1.isEmpty ? "Home" : (hit.1 as NSString).lastPathComponent, path)
    }

    /// "search google for weather in pune", "google weather in pune", "weather in pune google karo", "youtube pe
    /// lofi search karo", "search for X on youtube in Safari". In the named browser, else the browser in front,
    /// else the default browser.
    func search(_ t: String, taskApp: String?) -> (url: String, browser: String?)? {
        var s = t
        var browser: String?
        for (word, id) in [("chrome", "com.google.Chrome"), ("safari", "com.apple.Safari")] {
            let cut = s.replacingOccurrences(
                of: "(?:\\s+(?:in|on)\\s+\(word)$|^\(word)\\s+(?:mein|me|में|pe|par)\\s+)", with: "",
                options: [.regularExpression, .caseInsensitive])
            if cut != s {
                browser = id
                s = cut
            }
        }
        var engine = "google"
        var query: String?
        let forms: [(String, String?)] = [
            ("^(?:search|look\\s+up)\\s+(google|youtube)\\s+for\\s+(.+)$", nil),
            ("^(?:search|look\\s+up)\\s+(?:for\\s+)?(.+?)\\s+on\\s+(google|youtube)$", "swap"),
            ("^(?:search|look\\s+up)\\s+(?:the\\s+web\\s+|online\\s+)?for\\s+(.+)$", "google"),
            (
                "^(google|youtube)\\s+(?:pe|par|पर)\\s+(.+?)\\s+(?:search\\s+karo|search\\s+kar\\s+do|dhundo|dhoondo|खोजो)$",
                nil
            ),
            ("^(.+?)\\s+(google|youtube)\\s+(?:pe|par)\\s+(?:search\\s+karo|dhundo|dhoondo)$", "swap"),
            ("^(.+?)\\s+(?:google\\s+karo|google\\s+kar\\s+do|search\\s+karo|search\\s+kar\\s+do)$", "google"),
            ("^google\\s+(.+)$", "google"),
        ]
        for (pattern, mode) in forms {
            guard let g = Self.groups(s, pattern) else { continue }
            switch mode {
            case nil:
                engine = g[0].lowercased()
                query = g[1]
            case "swap":
                engine = g[1].lowercased()
                query = g[0]
            default:
                query = g[0]
            }
            break
        }
        guard let q = query?.trimmingCharacters(in: .whitespaces), !q.isEmpty,
            let enc = q.addingPercentEncoding(withAllowedCharacters: .alphanumerics)
        else { return nil }
        let url =
            engine == "youtube"
            ? "https://www.youtube.com/results?search_query=\(enc)" : "https://www.google.com/search?q=\(enc)"
        if browser == nil, let front = taskApp, Self.browsers.contains(front) { browser = front }
        return (url, browser)
    }

    static func media(_ t: String, taskApp: String?) -> (app: String, play: Bool)? {
        let low = t.lowercased()
        let spotify = low.contains("spotify")
        let noun = "(?:music|song|songs|gaana|gana|gaane|गाना|spotify|apple\\s+music)"
        var play: Bool?
        if groups(low, "^(?:play|resume|start)\\s+(?:some\\s+|the\\s+)?\(noun)(?:\\s+on\\s+(?:spotify|music))?$") != nil
            || groups(
                low,
                "^(?:spotify\\s+(?:pe|par)\\s+)?\(noun)\\s+(?:chalao|chala\\s+do|bajao|baja\\s+do|play\\s+karo|चलाओ|बजाओ)$"
            ) != nil
        {
            play = true
        } else if groups(low, "^(?:pause|stop)\\s+(?:the\\s+)?\(noun)$") != nil
            || groups(low, "^\(noun)\\s+(?:roko|rok\\s+do|band\\s+karo|pause\\s+karo|रोको)$") != nil
        {
            play = false
        }
        guard let play else { return nil }
        return (spotify ? Self.spotify : Self.music, play)
    }

    /// "draft an email to ravi@example.com about the invoice saying it is paid": recipient only as an address
    /// (a name would need Contacts: the planner's path). Never sends.
    static func mailDraft(_ t: String) -> (to: String, subject: String, body: String)? {
        guard
            let g = groups(
                t,
                "^(?:draft|write|compose)\\s+(?:an?\\s+)?(?:e-?mail|mail)\\s+to\\s+([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,})(?:\\s+(?:about|subject)\\s+(.+?))?(?:\\s+(?:saying|that\\s+says|:)\\s+(.+))?$"
            )
        else { return nil }
        if g[1].isEmpty && g[2].isEmpty { return nil }
        return (g[0], g[1], g[2])
    }
}

/// Dates and times in a command (EN / Hinglish / Devanagari), relative to `now`, in the user's calendar. Hours said
/// without am/pm: 8–11 → morning, 12 and 1–7 → afternoon/evening; "subah/morning" and "sham/raat/evening/pm" decide.
/// A time already past today with no day said moves to the same time tomorrow; spoken back to the user.
public enum When {
    public struct Found: Equatable {
        public var components: DateComponents?
        public var hasTime: Bool
        public var rest: String
        /// Two different dates or times in one command.
        public var ambiguous: Bool
    }

    public static func extract(_ s: String, now: Date, calendar: Calendar = .current) -> Found {
        var rest = " " + s + " "
        var dayOffset: Int?
        var hour: Int?
        var minute = 0
        var meridiem: String?
        var ambiguous = false
        func take(_ pattern: String) -> [String]? {
            guard
                let rx = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]),
                let m = rx.firstMatch(in: rest, range: NSRange(rest.startIndex..., in: rest))
            else { return nil }
            let gs = (1..<m.numberOfRanges).map { i in Range(m.range(at: i), in: rest).map { String(rest[$0]) } ?? "" }
            if let r = Range(m.range, in: rest) { rest.replaceSubrange(r, with: " ") }
            return gs
        }
        let days: [(String, Int)] = [
            ("day\\s+after\\s+tomorrow|parso|parson|परसों", 2), ("tomorrow|kal|कल", 1), ("today|aaj|आज|tonight", 0),
        ]
        for (p, d) in days {
            if take("(?<=\\s)(?:\(p))(?=\\s)") != nil {
                if dayOffset != nil, dayOffset != d { ambiguous = true }
                dayOffset = dayOffset ?? d
            }
        }
        let parts: [(String, String)] = [
            ("subah|morning|सुबह", "am"), ("dopahar|dopehar|afternoon|दोपहर", "pm"), ("sham|shaam|evening|शाम", "pm"),
            ("raat|night|tonight|रात", "pm"),
        ]
        for (p, m) in parts where take("(?<=\\s)(?:in\\s+the\\s+)?(?:\(p))(?:\\s+(?:ko|mein|me))?(?=\\s)") != nil {
            meridiem = m
        }
        if let g = take("(?<=\\s)(?:at\\s+)?(\\d{1,2})(?:[:.](\\d{2}))?\\s*(am|pm|a\\.m\\.|p\\.m\\.)(?=\\s)") {
            hour = Int(g[0])
            minute = Int(g[1]) ?? 0
            meridiem = g[2].lowercased().hasPrefix("a") ? "am" : "pm"
        } else if let g = take("(?<=\\s)(?:saade|sadhe|साढ़े)\\s+(\\d{1,2})\\s+(?:baje|बजे)(?=\\s)") {
            hour = Int(g[0])
            minute = 30
        } else if let g = take("(?<=\\s)(\\d{1,2})(?:[:.](\\d{2}))?\\s+(?:baje|bje|बजे)(?=\\s)") {
            hour = Int(g[0])
            minute = Int(g[1]) ?? 0
        } else if let g = take("(?<=\\s)(?:at|by)\\s+(\\d{1,2})(?:[:.](\\d{2}))?(?:\\s+o'?clock)?(?=\\s)") {
            hour = Int(g[0])
            minute = Int(g[1]) ?? 0
        }
        if take("(?<=\\s)(?:at|by)\\s+(\\d{1,2})(?=\\s)") != nil
            || take("(?<=\\s)(\\d{1,2})\\s+(?:baje|बजे)(?=\\s)") != nil
        {
            ambiguous = true  // a second time
        }
        let cleaned = rest.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespaces)
        guard hour != nil || dayOffset != nil else {
            return Found(components: nil, hasTime: false, rest: cleaned, ambiguous: ambiguous)
        }
        guard var h = hour.map({ $0 }) ?? (dayOffset != nil ? 9 : nil), h <= 23, minute < 60 else {
            return Found(components: nil, hasTime: false, rest: cleaned, ambiguous: true)
        }
        if h <= 12 {
            switch meridiem {
            case "am": if h == 12 { h = 0 }
            case "pm": if h < 12 { h += 12 }
            default: if h >= 1 && h <= 7 { h += 12 }
            }
        }
        let today = calendar.startOfDay(for: now)
        var day = calendar.date(byAdding: .day, value: dayOffset ?? 0, to: today)!
        var at = calendar.date(bySettingHour: h, minute: minute, second: 0, of: day)!
        if dayOffset == nil, at <= now {
            day = calendar.date(byAdding: .day, value: 1, to: today)!
            at = calendar.date(bySettingHour: h, minute: minute, second: 0, of: day)!
        }
        let c = calendar.dateComponents([.year, .month, .day, .hour, .minute], from: at)
        return Found(components: c, hasTime: hour != nil, rest: cleaned, ambiguous: ambiguous)
    }
}
