import Foundation
import VoxCore

/// T0 of the command compiler (ADR-0024, SPEED_PLAN §4.4): a grammar for the S21 ops in English, Hinglish and
/// Devanagari. It returns a complete VoxScript program, a question (an app name that matched two apps), or
/// `pass` — never a partial program. Anything it is not sure of passes to the brain unchanged.
public struct FastCompiler: Sendable {
    public enum Outcome: Sendable, Equatable {
        case program(VoxScript)
        case ask(name: String, options: [AppMatch])
        case pass(String)
        /// A menu command for an app whose menus aren't read yet: read them, then compile again.
        case needMenus(String)
        /// A person named in a message: look them up in Contacts, then compile again (ADR-0027).
        case needContact(String)
        /// Two or more contacts (or numbers) match the name: the user picks one, never a guess.
        case askContact(name: String, options: [ContactMatch])
    }

    public let index: AppIndex

    public init(index: AppIndex) { self.index = index }

    static let calculator = "com.apple.calculator"

    /// `taskApp`: the app the command is said in (frontmost or pinned); math is left to Calculator there.
    public func compile(
        _ text: String, id: String, taskApp: String? = nil, resolved: [String: String] = [:],
        menus: [String: [MenuItemInfo]] = [:], running: Set<String> = [], now: Date = Date(),
        contacts: [String: [ContactMatch]] = [:]
    ) -> Outcome {
        // Adapter commands carry free text across commas ("…, ABC likho, kal lecture hai, save karo"): whole first.
        if let adapted = adapterProgram(
            text, id: id, taskApp: taskApp, running: running, now: now, resolved: resolved, contacts: contacts)
        {
            return adapted
        }
        let clauses = Self.clauses(text)
        guard !clauses.isEmpty, clauses.count <= 4 else { return .pass("no clauses") }
        var steps: [VoxStep] = []
        var speak: [String] = []
        for clause in clauses {
            // After "Safari kholo", the next clause ("new tab kholo") is about Safari.
            let currentApp = steps.last(where: { $0.op == .appOpen || $0.op == .appActivate })?.app ?? taskApp
            if let menu = menuStep(
                clause, stepID: "s\(steps.count + 1)", after: steps.last.map { [$0.id] } ?? [], taskApp: currentApp,
                menus: menus, running: running, hindi: Self.isHinglish(text))
            {
                switch menu {
                case .steps(let s, let said):
                    steps += s
                    speak.append(said)
                    continue
                case .outcome(let o):
                    return o
                }
            }
            guard let parsed = Self.parse(clause) else { return .pass("not a fast command: \(clause)") }
            let stepID = "s\(steps.count + 1)"
            let after = steps.last.map { [$0.id] } ?? []
            switch parsed {
            case .app(let op, let name):
                let target: (id: String, name: String)
                if let chosen = resolved[name] ?? resolved[NameNorm.normalize(name)] {
                    target = (chosen, index.entries.first { $0.bundleID == chosen }?.name ?? name)
                } else {
                    switch index.resolve(name) {
                    case .app(let m): target = (m.entry.bundleID, m.entry.name)
                    case .ambiguous(let options): return .ask(name: name, options: options)
                    case .none: return .pass("no app named \(name)")
                    }
                }
                let risk: Risk = op == .appQuit ? .medium : .low
                steps.append(
                    VoxStep(
                        after: after, app: target.id, appName: target.name, args: nil, id: stepID, op: op,
                        reversible: op != .appQuit, risk: risk))
                speak.append(Self.said(op, target.name, hindi: Self.isHinglish(text)))
            case .url(let url):
                // "zoom.us" is an app's name too: an installed app that matches the words wins over a website.
                let bare = url.replacingOccurrences(of: "https://", with: "")
                if case .app(let m) = index.resolve(bare), m.score >= 0.85 {
                    steps.append(
                        VoxStep(
                            after: after, app: m.entry.bundleID, appName: m.entry.name, args: nil, id: stepID,
                            op: .appOpen, reversible: true, risk: .low))
                    speak.append(Self.said(.appOpen, m.entry.name, hindi: Self.isHinglish(text)))
                    continue
                }
                steps.append(
                    VoxStep(
                        after: after, app: nil, appName: nil, args: VoxArgs(url: url), id: stepID, op: .urlOpen,
                        reversible: true, risk: .low))
            case .volume(let op, let args):
                steps.append(
                    VoxStep(
                        after: after, app: nil, appName: nil, args: args, id: stepID, op: op, reversible: true,
                        risk: .low))
            case .math(let expr):
                // In Calculator (or right after opening it) the user expects the answer on its display: S23's
                // adapter does that; here the brain's path keeps doing it.
                if taskApp == Self.calculator || steps.contains(where: { $0.app == Self.calculator }) {
                    return .pass("math for Calculator's display")
                }
                guard let value = MathEval.evaluate(expr) else { return .pass("not arithmetic: \(expr)") }
                steps.append(
                    VoxStep(
                        after: after, app: nil, appName: nil, args: VoxArgs(expression: expr), id: stepID,
                        op: .mathEval, reversible: true, risk: .low))
                speak.append(MathEval.format(value))
            }
        }
        let program = VoxScript(
            id: id, lang: Self.isHinglish(text) ? "hinglish" : "en",
            speak: speak.isEmpty ? nil : speak.joined(separator: ". "),
            steps: steps, tier: "t0", utterance: text)
        return .program(program)
    }

