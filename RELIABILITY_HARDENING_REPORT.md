# JARVIS — Reliability Hardening Batch 1 Report

**Project:** `C:\Users\helen\.gemini\antigravity\scratch\hinglish-voice-bot`
**Date:** 2026-12-24
**Scope:** P1 Security Hygiene (`.gitignore`) + P2 Runtime Reliability (Wake-Word Input Device + Screen Vision Cancellation Lifecycle).

---

## 1. Confirmed Findings & Root Causes
1. **P1 (`F-01`) — Missing `.gitignore`:** No `.gitignore` existed in the project root, leaving `.env`, DPAPI files, `*.db`, backups, and local model weights unprotected if Git or CodeRabbit is initialized.
2. **P2 (`F-05`) — Wake-word ignored `--input-device`:** `WakeWordDetector` in `wake_word.py` hardcoded `$rec.SetInputToDefaultAudioDevice()` in Windows `System.Speech`, ignoring `--input-device <index>` (e.g. `2` for `realme Buds T01`).
3. **P2 (`F-04`) — Screen Vision cancellation didn't reach worker:** `bot.py` cancelled only the `asyncio` wrapper around `asyncio.to_thread(execute_any_tool, ...)` without passing a `threading.Event` down to `VisionEngine.analyze_screen()`, so cancelled vision calls still performed screen capture or returned stale results. *(Note: Python cannot forcibly terminate a blocking `generate_content` socket thread mid-flight; `HttpOptions(timeout=20000)` bounds worst-case worker exit to 20s.)*

---

## 2. Files Changed & Backups
- **Backup Location:** `_backup_hardening_b1_20261224_135141` (`wake_word.py`, `bot.py`, `vision_engine.py`)
- **Created:**
  - `.gitignore` — protects `.env`, `.env.*` (with `!.env.example`), `secrets.dpapi.json`, `second_brain_config.json`, `*.db*`, `__pycache__/`, `.venv/`, `_backup_*/`, logs, local model weights (`*.gguf`, `*.onnx`, etc.), and IDE/OS temp files. **Git was NOT initialized.**
  - `test_hardening_b1.py` — 9 targeted unit/async tests covering `.gitignore`, device validation/disconnects, vision pre-capture & mid-flight cancellation, timeout lock release, and 24-tool registry integrity.
- **Modified:**
  - `wake_word.py` — added `input_device`, `validate_input_device()`, and `sounddevice.RawInputStream` 16 kHz PCM streaming to `SpeechRecognitionEngine.SetInputToAudioStream(...)` when `input_device` is set (preserving `SetInputToDefaultAudioDevice()` when `None`, and falling back gracefully if disconnected/invalid).
  - `vision_engine.py` — added optional `cancel_event: threading.Event` checked pre-capture, pre-API upload, and post-API response (discarding stale output and always releasing `_in_flight_lock`).
  - `bot.py` — passed `input_device=args.input_device` to `WakeWordDetector`, wired per-call `tool_cancel_events` into `handle_tool_call` and `cancel_tool_calls()`, and cleared events on session teardown.

---

## 3. Tool Registry Integrity
- **Before:** `24` total, `24` unique live tools.
- **After:** **`24` total, `24` unique live tools** (unchanged; zero schema modifications; Safety Gate & Loop Guard intact).

---

## 4. Test Verification Summary (Zero Gemini API Calls)

| Suite | Mode | Result | Runtime |
|---|---|---|---|
| `test_hardening_b1.py` | Unit / Mocked | **9/9 OK** | `0.066s` |
| `test_phase_d1.py` | Unit / Mocked | **15/15 OK** | `0.322s` |
| `test_phase_d2.py` | Real Windows DPAPI + Unit | **7/7 OK** | `0.275s` |
| `test_phase_d2_5.py` | Unit / Async | **5/5 OK** | `0.120s` |
| `test_phase_e.py` | Real Temp Vault + FTS5 | **7/7 OK** | `1.120s` |
| `test_phase_f1.py` | Unit / Mocked | **4/4 OK** | `0.028s` |
| `test_research_restore.py` | Unit / Mocked | **8/8 OK** | `0.963s` |
| `test_phase3.py` | Unit / Mocked | **PASS** | — |
| `test_phase_c.py` | Unit / Mocked | **PASS** | — |
| `test_phase_b2.py` | Real Tkinter HUD + Unit | **PASS** | — |
| `test_phase_b.py` | Unit / Async | **PASS** | — |
| `test_phase4.py` | Unit | **PASS** *(completed in Batch 2)* | — |

---

## 5. Remaining Limitations & Manual Windows Hardware Tests Required
- **Python thread limitation:** `google-genai`'s synchronous `generate_content` call cannot be forcibly killed mid-socket in Python; worst-case worker exit remains bounded by `HttpOptions(timeout=20000)` (`20s`).
- **Manual hardware tests still required:**
  1. Run `python bot.py --hud --wake-word --input-device 2 --output-device 4` and verify `"Hey Jarvis"` wakes cleanly on `realme Buds T01` `[2]` without needing Windows default mic to be changed.
  2. Trigger `"Meri screen dekh"` and immediately barge in (`"ruk ja"`) to verify `look_at_screen` cancellation + zero stale response on live Gemini Live.

*Batch 1 complete — stopped here as requested. Waiting for explicit approval before Batch 2.*
