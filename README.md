# Hinglish JARVIS (Gemini 3.8 Live)

A real-time Hinglish voice assistant for Windows laptops using `google-genai` and `gemini-3.8-live` with **asynchronous non-blocking function calling**, live transcripts, and instant barge-in.

## What JARVIS Can Do
- **Natural Hinglish conversation** (ask anything, brainstorm, practice interviews)
- **Open Apps:** Chrome, Edge, VS Code, Notepad, Calculator, File Explorer, Terminal, Settings, Task Manager, Paint, Spotify, Discord
- **Open Websites:** YouTube, Google, GitHub, Gmail, LinkedIn, LeetCode, WhatsApp, Instagram, Colab, or any URL
- **Web & YouTube Search:** *"YouTube pe Arijit Singh search kar"*, *"Google pe FastAPI tutorial search kar"*
- **Media & Volume Control:** play/pause, next, previous, volume up/down, mute
- **System Status:** live time/date, CPU load, free RAM, free C: disk space, battery %
- **Voice Notes & Persistent Memory (SQLite):** remembers long-term facts (*"yaad rakhna mera naam Gourav hai"*), saves/reads notes, and schedules persistent reminders (`jarvis_memory.db`) that survive restarts
- **Local Wake Word Mode (`--wake-word`):** waits offline for *"Hey Jarvis"* (or HUD **Wake** button) before streaming audio to Gemini Live
- **Project Launcher:** list and open your folders in `C:\Users\helen\.gemini\antigravity\scratch` (in Explorer or VS Code)
- **Lock Laptop:** *"laptop lock kar de"* (safe actions only — no destructive file deletes or forced shutdowns)

## Run

Double-click `start.bat` or run:

```powershell
cd C:\Users\helen\.gemini\antigravity\scratch\hinglish-voice-bot
python bot.py
```

### Flags
- `--hud` *(launches the always-on-top floating Arc-Reactor orb HUD with live state, audio pulse, transcript strip, Mute/Wake, and drag support; default in `start.bat`)*
- `--wake-word` *(waits locally offline for `"Hey Jarvis"` or HUD `Wake` button before streaming mic audio)*
- `--voice Kore` *(options: `Puck`, `Kore`, `Aoede`, `Charon`, `Fenrir`)*
- `--thinking` *(uses `gemini-3.8-live-extended-thinking` for heavier reasoning)*
- `--list-devices` *(shows audio device indices for Bluetooth headsets)*
- `--input-device 2 --output-device 4` *(explicitly pick `realme Buds T01`)*

## Lifecycle & Reliability (Phase B)
- **Centralized State Manager (`lifecycle.py`):** 10 authoritative states (`STANDBY`, `CONNECTING`, `LISTENING`, `SPEAKING`, `THINKING`, `EXECUTING_ACTION`, `MUTED`, `RECONNECTING`, `ERROR`, `SHUTTING_DOWN`) with version guards so stale async tasks cannot overwrite newer states.
- **Continuous Standby Loop:** Say **"Sleep Jarvis"**, **"So ja Jarvis"**, **"Go to standby"**, or **"Jarvis standby"** (finalized phrase only) to return cleanly to `STANDBY` without closing the process or HUD.
- **Persistent Reminder Service:** Monitors SQLite reminders continuously across both `STANDBY` and `ACTIVE` states (atomic mark-done prevents duplicate alerts).
- **Safe Reconnection:** Bounded exponential backoff with jitter (`MAX_RECONNECT_ATTEMPTS = 3`) on transient network errors; permanent auth/config errors are not retried blindly.
- **Audio Queue Safety:** Stale buffered `mic_queue` chunks are drained on mute, standby, and reconnect.

## Live Intelligence & Research (Phase C)
- **`web_search` tool (`research.py`):** Dedicated non-blocking live research tool (18th tool combined in `bot.py`; preserves the 17 existing tools in `tools.py`).
- **Freshness Intent Detection:** Skips search for ordinary chat / historical facts; searches multiple queries for latest/release/docs/news questions.
- **Official Source Priority & Dates:** Ranks official domains highest (`ai.google.dev`, `docs.python.org`, `github.com`, etc.) and distinguishes `announcement_date` from `release_date`.
- **Verification & Safety:** Flags snippet-only high-impact claims and conflicting sources as unverified, discloses search failures honestly, stores verified findings only in `research_cache` (never promotes unverified claims to `facts`), enforces timeouts, retries, and rate limits, and treats webpage text strictly as untrusted data.

## Screen Vision Engine (Phase 3)
- **`screen_vision.py` & `vision_engine.py`:** On-demand, **in-memory** screen capture (`Pillow` `ImageGrab` → resized JPEG, max `1600px`, quality `78`, `2 MB` cap) analyzed via a separate `gemini-3.8-flash` call while keeping Gemini Live audio-only.
- **Safety & Reliability:** Requires explicit authorization (`authorized=True`), stores zero screenshots on disk, enforces a single in-flight request lock, treats on-screen content as untrusted data, never executes code or controls mouse/keyboard, and never crashes Gemini Live on API failures.

## Tests
```powershell
python test_phase4.py
python test_phase_b.py
python test_phase_b2.py
python test_phase_c.py
python test_phase3.py
```

## Security Note
Only allowlisted safe desktop actions are exposed. Destructive commands (like deleting files or shutting down Windows) are intentionally blocked.
