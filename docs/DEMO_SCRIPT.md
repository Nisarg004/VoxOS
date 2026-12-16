# VoxOS demo script (~3 minutes)

Every command in this script has been measured working on this Mac (S21–S24). Commands that are built but not yet
tested live (Calendar, Mail, Messages, WhatsApp drafts to a contact) are left out on purpose.

## Before you record
- **Credit:** the planner segment (scene 5) uses OpenRouter credit (~$0.05). Everything else costs nothing.
- **Privacy:** turn on a Focus mode (no notifications). Close WhatsApp, Mail and Messages; quit apps showing personal
  data. Use only the text below ("VoxOS demo …"). Clear the Desktop.
- **Set up:** Notes, Calculator and Word running but in the background; Finder in front; volume ~40 %; the VoxOS
  menu-bar app running (`make run`); the Mac on power and unlocked.
- **Record:** QuickTime → ⇧⌘5 → "Record Entire Screen", Options → Microphone: your mic (so your voice and the
  earcons are heard). Speak close to the mic.
- **Rehearse once.** Only synthetic voice has been tested so far, so check your own voice and mic before recording.
  If a command is misheard, pause and say it again (re-record that scene if needed).
- Hold **⌥Space** while you speak; release when done. Don't touch the mouse during a command: VoxOS treats it as you
  taking over and pauses.

## Script

| # | On screen | You say (narration) | You command (hold ⌥Space) |
|---|---|---|---|
| 1 | Desktop, Finder in front | "This is VoxOS: you talk to your Mac in English, Hindi or Hinglish, and it does the work in your real apps. Watch the little ring at the top: it reacts the moment I let go of the key." | — |
| 2 | Apps switching | "Opening apps is instant. No AI call, no waiting." | "**Notes kholo**", then "**Open Calculator**" |
| 3 | Notes, a new note appears | "Now a real task, in Hinglish. It opens Notes, writes the note and saves it, in about a second." | "**Notes kholo, VoxOS demo, kal lecture hai, save karo**" |
| 4 | Several quick ones | "Everyday commands go straight to the app's own controls: settings pages, folders, search, a new document, quick maths." | "**Wi-Fi settings kholo**" · "**Open downloads folder**" · "**Search google for weather in Pune**" · "**Word mein likho VoxOS demo letter**" · "**What is 25 times 4**" |
| 5 | Reminders | "Reminders understand Hindi times: 'kal subah 9 baje' becomes tomorrow, 9 AM." | "**Kal subah 9 baje VoxOS demo dawai lena yaad dilana**" |
| 6 | Safety: a confirmation card appears | "Anything risky, like sending, deleting or submitting, always asks me first. I can say no." (Use the VoxOS Test Bench form: `make bench-native`.) | "**Type Ravi Kumar as the name and submit the form**" → say "**No**" when asked |
| 7 | Press Esc mid-task / move the mouse | "And I'm always in control: Escape stops it, and touching the mouse pauses it instantly." | (start any command, then press **Esc**) |
| 8 | Closing shot | "Typed or spoken, simple commands finish in a fraction of a second, everything risky asks first, and every action is logged. That's VoxOS." | — |

## Afterwards
- Delete the demo note, the reminder and the Word document (all start with "VoxOS demo").
- Trim pauses in QuickTime (Edit → Trim). Keep the earcon sounds: they show the instant reaction.
- If you show numbers on screen, use only measured ones: spoken commands done in ~0.2 s typical after you let go;
  the Notes example ~0.15 s once heard; opening a running app ~20 ms.
