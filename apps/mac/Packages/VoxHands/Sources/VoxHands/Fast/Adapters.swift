import AppKit
import ApplicationServices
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
        "music": "com.apple.Music", "spotify": "com.spotify.client",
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

extension ActionExecutor {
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
        default:
            throw ActFailure(.unsupported, "\(op.rawValue) is not an adapter op")
        }
    }
}
