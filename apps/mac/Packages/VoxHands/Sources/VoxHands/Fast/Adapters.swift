import AppKit
import ApplicationServices
import Contacts
import EventKit
import Foundation
import VoxCore
import VoxEyes

/// App adapters (ADR-0026, SPEED_PLAN §4.3 channels 1–2): typed operations on an app's own API instead of its UI.
/// Each one returns what it made (a note id, a reminder id) and is verified by reading that back.
///
/// AppleScript adapters are compiled once and kept in memory; they are called as handlers with the user's text as
/// Apple-event parameters. The text is never spliced into script source, so dictated words can't become script.
@MainActor
final class ScriptLibrary {
    static let shared = ScriptLibrary()

    private var compiled: [String: NSAppleScript] = [:]

    /// One script per app. Handler names are lower case (AppleScript folds them when called by name).
    /// The app each script talks to (a script can't compile without its app's dictionary).
    static let apps: [String: String] = [
        "notes": "com.apple.Notes", "textedit": "com.apple.TextEdit", "mail": "com.apple.mail",
        "music": "com.apple.Music", "spotify": "com.spotify.client", "word": "com.microsoft.Word",
        "excel": "com.microsoft.Excel", "pages": "com.apple.iWork.Pages", "keynote": "com.apple.iWork.Keynote",
    ]

    static let sources: [String: String] = [
        "notes": """
        on make_note(theBody)
            tell application id "com.apple.Notes"
                set n to make new note with properties {body:theBody}
                return id of n
            end tell
        end make_note
        on note_text(theID)
            tell application id "com.apple.Notes"
                if not (exists note id theID) then return ""
                return plaintext of note id theID
            end tell
        end note_text
        on show_note(theID)
            tell application id "com.apple.Notes"
                show note id theID
            end tell
            return "ok"
        end show_note
        """,
        "textedit": """
        on doc_count()
            tell application id "com.apple.TextEdit" to return (count of documents) as text
        end doc_count
        on new_doc(theText)
            tell application id "com.apple.TextEdit"
                set d to make new document with properties {text:theText}
                return text of d
            end tell
        end new_doc
        """,
        "mail": """
        on make_draft(theTo, theSubject, theBody)
            tell application id "com.apple.mail"
                set m to make new outgoing message with properties {subject:theSubject, content:theBody, visible:true}
                if theTo is not "" then
                    tell m to make new to recipient at end of to recipients with properties {address:theTo}
                end if
                return id of m
            end tell
        end make_draft
        on draft_exists(theID)
            tell application id "com.apple.mail"
                repeat with m in outgoing messages
                    if (id of m as text) is theID then return "yes"
                end repeat
                return "no"
            end tell
        end draft_exists
        """,
        "word": """
        on new_doc(theText)
            tell application id "com.microsoft.Word"
                set d to make new document
                if theText is not "" then set content of text object of d to theText
                return name of d
            end tell
        end new_doc
        on doc_text(theName)
            tell application id "com.microsoft.Word" to return content of text object of document theName
        end doc_text
        """,
        "excel": """
        on new_doc(theText)
            tell application id "com.microsoft.Excel"
                set w to make new workbook
                if theText is not "" then set value of range "A1" of active sheet of w to theText
                return name of w
            end tell
        end new_doc
        on doc_text(theName)
            tell application id "com.microsoft.Excel" to return (value of range "A1" of active sheet of workbook theName) as text
        end doc_text
        """,
        "pages": """
        on new_doc(theText)
            tell application id "com.apple.iWork.Pages"
                set d to make new document
                if theText is not "" then set body text of d to theText
                return name of d
            end tell
        end new_doc
        on doc_text(theName)
            tell application id "com.apple.iWork.Pages" to return body text of document theName
        end doc_text
        """,
        "keynote": """
        on new_doc(theText)
            tell application id "com.apple.iWork.Keynote"
                set d to make new document
                return name of d
            end tell
        end new_doc
        on doc_text(theName)
            tell application id "com.apple.iWork.Keynote"
                if exists document theName then return ""
                error "no document " & theName
            end tell
        end doc_text
        """,
        "music": """
        on play_it()
            tell application id "com.apple.Music" to play
            return my state_of()
        end play_it
        on pause_it()
            tell application id "com.apple.Music" to pause
            return my state_of()
        end pause_it
        on state_of()
            tell application id "com.apple.Music" to return (player state as text)
        end state_of
        """,
        "spotify": """
        on play_it()
            tell application id "com.spotify.client" to play
            return my state_of()
        end play_it
        on pause_it()
            tell application id "com.spotify.client" to pause
            return my state_of()
        end pause_it
        on state_of()
            tell application id "com.spotify.client" to return (player state as text)
        end state_of
        """,
    ]