    // MARK: Grammar

    enum Parsed: Equatable {
        case app(VoxOp, String)
        case url(String)
        case volume(VoxOp, VoxArgs)
        case math(String)
    }

    static func clauses(_ text: String) -> [String] {
        var t = " " + text.lowercased().trimmingCharacters(in: .whitespacesAndNewlines) + " "
        t = t.replacingOccurrences(of: "[!?।]+", with: " ", options: .regularExpression)
        for sep in [
            " and then ", " and ", " then ", " aur phir ", " aur fir ", " aur ", " phir ", " fir ", " और फिर ", " और ",
            " फिर ", ", ", "; ",
        ] {
            t = t.replacingOccurrences(of: sep, with: " | ")
        }
        return t.split(separator: "|").map { $0.trimmingCharacters(in: CharacterSet(charactersIn: " .,")) }
            .filter { !$0.isEmpty }
    }

    static func isHinglish(_ text: String) -> Bool {
        let t = " " + text.lowercased() + " "
        if text.unicodeScalars.contains(where: { (0x0900...0x097F).contains($0.value) }) { return true }
        return [" kholo", " karo", " kar do", " band ", " aur ", " badhao", " ghatao", " kitna", " chhupao", " jao"]
            .contains { t.contains($0) }
    }

    static func said(_ op: VoxOp, _ name: String, hindi: Bool) -> String {
        switch (op, hindi) {
        case (.appQuit, true): return "\(name) band kar diya"
        case (.appQuit, false): return "Quit \(name)"
        case (.appHide, true): return "\(name) chhupa diya"
        case (.appHide, false): return "Hid \(name)"
        case (_, true): return "\(name) khul gaya"
        default: return "\(name) is open"
        }
    }

    private static func match(_ s: String, _ pattern: String) -> [String]? {
        guard let rx = try? NSRegularExpression(pattern: "^" + pattern + "$", options: [.caseInsensitive]) else {
            return nil
        }
        let range = NSRange(s.startIndex..., in: s)
        guard let m = rx.firstMatch(in: s, range: range) else { return nil }
        return (1..<m.numberOfRanges).map { i in
            Range(m.range(at: i), in: s).map { String(s[$0]) } ?? ""
        }
    }

    static let openVerbs = "(?:please\\s+)?(?:open|launch|start|run|switch\\s+to|go\\s+to|bring\\s+up)"
    static let openHi =
        "(?:kholo|khol\\s+do|kholiye|kholna|open\\s+karo|open\\s+kar\\s+do|chalu\\s+karo|chalao|start\\s+karo|launch\\s+karo|pe\\s+jao|par\\s+jao|pe\\s+switch\\s+karo|खोलो|खोल\\s+दो|खोलिए|चालू\\s+करो|चलाओ|पर\\s+जाओ|पे\\s+जाओ)"
    /// "close X" is not here: it may mean a window (ADR-0023 close_window); the planner decides (S21 gate review).
    static let quitVerbs = "(?:quit|exit|kill)"
    static let quitHi =
        "(?:band\\s+karo|band\\s+kar\\s+do|bandh\\s+karo|quit\\s+karo|बंद\\s+करो|बंद\\s+कर\\s+दो)"
    static let hideHi = "(?:hide\\s+karo|chhupao|chupao|छुपाओ|छिपाओ)"
    /// Words that name a window, tab or document, not an app ("close the tab", "close this note").
    static let notAnAppWhole = ["window", "tab", "this", "it", "that", "file", "document", "chat", "note"]
    static let notAnAppSuffix = ["window", "tab"]

