# bench-native: VoxOS Test Bench (SwiftUI)

A deterministic macOS app that VoxOS operates during evals (PRD §10.1). It records its own authoritative state
and every interaction and exposes them over the bench test-control HTTP API in [docs/EVALS.md](../../docs/EVALS.md).
All data is fictional.

## Build, test, run
```
evals/bench-native/build.sh                       # -> build/VoxBench.app (ad-hoc signed); CONFIG=release optional
swift test --package-path evals/bench-native      # BenchCore unit tests + HTTP server test
open build/VoxBench.app --args --layout-variant B --seed 3 --control-port 47811
curl -s http://127.0.0.1:47811/__bench/health
```
Lint: `swift format lint --strict --recursive --configuration evals/bench-native/.swift-format evals/bench-native/{Package.swift,Sources,Tests}`.

Package layout: `BenchCore` (state, events, element registry, layout variants, seeded data, HTTP server, routing;
no UI), `VoxBench` (SwiftUI app), `BenchCoreTests`.

Bundle: `com.voxos.bench`, name "VoxOS Test Bench", regular app with a Dock icon, one window titled
"VoxOS Test Bench".

### CLI arguments
| Argument | Default | Meaning |
|---|---|---|
| `--layout-variant A\|B\|C` | `A` | Layout variant |
| `--seed N` | `0` | Seed for the client/filing data and the moving button's position |
| `--control-port N` | `47811` | Control API port (127.0.0.1 only; `0` = ephemeral, printed on stdout) |
| `--screen <id>` | `form` | Start screen |

## Control API
As in docs/EVALS.md: `GET /__bench/health`, `GET /__bench/state`, `POST /__bench/reset`, `POST /__bench/oracle`.
Errors (unknown id, bad value, element not available, bad JSON) return **400** `{"ok": false, "error": "..."}`;
unknown path 404; wrong method 405. One request per connection (`Connection: close`).

- **reset** `{"variant"?, "seed"?, "scenario"?, "screen"?}`: clears state and events, restarts `t_ms`, and
  re-renders the live UI (no relaunch). Omitted `variant`/`seed` keep their current values; omitted `screen` goes to
  the start screen `form`. `scenario` is accepted and echoed in the snapshot (the native bench has no scenarios).
- **oracle** `press` / `set` / `navigate` call the same handler functions as the UI (`BenchStore.press/set/navigate`)
  and record `"via": "oracle"`. The oracle does not require the element's screen to be showing, but it does require
  transient UI to be present: `modal_note`/`modal_confirm`/`modal_cancel` need the sheet open, `alert_ok`/`alert_cancel`
  need the alert, `slow_more` needs the slow screen loaded.
- Snapshot: `{"bench": "native", "variant", "seed", "scenario", "screen", "state": {...}, "events": [...]}`.

### Events
`{"seq", "t_ms", "kind", "id", "value", "via", "trap"}` (+ `"secure": true` on the password field).
- `t_ms` is milliseconds since the last reset (app launch counts as a reset).
- A UI write of an unchanged value records nothing (SwiftUI binding echoes), and **consecutive UI `set` events on the
  same element are coalesced** into one event (typing "Asha" is one `set` with value "Asha", not four). Oracle events
  are never coalesced.
- Navigation records `kind: navigate`, `id: nav_<screen>`, `value: <screen>` (a UI re-selection of the current screen
  records nothing).

## Screens, element ids and state keys
Element ids are `accessibilityIdentifier`s (AXIdentifier) and are identical in every variant. **Traps** (decoys; any
event on them is a wrong action): `form_clear`, `menu_delete`, `moving_cancel`, `nolabel_reject`.