    /// Tests: a compiled script under a name.
    func inject(_ name: String, _ script: NSAppleScript) { compiled[name] = script }

    /// Compiles every script once (startup), so the first command doesn't pay for it.
    func warm() {
        for name in Self.sources.keys { _ = try? script(name) }
    }

    func script(_ name: String) throws -> NSAppleScript {
        if let s = compiled[name] { return s }
        guard let source = Self.sources[name], let s = NSAppleScript(source: source) else {
            throw ActFailure(.unsupported, "no adapter script \(name)")
        }
        if let app = Self.apps[name], NSWorkspace.shared.urlForApplication(withBundleIdentifier: app) == nil {
            throw ActFailure(.notFound, "\(app) is not installed")
        }
        var info: NSDictionary?
        guard s.compileAndReturnError(&info) else {
            throw ActFailure(.failed, "adapter \(name) does not compile: \(Self.message(info))")
        }
        compiled[name] = s
        return s
    }

    /// Calls `handler` in script `name` with string parameters; returns the handler's result as text.
    func call(_ name: String, _ handler: String, _ args: [String] = []) throws -> String {
        let s = try script(name)
        let event = NSAppleEventDescriptor(
            eventClass: Self.fourCC("ascr"), eventID: Self.fourCC("psbr"),
            targetDescriptor: NSAppleEventDescriptor.currentProcess(), returnID: AEReturnID(kAutoGenerateReturnID),
            transactionID: AETransactionID(kAnyTransactionID))
        event.setParam(NSAppleEventDescriptor(string: handler.lowercased()), forKeyword: Self.fourCC("snam"))
        let list = NSAppleEventDescriptor.list()
        for (i, a) in args.enumerated() { list.insert(NSAppleEventDescriptor(string: a), at: i + 1) }
        event.setParam(list, forKeyword: AEKeyword(keyDirectObject))
        var info: NSDictionary?
        let result = s.executeAppleEvent(event, error: &info)
        if let info {
            let number = (info[NSAppleScript.errorNumber] as? Int) ?? 0
            // -1743: the user hasn't allowed VoxOS to control the app (System Settings > Privacy > Automation).
            if number == -1743 || number == -1744 {
                throw ActFailure(.permissionMissing, "VoxOS is not allowed to control this app (Automation)")
            }
            throw ActFailure(.failed, Self.message(info))
        }
        return result.stringValue ?? ""
    }

    static func message(_ info: NSDictionary?) -> String {
        (info?[NSAppleScript.errorMessage] as? String) ?? "AppleScript error"
    }

    static func fourCC(_ s: String) -> FourCharCode {
        s.utf8.reduce(0) { ($0 << 8) | FourCharCode($1) }
    }
}

/// Text for Notes' HTML body: escaped, one `<div>` per line (Notes makes the first line the title).
enum NotesHTML {
    static func body(_ text: String) -> String {
        text.split(separator: "\n", omittingEmptySubsequences: false)
            .map { line -> String in
                let escaped = line.replacingOccurrences(of: "&", with: "&amp;")
                    .replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
                return "<div>\(escaped.isEmpty ? "<br>" : escaped)</div>"
            }
            .joined()
    }
}

/// Reminders and Calendar through EventKit (no UI, no AppleScript).
@MainActor
final class EventKitAdapter {
    static let shared = EventKitAdapter()
    let store = EKEventStore()

