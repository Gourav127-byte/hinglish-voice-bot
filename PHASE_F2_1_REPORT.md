# JARVIS — Phase F2.1 Reliability Improvements Report

**Project:** `C:\Users\helen\.gemini\antigravity\scratch\hinglish-voice-bot`
**Date:** 2026-12-24
**Backup:** `_backup_phase_f2_1_20261224_161218` (`jobs.py`, `bot.py`, `vision_engine.py`, `test_phase3.py`)

---

## 1. Changes Implemented

### A. Non-Blocking Scheduled Job Notifications (`jobs.py`, `bot.py`)
- Updated `ScheduledJobService._loop()` in `jobs.py` to execute `take_due_jobs()` and synchronous `on_due(job)` callbacks (including `winsound.Beep(1120, 160)`) off the asyncio event-loop thread via `await asyncio.to_thread(...)`, wrapped in `try/except Exception` so notification errors never crash the scheduler.
- Updated `_on_job_due()` in `bot.py` to schedule `sess.send_realtime_input(...)` via `loop.call_soon_threadsafe(asyncio.create_task, ...)` so event-loop scheduling remains thread-safe from the worker thread.

### B. Vision Performance Instrumentation (`vision_engine.py`)
- Preserved `VISION_MODEL = "gemini-3.5-flash-lite"`, `FALLBACK_VISION_MODEL = "gemini-3.8-flash"`, and `HttpOptions(timeout=12000)` with zero new retries or providers.
- Added `VisionMetrics` (`model_used`, `fallback_attempted`, `capture_ms`, `api_ms`, `total_ms`, `status`, `http_status`) and `[VISION TIMING]` console logging. Never logs API keys or screenshot contents.
- **Benchmark Methodology & Honesty:** All automated timing runs used mocked `capture_fn` and mocked Gemini clients (`0` live API calls). **Actual live `2–4s` end-to-end latency on `gemini-3.5-flash-lite` remains UNVERIFIED until measured in a live session.**

### C. Tightened Regression Assertion (`test_phase3.py`)
- Tightened line 114 back from `assert called_model in ("gemini-3.5-flash-lite", "gemini-3.8-flash")` to `assert called_model == vision_engine.VISION_MODEL` (`"gemini-3.5-flash-lite"`).

### D. New Lifecycle Test Suite (`test_phase_f2_lifecycle.py`)
- Added **5** tests covering: `ScheduledJobService` start/stop + off-loop non-blocking execution, notification exception resilience, SQLite restart persistence + single catch-up for missed runs, duplicate prevention, concurrent thread-safe `take_due_jobs()`, and `VisionMetrics` instrumentation.

---

## 2. Test Results — 14/14 Suites Passed (exit `0`, 0 Live API Calls)

### Batch 1 (9 suites — `task-4080`)
- `test_phase_f2_lifecycle.py`: **5/5 OK** (`0.340s`)
- `test_phase_f2.py`: **4/4 OK** (`0.051s`)
- `test_hardening_b1.py`: **10/10 OK** (`0.028s`)
- `test_phase_d1.py`: **15/15 OK** (`0.275s`)
- `test_phase_d2.py`: **7/7 OK** (`0.080s`)
- `test_phase_d2_5.py`: **5/5 OK** (`0.086s`)
- `test_phase_e.py`: **7/7 OK** (`0.228s`)
- `test_phase_f1.py`: **4/4 OK** (`0.012s`)
- `test_research_restore.py`: **8/8 OK** (`0.474s`)

### Batch 2 (5 suites — `task-4081`)
- `test_phase3.py`: **PASS** (with tightened `== vision_engine.VISION_MODEL`)
- `test_phase_c.py`: **PASS**
- `test_phase_b2.py`: **PASS**
- `test_phase_b.py`: **PASS**
- `test_phase4.py`: **PASS**

*(Minor non-blocking observation: Python 3.14 emitted a `DeprecationWarning` for `asyncio.iscoroutinefunction` in `jobs.py:288`.)*

---

## 3. Remaining Manual Verification
1. Live `"Meri screen dekh"` run to measure real `[VISION TIMING]` (`capture_ms`, `api_ms`, `total_ms`) on `gemini-3.5-flash-lite`.
2. Live `schedule_job` + due-time chime/HUD/speech notification test during both `ACTIVE` and `STANDBY` states.

*Phase F2.1 complete — stopped here as requested. Waiting for approval before any further work.*
