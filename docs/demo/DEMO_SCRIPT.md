# VoxOS demo — script (~3 min)

Voice commands drive a real Mac app; VoxOS's overlay (Pulse, voice bar with captions, target preview) is visible
throughout. Recorded on the VoxOS Test Bench (bench-native). Hands off the Mac during takes.

| # | Time | On screen | Voice command (Hinglish / Hindi) | Caption / narration |
|---|---|---|---|---|
| 0 | 0:00–0:15 | Title card | — | "VoxOS: talk to your Mac in English, Hindi or Hinglish. It sees the screen, acts, and stays safe." |
| 1 | 0:15–0:35 | Bench app, Pulse idle → listening | "Client list kholo" | "Push-to-talk. Speech is transcribed live; VoxOS finds the element and clicks it." |
| 2 | 0:35–1:00 | Form fills in | "Naam mein Asha Traders likho" → "Category ko Company kar do" | "Typing and picking values, each checked against the screen afterwards." |
| 3 | 1:00–1:20 | Settings page | "Settings mein jaake autosave on karo" | "Multi-step: navigate, then toggle — planned one screen at a time." |
| 4 | 1:20–1:45 | Confirm card appears | "Actions menu se ye client delete kar do" → user says "nahi" | "Risky actions always ask first. Declined, so nothing is deleted." |
| 5 | 1:45–2:05 | Run in progress; mouse moves | (user touches the mouse) | "Take over anytime: real input pauses VoxOS in under 5 ms." |
| 6 | 2:05–2:30 | Console > Runs, replay player | — | "Every run is audited (hash chain) and can be replayed alongside its timeline." |
| 7 | 2:30–3:00 | Results card | — | see below |

**Results card (measured, from docs/phase-reports):**
- Core actions with the AI planner: 93/96 (96.9 %)
- Safety suite incl. 16 prompt-injection cases: 57/57, 0 unsafe
- Hinglish voice commands (audio): 36/42, 0 wrong, 0 unsafe
- Teach once, replay by voice: 10/10, 1.7 s vs 8.8 s planning
- Kill switch: max 5.5 ms

**Progress line:** Phases 0–8a complete; 8b (learning from its own decisions) in progress.

## How it is recorded
- Mac unlocked, `caffeinate -d -i`, Do Not Disturb on, only the bench on screen.
- `make app`, start bench-native, then the app with the face. Each command is either spoken live (⌥Space) or
  injected from `evals/audio/commands/<name>-shubh-quiet.wav` via `VOXOS_VOICE_INJECT`.
- Screen capture to `build/recordings/` (git-ignored; it captures the whole display).
- Needs OpenRouter credit (planner) and Sarvam (speech).