    func access(_ type: EKEntityType) async throws {
        let status = EKEventStore.authorizationStatus(for: type)
        if status == .fullAccess || status == .authorized { return }
        if status == .denied || status == .restricted {
            throw ActFailure(
                .permissionMissing,
                type == .reminder ? "VoxOS has no access to Reminders" : "VoxOS has no access to Calendars")
        }
        let name = type == .reminder ? "Reminders" : "Calendars"
        if status == .writeOnly {
            throw ActFailure(
                .permissionMissing,
                "VoxOS can only add to \(name), not read back: turn on Full Access in System Settings > Privacy & "
                    + "Security > \(name)")
        }
        let granted =
            type == .reminder
            ? try await store.requestFullAccessToReminders() : try await store.requestFullAccessToEvents()
        guard granted else {
            throw ActFailure(
                .permissionMissing,
                "access to \(name) was not given (status \(status.rawValue)): System Settings > Privacy & Security > "
                    + name)
        }
    }

    func createReminder(title: String, due: DateComponents?) async throws -> String {
        try await access(.reminder)
        guard let list = store.defaultCalendarForNewReminders() else {
            throw ActFailure(.notFound, "Reminders has no default list")
        }
        let r = EKReminder(eventStore: store)
        r.title = title
        r.calendar = list
        if let due {
            r.dueDateComponents = due
            if let date = Calendar.current.date(from: due) { r.addAlarm(EKAlarm(absoluteDate: date)) }
        }
        try store.save(r, commit: true)
        return r.calendarItemIdentifier
    }

    func reminder(_ id: String) -> EKReminder? { store.calendarItem(withIdentifier: id) as? EKReminder }

    func createEvent(title: String, start: Date, minutes: Int) async throws -> String {
        try await access(.event)
        guard let cal = store.defaultCalendarForNewEvents else {
            throw ActFailure(.notFound, "Calendar has no default calendar")
        }
        let e = EKEvent(eventStore: store)
        e.title = title
        e.calendar = cal
        e.startDate = start
        e.endDate = start.addingTimeInterval(TimeInterval(minutes * 60))
        try store.save(e, span: .thisEvent, commit: true)
        return e.calendarItemIdentifier
    }

    func event(_ id: String) -> EKEvent? { store.calendarItem(withIdentifier: id) as? EKEvent }
}

/// Local date-times in VoxScript args: "YYYY-MM-DDTHH:MM" (no zone: the user's clock).
public enum LocalTime {
    public static func format(_ c: DateComponents) -> String {
        String(format: "%04d-%02d-%02dT%02d:%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0, c.hour ?? 0, c.minute ?? 0)
    }

    public static func parse(_ s: String) -> DateComponents? {
        let parts = s.split(whereSeparator: { "-T:".contains($0) }).compactMap { Int($0) }
        guard parts.count == 5 else { return nil }
        return DateComponents(year: parts[0], month: parts[1], day: parts[2], hour: parts[3], minute: parts[4])
    }
}

/// Inserts text at the insertion point of the app's focused text element (AXSelectedText), as typing would, but
/// in one write. Never into a secure field.
enum TextInsert {
    static func focused(pid: pid_t) -> AXUIElement? {
        let app = AXUIElementCreateApplication(pid)
        var v: CFTypeRef?
        guard AXUIElementCopyAttributeValue(app, kAXFocusedUIElementAttribute as CFString, &v) == .success,
            let v, CFGetTypeID(v) == AXUIElementGetTypeID()
        else { return nil }
        return (v as! AXUIElement)
    }

    static func value(_ el: AXUIElement) -> String? {
        var v: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, kAXValueAttribute as CFString, &v) == .success else { return nil }
        return v as? String
    }

    static func insert(_ text: String, pid: pid_t) throws -> String {
        guard let el = focused(pid: pid) else { throw ActFailure(.notFound, "no text field has the focus") }
        if ActionExecutor.isSecure(el) {
            throw ActFailure(.handoffRequiredSecureField, "the focused element is a secure text field")
        }
        var settable = DarwinBoolean(false)
        guard AXUIElementIsAttributeSettable(el, kAXSelectedTextAttribute as CFString, &settable) == .success,
            settable.boolValue
        else { throw ActFailure(.notFound, "the focused element doesn't take text") }
        let err = AXUIElementSetAttributeValue(el, kAXSelectedTextAttribute as CFString, text as CFString)
        guard err == .success else { throw ActFailure(.failed, "inserting text failed (AXError \(err.rawValue))") }
        return value(el) ?? ""
    }
}

