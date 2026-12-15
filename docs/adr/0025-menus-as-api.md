# ADR-0025: Menus as an API (speed plan S22) — a command index from each app's menu bar, strict matching, menu commands through the guard

**Context.** SPEED_PLAN §4.3 (channel 3–4: menu commands and their shortcuts before pointing at the UI), §4.4 (T0
grammar), §7 S22 gate ("new tab in the existing window" ≤ 400 ms p50 in Chrome and Safari; `everyday_100` ≥ 90 %
via T0 + menus). Reading the real menus (S22) showed: a full read takes 100–300 ms; titles differ between apps
("New tab" / "New Tab", "Reload This Page" / "Reload Page"); items are often disabled in AX until the app is in
front; History, Recent Items, Bookmarks and Window lists hold the user's own pages, files and windows.

**Decisions.**
1. **Menu index = commands only.** The Apple menu and the submenus Recent Items / Open Recent / Recently Closed /
   Services are skipped; in History, Bookmarks and Window only items with a keyboard shortcut are kept (Back,
   Reopen Closed Tab, Show Next Tab). The index never leaves the Mac. Cached per bundle + version (10 minutes),
   refreshed on a miss, and read in the background when an app comes to the front.
2. **Strict matching.** A spoken command is a menu command only when a phrase pattern (EN / Hinglish / Devanagari)
   of an intent covers the whole clause (new/close/reopen/next/previous tab, new/close window, minimise, full
   screen, undo, redo, cut, copy, paste, select all, save, print, find, reload, zoom, back, forward, new
   note/folder/document) and the app has a matching item (candidate titles in order; Undo/Redo by prefix); or when
   the clause is exactly one of the app's menu titles (two words or more, or a known one-word title). A tabbed
   app's ⌘W item stands for "close tab" when it is named for the window (Chrome with one tab). Otherwise the
   command passes to the brain. The app is the one named ("Chrome mein …", "… in Safari"), the one a previous
   clause opened, or the one in front.
3. **Risk.** Items whose title has a risky word (delete, send, erase, empty trash, log out, quit, …) are never run
   by the fast path: they pass to the brain, which asks first. Closing a tab or window is medium: 250 ms preview
   before acting, as for quit (ADR-0024).
4. **Execution (`menu.invoke`, action `menu_command`).** The app is brought to the front if it isn't, the item is
   re-found live by its path, pressed (AXPress) through the guard; if AX reports it disabled or the press fails,
   the item's own shortcut is sent to that app's pid (never to whatever is frontmost).
5. **Verification by events.** One AX observer per app is kept for the session (adding and removing 13
   notifications per action cost ~100–300 ms); a menu command is verified by the first AX change notification
   within 500 ms (window/tab/title/value/focus/destroyed). A command that changes nothing visible ("Save" on a saved
   document) is reported as "pressed; no visible change", not as a failure. The event proves a change happened,
   not which one: browser tab counts are checked by the eval's own checker.
6. **A new command clears a stale pause.** Like `task.update running` on the planner path, a new fast command
   resumes a guard paused by the previous run (a takeover): the user asking again is the consent to act.

**Consequences.** Every app with a standard menu bar gets dozens of commands without custom code. Menu titles are
English here; other UI languages fall back to the brain. Known issue (logged): while the VoxOS Chrome profile is
running, "open Chrome" activates that instance (same bundle id as the user's Chrome) — S23.
