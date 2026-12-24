"""Automated tests for JARVIS EVOLVE Phase F2 (Jobs, Fast Vision Primary, 27 Tools)."""

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import bot
import vision_engine
from jobs import JobStore, parse_repeat_spec
from safety_gate import SafetyDecision, evaluate_tool_action


class TestScheduledJobs(unittest.TestCase):
    def test_repeat_spec_parsing_and_validation(self):
        self.assertIsNone(parse_repeat_spec(""))
        self.assertIsNone(parse_repeat_spec("once"))
        self.assertEqual(parse_repeat_spec("daily"), "daily")
        self.assertEqual(parse_repeat_spec("Weekdays"), "weekdays")
        self.assertEqual(parse_repeat_spec("every 30 minutes"), "every 30m")
        self.assertEqual(parse_repeat_spec("every 2 hours"), "every 120m")
        with self.assertRaises(ValueError):
            parse_repeat_spec("every 1 minute")
        with self.assertRaises(ValueError):
            parse_repeat_spec("sometimes")

    def test_add_due_catchup_pause_resume_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = JobStore(db_path=Path(tmp) / "jobs.db")
            t0 = datetime.datetime(2026, 12, 24, 9, 0, 0)
            j = store.add_job("Morning Briefing", "Summarize reminders", delay_minutes=10, repeat="daily", now=t0)
            self.assertEqual(j.runs, 0)
            self.assertEqual(j.repeat_spec, "daily")

            # Far future (missed 3 days) -> fires ONCE and advances past `now`
            t_later = datetime.datetime(2026, 12, 27, 10, 0, 0)
            due = store.take_due_jobs(now=t_later)
            self.assertEqual(len(due), 1)
            self.assertEqual(due[0].id, j.id)
            self.assertEqual(store.take_due_jobs(now=t_later), [])

            updated = store.get_job(j.id)
            self.assertEqual(updated.runs, 1)
            self.assertEqual(updated.next_run_at, "2026-12-28T10:00:00")

            self.assertTrue(store.set_paused(j.id, True))
            self.assertTrue(store.get_job(j.id).paused)
            self.assertTrue(store.set_paused(j.id, False))
            self.assertFalse(store.get_job(j.id).paused)
            self.assertTrue(store.remove_job(j.id))
            self.assertIsNone(store.get_job(j.id))


class TestFastVisionAndToolRegistry(unittest.TestCase):
    def test_vision_uses_fast_flash_lite_primary_with_38_fallback(self):
        self.assertEqual(vision_engine.VISION_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(vision_engine.FALLBACK_VISION_MODEL, "gemini-3.8-flash")

    def test_27_unique_tools_and_jobs_safe(self):
        names = [d.name for d in bot.ALL_TOOL_DECLARATIONS]
        self.assertEqual(len(names), 27)
        self.assertEqual(len(set(names)), 27)
        for jtool in ("schedule_job", "list_jobs", "manage_job"):
            self.assertEqual(evaluate_tool_action(jtool, {}).decision, SafetyDecision.SAFE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
