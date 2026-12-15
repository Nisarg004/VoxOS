import Foundation
import VoxCore

/// Everyday commands that are menu commands (ADR-0025): the words people say (English, Hinglish, Devanagari) and the
/// menu titles that carry them out in different apps. Matching is strict: a phrase pattern must cover the whole
/// clause, and the item must be in the app's own menu; otherwise the command passes to the brain.
public struct MenuIntent: Sendable {
    public let id: String
    let patterns: [String]
    /// Normalised titles, in order of preference ("new tab", …). A title also matches with a suffix after a space
    /// for Undo/Redo ("undo typing").
    public let titles: [String]
    public let risk: Risk
    let prefixOK: Bool

    init(_ id: String, _ patterns: [String], titles: [String], risk: Risk = .low, prefixOK: Bool = false) {
        self.id = id
        self.patterns = patterns
        self.titles = titles
        self.risk = risk
        self.prefixOK = prefixOK
    }
}

public enum MenuMatch {
    /// Lower case, no ellipsis, single spaces ("Find…" → "find").
    static func normalize(_ s: String) -> String {
        s.lowercased().replacingOccurrences(of: "…", with: "").replacingOccurrences(of: "...", with: "")
            .replacingOccurrences(of: "-", with: " ").split(separator: " ").joined(separator: " ")
            .trimmingCharacters(in: .whitespaces)
    }

    static let kholo =
        "(?:\\s+(?:kholo|khol\\s+do|open\\s+karo|karo|kar\\s+do|banao|bana\\s+do|खोलो|करो|कर\\s+दो|बनाओ))?"
    static let band = "(?:band\\s+karo|band\\s+kar\\s+do|close\\s+karo|बंद\\s+करो|बंद\\s+कर\\s+दो)"

    public static let intents: [MenuIntent] = [
        MenuIntent(
            "new_tab",
            [
                "(?:open\\s+)?(?:a\\s+)?new\\s+tab(?:\\s+in\\s+the\\s+existing\\s+window)?" + kholo,
                "naya\\s+tab" + kholo, "नया\\s+टैब" + kholo, "tab\\s+kholo", "टैब\\s+खोलो",
            ],
            titles: ["new tab"]),
        MenuIntent(
            "close_tab",
            ["close\\s+(?:this\\s+|the\\s+)?(?:current\\s+)?tab", "(?:ye\\s+)?tab\\s+" + band, "टैब\\s+" + band],
            titles: ["close tab"], risk: .medium),
        MenuIntent(
            "reopen_tab",
            [
                "(?:re\\s*open|undo\\s+close)\\s+(?:the\\s+)?(?:last\\s+)?(?:closed\\s+)?tab",
                "(?:band\\s+kiya\\s+hua\\s+)?tab\\s+wapas\\s+(?:kholo|lao)", "pichla\\s+tab\\s+wapas\\s+(?:kholo|lao)",
            ],
            titles: ["reopen closed tab", "re open closed tab", "reopen last closed tab", "undo close tab"]),
        MenuIntent(
            "next_tab", ["(?:go\\s+to\\s+(?:the\\s+)?)?next\\s+tab", "agla\\s+tab" + kholo, "अगला\\s+टैब"],
            titles: ["select next tab", "show next tab", "next tab"]),
        MenuIntent(
            "previous_tab", ["(?:go\\s+to\\s+(?:the\\s+)?)?previous\\s+tab", "pichla\\s+tab" + kholo, "पिछला\\s+टैब"],
            titles: ["select previous tab", "show previous tab", "previous tab"]),
        MenuIntent(
            "new_window",
            ["(?:open\\s+)?(?:a\\s+)?new\\s+window" + kholo, "naya\\s+window" + kholo, "नई\\s+विंडो" + kholo],
            titles: ["new window", "new finder window"]),
        MenuIntent(
            "close_window",
            ["close\\s+(?:this\\s+|the\\s+)?window", "(?:ye\\s+)?window\\s+" + band, "विंडो\\s+" + band],
            titles: ["close window", "close"], risk: .medium),
        MenuIntent(
            "minimize", ["minimi[sz]e(?:\\s+(?:this|the))?(?:\\s+window)?", "window\\s+chhota\\s+karo"],
            titles: ["minimize", "minimise"]),
        MenuIntent(
            "full_screen", ["(?:enter\\s+|go\\s+)?full\\s*screen(?:\\s+mode)?" + kholo, "full\\s*screen\\s+karo"],
            titles: ["enter full screen", "toggle full screen"]),
        MenuIntent(
            "undo", ["undo(?:\\s+(?:that|it|this))?", "undo\\s+karo", "wapas\\s+karo"], titles: ["undo"], prefixOK: true
        ),
        MenuIntent("redo", ["redo(?:\\s+(?:that|it))?", "redo\\s+karo"], titles: ["redo"], prefixOK: true),
        MenuIntent("cut", ["cut(?:\\s+(?:that|it|this))?", "cut\\s+karo"], titles: ["cut"]),
        MenuIntent("copy", ["copy(?:\\s+(?:that|it|this))?", "copy\\s+karo", "कॉपी\\s+करो"], titles: ["copy"]),
        MenuIntent("paste", ["paste(?:\\s+(?:it|that|here))?", "paste\\s+karo", "पेस्ट\\s+करो"], titles: ["paste"]),
        MenuIntent(
            "select_all", ["select\\s+all", "sab\\s+select\\s+karo", "sab\\s+kuch\\s+select\\s+karo"],
            titles: ["select all"]),
        MenuIntent(
            "save", ["save(?:\\s+(?:it|this|the\\s+file|the\\s+document))?", "save\\s+karo", "सेव\\s+करो"],
            titles: ["save"]),
        MenuIntent("print", ["print(?:\\s+(?:it|this|the\\s+page))?", "print\\s+karo"], titles: ["print"]),
        MenuIntent("find", ["find", "search\\s+(?:in\\s+)?(?:this\\s+)?page", "dhundo"], titles: ["find"]),
        MenuIntent(
            "reload",
            [
                "(?:reload|refresh)(?:\\s+(?:the|this))?(?:\\s+page)?", "page\\s+(?:reload|refresh)\\s+karo",
                "(?:reload|refresh)\\s+karo",
            ],
            titles: ["reload this page", "reload page", "reload"]),
        MenuIntent("zoom_in", ["zoom\\s+in", "bada\\s+karo", "zoom\\s+in\\s+karo"], titles: ["zoom in"]),
        MenuIntent("zoom_out", ["zoom\\s+out", "chhota\\s+karo", "zoom\\s+out\\s+karo"], titles: ["zoom out"]),
        MenuIntent(
            "back", ["(?:go\\s+)?back", "peeche\\s+jao", "wapas\\s+jao", "पीछे\\s+जाओ"], titles: ["back"]),
        MenuIntent("forward", ["(?:go\\s+)?forward", "aage\\s+jao", "आगे\\s+जाओ"], titles: ["forward"]),
        MenuIntent("new_note", ["(?:create\\s+)?(?:a\\s+)?new\\s+note", "naya\\s+note" + kholo], titles: ["new note"]),
        MenuIntent(
            "new_folder", ["(?:create\\s+)?(?:a\\s+)?new\\s+folder", "naya\\s+folder" + kholo], titles: ["new folder"]),
        MenuIntent(
            "new_document",
            ["(?:create\\s+)?(?:a\\s+)?new\\s+(?:document|file)", "naya\\s+(?:document|file)" + kholo],
            titles: ["new document", "new"]),
    ]