    static func parse(_ clause: String) -> Parsed? {
        let c = clause.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
        if let v = volume(c) { return v }
        if let e = mathExpression(c) { return .math(e) }
        if let g = match(
            c, "(?:open|go\\s+to|visit)\\s+((?:https?://)?[a-z0-9-]+(?:\\.[a-z0-9-]+)*\\.[a-z]{2,}(?:/\\S*)?)")
        {
            let raw = g[0]
            return .url(raw.hasPrefix("http") ? raw : "https://" + raw)
        }
        func app(_ name: String) -> String? {
            let n = name.trimmingCharacters(in: .whitespaces)
            let plain = n.replacingOccurrences(of: "^(?:the|my)\\s+", with: "", options: .regularExpression)
            let pointer = plain.replacingOccurrences(
                of: "^(?:this|that|current|my|the)\\s+", with: "", options: .regularExpression)
            guard !plain.isEmpty, !notAnAppWhole.contains(pointer),
                !notAnAppSuffix.contains(where: { plain.hasSuffix(" " + $0) })
            else { return nil }
            return plain
        }
        if let g = match(c, "hide\\s+(.+)") ?? match(c, "(.+?)\\s+\(hideHi)"), let n = app(g[0]) {
            return .app(.appHide, n)
        }
        if let g = match(c, "\(quitVerbs)\\s+(.+)") ?? match(c, "(.+?)\\s+\(quitHi)"), let n = app(g[0]) {
            return .app(.appQuit, n)
        }
        if let g = match(c, "\(openVerbs)\\s+(.+)") ?? match(c, "(.+?)\\s+\(openHi)"), let n = app(g[0]) {
            return .app(.appOpen, n)
        }
        return nil
    }

    static func volume(_ c: String) -> Parsed? {
        let noun = "(?:volume|sound|awaaz|aawaz|awaz|आवाज़|आवाज)"
        if match(
            c, "(?:mute|mute\\s+(?:the\\s+)?\(noun)|\(noun)\\s+(?:mute|band)\\s+(?:karo|kar\\s+do|करो|कर\\s+दो)|म्यूट\\s+करो)"
        ) != nil {
            return .volume(.audioMute, VoxArgs(muted: true))
        }
        if match(c, "(?:unmute|unmute\\s+(?:the\\s+)?\(noun)|\(noun)\\s+(?:on|chalu)\\s+(?:karo|kar\\s+do))") != nil {
            return .volume(.audioMute, VoxArgs(muted: false))
        }
        if let g = match(
            c,
            "(?:set\\s+)?(?:the\\s+)?\(noun)\\s+(?:to\\s+|ko\\s+)?(\\d{1,3})\\s*(?:%|percent|pratishat)?(?:\\s+(?:kar\\s+do|karo|par\\s+karo|pe\\s+karo|set\\s+karo|कर\\s+दो|करो))?"
        ),
            let level = Int(g[0]), level <= 100
        {
            return .volume(.audioVolumeSet, VoxArgs(level: level))
        }
        let up = "(?:up|badhao|badha\\s+do|tez\\s+karo|increase|zyada\\s+karo|louder|बढ़ाओ|बढ़ा\\s+दो|तेज़\\s+करो)"
        let down =
            "(?:down|kam\\s+karo|kam\\s+kar\\s+do|ghatao|decrease|dheere\\s+karo|lower|softer|कम\\s+करो|कम\\s+कर\\s+दो|घटाओ)"
        if match(c, "(?:turn\\s+)?(?:the\\s+)?\(noun)\\s+\(up)") != nil
            || match(c, "turn\\s+(?:the\\s+)?\(noun)\\s+up") != nil
        {
            return .volume(.audioVolumeStep, VoxArgs(delta: 10))
        }
        if match(c, "(?:turn\\s+)?(?:the\\s+)?\(noun)\\s+\(down)") != nil
            || match(c, "turn\\s+(?:the\\s+)?\(noun)\\s+down") != nil
        {
            return .volume(.audioVolumeStep, VoxArgs(delta: -10))
        }
        return nil
    }

