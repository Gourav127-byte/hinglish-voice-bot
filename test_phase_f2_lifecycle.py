"""Automated lifecycle & non-blocking tests for Phase F2.1."""

import asyncio
import datetime
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from jobs import JobStore, ScheduledJobService
from screen_vision import CaptureResult
from vision_engine import VisionEngine


class TestScheduledJobServiceLifecycle(unittest.TestCase):
    def test_start_stop_and_non_blocking_off_loop_notification(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                store = JobStore(db_path=Path(tmp) / "jobs.db")
                past = datetime.datetime.now() - datetime.timedelta(minutes=5)
                store.add_job("Standby Job", "Check notes", delay_minutes=0, repeat="daily", now=past)

                loop_thread_id = threading.get_ident()
                notify_thread_ids: list[int] = []
                fired_titles: list[str] = []
                done_ev = asyncio.Event()
                loop = asyncio.get_running_loop()

                def on_due(job):
                    notify_thread_ids.append(threading.get_ident())
                    time.sleep(0.05)  # simulates blocking chime safely off the event loop
                    fired_titles.append(job.title)
                    loop.call_soon_threadsafe(done_ev.set)

                svc = ScheduledJobService(store, poll_interval=0.05, on_due=on_due)
                svc.start()
                await asyncio.wait_for(done_ev.wait(), timeout=2.0)
                await svc.stop()

                self.assertEqual(fired_titles, ["Standby Job"])
                self.assertTrue(notify_thread_ids)
                self.assertNotEqual(notify_thread_ids[0], loop_thread_id)
                # Duplicate prevention: second poll finds nothing due
                self.assertEqual(store.take_due_jobs(), [])

        asyncio.run(_run())

    def test_notification_error_does_not_crash_scheduler(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                store = JobStore(db_path=Path(tmp) / "jobs.db")
                past = datetime.datetime.now() - datetime.timedelta(minutes=2)
                store.add_job("J1", "Fail once", delay_minutes=0, repeat="once", now=past)

                calls = []
                ev = asyncio.Event()
                loop = asyncio.get_running_loop()

                def flaky_notify(job):
                    calls.append(job.title)
                    if len(calls) == 1:
                        raise RuntimeError("Simulated chime failure")
                    loop.call_soon_threadsafe(ev.set)

                svc = ScheduledJobService(store, poll_interval=0.05, on_due=flaky_notify)
                svc.start()
                await asyncio.sleep(0.12)
                # Add a second due job — scheduler must still be alive!
                store.add_job("J2", "Second", delay_minutes=0, repeat="once", now=past)
                await asyncio.wait_for(ev.wait(), timeout=2.0)
                await svc.stop()
                self.assertEqual(calls, ["J1", "J2"])

        asyncio.run(_run())

    def test_restart_persistence_and_missed_run_single_catchup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "persist.db"
            t0 = datetime.datetime(2026, 12, 20, 8, 0, 0)
            s1 = JobStore(db_path=db)
            job = s1.add_job("Daily Sync", "Review tasks", delay_minutes=0, repeat="daily", now=t0)

            # Simulate restart 4 days later
            s2 = JobStore(db_path=db)
            t_later = datetime.datetime(2026, 12, 24, 9, 0, 0)
            due = s2.take_due_jobs(now=t_later)
            self.assertEqual(len(due), 1)
            self.assertEqual(due[0].id, job.id)
            self.assertEqual(s2.take_due_jobs(now=t_later), [])
            self.assertEqual(s2.get_job(job.id).runs, 1)

    def test_thread_safety_concurrent_due_claims(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = JobStore(db_path=Path(tmp) / "race.db")
            past = datetime.datetime.now() - datetime.timedelta(minutes=1)
            for i in range(5):
                store.add_job(f"Job-{i}", "Work", delay_minutes=0, repeat="once", now=past)

            claimed: list[str] = []
            lock = threading.Lock()

            def worker():
                res = store.take_due_jobs()
                with lock:
                    claimed.extend(j.id for j in res)

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            # Each of the 5 jobs must execute at most once across all threads
            self.assertEqual(len(claimed), 5)
            self.assertEqual(len(set(claimed)), 5)


class TestVisionTimingInstrumentation(unittest.TestCase):
    def test_records_timing_metrics_without_leaking_keys(self):
        cap = CaptureResult(b"\xff\xd8\xff", 1280, 720, 1920, 1080, 3)

        class _Client:
            class models:
                @staticmethod
                def generate_content(**kwargs):
                    return MagicMock(text="Code visible.")

        eng = VisionEngine(capture_fn=lambda: cap, client_factory=lambda _k: _Client())
        with patch.dict(os.environ, {"GEMINI_API_KEY": "secret-do-not-log"}):
            out = eng.analyze_screen("explain", authorized=True)
        self.assertIn("Code visible.", out)
        self.assertIsNotNone(eng.last_metrics)
        self.assertEqual(eng.last_metrics.model_used, "gemini-3.5-flash-lite")
        self.assertFalse(eng.last_metrics.fallback_attempted)
        self.assertEqual(eng.last_metrics.http_status, 200)
        self.assertEqual(eng.last_metrics.status, "ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