    /// Words that make a menu command risky: the brain plans those and asks first (mirrors brain/risk.py).
    /// A second line of defence: the brain assesses every fast program with its own rules and per-app policy
    /// before it runs (ADR-0025); these words keep the app from compiling the obvious ones at all. App-specific
    /// words (Mail forward/reply, WhatsApp call, Finder rename) are the brain's per-app policy, not here:
    /// "Forward" is harmless navigation in a browser.
    static let riskyWords = [
        "send", "submit", "pay", "transfer", "delete", "remove", "publish", "post", "file", "sign", "approve",
        "purchase", "book", "confirm order", "erase", "empty trash", "move to trash", "move to junk", "log out",
        "shut down", "restart", "sign out", "quit",
        "bhejo", "bhej do", "bhejna", "jama karo", "bhugtan", "hatao", "hata do", "mitao", "mita do", "kharido",
        "भेजो", "भेज दो", "जमा करो", "भुगतान", "हटाओ", "हटा दो", "मिटाओ", "मिटा दो", "खरीदो",
    ]
    /// Exact menu titles that close something: medium risk (250 ms preview before acting).
    static func titleRisk(_ title: String) -> Risk {
        let t = " " + normalize(title) + " "
        return [" close ", " closes ", " minimize all ", " hide others "].contains { t.contains($0) } ? .medium : .low
    }

    public static func isRisky(_ text: String) -> Bool {
        let t = " " + normalize(text) + " "
        return riskyWords.contains { t.contains(" " + $0 + " ") }
    }

    /// The intent whose pattern covers the whole clause.
    public static func intent(for clause: String) -> MenuIntent? {
        let c = clause.trimmingCharacters(in: .whitespaces)
        for i in intents {
            for p in i.patterns {
                guard
                    let rx = try? NSRegularExpression(
                        pattern: "^(?:please\\s+)?" + p + "$", options: [.caseInsensitive])
                else { continue }
                if rx.firstMatch(in: c, range: NSRange(c.startIndex..., in: c)) != nil { return i }
            }
        }
        return nil
    }

    /// The app's menu item for an intent: the first candidate title that is in its menus (enabled ones first).
    public static func item(for intent: MenuIntent, in items: [MenuItemInfo]) -> MenuItemInfo? {
        for title in intent.titles {
            let hits = items.filter { m in
                let n = m.normalized
                return n == title || (intent.prefixOK && n.hasPrefix(title + " "))
            }
            if let best = hits.first(where: \.enabled) ?? hits.first { return best }
        }
        // A tabbed app whose ⌘W item is named for the window while one tab is open (Chrome: "Close Window"):
        // ⌘W is "close this tab" there. Only in apps that have a New Tab command.
        if intent.id == "close_tab", items.contains(where: { $0.normalized == "new tab" }) {
            return items.first { $0.cmdChar?.uppercased() == "W" && $0.cmdModifiers == 0 }
        }
        return nil
    }

    /// A clause that is exactly one of the app's menu titles ("Show Sidebar", "Bold"), for commands no intent
    /// covers. At least two words or a known single-word title, never a risky one.
    public static func exactTitle(_ clause: String, in items: [MenuItemInfo]) -> MenuItemInfo? {
        let c = normalize(
            clause.replacingOccurrences(
                of: "^(?:click\\s+|choose\\s+|select\\s+)", with: "", options: .regularExpression))
        guard !c.isEmpty, !isRisky(c) else { return nil }
        let hits = items.filter { $0.normalized == c }
        guard hits.count == 1 || Set(hits.map(\.path)).count == 1, let hit = hits.first else { return nil }
        let single = ["bold", "italic", "underline", "minimize", "zoom"]
        return c.contains(" ") || single.contains(c) ? hit : nil
    }
}
