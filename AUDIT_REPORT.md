# JARVIS EVOLVE — Dual-Engine Code Audit Report

**Project:** `C:\Users\helen\.gemini\antigravity\scratch\hinglish-voice-bot`
**Date:** 2026-12-24
**Mode:** Audit & setup-planning only — **no application code refactored, no Git initialized, no cloud code uploaded, no Docker started.**

---

## 1. Phase 0 — Pre-Flight Report

| Check | Status | Evidence |
|---|---|---|
| **Application Modules** | **19 `.py` files** | `bot.py` (829), `research.py` (683), `safety_gate.py` (454), `tools.py` (476), `document_parser.py` (322), `lifecycle.py` (320), `providers.py` (293), `loop_guard.py` (269), `memory.py` (266), `hud.py` (258), `knowledge_index.py` (253), `wake_word.py` (175), `vault_resolver.py` (167), `secrets_store.py` (144), `second_brain.py` (131), `knowledge_retriever.py` (127), `vision_engine.py` (113), `screen_vision.py` (95), `ollama_bench.py` (60) |
| **Test Suites** | **11 `test_*.py` files** | All **11/11** passed (`EXIT=0`) |
| **Live Tool Registry** | **24 total, 24 unique** | `18` base (`tools.py`), `1` research, `1` vision, `3` Second Brain, `1` `enter_standby` |
| **Git Repository (`.git`)** | **NOT initialized** | Not initialized per strict rules (requires explicit approval) |
| **`.gitignore`** | **MISSING** | Must be created before initializing Git or running CodeRabbit CLI |
| **Secrets / Sensitive Files** | **Checked (none printed)** | `.env`: absent (key in Windows User env); `secrets.dpapi.json`: absent; `second_brain_config.json`: absent; **local SQLite DBs present:** `jarvis_memory.db`, `second_brain_index.db`; **8 backup dirs:** `_backup_*` |
| **Installed Tools** | Partial | `git`: FOUND (`C:\Program Files\Git\cmd\git.exe`) · `docker`: **NOT INSTALLED** · `coderabbit`: **NOT INSTALLED** · `sonar-scanner`: **NOT INSTALLED** |
| **System RAM** | **CRITICAL** | `7.79 GB` total, **`0.81 GB` free (`89%` load)** — **unsafe to start Docker + SonarQube** |
| **Disk Space (`C:`)** | OK | `475.8 GB` total, **`106.9 GB` free** |
| **Port `9000`** | Free | Available for local SonarQube later |

---

## 2. Tool Coverage Status

| Engine | Coverage Status | Reason / Next Action |
|---|---|---|
| **CodeRabbit CLI** | **Not run (not installed)** | Requires explicit approval for hosted cloud review + Git init + `.gitignore` first. Official docs: https://docs.coderabbit.ai/cli |
| **SonarQube Community Build** | **Not run (Docker missing + low RAM)** | Docker Desktop is not installed and free RAM is **`0.81 GB`** (SonarQube requires 2–4 GB dedicated RAM). Official docs: https://docs.sonarsource.com/sonarqube-community-build/server-installation/from-docker-image/set-up-and-start-container |
| **Manual Static / AST Audit** | **100% of 19 app modules** | Automated AST scan + targeted manual logic review across runtime, safety, research, vision, memory, Second Brain, and provider modules |
| **Automated Test Suites** | **11/11 suites passed** | Controlled 2-batch execution; mocked/offline unless noted |

---

## 3. Cross-Validated Findings

| ID | Priority | Classification | Location | Description & Evidence | Suggested Fix |
|---|---|---|---|---|---|
| **F-01** | **P1** | **SECURITY RISK** *(Process/Workflow)* | Project root (`.gitignore` missing) | No `.gitignore` exists. Initializing Git or running hosted reviews risks committing `jarvis_memory.db`, `second_brain_index.db`, `.env`, `secrets.dpapi.json`, `second_brain_config.json`, `__pycache__/`, and 8 `_backup_*` folders. | Create strict `.gitignore` **before** `git init` or any CodeRabbit run. |
| **F-02** | **P1** | **RELIABILITY RISK** | `research.py` (`DefaultSearchProvider`) | Live search relies on `TAVILY_API_KEY` (not yet set). `GeminiGroundedSearchProvider` returns `429 RESOURCE_EXHAUSTED` on free tier; `DuckDuckGoSearchProvider` returns `HTTP 202` CAPTCHA. | Add free-tier `TAVILY_API_KEY` in `.env` (no credit card required). |
| **F-03** | **P2** | **PERFORMANCE ISSUE** | `bot.py` (`banner`) / `test_phase*.py` | Legacy print strings in `test_phase3.py`, `test_phase_c.py`, `test_phase_b2.py`, and `test_phase_b.py` still print historical `tools=17` / `total_live_tools=19` even though live registry is **24**. | Update test summary printouts only (non-breaking cosmetic fix). |
| **F-04** | **P2** | **RELIABILITY RISK** | `bot.py` (`asyncio.to_thread` on `look_at_screen`) | Cancelling an awaiting coroutine in Python does **not** kill the underlying HTTP worker thread (mitigated by `HttpOptions(timeout=20000)` in `vision_engine.py`, but slow requests still linger up to 20s). | Optionally keep a dedicated bounded executor or lower timeout to `15000ms` during shutdown. |
| **F-05** | **P2** | **RELIABILITY RISK** | `wake_word.py` | Local `System.Speech` uses PowerShell subprocess default audio device rather than `--input-device` index, so wake word may listen on silent Intel Array `[1]` instead of `realme Buds T01` `[2]`. | Document or pass default device check before enabling `--wake-word`. |
| **F-06** | **P3** | **MAINTAINABILITY ISSUE** | 7 files (17 sites) | Broad `except Exception: pass` cleanup handlers: `bot.py` (6), `hud.py` (4), `lifecycle.py` (3), `safety_gate.py` (1), `screen_vision.py` (1), `tools.py` (1), `wake_word.py` (1). No secrets leaked; mostly teardown cleanup. | Leave safe teardown intact or add optional debug logging. |
| **F-07** | **P3** | **MAINTAINABILITY ISSUE** | Project root | 8 accumulated `_backup_*` folders clutter the workspace root. | After Git init + initial commit, archive/remove old backups with approval. |
| **F-08** | **P3** | **FALSE POSITIVE (checked)** | `tools.py`, `research.py`, `secrets_store.py` | AST scan confirmed **`0` `shell=True`**, **`0` bare `except:`**, **`0` hardcoded API keys**, and **`0` `TODO/FIXME/HACK`** across all 19 app files. | No action needed. |

