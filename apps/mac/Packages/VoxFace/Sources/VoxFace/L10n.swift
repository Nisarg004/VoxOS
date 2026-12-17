import Foundation

/// VoxOS's own UI strings in English and Hindi (PRD §14: UI in English and Hindi, Devanagari). The interface
/// language is a Settings choice (default English); spoken replies follow the user's language separately.
/// One table, checked by a test: every key has both languages and the Hindi is in Devanagari.
public enum UILanguage: String, CaseIterable, Sendable {
    case en
    case hi

    public var label: String { self == .en ? "English" : "हिन्दी" }
}

public enum L10n {
    public static let defaultsKey = "ui.language"

    public static var language: UILanguage {
        get { UILanguage(rawValue: UserDefaults.standard.string(forKey: defaultsKey) ?? "") ?? .en }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: defaultsKey) }
    }

    /// The string for `key` in the current language (English if a key is missing; tests keep none missing).
    public static func t(_ key: String, _ lang: UILanguage = language) -> String {
        guard let pair = table[key] else { return key }
        return lang == .hi ? pair.1 : pair.0
    }

    /// `t` with `%@` / `%d` arguments.
    public static func f(_ key: String, _ args: any CVarArg...) -> String {
        String(format: t(key), arguments: args)
    }

    public static let table: [String: (String, String)] = [
        // Trust cards
        "card.waiting": ("Waiting for you", "आपका इंतज़ार है"),
        "card.heard_right": ("Did I hear that right?", "क्या मैंने सही सुना?"),
        "card.yes": ("Yes, do it", "हाँ, कर दो"),
        "card.trying_skill": ("Trying the new skill", "नई स्किल आज़मा रहे हैं"),
        "card.yes_step": ("Yes, this step", "हाँ, यह स्टेप"),
        "card.batch": ("Check the columns before I start", "शुरू करने से पहले कॉलम देख लीजिए"),
        "card.yes_batch": ("Yes, run every row", "हाँ, सारी पंक्तियाँ चलाओ"),
        "card.yes_all": ("Yes, do all of it", "हाँ, सब कर दो"),
        "card.cancel": ("Cancel", "रद्द करें"),
        "card.say_yes_no": ("Or say “haan” or “nahi”.", "या बोलिए “हाँ” या “नहीं”।"),
        "card.read_aloud": ("Read aloud", "पढ़कर सुनाया"),
        "card.cancels_in": ("Cancels in %d s", "%d से. में रद्द"),
        "card.which": ("Which one?", "कौन-सा?"),
        "card.say_number": ("Or say “pehla”, “doosra”…", "या बोलिए “पहला”, “दूसरा”…"),
        "card.option": ("Option %d", "विकल्प %d"),
        "card.handoff_done": ("Done, continue", "हो गया, आगे बढ़ो"),
        "card.handoff_saved": (
            "VoxOS saved its place and won't touch the screen until you're done.",
            "VoxOS ने अपनी जगह सहेज ली है और आपके पूरा करने तक स्क्रीन नहीं छुएगा।"
        ),
        "card.say_done": ("Or say “ho gaya”.", "या बोलिए “हो गया”।"),
        "card.done": ("Done · verified", "हो गया · जाँचा गया"),
        "card.paused": ("Paused", "रुका हुआ"),
        "card.cancelled": ("Cancelled", "रद्द"),
        "card.stopped": ("Stopped", "रोका गया"),
        "card.verified_n": ("%d verified", "%d जाँचे गए"),
        "card.failed_n": ("%d failed", "%d विफल"),
        "card.dismiss": ("Dismiss", "बंद करें"),
        "handoff.otp": ("Enter the OTP yourself", "OTP खुद डालिए"),
        "handoff.captcha": ("Solve the CAPTCHA yourself", "CAPTCHA खुद हल कीजिए"),
        "handoff.secure_field": ("Type the password yourself", "पासवर्ड खुद टाइप कीजिए"),
        "handoff.login": ("Log in yourself", "खुद लॉग इन कीजिए"),
        "handoff.other": ("Over to you", "अब आपकी बारी"),
        // Mission Control
        "mc.planning": ("Planning", "योजना बन रही है"),
        "mc.running": ("Running", "चल रहा है"),
        "mc.step_of": ("Step %d of %d", "चरण %d / %d"),
        "mc.needs_you": ("Needs you", "आपकी ज़रूरत है"),
        "mc.paused": ("Paused", "रुका हुआ"),
        "mc.done": ("Done · verified", "हो गया · जाँचा गया"),
        "mc.stopped": ("Stopped", "रोका गया"),
        "mc.cancelled": ("Cancelled", "रद्द"),
        "mc.pause": ("Pause", "रोकें"),
        "mc.stop": ("Stop (ruko)", "बंद (रुको)"),
        "mc.stop_short": ("Stop", "बंद"),
        "mc.resume": ("Resume", "फिर शुरू"),
        "mc.reading": ("Reading the screen and making a plan…", "स्क्रीन पढ़कर योजना बना रहा हूँ…"),
        "mc.no_steps": ("No steps.", "कोई चरण नहीं।"),
        "mc.of": ("%d of %d", "%d / %d"),
        "mc.need_you_n": ("%d need you", "%d को आपकी ज़रूरत"),
        "mc.failed_n": ("%d failed", "%d विफल"),
        "mc.trace": ("Trace %@", "ट्रेस %@"),
        "mc.expand": ("Expand Mission Control", "मिशन कंट्रोल खोलें"),
        "mc.collapse": ("Collapse Mission Control", "मिशन कंट्रोल छोटा करें"),
        "step.verified": ("Verified", "जाँचा गया"),
        "step.now": ("Now", "अभी"),
        "step.next": ("Next", "आगे"),
        "step.failed": ("Failed", "विफल"),
        "step.skipped": ("Skipped", "छोड़ा गया"),
        "step.waiting": ("Waiting for you", "आपका इंतज़ार"),
        // Voice bar
        "voice.listening": ("Listening…", "सुन रहा हूँ…"),
        "voice.stop_hint": ("Esc or say “ruko” to stop", "रोकने के लिए Esc या बोलिए “रुको”"),
        "voice.release": ("Release to send", "भेजने के लिए छोड़िए"),
        // Console
        "console.home": ("Home", "होम"),
        "console.runs": ("Runs", "रन"),
        "console.skills": ("Skills", "स्किल्स"),
        "console.needs_you": ("Needs you", "आपकी ज़रूरत"),
        "console.memory": ("Memory", "मेमोरी"),
        "console.settings": ("Settings", "सेटिंग्स"),
        "home.hint": ("Hold ⌥ Space and speak", "⌥ Space दबाकर बोलिए"),
        "home.type": ("Or type a command", "या कमांड टाइप कीजिए"),
        "home.run": ("Run", "चलाएँ"),
        "home.acts_in": ("Acts in", "यहाँ करेगा"),
        "home.week_runs": ("Runs this week", "इस हफ़्ते के रन"),
        "home.success": ("Verified success rate", "जाँची गई सफलता दर"),
        "home.median": ("Median time (done)", "औसत समय (पूरे)"),
        "home.hours_saved": ("Hours saved", "बचाए गए घंटे"),
        "home.not_measured": ("Not measured yet", "अभी मापा नहीं गया"),
        "home.recent": ("Recent runs", "हाल के रन"),
        "home.no_runs": ("No runs yet. Hold ⌥ Space and say what to do.", "अभी कोई रन नहीं। ⌥ Space दबाकर बोलिए क्या करना है।"),
        "runs.detail_hint": ("Select a run to see its steps.", "चरण देखने के लिए कोई रन चुनिए।"),
        "runs.replay": ("Replay", "रीप्ले"),
        "runs.not_recorded": (
            "Not recorded. Turn on Settings > Privacy & data > Record runs to replay future runs.",
            "रिकॉर्ड नहीं हुआ। आगे के रन रीप्ले करने के लिए सेटिंग्स > प्राइवेसी और डेटा > रन रिकॉर्ड करें चालू कीजिए।"
        ),
        "runs.recording_intact": ("Recording matches the audit log.", "रिकॉर्डिंग ऑडिट लॉग से मेल खाती है।"),
        "runs.recording_changed": (
            "This recording was changed after it was recorded.", "यह रिकॉर्डिंग बनने के बाद बदली गई है।"
        ),
        "runs.gap.secure_input": (
            "Not recorded: a password field had focus.", "रिकॉर्ड नहीं हुआ: पासवर्ड फ़ील्ड चुना हुआ था।"
        ),
        "runs.gap.handoff": (
            "Not recorded: you were finishing a step yourself.", "रिकॉर्ड नहीं हुआ: आप खुद एक चरण पूरा कर रहे थे।"
        ),
        "runs.gap.paused": ("Not recorded here.", "यहाँ रिकॉर्ड नहीं हुआ।"),
        "runs.seek_hint": ("Plays the recording from this moment.", "इस पल से रिकॉर्डिंग चलाता है।"),
        "runs.steps": ("What was done", "क्या किया गया"),
        "runs.notes": ("Notes", "नोट्स"),
        "runs.usage": ("Usage", "उपयोग"),
        "skills.empty": (
            "No skills yet. Choose Teach in the menu bar, show VoxOS a task, and say \u{201C}done\u{201D}.",
            "अभी कोई स्किल नहीं। मेन्यू बार में सिखाएँ चुनें, VoxOS को काम करके दिखाएँ, फिर \u{201C}हो गया\u{201D} बोलें।"
        ),
        "teach.recording": ("Teaching · %@ · %d:%02d", "सिखा रहे हैं · %@ · %d:%02d"),
        "teach.done": ("Done", "हो गया"),
        "teach.cancel": ("Cancel", "रद्द करें"),
        "review.window": ("New skill", "नई स्किल"),
        "review.heading": ("Check the steps", "स्टेप्स जाँचें"),
        "review.name": ("Skill name", "स्किल का नाम"),
        "review.app": ("In %@", "%@ में"),
        "review.params": ("Values that change each time", "हर बार बदलने वाली वैल्यू"),
        "review.param_fixed": ("Always use \u{201C}%2$@\u{201D} for %1$@", "%1$@ के लिए हमेशा \u{201C}%2$@\u{201D}"),
        "review.risky": ("Asks first", "पहले पूछेगा"),
        "review.mark_risky": ("Ask me before this step", "इस स्टेप से पहले पूछें"),
        "review.unmark_risky": ("Don't ask before this step", "इस स्टेप से पहले न पूछें"),
        "review.delete": ("Delete step", "स्टेप हटाएँ"),
        "review.restore": ("Keep step", "स्टेप रखें"),
        "review.step": ("Step %d", "स्टेप %d"),
        "review.step_menu": ("Options for step %d", "स्टेप %d के विकल्प"),
        "review.discard": ("Discard", "हटा दें"),
        "review.save": ("Save and try once", "सेव करें और एक बार आज़माएँ"),
        "memory.empty": (
            "Nothing remembered yet. When VoxOS asks which person you mean and you pick one twice, it remembers.",
            "अभी कुछ याद नहीं है। जब VoxOS पूछे कि आपका मतलब किससे है और आप दो बार एक ही चुनें, तो वह याद रखता है।"
        ),
        "memory.learned": ("What your words mean", "आपके शब्दों का मतलब"),
        "memory.entities": ("People, clients and apps", "लोग, क्लाइंट और ऐप"),
        "memory.picks": ("picked %d times", "%d बार चुना"),
        "memory.learning": ("not yet learned", "अभी सीखा नहीं"),
        "memory.forget": ("Forget", "भूल जाएँ"),
        "memory.forget_hint": (
            "Deletes it from this Mac for good.", "इसे इस Mac से हमेशा के लिए हटा देता है।"
        ),
        "memory.learned_from_choice": ("learned from your choices", "आपकी पसंद से सीखा"),
        "inbox.empty": ("Nothing needs you right now.", "अभी आपकी ज़रूरत नहीं है।"),
        "inbox.open": ("Open questions", "खुले सवाल"),
        "inbox.paused": ("Paused runs", "रुके हुए रन"),
        "status.done": ("Done", "पूरा"),
        "status.failed": ("Stopped", "रोका गया"),
        "status.cancelled": ("Cancelled", "रद्द"),
        "status.paused": ("Paused", "रुका"),
        "status.waiting_user": ("Needs you", "आपकी ज़रूरत"),
        "status.running": ("Running", "चल रहा"),
        "status.planning": ("Planning", "योजना"),
        "status.verified": ("Verified", "पुष्टि हुई"),
        "status.approved": ("Approved", "मंज़ूर"),
        "status.declined": ("Declined", "नामंज़ूर"),
        "status.parked": ("Needs you", "आपकी ज़रूरत"),
        "status.waiting": ("Waiting", "इंतज़ार"),
        "status.handoff": ("Your turn", "आपकी बारी"),
        "status.pending": ("Pending", "बाकी"),
        // Settings
        "settings.app": ("This Mac", "यह Mac"),
        "settings.ui_language": ("Interface language", "इंटरफ़ेस की भाषा"),
        "settings.show_idle_pulse": ("Show the Pulse when idle", "खाली समय में भी पल्स दिखाएँ"),
        "settings.hide_capture": (
            "Hide VoxOS overlays during screen sharing", "स्क्रीन शेयर के समय VoxOS ओवरले छिपाएँ"
        ),
        "settings.restart": ("Takes effect after the brain restarts", "ब्रेन रीस्टार्ट के बाद लागू होगा"),
        "settings.read_only": ("read-only", "सिर्फ़ पढ़ने के लिए"),
        "settings.advanced": ("Show advanced settings", "एडवांस्ड सेटिंग्स दिखाएँ"),
        "settings.providers": ("Providers", "प्रोवाइडर"),
        "settings.check": ("Check now", "अभी जाँचें"),
        "settings.key_saved": ("Saved to the Keychain", "कीचेन में सहेजा गया"),
        "settings.key_saved_later": (
            "Saved to the Keychain. A task is running: restart the brain below when it ends to use the key.",
            "कीचेन में सहेजा गया। अभी एक काम चल रहा है: उसके बाद नीचे से ब्रेन रीस्टार्ट करें।"
        ),
        "settings.permissions": ("Permissions", "अनुमतियाँ"),
        "settings.brain": ("Brain process", "ब्रेन प्रोसेस"),
        "settings.hotkeys": ("Hotkeys", "हॉटकीज़"),
        "settings.ptt": ("Push to talk", "बोलने के लिए दबाएँ"),
        "settings.kill": ("Stop everything", "सब रोकें"),
        "settings.data": ("Data on this Mac", "इस Mac पर डेटा"),
        "settings.open_folder": ("Show in Finder", "Finder में दिखाएँ"),
        "privacy.policy": ("Per-app risk policy", "हर ऐप की जोखिम नीति"),
        "privacy.policy_file": ("Edit in", "यहाँ बदलें"),
        "privacy.audit_chain": ("Audit log chain", "ऑडिट लॉग चेन"),
        "privacy.audit_ok": ("Verified", "जाँचा गया"),
        "privacy.audit_broken": ("Broken", "टूटी हुई"),
        "privacy.kept_days": ("kept %d days", "%d दिन रखा जाता है"),
        "privacy.kept_until_deleted": ("kept until deleted", "मिटाने तक रखा जाता है"),
        "privacy.delete_all": ("Delete all local data…", "सारा लोकल डेटा मिटाएँ…"),
        "privacy.delete_confirm_title": ("Delete all local data?", "सारा लोकल डेटा मिटाएँ?"),
        "privacy.delete_confirm_body": (
            "Task history, decision and audit logs, taught skills, batch checkpoints, recordings, logs and the VoxOS Chrome profile are deleted. Settings and API keys are kept. This can't be undone.",
            "टास्क इतिहास, निर्णय और ऑडिट लॉग, सिखाए गए स्किल, बैच चेकपॉइंट, रिकॉर्डिंग, लॉग और VoxOS Chrome प्रोफ़ाइल मिट जाएँगे। सेटिंग्स और API कुंजियाँ रहेंगी। यह वापस नहीं होगा।"
        ),
        "privacy.deleted": ("Deleted items", "मिटाए गए आइटम"),
        "settings.restart_brain": ("Restart brain", "ब्रेन रीस्टार्ट करें"),
        // Onboarding
        "onb.title": ("Set up VoxOS", "VoxOS सेट अप करें"),
        "onb.next": ("Continue", "आगे"),
        "onb.back": ("Back", "पीछे"),
        "onb.skip": ("Skip", "छोड़ें"),
        "onb.finish": ("Start using VoxOS", "VoxOS चलाना शुरू करें"),
        "onb.welcome.title": ("Speak. It acts.", "बोलिए। ये कर देगा।"),
        "onb.welcome.1": (
            "Say what you want done, in Hindi, English or Hinglish.",
            "जो करवाना है, हिंदी, अंग्रेज़ी या हिंग्लिश में बोलिए।"
        ),
        "onb.welcome.2": (
            "VoxOS shows you each target before it acts, and checks every step on the screen.",
            "VoxOS हर काम से पहले लक्ष्य दिखाता है और हर चरण स्क्रीन पर जाँचता है।"
        ),
        "onb.welcome.3": (
            "It asks before anything risky, and OTPs and passwords stay with you.",
            "जोखिम वाले काम से पहले पूछता है, और OTP व पासवर्ड आपके पास ही रहते हैं।"
        ),
        "onb.brain.title": ("Choose the brain", "ब्रेन चुनिए"),
        "onb.brain.hybrid": ("Hybrid (recommended)", "हाइब्रिड (सुझाया गया)"),
        "onb.brain.hybrid_help": (
            "Plans in the cloud; quick decisions run on this Mac, with a cloud second opinion.",
            "योजना क्लाउड में; छोटे फ़ैसले इसी Mac पर, क्लाउड की दूसरी राय के साथ।"
        ),
        "onb.brain.cloud": ("Cloud", "क्लाउड"),
        "onb.brain.cloud_help": ("Every component in the cloud.", "हर हिस्सा क्लाउड में।"),
        "onb.brain.local": ("Local-only — not available", "सिर्फ़ लोकल — उपलब्ध नहीं"),
        "onb.brain.local_help": (
            "VoxOS v1 needs the cloud planner (ADR-0007).", "VoxOS v1 को क्लाउड प्लानर चाहिए (ADR-0007)।"
        ),
        "onb.brain.privacy": (
            "Prompts go to the cloud with personal details replaced by placeholders; providers that train on prompts are excluded.",
            "प्रॉम्प्ट क्लाउड पर जाते हैं, निजी जानकारी की जगह प्लेसहोल्डर के साथ; प्रॉम्प्ट पर ट्रेनिंग करने वाले प्रोवाइडर बाहर रखे जाते हैं।"
        ),
        "onb.hw": ("This Mac", "यह Mac"),
        "onb.hw.ok": ("Supported", "समर्थित"),
        "onb.hw.no": (
            "Not supported (VoxOS needs Apple silicon and macOS 14)", "समर्थित नहीं (VoxOS को Apple silicon और macOS 14 चाहिए)"
        ),
        "onb.perm.title": ("Permissions", "अनुमतियाँ"),
        "onb.perm.help": (
            "Accessibility lets VoxOS read and press buttons. The microphone hears you only while you hold the hotkey or a run is listening for “ruko”. Screen Recording is only for apps that hide their buttons (later).",
            "एक्सेसिबिलिटी से VoxOS बटन पढ़ और दबा पाता है। माइक्रोफ़ोन तभी सुनता है जब आप हॉटकी दबाएँ या रन “रुको” के लिए सुन रहा हो। स्क्रीन रिकॉर्डिंग सिर्फ़ उन ऐप्स के लिए है जो बटन छिपाते हैं (बाद में)।"
        ),
        "onb.prov.title": ("Connect the providers", "प्रोवाइडर जोड़िए"),
        "onb.prov.help": (
            "Keys are stored in the macOS Keychain (or the repo's .env for development). They are never logged.",
            "कीज़ macOS कीचेन में (या डेवलपमेंट के लिए .env में) रहती हैं। इन्हें कभी लॉग नहीं किया जाता।"
        ),
        "onb.prov.openrouter": ("OpenRouter key (planner, second opinion)", "OpenRouter की (प्लानर, दूसरी राय)"),
        "onb.prov.sarvam": ("Sarvam key (speech)", "Sarvam की (आवाज़)"),
        "onb.prov.save": ("Save", "सहेजें"),
        "onb.voice.title": ("Your voice", "आपकी आवाज़"),
        "onb.voice.language": ("Language you speak", "आप कौन-सी भाषा बोलते हैं"),
        "onb.voice.hotkey": (
            "Hold ⌥ Space to talk. Esc stops any run.", "बोलने के लिए ⌥ Space दबाए रखिए। Esc हर रन रोक देता है।"
        ),
        "onb.voice.test": ("Test the microphone", "माइक्रोफ़ोन जाँचें"),
        "onb.voice.say": ("Say something; the words appear here.", "कुछ बोलिए; शब्द यहाँ दिखेंगे।"),
        "onb.browser.title": ("Browser (optional)", "ब्राउज़र (वैकल्पिक)"),
        "onb.browser.help": (
            "A separate VoxOS Chrome profile for web portals arrives with Phase 5. You can skip this step.",
            "वेब पोर्टल के लिए अलग VoxOS Chrome प्रोफ़ाइल फ़ेज़ 5 में आएगी। यह चरण छोड़ सकते हैं।"
        ),
        "onb.first.title": ("Your first command", "आपकी पहली कमांड"),
        "onb.first.help": (
            "Open an app, then hold ⌥ Space and say it — or type it here. Watch the Pulse: Ion while it plans, Ember while it acts, a green check when the step is verified.",
            "कोई ऐप खोलिए, फिर ⌥ Space दबाकर बोलिए — या यहाँ टाइप कीजिए। पल्स देखिए: योजना में आयन, काम करते समय एम्बर, चरण जाँचने पर हरा निशान।"
        ),
        "onb.first.example": ("Notes kholo aur likho: hello VoxOS", "Notes kholo aur likho: hello VoxOS"),
        // Menu
        "menu.listen": ("Start listening (or hold ⌥Space)", "सुनना शुरू करें (या ⌥Space दबाएँ)"),
        "menu.type": ("Type a command…", "कमांड टाइप करें…"),
        "menu.teach": ("Teach…", "सिखाएँ…"),
        "menu.teach_stop": ("Done teaching", "सिखाना पूरा"),
        "menu.console": ("Console…", "कंसोल…"),
        "menu.setup": ("Set up VoxOS…", "VoxOS सेट अप करें…"),
        "menu.pause": ("Pause all", "सब रोकें"),
        "menu.resume": ("Resume", "फिर शुरू"),
        "menu.stop": ("Stop", "बंद करें"),
        "menu.quit": ("Quit VoxOS", "VoxOS बंद करें"),
        "menu.mode": ("Mode", "मोड"),
        "mode.dry_run": ("Dry run — show, don't act", "ड्राई रन — दिखाएँ, करें नहीं"),
        "mode.background": (
            "Background — acts through Accessibility; a needed click puts your pointer back",
            "बैकग्राउंड — Accessibility से काम; ज़रूरी क्लिक के बाद पॉइंटर वापस अपनी जगह"
        ),
        "mode.drive": ("Drive — uses your mouse and keyboard", "ड्राइव — आपका माउस और कीबोर्ड"),
        "mode.guide": ("Guide — shows you how, never acts", "गाइड — तरीका दिखाए, खुद न करे"),
        "mode.allow_drive": ("Allow Drive mode (moves your pointer)", "ड्राइव मोड की अनुमति (पॉइंटर हिलेगा)"),
    ]
}