    /// "what is 25 times 4", "25 guna 4 kitna hai", "calculate (3 + 4) * 2" → "25*4".
    static func mathExpression(_ c: String) -> String? {
        var t = c
        for lead in ["what is ", "what's ", "whats ", "calculate ", "compute ", "solve "] where t.hasPrefix(lead) {
            t = String(t.dropFirst(lead.count))
        }
        t = t.replacingOccurrences(
            of:
                "\\s+(?:kitna\\s+hota\\s+hai|kitna\\s+hai|kitna|kya\\s+hai|karo|kar\\s+do|calculate\\s+karo|batao|equals|कितना\\s+है|कितना)$",
            with: "", options: .regularExpression)
        for (word, sym) in [
            ("multiplied by", "*"), ("divided by", "/"), ("times", "*"), ("into", "*"), ("guna", "*"), ("गुणा", "*"),
            ("x", "*"), ("×", "*"), ("plus", "+"), ("jod", "+"), ("जोड़", "+"), ("minus", "-"), ("ghata", "-"),
            ("घटा", "-"), ("over", "/"), ("÷", "/"), ("bata", "/"), ("भाग", "/"),
        ] {
            t = t.replacingOccurrences(
                of: "(?<![a-z])" + NSRegularExpression.escapedPattern(for: word) + "(?![a-z])", with: " \(sym) ",
                options: .regularExpression)
        }
        let compact = t.replacingOccurrences(of: " ", with: "")
        guard compact.range(of: "^[0-9.+\\-*/()]+$", options: .regularExpression) != nil,
            compact.range(of: "[0-9][+\\-*/(]|[)][+\\-*/]", options: .regularExpression) != nil,
            compact.range(of: "[0-9]", options: .regularExpression) != nil
        else { return nil }
        return compact
    }
}

/// Exact arithmetic for `math.eval`: + − × ÷ and parentheses on decimals. No functions, no variables.
public enum MathEval {
    public static func evaluate(_ expr: String) -> Decimal? {
        var p = Parser(chars: Array(expr.replacingOccurrences(of: " ", with: "")))
        guard let v = p.expression(), p.i == p.chars.count else { return nil }
        return v
    }

    public static func format(_ d: Decimal) -> String {
        var v = d
        var rounded = Decimal()
        NSDecimalRound(&rounded, &v, 10, .plain)
        return NSDecimalNumber(decimal: rounded).stringValue
    }

    struct Parser {
        let chars: [Character]
        var i = 0
        mutating func expression() -> Decimal? {
            guard var v = term() else { return nil }
            while i < chars.count, chars[i] == "+" || chars[i] == "-" {
                let op = chars[i]
                i += 1
                guard let r = term() else { return nil }
                v = op == "+" ? v + r : v - r
            }
            return v
        }
        mutating func term() -> Decimal? {
            guard var v = factor() else { return nil }
            while i < chars.count, chars[i] == "*" || chars[i] == "/" {
                let op = chars[i]
                i += 1
                guard let r = factor() else { return nil }
                if op == "/" {
                    if r == 0 { return nil }
                    v = v / r
                } else {
                    v = v * r
                }
            }
            return v
        }
        mutating func factor() -> Decimal? {
            guard i < chars.count else { return nil }
            if chars[i] == "-" {
                i += 1
                return factor().map { -$0 }
            }
            if chars[i] == "(" {
                i += 1
                guard let v = expression(), i < chars.count, chars[i] == ")" else { return nil }
                i += 1
                return v
            }
            var s = ""
            while i < chars.count, chars[i].isNumber || chars[i] == "." {
                s.append(chars[i])
                i += 1
            }
            return s.isEmpty ? nil : Decimal(string: s, locale: Locale(identifier: "en_US_POSIX"))
        }
    }
}

extension VoxArgs {
    init(
        url: String? = nil, expression: String? = nil, level: Int? = nil, delta: Int? = nil, muted: Bool? = nil,
        command: String? = nil, menuTitles: [String]? = nil, menuPath: [String]? = nil, text: String? = nil,
        title: String? = nil, due: String? = nil, start: String? = nil, durationMin: Int? = nil, path: String? = nil,
        to: String? = nil, subject: String? = nil, pane: String? = nil, paneTitle: String? = nil,
        handle: String? = nil
    ) {
        self.init(
            command: command, delta: delta, due: due, durationMin: durationMin, expression: expression,
            handle: handle, level: level, menuPath: menuPath, menuTitles: menuTitles, muted: muted, pane: pane,
            paneTitle: paneTitle, path: path, start: start, subject: subject, text: text, title: title, to: to, url: url
        )
    }
}

