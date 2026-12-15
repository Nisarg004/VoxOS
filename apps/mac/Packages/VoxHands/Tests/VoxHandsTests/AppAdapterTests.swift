import Foundation
import Testing
import VoxCore

@testable import VoxHands

/// S23b adapters (ADR-0027): System Settings panes, message drafts with Contacts, new Office / iWork documents.
struct AppAdapterTests {
    static let index = AppIndex(entries: [
        AppIndex.makeEntry(bundleID: "net.whatsapp.WhatsApp", names: ["WhatsApp"], path: ""),
        AppIndex.makeEntry(bundleID: "com.microsoft.Word", names: ["Microsoft Word"], path: ""),
        AppIndex.makeEntry(bundleID: "com.apple.finder", names: ["Finder"], path: ""),
    ])

    func compile(
        _ text: String, contacts: [String: [ContactMatch]] = [:], resolved: [String: String] = [:]
    ) -> FastCompiler.Outcome {
        FastCompiler(index: Self.index).compile(
            text, id: "c", taskApp: "com.apple.finder", resolved: resolved, running: ["com.apple.finder"],
            contacts: contacts)
    }

    func program(_ o: FastCompiler.Outcome) -> VoxScript? {
        if case .program(let p) = o { return p }
        return nil
    }

    // MARK: Settings

    @Test(arguments: [
        ("Wi-Fi settings kholo", "com.apple.wifi-settings-extension"),
        ("open Bluetooth settings", "com.apple.BluetoothSettings"),
        ("settings mein sound kholo", "com.apple.Sound-Settings.extension"),
        ("open display settings", "com.apple.Displays-Settings.extension"),
        ("battery settings", "com.apple.Battery-Settings.extension"),
        ("open settings for keyboard", "com.apple.Keyboard-Settings.extension"),
        ("privacy and security settings kholo", "com.apple.settings.PrivacySecurity.extension"),
        // As Sarvam writes them (S24 voice run): sentence marks and its spelling of "Wi-Fi".
        ("Open Bluetooth settings.", "com.apple.BluetoothSettings"),
        ("Sound settings खोलो।", "com.apple.Sound-Settings.extension"),
        ("WI5 settings खोलो।", "com.apple.wifi-settings-extension"),
    ])
    func settingsPanes(_ text: String, _ pane: String) throws {
        let p = try #require(program(compile(text)), "\(text)")
        #expect(p.steps.map(\.op) == [.settingsOpen])
        #expect(p.steps[0].args?.pane == pane)
        #expect(p.steps[0].args?.paneTitle?.isEmpty == false)
    }

