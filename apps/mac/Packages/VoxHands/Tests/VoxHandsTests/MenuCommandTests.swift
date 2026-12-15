import Foundation
import Testing
import VoxCore

@testable import VoxHands

/// Menu commands (ADR-0025): matching spoken commands to the menus apps really have (titles from Chrome, Safari and
/// TextEdit on macOS 27, read in S22).
struct MenuCommandTests {
    static func item(_ path: String, _ char: String? = nil, _ mods: Int = 0, enabled: Bool = true) -> MenuItemInfo {
        MenuItemInfo(path: path.components(separatedBy: " > "), enabled: enabled, cmdChar: char, cmdModifiers: mods)
    }

    static let chrome = [
        item("File > New tab", "T"), item("File > New Window", "N"), item("File > Re-open Closed Tab", "T", 1),
        item("File > Close Window", "W", enabled: false), item("Edit > Undo", "Z"), item("Edit > Copy", "C"),
        item("View > Reload This Page", "R"), item("History > Back", "["), item("Tab > Select Next Tab", "\t", 12),
        item("Edit > Delete", nil),
    ]
    static let safari = [
        item("File > New Window", "N"), item("File > New Tab", "T"), item("File > Close Tab", "W"),
        item("File > Close Window", "W", 1), item("Edit > Undo Close Tab", "Z"), item("View > Reload Page", "R"),
        item("History > Reopen Last Closed Tab", "T", 1), item("Window > Show Next Tab", "\t", 12),
        item("View > Show Sidebar", "L", 1),
    ]
    static let textEdit = [
        item("File > New", "N"), item("File > Save", "S"), item("Edit > Undo Typing", "Z"),
        item("Format > Font > Bold", "B"),
    ]

    static let index = AppIndex(entries: [
        AppIndex.makeEntry(bundleID: "com.google.Chrome", names: ["Google Chrome"], path: ""),
        AppIndex.makeEntry(bundleID: "com.apple.Safari", names: ["Safari"], path: ""),
        AppIndex.makeEntry(bundleID: "com.apple.TextEdit", names: ["TextEdit"], path: ""),
    ])
    static let menus = ["com.google.Chrome": chrome, "com.apple.Safari": safari, "com.apple.TextEdit": textEdit]
    static let running: Set<String> = ["com.google.Chrome", "com.apple.Safari", "com.apple.TextEdit"]

    func compile(_ text: String, front: String = "com.google.Chrome") -> FastCompiler.Outcome {
        FastCompiler(index: Self.index).compile(text, id: "c", taskApp: front, menus: Self.menus, running: Self.running)
    }

    func menuSteps(_ text: String, front: String = "com.google.Chrome") -> [String] {
        guard case .program(let p) = compile(text, front: front) else { return [] }
        return p.steps.map { s in
            s.op == .menuInvoke
                ? "\(s.app ?? "") \((s.args?.menuPath ?? []).joined(separator: " > "))"
                : "\(s.op.rawValue) \(s.app ?? "")"
        }
    }