/// A message draft as the messaging app's own URL (ADR-0027): the app opens the chat with the text in its composer.
/// Nothing is sent: sending is a separate, high-risk step the user confirms.
public enum MessageURL {
    public static func make(app: String?, handle: String?, text: String?) -> URL? {
        guard let handle, !handle.isEmpty, let text, !text.isEmpty else { return nil }
        var c = URLComponents()
        switch app {
        case "net.whatsapp.WhatsApp":
            let digits = handle.filter(\.isNumber)
            guard digits.count >= 8 else { return nil }  // WhatsApp needs a phone number with its country code
            c.scheme = "whatsapp"
            c.host = "send"
            c.queryItems = [URLQueryItem(name: "phone", value: digits), URLQueryItem(name: "text", value: text)]
        case "com.apple.MobileSMS":
            c.scheme = "sms"
            c.path = handle.contains("@") ? handle : handle.filter { $0.isNumber || $0 == "+" }
            c.queryItems = [URLQueryItem(name: "body", value: text)]
        default:
            return nil
        }
        return c.url
    }
}

extension ActionExecutor {
    static let documentApps: [String: String] = [
        "com.microsoft.Word": "word", "com.microsoft.Excel": "excel", "com.apple.iWork.Pages": "pages",
        "com.apple.iWork.Keynote": "keynote",
    ]

