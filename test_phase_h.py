"""Automated tests for JARVIS EVOLVE Phase H (Reliability, Memory & Security Polish)."""

import asyncio
import datetime
import os
import tempfile
import threading
import unittest
import warnings
from pathlib import Path
from unittest.mock import MagicMock, patch

import bot
import lifecycle
import providers
import research
import secrets_store
import tools
import vision_engine
from jobs import JobStore, ScheduledJobService
from memory import JarvisMemory
from safety_gate import SafetyDecision, evaluate_tool_action
from screen_vision import CaptureResult


class TestPhaseHMemoryAndRecall(unittest.TestCase):
    def test_preferences_not_evicted_by_many_newer_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = JarvisMemory(db_path=Path(tmp) / "pref_evict.db")
            mem.remember_fact("pref_language", "Hinglish")
            mem.remember_fact("pref_depth", "concise")
            mem.remember_fact("response_style", "direct")
            # Insert 20 newer general facts with later timestamps
            with mem._lock, mem._connect() as conn:
                for i in range(20):
                    ts = f"2026-12-25T10:{i:02d}:00"
                    conn.execute(
                        "INSERT INTO facts (key, value, updated_at) VALUES (?, ?, ?)",
                        (f"fact_{i:02d}", f"value_{i:02d}", ts),
                    )
                conn.commit()

            ctx = mem.build_context_summary()
            self.assertIn("User preferences:", ctx)
            self.assertIn("pref_language=Hinglish", ctx)
            self.assertIn("pref_depth=concise", ctx)
            self.assertIn("response_style=direct", ctx)
            # General memory still capped to 15 newest facts
            self.assertIn("fact_19=value_19", ctx)
            self.assertNotIn("fact_00=value_00", ctx)

    def test_recall_fact_filters_stopwords_and_avoids_short_substrings(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = JarvisMemory(db_path=Path(tmp) / "recall.db")
            mem.remember_fact("laptop_os", "Windows 11")
            mem.remember_fact("college_name", "SVVV Indore")
            mem.remember_fact("ai", "Gemini")

            # Stopwords like "in", "at", "what", "is" must NOT spuriously match Windows / laptop
            miss = mem.recall_fact("what is in at the")
            self.assertTrue(miss.startswith("No memory found"))

            # Natural question with punctuation still matches relevant fact
            hit = mem.recall_fact("Which university in Indore do I study at?")
            self.assertIn("college_name = SVVV Indore", hit)

            # Exact short key still works
            short_hit = mem.recall_fact("ai")
            self.assertEqual(short_hit, "ai: Gemini")


class TestPhaseHSecretStoreParity(unittest.TestCase):
    def test_secret_or_env_precedence_and_dpapi_fallback(self):
        fake_store = MagicMock()
        fake_store.get_secret.return_value = "dpapi-secret-xyz"
        with patch.object(secrets_store, "default_secret_store", fake_store):
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(secrets_store.get_secret_or_env("gemini_api_key", "GEMINI_API_KEY"), "dpapi-secret-xyz")
                self.assertEqual(secrets_store.get_gemini_api_key(), "dpapi-secret-xyz")
            with patch.dict(os.environ, {"GEMINI_API_KEY": "env-wins"}, clear=True):
                self.assertEqual(secrets_store.get_gemini_api_key(), "env-wins")

    def test_vision_tavily_and_groq_use_secret_store_fallback(self):
        def _fake_capture():
            return CaptureResult(jpeg_bytes=b"\xff\xd8\xff", width=640, height=360, original_width=640, original_height=360, byte_size=3)

        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = MagicMock(text="DPAPI vision ok")
        eng = vision_engine.VisionEngine(capture_fn=_fake_capture, client_factory=lambda key: fake_client if key == "dpapi-gem" else None)

        with patch.dict(os.environ, {}, clear=True):
            with patch("vision_engine.get_gemini_api_key", return_value="dpapi-gem"):
                out = eng.analyze_screen("test", authorized=True)
                self.assertIn("DPAPI vision ok", out)

            with patch("secrets_store.default_secret_store.get_secret", side_effect=lambda k: {"tavily_api_key": "dpapi-tav", "groq_api_key": "dpapi-groq"}.get(k)):
                tav = research.TavilySearchProvider()
                self.assertEqual(tav._get_key(), "dpapi-tav")
                self.assertTrue(tav.is_configured())

                groq = providers.GroqProvider()
                self.assertEqual(groq._key(), "dpapi-groq")
                self.assertTrue(groq.is_available())


class TestPhaseHToolEnvelopeAndSafety(unittest.TestCase):
    def test_validation_and_not_found_messages_return_ok_false(self):
        error_samples = [
            "Both key and value are required.",
            "Note text was empty.",
            "Reminder message cannot be empty.",
            "Minutes must be between 0.1 and 10080 (7 days).",
            "No memory found matching 'quantum'.",
            "No memory found with key 'missing'.",
            "Empty search query.",
            "Empty YouTube query.",
            "Unknown website 'not a real site'. Try a full domain like example.com or a common site name.",
            "App 'malicious' is not in the safe allowlist. Supported: chrome.",
            "Job 'job_123' not found.",
            "Project 'foo' not found in C:\\scratch.",
            "Projects directory not found: C:\\scratch",
            "Screen analysis cancelled before capture.",
            "A screen analysis is already running. Please wait for it to finish.",
            "Screen captured, but Gemini returned an empty visual explanation.",
        ]
        for msg in error_samples:
            payload = bot.build_tool_response_payload(msg)
            self.assertFalse(payload["ok"], f"Expected ok=False for: {msg}")
            self.assertEqual(payload["status"], "error", f"Expected status='error' for: {msg}")

        # Normal success strings remain ok=True
        for ok_msg in ("Opened notepad.", "Remembered: name = Gourav", "Saved note: 'Buy milk'.", "Jobs: j1: Brief [daily]"):
            payload = bot.build_tool_response_payload(ok_msg)
            self.assertTrue(payload["ok"], f"Expected ok=True for: {ok_msg}")
            self.assertEqual(payload["status"], "ok")

    def test_close_app_explorer_is_blocked_and_browser_targeting_works(self):
        verdict = evaluate_tool_action("close_app", {"app_name": "explorer"})
        self.assertEqual(verdict.decision, SafetyDecision.BLOCK)
        out = bot.execute_any_tool("close_app", {"app_name": "explorer"})
        payload = bot.build_tool_response_payload(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["status"], "blocked")

        with patch("tools.subprocess.Popen") as popen_mock:
            res = tools.open_website("https://example.com", browser="brave")
            popen_mock.assert_called_once_with(["brave", "https://example.com"], shell=False)
            self.assertIn("brave", res.lower())

        bad_browser = tools.open_website("https://example.com", browser="unknownbrowser")
        self.assertFalse(bot.build_tool_response_payload(bad_browser)["ok"])

    def test_27_unique_tools_preserved(self):
        names = [d.name for d in bot.ALL_TOOL_DECLARATIONS]
        self.assertEqual(len(names), 27)
        self.assertEqual(len(set(names)), 27)


class TestPhaseHAsyncLifecycle(unittest.TestCase):
    def test_reminder_service_runs_off_loop_and_survives_errors(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                mem = JarvisMemory(db_path=Path(tmp) / "rem.db")
                mem.add_reminder(5, "First alert")
                with mem._connect() as conn:
                    conn.execute("UPDATE reminders SET due_at = ?", ("2000-01-01T00:00:00",))
                    conn.commit()

                loop_tid = threading.get_ident()
                seen_tids = []
                seen_msgs = []
                done = asyncio.Event()
                loop = asyncio.get_running_loop()

                def on_due(msg):
                    seen_tids.append(threading.get_ident())
                    seen_msgs.append(msg)
                    if len(seen_msgs) == 1:
                        raise RuntimeError("transient reminder callback failure")
                    loop.call_soon_threadsafe(done.set)

                svc = lifecycle.ReminderService(mem, poll_interval=0.05, on_due=on_due)
                svc.start()
                await asyncio.sleep(0.12)
                mem.add_reminder(5, "Second alert")
                with mem._connect() as conn:
                    conn.execute("UPDATE reminders SET due_at = ? WHERE message = ?", ("2000-01-01T00:00:00", "Second alert"))
                    conn.commit()
                await asyncio.wait_for(done.wait(), timeout=2.0)
                await svc.stop()

                self.assertEqual(seen_msgs, ["First alert", "Second alert"])
                self.assertTrue(all(tid != loop_tid for tid in seen_tids))

        asyncio.run(_run())

    def test_scheduler_has_no_iscoroutinefunction_deprecation(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                store = JobStore(db_path=Path(tmp) / "jobs.db")
                past = datetime.datetime.now() - datetime.timedelta(minutes=2)
                store.add_job("NoWarn", "Check", delay_minutes=0, repeat="once", now=past)
                done = asyncio.Event()

                async def on_due(_job):
                    done.set()

                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always", DeprecationWarning)
                    svc = ScheduledJobService(store, poll_interval=0.05, on_due=on_due)
                    svc.start()
                    await asyncio.wait_for(done.wait(), timeout=2.0)
                    await svc.stop()

                dep_msgs = [str(w.message) for w in caught if "iscoroutinefunction" in str(w.message)]
                self.assertEqual(dep_msgs, [])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