    @Test func newTabInEveryLanguageAndApp() {
        #expect(menuSteps("new tab") == ["com.google.Chrome File > New tab"])
        #expect(
            menuSteps("Chrome mein new tab kholo", front: "com.apple.TextEdit") == [
                "app.open com.google.Chrome", "com.google.Chrome File > New tab",
            ])
        #expect(menuSteps("new tab in Safari") == ["app.open com.apple.Safari", "com.apple.Safari File > New Tab"])
        #expect(menuSteps("naya tab kholo", front: "com.apple.Safari") == ["com.apple.Safari File > New Tab"])
        #expect(menuSteps("नया टैब खोलो") == ["com.google.Chrome File > New tab"])
        #expect(menuSteps("open a new tab in the existing window") == ["com.google.Chrome File > New tab"])
    }

    @Test func titlesDifferAcrossApps() {
        #expect(menuSteps("reload the page") == ["com.google.Chrome View > Reload This Page"])
        #expect(menuSteps("reload the page", front: "com.apple.Safari") == ["com.apple.Safari View > Reload Page"])
        #expect(menuSteps("reopen closed tab") == ["com.google.Chrome File > Re-open Closed Tab"])
        #expect(
            menuSteps("reopen closed tab", front: "com.apple.Safari") == [
                "com.apple.Safari History > Reopen Last Closed Tab"
            ])
        #expect(menuSteps("undo", front: "com.apple.TextEdit") == ["com.apple.TextEdit Edit > Undo Typing"])
        #expect(menuSteps("save karo", front: "com.apple.TextEdit") == ["com.apple.TextEdit File > Save"])
        #expect(menuSteps("next tab", front: "com.apple.Safari") == ["com.apple.Safari Window > Show Next Tab"])
    }

    @Test func chromeClosesItsOnlyTabWithCommandW() {
        #expect(menuSteps("tab band karo") == ["com.google.Chrome File > Close Window"])
        #expect(
            menuSteps("Safari kholo aur new tab kholo", front: "com.apple.TextEdit") == [
                "app.open com.apple.Safari", "com.apple.Safari File > New Tab",
            ])
    }

    @Test func closingIsMediumRiskAndPreviewed() {
        guard case .program(let p) = compile("close this tab", front: "com.apple.Safari") else {
            Issue.record("no program")
            return
        }
        #expect(p.steps.last?.risk == .medium && p.steps.last?.reversible == false)
    }

    @Test func missingOrRiskyMenuCommandsPass() {
        if case .program = compile("close this tab", front: "com.apple.TextEdit") {
            Issue.record("TextEdit has no Close Tab")
        }
        if case .program = compile("delete") { Issue.record("risky") }
    }

    @Test func exactMenuTitles() {
        #expect(menuSteps("show sidebar", front: "com.apple.Safari") == ["com.apple.Safari View > Show Sidebar"])
        #expect(menuSteps("bold", front: "com.apple.TextEdit") == ["com.apple.TextEdit Format > Font > Bold"])
        if case .program = compile("delete") { Issue.record("a risky exact title must pass") }
    }

    @Test func exactTitlesThatCloseArePreviewedFirst() {
        #expect(MenuMatch.titleRisk("Close Other Tabs") == .medium)
        #expect(MenuMatch.titleRisk("Close All") == .medium)
        #expect(MenuMatch.titleRisk("Show Sidebar") == .low)
        #expect(MenuMatch.isRisky("Move to Junk") && MenuMatch.isRisky("Empty Trash"))
        #expect(!MenuMatch.isRisky("Forward"))  // browser navigation; Mail's forward is the brain's per-app policy
        #expect(MenuMatch.isRisky("mita do") && MenuMatch.isRisky("File Return"))
    }

    @Test func nativeAppOpsWinOverTheSameMenuTitle() {
        let items = [Self.item("Safari > Hide Safari", "H"), Self.item("Safari > Quit Safari", "Q")]
        let c = FastCompiler(index: Self.index)
        guard
            case .program(let p) = c.compile(
                "hide safari", id: "c", taskApp: "com.apple.Safari", menus: ["com.apple.Safari": items],
                running: Self.running)
        else {
            Issue.record("no program")
            return
        }
        #expect(p.steps.map(\.op) == [.appHide])
    }

    @Test func unknownAppMenusAreRequested() {
        let c = FastCompiler(index: Self.index)
        #expect(
            c.compile("new tab", id: "c", taskApp: "com.apple.Safari", menus: [:], running: Self.running)
                == .needMenus("com.apple.Safari"))
    }

    @Test func shortcutKeysFromMenuModifiers() {
        #expect(ActionExecutor.shortcutKeys("T", 0) == ["cmd", "t"])
        #expect(ActionExecutor.shortcutKeys("T", 1) == ["cmd", "shift", "t"])
        #expect(ActionExecutor.shortcutKeys("\t", 12) == ["ctrl", "tab"])
    }
}

/// VoxOS's own browser instance is never a command's target (S22: New Tab went to it, the user's Chrome got nothing).
struct AppInstanceTests {
    @Test func recognisesVoxOSDrivenChromeFromItsArguments() {
        let voxos = [
            "--no-startup-window", "--remote-debugging-port=0",
            "--user-data-dir=/Users/u/Library/Application Support/VoxOS/browser/chrome-profile",
        ]
        let evalHome = [
            "--remote-debugging-port=0", "--user-data-dir=/repo/build/eval-home/s22/browser/chrome-profile",
        ]
        let user = ["--profile-directory=Default"]
        let devtools = ["--remote-debugging-port=9222", "--user-data-dir=/tmp/my-debug-profile"]
        #expect(AppInstances.isVoxOSDriven(arguments: voxos))
        #expect(AppInstances.isVoxOSDriven(arguments: evalHome))
        #expect(!AppInstances.isVoxOSDriven(arguments: user))
        #expect(!AppInstances.isVoxOSDriven(arguments: devtools), "a user's own debugging Chrome is still theirs")
    }

    @Test func readsARealProcessesArguments() throws {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sleep")
        p.arguments = ["30"]
        try p.run()
        defer { p.terminate() }
        #expect(AppInstances.arguments(pid: p.processIdentifier) == ["/bin/sleep", "30"])
    }
}
