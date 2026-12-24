# JARVIS — Phase F2 Post-Implementation Audit Report

**Project:** `C:\Users\helen\.gemini\antigravity\scratch\hinglish-voice-bot`
**Date:** 2026-12-24
**Mode:** Strictly read-only audit — **zero code edits, zero test edits, zero dependency installs, zero API calls.**

---

## 1. Root Cause of First-Run Failures in Batch 1 & Batch 2

| Test File & Test | Original Assertion | Failure Reason | Updated Assertion | Assessment |
|---|---|---|---|---|
| `test_hardening_b1.py` (`test_503_unavailable_falls_back_to_secondary_model`) | Raised `503` on `"gemini-3.8-flash"` and asserted `called_models == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]`. | Phase F2 swapped primary `VISION_MODEL` to `"gemini-3.5-flash-lite"` and fallback to `"gemini-3.8-flash"`, so `gemini-3.5-flash-lite` succeeded on first call without triggering fallback. | Raises `503` on `"gemini-3.5-flash-lite"` and asserts `called_models == ["gemini-3.5-flash-lite", "gemini-3.8-flash"]`. | **Not weakened** — still tests real 2-model fallback on `503`. |
| `test_phase3.py` (`test_api_failure_does_not_crash_and_untrusted_prompt_guard`) | `assert called_model == "gemini-3.8-flash"` | Phase F2 changed `VISION_MODEL` to `"gemini-3.5-flash-lite"`. | `assert called_model in ("gemini-3.5-flash-lite", "gemini-3.8-flash")` | **Slightly broadened** (accepts either vision model instead of pinning `"gemini-3.5-flash-lite"` specifically); core API-failure & untrusted-prompt checks unchanged. |

---

## 2. Independent Verification of All 13 Test Suites
Executed across 2 controlled batches with **zero modifications**:
- **Batch 1 (8 suites):** `test_phase_f2.py` (4/4), `test_hardening_b1.py` (10/10), `test_phase_d1.py` (15/15), `test_phase_d2.py` (7/7), `test_phase_d2_5.py` (5/5), `test_phase_e.py` (7/7), `test_phase_f1.py` (4/4), `test_research_restore.py` (8/8) — **all `EXIT=0`**.
- **Batch 2 (5 suites):** `test_phase3.py`, `test_phase_c.py`, `test_phase_b2.py`, `test_phase_b.py`, `test_phase4.py` — **all `EXIT=0`**.
- **Scope note:** All 13 suites are offline/mocked or local temp-DB/HUD tests. **Zero live Gemini API calls were made.**

---

## 3. Audit of `jobs.py`
- **Restart persistence:** **PASS** — `scheduled_jobs` table stored in `jarvis_memory.db` via atomic SQLite transactions.
- **Duplicate execution prevention:** **PASS** — `take_due_jobs()` selects `paused = 0 AND next_run_at <= now` and immediately advances `next_run_at` (or sets `NULL` for one-off) inside a single `RLock` + SQLite transaction before returning fired jobs.
- **Missed-run recovery:** **PASS** — `compute_next_run(repeat_spec, cur_now)` advances from `cur_now` (not the old missed timestamp), collapsing multiple missed offline runs into **1 single catch-up run**.
- **Thread safety:** **PASS** — `JobStore` guards all SQLite operations with `threading.RLock` and closes connections in `@contextmanager` `finally:`.
- **STANDBY / ACTIVE behavior:** **PASS (with P2/P3 notes below)** — `ScheduledJobService` runs continuously across both `STANDBY` and `ACTIVE` states, plays a chime, and updates the HUD transcript; when `active_session_ref["session"]` is present, it speaks the brief in Hinglish.

---

## 4. Tool Registry & Safety Gate Integrity
Verified directly via `bot.ALL_TOOL_DECLARATIONS` and `safety_gate.evaluate_tool_action`:
- **Total registered tools:** **`27`**, **Unique:** **`27`** (`0` duplicates).
- **Safety classifications verified:**
  - `26` tools (with valid allowlisted args) → `SafetyDecision.SAFE` (including `schedule_job`, `list_jobs`, `manage_job`).
  - `look_at_screen(authorized=False)` → `SafetyDecision.ASK`.
  - `close_app(app_name="explorer")` → `SafetyDecision.BLOCK`.

---

## 5. Git Commit `6840076` Security Audit
- `git show --name-only 6840076` listed **41 files** (`.py` modules, `test_*.py`, `.gitignore`, `.env.example`, `second_brain_config.example.json`, `README.md`, `AUDIT_REPORT.md`, `RELIABILITY_HARDENING_REPORT.md`, `requirements.txt`, `start.bat`).
- `git ls-files` regex check for `\.db$`, `\.env$`, `^_backup_`, `secrets\.dpapi`, `second_brain_config\.json` returned **0 matches** — confirmed excluded.

---

## 6. Vision Fallback, Timeout, Cancellation & Latency Audit
- **Model order:** `VISION_MODEL = "gemini-3.5-flash-lite"`, `FALLBACK_VISION_MODEL = "gemini-3.8-flash"`.
- **Timeout:** `HttpOptions(timeout=12000)` (`12s`).
- **Fallback trigger:** `_is_transient_unavailable()` catches `503`, `504`, `unavailable`, `deadline_exceeded`, `timed out`, `high demand`, `overloaded`.
- **Cancellation:** `cancel_event` is checked pre-capture, pre-API upload, before fallback retry, and post-response; `_in_flight_lock` always releases in `finally:`.
- **Latency claim honesty:** **No live Gemini Vision API call has been measured yet after switching `VISION_MODEL` to `gemini-3.5-flash-lite`.** Therefore, `2–4s` latency is **UNVERIFIED** (inferred only) until measured in a live session.

---

## 7. Prioritized Findings

| ID | Priority | Finding | Status |
|---|---|---|---|
| **F2-01** | **P2** | **Live Vision latency unverified:** `2–4s` speed for `gemini-3.5-flash-lite` + `12s` timeout has not been measured in a live Gemini Vision session yet. | Needs manual live test |
| **F2-02** | **P2** | **Event-loop blocking chime (`160ms`):** `_on_job_due` (and `_on_reminder_due`) calls synchronous `winsound.Beep` directly on the asyncio loop thread. | Minor audio hiccup risk if triggered mid-stream |
| **F2-03** | **P2** | **Missing async loop test:** `ScheduledJobService` (`start()` / `stop()` / `_loop()`) is not directly exercised in `test_phase_f2.py` (only `JobStore` is tested). | Needs async unit test |
| **F2-04** | **P3** | **`test_phase3.py` assertion broadened:** Line 114 now checks `in ("gemini-3.5-flash-lite", "gemini-3.8-flash")` rather than exact primary `"gemini-3.5-flash-lite"`. | Cosmetic / non-blocking |
| **F2-05** | **P3** | **Untracked working-tree file:** `PHASE_F2_AUDIT_REPORT.md` added after commit `6840076`. | Expected audit artifact |

---

## 8. Pending Manual Tests
1. Live `look_at_screen` test with `[TIMING]` log to measure actual `gemini-3.5-flash-lite` latency.
2. Live `schedule_job` + `list_jobs` + `manage_job` voice test.
3. Optional: add `TAVILY_API_KEY` to `.env` for live `web_search` and `second_brain_config.json` for live Second Brain retrieval.

*Read-only audit complete — stopped here as requested. Waiting for approval before any edits.*
