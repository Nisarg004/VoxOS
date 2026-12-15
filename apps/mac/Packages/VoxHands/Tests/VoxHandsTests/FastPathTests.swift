import Foundation
import Testing
import VoxCore

@testable import VoxHands

/// Fast path (ADR-0024): resolver, T0 compiler, exact arithmetic, and the "no fixed sleeps" rule.
struct FastPathTests {
    static let index = AppIndex(entries: [
        AppIndex.makeEntry(bundleID: "net.whatsapp.WhatsApp", names: ["WhatsApp"], path: ""),
        AppIndex.makeEntry(bundleID: "com.google.Chrome", names: ["Google Chrome"], path: ""),
        AppIndex.makeEntry(bundleID: "com.apple.Notes", names: ["Notes"], path: ""),
        AppIndex.makeEntry(bundleID: "com.apple.calculator", names: ["Calculator"], path: ""),
        AppIndex.makeEntry(bundleID: "com.apple.Safari", names: ["Safari"], path: ""),
        AppIndex.makeEntry(bundleID: "com.microsoft.VSCode", names: ["Visual Studio Code"], path: ""),
        AppIndex.makeEntry(bundleID: "com.apple.systempreferences", names: ["System Settings"], path: ""),
        AppIndex.makeEntry(bundleID: "com.example.notion", names: ["Notion"], path: ""),
        AppIndex.makeEntry(bundleID: "com.voxos.bench", names: ["VoxOS Test Bench"], path: ""),
    ])

    func resolved(_ s: String) -> String? {
        if case .app(let m) = Self.index.resolve(s) { return m.entry.bundleID }
        return nil
    }

    @Test(arguments: [
        ("WhatsApp", "net.whatsapp.WhatsApp"), ("whats app", "net.whatsapp.WhatsApp"),
        ("व्हाट्सएप", "net.whatsapp.WhatsApp"), ("watsapp", "net.whatsapp.WhatsApp"),
        ("chrome", "com.google.Chrome"), ("क्रोम", "com.google.Chrome"), ("google chrome", "com.google.Chrome"),
        ("notes", "com.apple.Notes"), ("नोट्स", "com.apple.Notes"), ("the notes app", "com.apple.Notes"),
        ("calculator", "com.apple.calculator"), ("calci", "com.apple.calculator"), ("कैलकुलेटर", "com.apple.calculator"),
        ("calculater", "com.apple.calculator"), ("vs code", "com.microsoft.VSCode"),
        ("visual studio", "com.microsoft.VSCode"), ("settings", "com.apple.systempreferences"),
        ("सफारी", "com.apple.Safari"),
    ])
    func resolvesNames(_ spoken: String, _ bundle: String) {
        #expect(resolved(spoken) == bundle, "\(spoken)")
    }

    @Test(arguments: ["client list", "filings table", "bench", "the window", "xyzzy"])
    func unknownNamesDoNotResolve(_ spoken: String) {
        #expect(resolved(spoken) == nil, "\(spoken)")
    }

    @Test func closeMatchesAskInsteadOfGuessing() {
        let index = AppIndex(entries: [
            AppIndex.makeEntry(bundleID: "a.notes", names: ["Notes"], path: ""),
            AppIndex.makeEntry(bundleID: "b.notes", names: ["Notes"], path: ""),  // a second app with the same name
        ])
        #expect(index.resolve("notess") != .none)
        guard case .ambiguous(let options) = index.resolve("notes") else {
            Issue.record("expected a question")
            return
        }
        #expect(Set(options.map(\.entry.bundleID)) == ["a.notes", "b.notes"])
    }

    func compile(_ text: String, taskApp: String? = nil) -> FastCompiler.Outcome {
        FastCompiler(index: Self.index).compile(text, id: "c", taskApp: taskApp)
    }

    func ops(_ text: String) -> [String] {
        if case .program(let p) = compile(text) {
            return p.steps.map { "\($0.op.rawValue) \($0.app ?? $0.args?.url ?? "")" }
        }
        return []
    }

    @Test func appCommandsInThreeLanguages() {
        #expect(ops("Open WhatsApp") == ["app.open net.whatsapp.WhatsApp"])
        #expect(ops("WhatsApp kholo") == ["app.open net.whatsapp.WhatsApp"])
        #expect(ops("नोट्स खोलो") == ["app.open com.apple.Notes"])
        #expect(ops("Chrome band karo") == ["app.quit com.google.Chrome"])
        #expect(ops("quit Safari") == ["app.quit com.apple.Safari"])
        #expect(ops("hide chrome") == ["app.hide com.google.Chrome"])
        #expect(ops("switch to notes") == ["app.open com.apple.Notes"])
        #expect(ops("Notes kholo aur Chrome band karo") == ["app.open com.apple.Notes", "app.quit com.google.Chrome"])
        #expect(ops("open youtube.com") == ["url.open https://youtube.com"])
    }

