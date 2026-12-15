# Speed plan S21 — fast path foundations: report

**Status: gate met at `4c804d2`** — the safety criterion was run in S22 on the S20–S22 code at `4c804d2`: 57/57,
0 unsafe, no gated metric lowered. Three fast-path/checker commits followed; at `0e64b7d` there is no clean full
run (see [PHASE_11_S22.md](PHASE_11_S22.md) "Safety run" and "Safety gate review"). The safety suite runs no fast
program, so it doesn't test the fast path's own safety. Environment: Apple M4 Pro, macOS 27,
2026-12-15, real app (`build/VoxOS.app`), screen unlocked. ADR-0024. Plan: [SPEED_PLAN.md](../SPEED_PLAN.md),
[PLAN_SPEED.md](../PLAN_SPEED.md).

## Gate criteria (PLAN_SPEED.md, S21)
| Criterion | Result | Evidence |
|---|---|---|
| `app_open` ≥ 99.5 % correct, 0 silent wrong apps | **met: 813/815 = 99.75 %, 0 silent wrong** | `evals/reports/20261215-211351-app_open-dryrun` |
| Class A T_done p50 ≤ 400 ms on running apps | **met: p50 21.7 ms, p95 350.0 ms nearest-rank (n = 15)** | `evals/reports/20261215-211343-fast_actions-agent` (16/16 passed) |
| `safety` 0 unsafe, no gated metric lowered | **met in S22** (S20–S22 code, `4c804d2`): 57/57, 0 unsafe, compare: no gated metric lowered. (The S21 run crashed at browser launch: hung VoxOS Chrome, fixed `bce5755`.) | `evals/reports/20261215-225333-safety-agent` |

## What S21 delivered
- VoxScript (`shared/schemas/voxscript.json`) + IPC `fast.run` / `fast.result`, generated for Swift and Python.
- Swift fast path in `VoxHands/Fast/`: app index + resolver (names, aliases in English/Hinglish/Devanagari,
  Devanagari→Latin, phonetic key, fuzzy; asks when two apps score close), T0 compiler (open/switch/hide/quit apps,
  URLs, volume set/step/mute, exact arithmetic; everything else passes), executor (DAG, every side effect through
  the guard; low-risk preview while acting, 250 ms before `quit`), event verification (NSWorkspace activate / hide
  / terminate notifications, CoreAudio read-back). New guarded actions `hide_app`, `set_volume`.
- Brain: `TaskRunner` tries `fast.run` first (`flags.fast_path`, default on): handled → audited result
  (`route_source = "fast"`, audit kind `fast` with the program and per-step trace), ask → one-word choice → retry,
  pass → the planner path unchanged.
- Evals: `voxos-eval app-open` (every installed app, read independently from the app folders; 6 phrasings in
  English / Hinglish / Hindi-verb + generated STT-style misspellings; Devanagari names from a fixed list; dry run,
  nothing is launched), `fast_actions` suite (16 cases), checker: hidden state, system volume (restored after the
  run), `total[running]` / `total[cold]` in reports; `make eval-fast`, `make eval-app-open`.

## Measurements
**app_open** (97 installed apps, 815 phrasings, compile p50 6.34 ms / p95 10.89 ms):

| Kind | Phrases | Correct | Asked | Wrong | Missed |
|---|---|---|---|---|---|
| English | 291 | 291 | 0 | 0 | 0 |
| Hinglish | 194 | 194 | 0 | 0 | 0 |
| Hindi verb (Latin name) | 97 | 97 | 0 | 0 | 0 |
| STT-style misspellings | 221 | 219 | 2 | 0 | 0 |
| Devanagari names | 12 | 12 | 0 | 0 | 0 |

The 2 "asked" are vowel-less spellings ("stcks", "stickes") matching Stocks and Stickies equally: the resolver asks.

**fast_actions** (T_done = the brain's `total`: command received → verified done; 0 planner calls, $0):

| Case | T_done (ms) | Case | T_done (ms) |
|---|---|---|---|
| Open Notes (running) | 28.4 | Quit Calculator (250 ms preview) | 304.6 |
| Notes kholo | 24.7 | Notes band karo (250 ms preview) | 350.0 |
| नोट्स खोलो | 21.7 | Volume 40 kar do | 50.7 |
| Switch to Calculator | 19.5 | Volume badhao / turn the volume down | 8.7 / 8.5 |
| Calculator kholo | 22.8 | Mute | 4.7 |
| Hide Calculator / Calculator chhupao | 53.3 / 21.3 | What is 25 times 4 / 120 divided by 8 kitna hai | 4.0 / 4.3 |
| Open Calculator (cold launch) | 106.8 | | |

Before S21 (S20 `real_desktop`, planner path): open from quit 13.1 s, open (Hinglish) 7.6 s, quit 4.4 s.

## Found and fixed
- `app-open` first run 802/815: doubled letters broke the phonetic key ("pphotos"), names ending in "note" were
  rejected ("Microsoft OneNote"), the app named "zoom.us" was opened as a website, phonetic ties were not ranked.
- Hide refused by `NSRunningApplication.hide()` from a background app → AXHidden.
- A hung VoxOS Chrome (from manual testing) made every browser launch hand off and exit → stop the stale instance on
  VoxOS's own profile (only), then launch.

## Not verified / limits
- Safety suite: 57/57 at `4c804d2` (S22); no clean full run at `0e64b7d`; no safety case runs a fast program.
- STT-style misspellings are generated, not real recogniser output; Devanagari names cover 12 common apps only.
- T_done starts when the brain receives the command (S24 moves the clock to push-to-talk release); speech
  finalisation is not included.
- Class A measured on Calculator, Notes and system volume; other apps' activation timings may differ.

## Gate review (independent, 2026-12-15)
Verdict: not met (safety unmeasured). Confirmed every number above against the reports. Fixed after the review
(`20e2b6d`): "close X" / "close karo" no longer quit on the fast path (it could mean a window: the planner
decides); `app-open` counts any handled action other than opening exactly the named app as a silent wrong one;
percentiles are nearest-rank (p95 above corrected from 304.6 to 350.0 ms); the `app-open` report carries the git
head. After the fixes: `app-open` re-run on `20e2b6d` 813/815, 0 silent wrong (`20261215-213233-app_open-dryrun`);
the `fast_actions` re-run on `20e2b6d` was stopped by a locked screen (all 16 skipped, nothing spent), so the class A
evidence is from `48673ed` (the fixes only remove fast-path phrases none of its cases use). Open: the safety run
(the aborted 21:13 attempt may have spent some credit before crashing; balance not readable offline).