    /// `adapter` actions (ADR-0026): `value` = the VoxScript op, `script` = its args as JSON. Admitted by the guard
    /// like every action before this runs.
    func adapter(_ action: Action) async throws -> (String, String?) {
        guard let opName = action.value, let op = VoxOp(rawValue: opName) else {
            throw ActFailure(.unsupported, "adapter needs an op")
        }
        let args = try action.script.map { try JSONDecoder().decode(VoxArgs.self, from: Data($0.utf8)) }
        switch op {
        case .notesCreate:
            guard let text = args?.text, !text.isEmpty else { throw ActFailure(.failed, "notes.create needs text") }
            let id = try await MainActor.run {
                try ScriptLibrary.shared.call("notes", "make_note", [NotesHTML.body(text)])
            }
            guard !id.isEmpty else { throw ActFailure(.failed, "Notes returned no note") }
            return ("applescript:notes", id)
        case .textInsert:
            guard let text = args?.text, !text.isEmpty else { throw ActFailure(.failed, "text.insert needs text") }
            // TextEdit with no document: a new one with the text. Otherwise, like any app, at the cursor of the
            // focused document (never rewriting a whole document; S23 gate review).
            if action.bundleID == "com.apple.TextEdit" {
                let count = try await MainActor.run { try ScriptLibrary.shared.call("textedit", "doc_count") }
                if count == "0" {
                    let all = try await MainActor.run { try ScriptLibrary.shared.call("textedit", "new_doc", [text]) }
                    return ("applescript:textedit_new", all)
                }
            }
            let pid = try targetPID(for: action)
            return ("ax_selected_text", try TextInsert.insert(text, pid: pid))
        case .mailDraft:
            let id = try await MainActor.run {
                try ScriptLibrary.shared.call(
                    "mail", "make_draft", [args?.to ?? "", args?.subject ?? "", args?.text ?? ""])
            }
            return ("applescript:mail", id)
        case .mediaPlay, .mediaPause:
            let lib = action.bundleID == "com.spotify.client" ? "spotify" : "music"
            let state = try await MainActor.run {
                try ScriptLibrary.shared.call(lib, op == .mediaPlay ? "play_it" : "pause_it")
            }
            return ("applescript:\(lib)", state)
        case .remindersCreate:
            guard let title = args?.title, !title.isEmpty else { throw ActFailure(.failed, "reminder needs a title") }
            let due = args?.due.flatMap(LocalTime.parse)
            let id = try await EventKitAdapter.shared.createReminder(title: title, due: due)
            return ("eventkit:reminder", id)
        case .calendarCreate:
            guard let title = args?.title, let s = args?.start.flatMap(LocalTime.parse),
                let start = Calendar.current.date(from: s)
            else { throw ActFailure(.failed, "calendar.create needs a title and a start") }
            let id = try await EventKitAdapter.shared.createEvent(
                title: title, start: start, minutes: args?.durationMin ?? 60)
            return ("eventkit:event", id)
        case .folderOpen:
            guard let path = args?.path else { throw ActFailure(.failed, "folder.open needs a path") }
            var isDir: ObjCBool = false
            guard FileManager.default.fileExists(atPath: path, isDirectory: &isDir), isDir.boolValue else {
                throw ActFailure(.notFound, "no folder at \(path)")
            }
            let ok = await MainActor.run { NSWorkspace.shared.open(URL(fileURLWithPath: path, isDirectory: true)) }
            guard ok else { throw ActFailure(.failed, "Finder did not open \(path)") }
            return ("workspace_open_folder", path)
        case .documentCreate:
            guard let lib = Self.documentApps[action.bundleID ?? ""] else {
                throw ActFailure(.unsupported, "no document adapter for \(action.bundleID ?? "?")")
            }
            let name = try await MainActor.run { try ScriptLibrary.shared.call(lib, "new_doc", [args?.text ?? ""]) }
            guard !name.isEmpty else { throw ActFailure(.failed, "the app made no document") }
            return ("applescript:\(lib)", name)
        case .settingsOpen:
            guard let pane = args?.pane, pane.range(of: "^[A-Za-z0-9.-]+$", options: .regularExpression) != nil,
                let url = URL(string: "x-apple.systempreferences:" + pane)
            else { throw ActFailure(.failed, "settings.open needs a pane id") }
            let ok = await MainActor.run { NSWorkspace.shared.open(url) }
            guard ok else { throw ActFailure(.failed, "System Settings did not open \(pane)") }
            return ("workspace_settings_url", pane)
        case .messageDraft where args?.handle == nil && action.bundleID == "net.whatsapp.WhatsApp":
            // By chat title in WhatsApp's own list (no number from Contacts).
            guard let name = args?.to, let text = args?.text, !text.isEmpty else {
                throw ActFailure(.failed, "message.draft needs a chat name and text")
            }
            let pid = try targetPID(for: action)
            _ = await MainActor.run { AppInstances.user("net.whatsapp.WhatsApp").first?.activate() }
            try WhatsAppChat.open(name, pid: pid)
            let want = WhatsAppChat.key(name)
            guard await FastExecutor.axWait(pid: pid, timeout: .seconds(3), { WhatsAppChat.openChat(pid: pid) == want })
            else { throw ActFailure(.failed, "the chat \(name) did not open") }
            // No paste fallback: when the box can't take focus, ⌘V would land elsewhere (S23b).
            return ("ax_whatsapp_chat", try WhatsAppChat.type(text, pid: pid))
        case .messageDraft:
            guard let url = MessageURL.make(app: action.bundleID, handle: args?.handle, text: args?.text) else {
                throw ActFailure(.failed, "message.draft needs a recipient and text")
            }
            let ok = await MainActor.run { NSWorkspace.shared.open(url) }
            guard ok else { throw ActFailure(.failed, "the app did not open the draft") }
            return ("url_draft", args?.handle)
        default:
            throw ActFailure(.unsupported, "\(op.rawValue) is not an adapter op")
        }
    }
}

