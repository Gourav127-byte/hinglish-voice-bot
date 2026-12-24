# JARVIS — Phase G0: Adaptive Intelligence Architecture Audit

**Project:** `C:\Users\helen\.gemini\antigravity\scratch\hinglish-voice-bot`
**Date:** 2026-12-24
**Mode:** Strictly READ-ONLY audit — **no code edits, no installations, zero live API calls, all 27 tools & safety gates preserved.**

---

## 1. Current Capabilities & Verified Gaps (Source-File Evidence)

| Dimension | Current Capability | Verified Gap & Evidence |
|---|---|---|
| **1. Follow-up Question Understanding** | Active Gemini Live WebSocket retains intra-session audio turns (`bot.py:555–610`), and `SessionResumptionConfig` preserves context across `go_away` (`bot.py:255–275`). | **Gap G-01:** `user_line` and `bot_line` (`bot.py:732–733`) are ephemeral locals discarded on `turn_complete` / `STANDBY` / expired-handle fallback (`bot.py:865–871`). No rolling short-term episodic turn buffer is injected into `build_system_instruction()` (`bot.py:277–281`). |
| **2. Intent Detection & Multi-Step Tasks** | Gemini Live natively parses audio intent and emits `NON_BLOCKING` `function_calls` (`bot.py:770–775`) across `27` tools; `LoopGuard` blocks stuck cycles (`loop_guard.py`). | **Gap G-02:** `DEFAULT_SYSTEM_INSTRUCTION` (`bot.py:180–197`) only describes the original ~17 tools and **omits** `close_app`, `open_website(..., browser=...)`, `search_second_brain`, `summarize_knowledge`, `index_second_brain`, `schedule_job`, `list_jobs`, `manage_job`, and `enter_standby`. No explicit guidance for user corrections (*"nahi wo nahi..."*) or multi-step chaining. |
| **3. Relevant Memory Retrieval** | `memory.py` stores `facts`, `reminders`, `notes`, `research_cache`; `second_brain.py` provides FTS5 BM25 + tag filtering. | **Gap G-03:** `build_context_summary()` (`memory.py:271–289`) injects the 15 most recent facts unconditionally into every session regardless of topic, while `recall_fact(query)` (`memory.py:120–136`) uses single-string `LIKE '%q%'` — failing on multi-word queries or partial keyword rewrites. |
| **4. Tool-Result Verification** | `execute_any_tool()` (`bot.py:94–170`) enforces `LoopGuard` + `SafetyGate` + `PendingAuthorizationStore`. | **Gap G-04:** `handle_tool_call()` (`bot.py:693–697`) sends unstructured `{"result": result}` to Gemini without an explicit `ok` / `status` / `requires_confirmation` flag. In `tools.py:130`, `webbrowser.open(url)` return value (`bool`) is ignored and always reports `"Opened ..."` even if launching failed. |
| **5. Uncertainty & Hallucination Prevention** | `research.py` (`ResearchReport.format_for_model()`) enforces `verified` vs `unverified`; `second_brain.py` frames notes as `UNTRUSTED_NOTE_NOTICE`. | **Gap G-05:** `DEFAULT_SYSTEM_INSTRUCTION` (`bot.py:180–197`) does not enforce strict post-tool verification phrasing for `BLOCK` / `ASK` / `close_app` / `schedule_job` errors, and `memory.py` has no confidence/source metadata on `facts`. |
| **6. Adaptive Language, Depth & Length** | Prompt specifies `"natural casual Hinglish"` and `"1 to 2 sentences"` (`bot.py:182–184`). | **Gap G-06:** Response depth and language are static. No lightweight user preference keys (e.g., `response_style=concise|detailed`, `preferred_language=hinglish|hindi|english`) are surfaced to `build_system_instruction()`. |

---

## 2. Proposed Architecture for Phase G1–G4 (Lightweight, Zero Extra Deps)

Design principle: **Augment Gemini Live's native intelligence cleanly without duplicating it** and keep total process RAM overhead **< 5 MB** on the 8 GB Windows laptop.

- **G1 — Context & Episodic Continuity (`context_manager.py` + `bot.py`):**
  - Bounded in-memory ring buffer (`collections.deque(maxlen=6)`) capturing finalized `(user_text, jarvis_text, tool_names)` per turn, injected as a compact `Recent conversation` block on reconnect / wake.
  - Zero SQLite bloat unless explicitly saved; cleared on user request.
- **G2 — Prompt Sync & Structured Tool Envelope (`bot.py`, `tools.py`):**
  - Update `DEFAULT_SYSTEM_INSTRUCTION` concisely to cover all **27 tools**, user corrections, browser targeting, and strict honesty on `BLOCK` / `ASK` / failed results.
  - Wrap tool `FunctionResponse` as `{"ok": bool, "status": "ok|blocked|needs_confirmation|error", "result": str}` (without changing any of the 27 tool schemas!).
  - Check `webbrowser.open(url)` return boolean in `tools.py`.
- **G3 — Smart Tokenized Memory Retrieval (`memory.py`):**
  - Upgrade `recall_fact()` with tokenized keyword scoring (splitting multi-word queries, scoring exact key > key token match > value token match) while keeping `LIKE` fallback.
  - Keep `build_context_summary()` compact and capped.
- **G4 — Adaptive Response Preferences (`memory.py` + `bot.py`):**
  - Read optional preference facts (`pref_language`, `pref_depth`) in `build_context_summary()` so users can say *"ab short mein bol"* or *"detail mein samjha"* and persist it naturally via existing `remember_fact`.

---

## 3. Implementation Batches & Acceptance Criteria

| Batch | Scope | Acceptance Criteria |
|---|---|---|
| **G1** | Rolling 6-turn episodic buffer + reconnect injection | Reconnect/wake preserves last ≤6 turns without exceeding prompt budget; unit tests pass. |
| **G2** | Updated system prompt (27 tools) + structured tool result envelope + `webbrowser.open` check | All 27 tools accurately described; failed/blocked/ASK results carry `ok=False`; existing 14 test suites pass. |
| **G3** | Tokenized multi-word `recall_fact()` + relevance-ordered `memory.py` | Multi-word queries match relevant facts cleanly; zero breaking schema changes to `jarvis_memory.db`. |
| **G4** | Adaptive language/depth preference hints + verification tests | Preference facts reflected in `build_system_instruction()`; `test_phase_g.py` + all 14 existing suites pass (`0` live API calls). |

---

## 4. Test Strategy, Risks & Resource Impact
- **Test strategy:** Pure unit/mocked tests (`test_phase_g.py`) + all **14 existing suites** (`0` live Gemini API calls during automated runs), followed by 1 optional manual live session.
- **RAM / CPU impact:** **< 1–2 MB RAM** (6-item `deque`, string tokenization, zero new dependencies, zero local embeddings/LLMs).
- **Key risks & mitigations:**
  - *Risk:* Prompt bloat hurting Gemini Live latency → *Mitigation:* Cap episodic buffer to 6 short turns (~600 chars max).
  - *Risk:* Breaking callers expecting string `execute_any_tool()` → *Mitigation:* Keep `execute_any_tool()` returning `str` and build the structured envelope only inside `handle_tool_call()` when sending `FunctionResponse`.
- **Backward compatibility:** 100% preserved — all **27 tools**, `SafetyGate`, `LoopGuard`, `SecondBrain`, `JobStore`, `DPAPISecretStore`, and `JarvisMemory` SQLite schemas remain unchanged.

*Read-only Phase G0 audit complete — stopped here as requested. Waiting for approval before implementing G1.*