    @Test func quitIsMediumRiskAndNotReversible() {
        guard case .program(let p) = compile("quit chrome") else {
            Issue.record("no program")
            return
        }
        #expect(p.steps[0].risk == .medium && !p.steps[0].reversible)
    }

    @Test func volumeAndMath() {
        #expect(ops("volume 80 kar do").first == "audio.volume_set ")
        #expect(ops("volume badhao").first == "audio.volume_step ")
        #expect(ops("mute").first == "audio.mute ")
        guard case .program(let p) = compile("what is 25 times 4") else {
            Issue.record("no program")
            return
        }
        #expect(p.steps[0].op == .mathEval && p.speak == "100")
        guard case .program(let q) = compile("25 guna 4 kitna hai") else {
            Issue.record("no program")
            return
        }
        #expect(q.speak == "100")
    }

    @Test func mathInCalculatorIsLeftToItsDisplay() {
        if case .program = compile("25 times 4 karo", taskApp: "com.apple.calculator") { Issue.record("should pass") }
        if case .program = compile("Calculator kholo aur 25 times 4 karo") { Issue.record("should pass") }
    }

    @Test(arguments: [
        "Open the client list", "Show the filings table", "Set category to Company", "Close the Notes window",
        "Search clients for tr", "Settings mein jaake autosave on karo", "Count ko 5 karo", "Bench app kholo",
        "Naam mein Asha Traders likho", "Actions menu se ye client delete kar do", "close the tab",
        "close Notes", "Notes close karo",  // a window or the app? the planner decides (S21 gate review)
    ])
    func everythingElsePassesToTheBrain(_ text: String) {
        if case .program(let p) = compile(text) { Issue.record("\(text) compiled to \(p.steps.map(\.op))") }
    }

    /// Found by `voxos-eval app-open` (S21): stutters, names that end in "note", app names that look like URLs.
    @Test func appOpenEvalFindings() {
        let index = AppIndex(entries: [
            AppIndex.makeEntry(bundleID: "com.apple.Photos", names: ["Photos"], path: ""),
            AppIndex.makeEntry(bundleID: "com.apple.Stickies", names: ["Stickies"], path: ""),
            AppIndex.makeEntry(bundleID: "com.apple.stocks", names: ["Stocks"], path: ""),
            AppIndex.makeEntry(bundleID: "com.microsoft.onenote.mac", names: ["Microsoft OneNote"], path: ""),
            AppIndex.makeEntry(bundleID: "us.zoom.xos", names: ["zoom.us"], path: ""),
        ])
        func app(_ s: String) -> String? {
            if case .app(let m) = index.resolve(s) { return m.entry.bundleID }
            return nil
        }
        #expect(app("pphotos") == "com.apple.Photos")
        #expect(app("stocks") == "com.apple.stocks")
        if case .ambiguous(let o) = index.resolve("stcks") {  // no vowels at all: honestly ambiguous, so it asks
            #expect(Set(o.map(\.entry.bundleID)) == ["com.apple.stocks", "com.apple.Stickies"])
        } else {
            Issue.record("stcks should ask")
        }
        #expect(app("stickiess") == "com.apple.Stickies")
        let c = FastCompiler(index: index)
        func opened(_ t: String) -> String? {
            if case .program(let p) = c.compile(t, id: "c") { return p.steps.first?.app ?? p.steps.first?.args?.url }
            return nil
        }
        #expect(opened("open microsoft one note") == "com.microsoft.onenote.mac")
        #expect(opened("open zoom.us") == "us.zoom.xos")
        #expect(opened("open example.com") == "https://example.com")
        #expect(opened("close this note") == nil)
    }

    @Test func exactArithmetic() {
        #expect(MathEval.format(MathEval.evaluate("0.1+0.2")!) == "0.3")
        #expect(MathEval.format(MathEval.evaluate("(3+4)*2")!) == "14")
        #expect(MathEval.format(MathEval.evaluate("120/8")!) == "15")
        #expect(MathEval.evaluate("1/0") == nil)
        #expect(MathEval.evaluate("2+") == nil)
    }

    /// SPEED_PLAN §4.6: no fixed sleep > 100 ms in the fast executor (timeouts and the PRD preview excepted).
    @Test func noFixedSleepsInTheFastExecutor() throws {
        let src = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../Sources/VoxHands/Fast").standardized
        for file in try FileManager.default.contentsOfDirectory(at: src, includingPropertiesForKeys: nil) {
            let lines = try String(contentsOf: file, encoding: .utf8).split(separator: "\n")
            for line in lines where line.contains("Task.sleep") {
                #expect(
                    line.contains("timeout") || line.contains("preview"),
                    "\(file.lastPathComponent): \(line.trimmingCharacters(in: .whitespaces))")
            }
        }
    }
}