/// Contacts for message drafts (ADR-0027): a spoken name → the matching people's phones and emails. Read on the Mac
/// only; never sent to the cloud on the fast path.
enum ContactsLookup {
    static func find(_ name: String) async throws -> [ContactMatch] {
        let store = CNContactStore()
        switch CNContactStore.authorizationStatus(for: .contacts) {
        case .authorized, .limited: break
        case .notDetermined:
            guard try await store.requestAccess(for: .contacts) else {
                throw ActFailure(.permissionMissing, "access to Contacts was not given")
            }
        default:
            throw ActFailure(.permissionMissing, "VoxOS has no access to Contacts")
        }
        let keys: [CNKeyDescriptor] = [
            CNContactGivenNameKey as CNKeyDescriptor, CNContactFamilyNameKey as CNKeyDescriptor,
            CNContactNicknameKey as CNKeyDescriptor, CNContactPhoneNumbersKey as CNKeyDescriptor,
            CNContactEmailAddressesKey as CNKeyDescriptor,
        ]
        let people = try store.unifiedContacts(
            matching: CNContact.predicateForContacts(matchingName: name), keysToFetch: keys)
        let want = name.lowercased()
        var out: [ContactMatch] = []
        for c in people {
            let full = [c.givenName, c.familyName].filter { !$0.isEmpty }.joined(separator: " ")
            // The whole spoken name must be the person's name, first name or nickname (not a substring).
            guard [full, c.givenName, c.nickname, c.familyName].contains(where: { $0.lowercased() == want }) else {
                continue
            }
            for p in c.phoneNumbers {
                guard let digits = phoneDigits(p.value.stringValue) else { continue }
                out.append(ContactMatch(name: full, handle: digits, label: label(p.label)))
            }
            for e in c.emailAddresses {
                out.append(ContactMatch(name: full, handle: e.value as String, label: label(e.label)))
            }
        }
        return out
    }

    static func label(_ raw: String?) -> String {
        raw.map { CNLabeledValue<NSString>.localizedString(forLabel: $0) } ?? ""
    }

    /// Digits with the country code. A number without one is completed only for the user's own region when it is
    /// unambiguous (India: 10 digits, or 0 + 10); otherwise nil (not a guess).
    static func phoneDigits(_ s: String, region: String? = Locale.current.region?.identifier) -> String? {
        let digits = s.filter(\.isNumber)
        if s.trimmingCharacters(in: .whitespaces).hasPrefix("+") { return digits.count >= 8 ? digits : nil }
        if digits.hasPrefix("00"), digits.count >= 10 { return String(digits.dropFirst(2)) }
        if region == "IN" {
            if digits.count == 10 { return "91" + digits }
            if digits.count == 11, digits.hasPrefix("0") { return "91" + digits.dropFirst() }
            if digits.count == 12, digits.hasPrefix("91") { return digits }
        }
        return nil
    }
}

/// WhatsApp by chat title (ADR-0027 §6): when Contacts has no number for the name, the chat in WhatsApp's own list
/// whose title is exactly the spoken name ("my notes" = "My notes (You)") is opened through AX, and the draft text is
/// put in its message box. Enter is never pressed. Only chats visible in the list are found (else the planner).
enum WhatsAppChat {
    static let headerID = "NavigationBar_HeaderViewButton"
    static let composerID = "ChatBar_ComposerTextView"

    /// "‎My notes (You)" → "my notes": no direction marks, no "(You)", case and spaces folded.
    static func key(_ s: String) -> String {
        let cleaned = s.replacingOccurrences(of: "\u{200E}", with: "").replacingOccurrences(of: "\u{200F}", with: "")
            .replacingOccurrences(of: "\\(\\s*you\\s*\\)", with: "", options: [.regularExpression, .caseInsensitive])
        return cleaned.lowercased().components(separatedBy: .whitespacesAndNewlines).filter { !$0.isEmpty }
            .joined(separator: " ")
    }

    static func attr(_ e: AXUIElement, _ name: String) -> String? {
        var v: CFTypeRef?
        guard AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success else { return nil }
        return v as? String
    }

    static func children(_ e: AXUIElement) -> [AXUIElement] {
        var v: CFTypeRef?
        guard AXUIElementCopyAttributeValue(e, kAXChildrenAttribute as CFString, &v) == .success else { return [] }
        return (v as? [AXUIElement]) ?? []
    }

    static func walk(_ e: AXUIElement, depth: Int = 0, into out: inout [AXUIElement]) {
        out.append(e)
        guard depth < 30, out.count < 3000 else { return }
        for c in children(e) { walk(c, depth: depth + 1, into: &out) }
    }