    @Test func settingsNeedASettingsWord() {
        #expect(
            program(compile("open bluetooth")) == nil
                || program(compile("open bluetooth"))?.steps[0].op != .settingsOpen)
        #expect(program(compile("turn off wifi"))?.steps.first?.op != .settingsOpen)  // a change, not a pane: planner
    }

    // MARK: Messages

    static let ravi = ContactMatch(name: "Ravi Kumar", handle: "919876543210", label: "mobile")
    static let ravi2 = ContactMatch(name: "Ravi Shah", handle: "919812345678", label: "mobile")

    @Test func aMessageLooksUpThePersonFirst() {
        guard case .needContact(let name) = compile("Ravi ko WhatsApp pe likho kal milte hain") else {
            Issue.record("expected a Contacts lookup")
            return
        }
        #expect(name == "Ravi")
    }

    @Test(arguments: [
        ("Ravi ko WhatsApp pe likho kal milte hain", "kal milte hain", "net.whatsapp.WhatsApp"),
        ("Ravi ko WhatsApp pe kal milte hain likho", "kal milte hain", "net.whatsapp.WhatsApp"),
        ("message Ravi on WhatsApp saying I'm running late", "I'm running late", "net.whatsapp.WhatsApp"),
        ("WhatsApp Ravi: see you at 5", "see you at 5", "net.whatsapp.WhatsApp"),
        ("send a WhatsApp to Ravi saying hi", "hi", "net.whatsapp.WhatsApp"),
        ("iMessage Ravi that I'm on my way", "I'm on my way", "com.apple.MobileSMS"),
        ("Ravi ko messages pe bhejo ghar aa raha hoon", "ghar aa raha hoon", "com.apple.MobileSMS"),
    ])
    func oneContactGivesADraft(_ text: String, _ body: String, _ app: String) throws {
        let p = try #require(program(compile(text, contacts: ["ravi": [Self.ravi]])), "\(text)")
        #expect(p.steps.map(\.op) == [.messageDraft])
        #expect(p.steps[0].app == app)
        #expect(p.steps[0].args?.text == body)
        #expect(p.steps[0].args?.handle == "919876543210")
        #expect(p.speak?.contains("not sent") == true || p.speak?.contains("bheja nahi") == true)
    }

    @Test func twoPeopleAskNeverGuess() throws {
        guard
            case .askContact(_, let options) = compile(
                "Ravi ko WhatsApp pe likho hi", contacts: ["ravi": [Self.ravi, Self.ravi2]])
        else {
            Issue.record("expected a question")
            return
        }
        #expect(options.count == 2)
        // The pick comes back as resolved[name] = "contact:<handle>".
        let p = try #require(
            program(
                compile(
                    "Ravi ko WhatsApp pe likho hi", contacts: ["ravi": [Self.ravi, Self.ravi2]],
                    resolved: ["Ravi": "contact:919812345678"])))
        #expect(p.steps[0].args?.handle == "919812345678")
    }

    @Test func noUsableNumberPasses() {
        let mailOnly = ContactMatch(name: "Ravi Kumar", handle: "ravi@example.com", label: "home")
        // WhatsApp without a number: its own chat with exactly that title (no handle); Messages passes.
        let chat = program(compile("Ravi ko WhatsApp pe likho hi", contacts: ["ravi": [mailOnly]]))
        #expect(chat?.steps.first?.op == .messageDraft && chat?.steps.first?.args?.handle == nil)
        #expect(chat?.steps.first?.args?.to == "Ravi")
        guard case .pass = compile("iMessage Ravi that hi", contacts: ["ravi": []]) else {
            Issue.record("Messages without a contact: should pass")
            return
        }
    }

    @Test func sendingIsNeverPartOfTheDraft() throws {
        let p = try #require(
            program(compile("Ravi ko WhatsApp pe likho kal milte hain aur bhej do", contacts: ["ravi": [Self.ravi]])))
        #expect(p.steps.map(\.op) == [.messageDraft])
        #expect(p.steps[0].args?.text == "kal milte hain")
        #expect(p.speak?.contains("Send dabaiye") == true)  // the user presses Send; VoxOS doesn't
    }

    @Test(arguments: [
        "Ravi ko message karo hi",  // no app named: no default messaging app is guessed
        "message Ravi saying hi",
        "Ravi ko WhatsApp pe likho hi and delete the chat",
        "Ravi ko WhatsApp pe OTP 4821 bhejo",
    ])
    func notADraft(_ text: String) {
        #expect(program(compile(text, contacts: ["ravi": [Self.ravi]]))?.steps.first?.op != .messageDraft, "\(text)")
    }

    @Test func whatsAppChatTitles() {
        #expect(WhatsAppChat.key("\u{200E}My notes (You)") == "my notes")
        #expect(WhatsAppChat.key("my notes(you)") == "my notes")
        #expect(WhatsAppChat.key("My notes 2") != "my notes")
    }

    @Test func messageURLs() {
        let w = MessageURL.make(app: "net.whatsapp.WhatsApp", handle: "919876543210", text: "kal milte hain & bye")
        #expect(w?.absoluteString == "whatsapp://send?phone=919876543210&text=kal%20milte%20hain%20%26%20bye")
        #expect(MessageURL.make(app: "net.whatsapp.WhatsApp", handle: "a@b.co", text: "hi") == nil)
        let m = MessageURL.make(app: "com.apple.MobileSMS", handle: "+91 98765 43210", text: "hi")
        #expect(m?.absoluteString == "sms:+919876543210?body=hi")
    }

    @Test func phoneNumbers() {
        #expect(ContactsLookup.phoneDigits("+91 98765 43210", region: "IN") == "919876543210")
        #expect(ContactsLookup.phoneDigits("98765 43210", region: "IN") == "919876543210")
        #expect(ContactsLookup.phoneDigits("098765 43210", region: "IN") == "919876543210")
        #expect(ContactsLookup.phoneDigits("98765 43210", region: "US") == nil)  // no country code: not guessed
        #expect(ContactsLookup.phoneDigits("+1 415 555 0100", region: "IN") == "14155550100")
    }

    // MARK: Documents

    @Test(arguments: [
        ("Word mein naya document kholo", "com.microsoft.Word", ""),
        ("new Excel sheet", "com.microsoft.Excel", ""),
        ("open a new Pages document and write Meeting notes", "com.apple.iWork.Pages", "Meeting notes"),
        ("Word mein likho Dear Sir", "com.microsoft.Word", "Dear Sir"),
        ("create a new Keynote presentation", "com.apple.iWork.Keynote", ""),
        ("excel mein nayi sheet banao", "com.microsoft.Excel", ""),
    ])
    func documents(_ text: String, _ app: String, _ body: String) throws {
        let p = try #require(program(compile(text)), "\(text)")
        #expect(p.steps.map(\.op) == [.appOpen, .documentCreate])
        #expect(p.steps[1].app == app)
        #expect((p.steps[1].args?.text ?? "") == body)
    }

    @Test func documentTextIsContentOnly() {
        #expect(program(compile("Word mein likho Dear Sir and save it"))?.steps.last?.op != .documentCreate)
        #expect(program(compile("Keynote mein likho hello"))?.steps.last?.op != .documentCreate)
    }
}