---

## 4. Missing Test Coverage Observations
1. **No live `TavilySearchProvider` verification** yet (`TAVILY_API_KEY` not configured).
2. **No live Ollama (`qwen2.5:1.5b`) benchmark** yet (Ollama installation was interrupted by server restart).
3. **No live Second Brain retrieval test** against your real Obsidian/notes vault (`second_brain_config.json` not yet created).
4. **No explicit unit test** for `close_app('explorer')` blocking inside `test_phase_d1.py` (verified via inline check only).
5. **No explicit unit test** for `open_website(..., browser='brave')` inside a permanent `test_*.py` file.

---

## 5. Test Execution Evidence (2 Controlled Batches)

| Batch | Test Suite | Exit | Result | Runtime | Mode |
|---|---|---|---|---|---|
| 1 | `test_phase_d1.py` | `0` | **15/15 OK** | `0.353s` | Mocked/unit |
| 1 | `test_phase_d2.py` | `0` | **7/7 OK** | `0.228s` | Real Windows DPAPI + unit |
| 1 | `test_phase_d2_5.py` | `0` | **5/5 OK** | `0.118s` | Mocked/async |
| 1 | `test_phase_e.py` | `0` | **7/7 OK** | `1.131s` | Real temp files + SQLite FTS5 |
| 1 | `test_phase_f1.py` | `0` | **4/4 OK** | `0.012s` | Mocked/unit |
| 1 | `test_research_restore.py` | `0` | **8/8 OK** | `0.477s` | Mocked/offline |
| 2 | `test_phase3.py` | `0` | **PASS** | — | Mocked/unit |
| 2 | `test_phase_c.py` | `0` | **PASS** | — | Mocked/unit |
| 2 | `test_phase_b2.py` | `0` | **PASS** | — | Real Tkinter HUD + unit |
| 2 | `test_phase_b.py` | `0` | **PASS** | — | Unit/async |
| 2 | `test_phase4.py` | `0` | **PASS** | — | Unit |

**Gemini API calls made during this audit:** **`0`**.

---

## 6. Proposed Configs (Not Yet Written — Awaiting Approval)

### Proposed `.gitignore`
```gitignore
.env
*.env
secrets.dpapi.json
second_brain_config.json
*.db
*.db-journal
*.db-wal
__pycache__/
*.pyc
.venv/
venv/
_backup_*/
*.log
```

### Proposed `.coderabbit.yaml`
```yaml
language: "en-US"
reviews:
  auto_review:
    enabled: false
  instructions: >
    Focus on Python 3.14 async correctness, race conditions, task cancellation,
    thread shutdown safety (Tkinter), SQLite transactions/concurrency, Windows
    path handling, Safety Gate/Loop Guard bypasses, API timeouts/retries, and
    secret redaction. Do not suggest rewriting the architecture or adding heavy
    dependencies unsuitable for an 8 GB RAM Windows laptop.
```

### Proposed `sonar-project.properties` (Only after Docker + RAM freed)
```properties
sonar.projectKey=jarvis-hinglish-voice-bot
sonar.sources=.
sonar.tests=.
sonar.test.inclusions=test_*.py
sonar.exclusions=**/__pycache__/**,**/_backup_*/**,**/.venv/**,**/venv/**,**/*.db,test_*.py
sonar.python.version=3.14
```

---

## 7. Prioritized Remediation Roadmap (Awaiting Approval)
1. **P1 (Immediate, safe):** Create `.gitignore` → initialize Git (if desired) → commit clean baseline.
2. **P1 (Research):** Add free-tier `TAVILY_API_KEY` to `.env` and run 1 live `web_search` check.
3. **P2 (Tests):** Add permanent unit tests for `close_app` safety blocking and `open_website(..., browser=...)`.
4. **P2 (Optional Cloud Review):** Install & authenticate **CodeRabbit CLI** (`https://docs.coderabbit.ai/cli`) only after `.gitignore` is in place and you approve hosted code review.
5. **P3 (Optional Local Static Analysis):** Install Docker Desktop / SonarQube **only** when free RAM is `>= 3–4 GB` (not recommended while free RAM is `0.81 GB`).

*Audit complete — stopped here as requested. No fixes applied.*