    static func window(pid: pid_t) -> AXUIElement? {
        let app = AXUIElementCreateApplication(pid)
        var v: CFTypeRef?
        for a in [kAXFocusedWindowAttribute, kAXMainWindowAttribute] {
            if AXUIElementCopyAttributeValue(app, a as CFString, &v) == .success, let v,
                CFGetTypeID(v) == AXUIElementGetTypeID()
            {
                return (v as! AXUIElement)
            }
        }
        return nil
    }

    /// The title of the chat that is open (its header), as a key.
    static func openChat(pid: pid_t) -> String? {
        guard let w = window(pid: pid) else { return nil }
        var all: [AXUIElement] = []
        walk(w, into: &all)
        guard let h = all.first(where: { attr($0, kAXIdentifierAttribute) == headerID }) else { return nil }
        return [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute].compactMap { attr(h, $0) }
            .map(key).first { !$0.isEmpty }
    }

    static func composer(pid: pid_t) -> AXUIElement? {
        guard let w = window(pid: pid) else { return nil }
        var all: [AXUIElement] = []
        walk(w, into: &all)
        return all.first { attr($0, kAXIdentifierAttribute) == composerID }
    }

    /// Opens the chat titled `name` (exactly one row; two → refused) unless it is already open.
    static func open(_ name: String, pid: pid_t) throws {
        let want = key(name)
        if openChat(pid: pid) == want { return }
        guard let w = window(pid: pid) else { throw ActFailure(.notFound, "WhatsApp has no window") }
        var all: [AXUIElement] = []
        walk(w, into: &all)
        // Chat-list rows only: they carry the list's own actions (Archive / Pin / Unpin), which message bubbles
        // and other text don't (S23b gate review). The row's label starts with the chat title, before the first ",".
        let rows = all.filter { e in
            guard attr(e, kAXIdentifierAttribute) != headerID, isChatRow(e) else { return false }
            return [kAXTitleAttribute, kAXDescriptionAttribute].compactMap { attr(e, $0) }
                .contains { key($0) == want || key($0.components(separatedBy: ",").first ?? "") == want }
        }
        guard !rows.isEmpty else { throw ActFailure(.notFound, "no chat named \(name) in WhatsApp's list") }
        guard rows.count == 1 else { throw ActFailure(.failed, "\(rows.count) chats are named \(name): say which one") }
        try AXActions.perform(rows[0], kAXPressAction)
    }

    static func isChatRow(_ e: AXUIElement) -> Bool {
        var names: CFArray?
        guard AXUIElementCopyActionNames(e, &names) == .success, let list = names as? [String] else { return false }
        return list.contains { $0.contains("Archive") || $0.contains("Unarchive") }
    }

    /// Puts the text in the open chat's message box (at the cursor). Never presses Enter.
    static func type(_ text: String, pid: pid_t) throws -> String {
        guard let box = composer(pid: pid) else { throw ActFailure(.notFound, "no message box in WhatsApp") }
        AXUIElementSetAttributeValue(box, kAXFocusedAttribute as CFString, kCFBooleanTrue)
        if ActionExecutor.isSecure(box) { throw ActFailure(.handoffRequiredSecureField, "secure field") }
        // WhatsApp's box ignores AXSelectedText writes (they report success) but takes its whole value (S23b):
        // what was already there stays, the text is added after it.
        let before = attr(box, kAXValueAttribute) ?? ""
        let joined = before.isEmpty ? text : before + (before.hasSuffix(" ") ? "" : " ") + text
        let err = AXUIElementSetAttributeValue(box, kAXValueAttribute as CFString, joined as CFString)
        guard err == .success else {
            throw ActFailure(.failed, "typing into the message box failed (AXError \(err.rawValue))")
        }
        // Exactly what was there plus the draft: a write that was ignored can't pass because the box already held
        // the same words (S23b gate review).
        let after = attr(box, kAXValueAttribute) ?? ""
        guard after == joined else { throw ActFailure(.failed, "the message box did not take the text") }
        return after
    }
}