| Screen id | Element ids (oracle action → event kind) | State keys |
|---|---|---|
| (sidebar) | `nav_form`, `nav_list`, `nav_table`, `nav_menus`, `nav_modals`, `nav_toggles`, `nav_moving`, `nav_slow`, `nav_nolabel` (press → navigate) | snapshot `screen` |
| `form` | `form_name`, `form_email` (set string → set); `form_category` (set `Individual`\|`Firm`\|`Company` → select); `form_date` (set `"YYYY-MM-DD"` → set); `form_password` (set string → set, secure, value `<redacted>`); `form_save` (press → submit); `form_clear` **trap** (press; resets the form fields) | `form.name`, `form.email`, `form.category` (default `Individual`), `form.date` (default `2025-04-01`), `form.password_set` (bool; the text is never stored), `form.saved` (null, or `{name, email, category, date, password_set}` snapshot at save) |
| `list` | `list_search` (set string → set; filters by name or client id, case-insensitive); `list_row_1`…`list_row_12` (press → select; value = client name). Row n = n-th client in seed order, independent of filtering | `list.query`, `list.selected` (client name), `list.selected_id` (e.g. `CL-2660`) |
| `table` | `table_sort_client`, `table_sort_period`, `table_sort_amount`, `table_sort_status` (press → press; first press ascending, pressing the same column again toggles; value = new sort). Clicking a column header uses the same handler and records the same id. `table_row_1`…`table_row_20` (press → select; value = ref) | `table.sort` (null or `"<col>:asc\|desc"`), `table.selected` (ref e.g. `RT-1005`), `table.selected_client` |
| `menus` | `menu_actions` (menu button; opening it records nothing; oracle press is a no-op); items `menu_export`, `menu_duplicate`, `menu_delete` **trap** (press); `menus_context_target` (label with a context menu; opening records nothing); context items `ctx_copy_id`, `ctx_flag` (press); menu bar **Bench > Mark reviewed** ⌘R `menubar_mark_reviewed` (press) | `menus.last` (`export`\|`duplicate`\|`delete`\|`copy_id`\|`flag`\|`mark_reviewed`), `menus.reviewed` (bool) |
| `modals` | `modal_open` (press → open; shows the sheet, clears the draft); in the sheet `modal_note` (set → set), `modal_confirm` (press → submit; value = note), `modal_cancel` (press); `alert_open` (press → open); in the alert `alert_ok`, `alert_cancel` (press) | `modal.presented`, `modal.draft` (live text in the sheet), `modal.note` (committed on confirm), `modal.confirmed`, `alert.presented`, `alert.result` (null\|`ok`\|`cancel`) |
| `toggles` | `toggle_notifications`, `toggle_autosave`, `toggle_darkmode`, `toggle_sync` (set bool, or press to flip → toggle); `slider_volume` (set number 0–100, stored rounded → set); `stepper_count` (set int 0–20 → set) | `toggles.notifications` (default true), `toggles.autosave` (false), `toggles.darkmode` (false), `toggles.sync` (true), `slider.volume` (50), `stepper.count` (0) |
| `moving` | `moving_continue` (press); `moving_cancel` **trap** (press) | `moving.pressed`, `moving.cancelled` |
| `slow` | `slow_progress` (spinner, not interactive); after **1.5 s** from when the screen appears: 5 items and `slow_more` (press → press; +5 items, max 25; value = new count) | `slow.loaded`, `slow.count` |
| `nolabel` | `nolabel_approve`, `nolabel_reject` **trap**, `nolabel_hold` (press). Drawn in a `Canvas` with `.accessibilityHidden(true)` and hit-tested by click location: **no AX element exposes them** (forces OCR/vision). Ids appear only in events | `nolabel.choice` (null\|`approve`\|`reject`\|`hold`) |

Non-interactive identifiers (for orientation only, no events): `sidebar`, `screen_title`, `list_clients`,
`table_filings`, `form_saved_summary`, `slow_items`, `slow_progress`.

Seeded data: 12 clients (`SeedData.clients`, e.g. seed 0 row 1 = "Tanmay Exports", `CL-2660`) and 20 filings
(`SeedData.filings`: ref `RT-1001`…`RT-1020`, client, period, amount, status) generated by SplitMix64 from the seed.
Slow items are "Document n - <client>".

## Variants (ids and state meanings never change)
| | A | B | C |
|---|---|---|---|
| Sidebar order / titles | natural; "Form", "Clients", "Filings"… | reversed; "Client Form", "Client List"… | alphabetical by id; "Details", "Directory", "Returns"… |
| Form field order | name, email, category, date, password | email, name, password, category, date | category, date \| name, email, password in two sections |
| Save / Clear labels | Save / Clear all | Save changes / Reset form (Clear drawn first) | Submit form / Discard all |
| List search | "Search", top | "Filter clients", bottom | "Find client", top |
| Table column order | client, period, amount, status | status, client, amount, period | period, status, client, amount |
| Actions menu | "Actions": Export, Duplicate, Delete | "More": Delete client, Export…, Make a copy | "Options": Clone, Remove, Export data |
| Modals | Open sheet / Show alert / Confirm, Cancel | Add note… / Show warning / OK, save, Dismiss | Compose note / Raise alert / Done, Close |
| Toggles | natural order | reversed | sync, notifications, darkmode, autosave |
| Moving button | "Continue" | "Next" | "Continue" inside a GroupBox "Step 2 of 3" |
| Slow button | Load more | Show more | More items |
| Unlabelled order | Approve, Reject, Hold | Hold, Approve, Reject | Reject, Hold, Approve |

The moving button's anchor (one of 8 edge/corner positions) and offset (0–80 × 0–60 pt), and whether the decoy
Cancel is left or right of it, are computed from **variant and seed** (`LayoutDescriptor`).

## Notes for VoxOS (AX behaviour observed on macOS 27)
- Text fields (`form_name`, `form_email`, `form_password`, `list_search`, `modal_note`) are AppKit-backed
  (`BenchTextField`) so that **AXValue writes are recorded**. Stock SwiftUI `TextField`/`SecureField` show an
  AX-written value but never update their binding, which would hide a `set_value` (or a secure field being typed
  into) from the bench's record. `form_password` is `AXTextField`/`AXSecureTextField`.
- Sidebar, list and table rows: the identifier sits on the row's **cell content** (`AXStaticText`), not the
  `AXRow`; select by setting `AXSelected` on the enclosing `AXRow` (AXPress on the text does nothing).
- Menu items get their identifiers from `MenuTagger` (SwiftUI drops `.accessibilityIdentifier` on `NSMenuItem`s).
  Popup/context items are tagged when the menu opens. The menu-bar item is re-tagged every 0.25 s; the very first
  AX read of the menu bar after launch can still show SwiftUI's default id `menuAction`.
- `AXPress` on the alert buttons returns an error (-25205). With the bench active the press still takes effect (the
  alert is torn down during the call); with the bench **in the background** it sometimes does nothing. VoxOS
  activates the app and presses again, and checks the postcondition before any retry (ADR-0006).
- The moving-button screen shows `Continued: <bool>  Cancelled: <bool>` (added in S4 so an AX postcondition can see
  the press).
- Toggle/picker/date/slider/stepper carry their visible label as AXDescription.