// MARK: Menu commands (ADR-0025)

extension FastCompiler {
    enum MenuCompiled {
        case steps([VoxStep], String)
        case outcome(Outcome)
    }

    /// "new tab", "Chrome mein new tab kholo", "undo", "new tab in Safari": a menu command of the named app, or
    /// of the app in front. Nil when the clause isn't a menu command (the other grammar tries it).
    func menuStep(
        _ clause: String, stepID: String, after: [String], taskApp: String?, menus: [String: [MenuItemInfo]],
        running: Set<String>, hindi: Bool
    ) -> MenuCompiled? {
        var rest = clause
        var named: AppMatch?
        let scoped: [(String, Int, Int)] = [
            ("^(.+?)\\s+(?:mein|me|main|में|par|pe|पर)\\s+(.+)$", 0, 1), ("^(.+?)\\s+in\\s+(.+)$", 1, 0),
        ]
        for (pattern, appGroup, restGroup) in scoped {
            guard let g = Self.groups(clause, pattern) else { continue }
            if case .app(let m) = index.resolve(g[appGroup]), m.score >= Self.scopeScore,
                MenuMatch.intent(for: g[restGroup]) != nil
            {
                named = m
                rest = g[restGroup]
                break
            }
        }
        let intent = MenuMatch.intent(for: rest)
        guard let target = named?.entry.bundleID ?? taskApp else {
            return intent == nil ? nil : .outcome(.pass("no app for \(rest)"))
        }
        let items = menus[target]
        if intent == nil {
            // A native app op ("hide calculator", "quit safari") wins over the same words as a menu title ("Hide
            // Calculator"): it is verified by NSWorkspace events (S22 gate review: 53 → 530 ms otherwise).
            if Self.parse(clause) != nil { return nil }
            // An exact menu title of the app in front ("show sidebar"); only when its menus are known.
            guard let items, let item = MenuMatch.exactTitle(rest, in: items) else { return nil }
            return .steps(
                [
                    menuVoxStep(
                        stepID, after, target, named?.entry.name, "title", [item.normalized], item.path,
                        MenuMatch.titleRisk(item.title))
                ],
                item.title)
        }
        guard let intent else { return nil }
        let isRunning = running.contains(target)
        var steps: [VoxStep] = []
        var deps = after
        if let named, named.entry.bundleID != taskApp || !isRunning {
            steps.append(
                VoxStep(
                    after: after, app: target, appName: named.entry.name, args: nil, id: stepID + "a", op: .appOpen,
                    reversible: true, risk: .low))
            deps = [stepID + "a"]
        }
        var path: [String]?
        if isRunning {
            guard let items else { return .outcome(.needMenus(target)) }
            guard let item = MenuMatch.item(for: intent, in: items) else {
                return .outcome(.pass("no \(intent.id) in the menus of \(target)"))
            }
            if MenuMatch.isRisky(item.title) { return .outcome(.pass("risky menu command \(item.title)")) }
            path = item.path
        }
        steps.append(menuVoxStep(stepID, deps, target, named?.entry.name, intent.id, intent.titles, path, intent.risk))
        let said = hindi ? "Ho gaya" : "Done"
        return .steps(steps, said)
    }

    static let scopeScore = 0.85

    func menuVoxStep(
        _ id: String, _ after: [String], _ app: String, _ appName: String?, _ command: String, _ titles: [String],
        _ path: [String]?, _ risk: Risk
    ) -> VoxStep {
        VoxStep(
            after: after, app: app, appName: appName,
            args: VoxArgs(command: command, menuTitles: titles, menuPath: path), id: id, op: .menuInvoke,
            reversible: risk == .low, risk: risk)
    }

    static func groups(_ s: String, _ pattern: String) -> [String]? {
        guard let rx = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]),
            let m = rx.firstMatch(in: s, range: NSRange(s.startIndex..., in: s))
        else { return nil }
        return (1..<m.numberOfRanges).map { i in Range(m.range(at: i), in: s).map { String(s[$0]) } ?? "" }
    }
}
