"""Phase D2.5 Runtime Reliability & Integration Audit Tests."""

import asyncio
import inspect
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
import lifecycle
from secrets_store import DPAPISecretStore, get_gemini_api_key


class TestCancellationAndResumptionAudit(unittest.TestCase):
    def test_compute_backoff_signature_matches_bot_usage(self):
        sig = inspect.signature(lifecycle.compute_backoff_delay)
        params = set(sig.parameters.keys())
        self.assertIn("base", params, f"Expected 'base' param in {params}")
        self.assertIn("cap", params, f"Expected 'cap' param in {params}")

    def test_is_resumption_handle_error_classification(self):
        self.assertTrue(bot.is_resumption_handle_error(Exception("Session resumption handle expired")))
        self.assertTrue(bot.is_resumption_handle_error(Exception("Invalid session handle")))
        self.assertFalse(bot.is_resumption_handle_error(Exception("Connection reset by peer")))
        self.assertFalse(bot.is_resumption_handle_error(Exception("HTTP 429 quota exceeded")))

    def test_targeted_cancellation_leaves_unrelated_tool_running(self):
        async def _run():
            started_a = asyncio.Event()
            started_b = asyncio.Event()

            async def slow_a():
                started_a.set()
                await asyncio.sleep(5)
                return "A done"

            async def quick_b():
                started_b.set()
                await asyncio.sleep(0.05)
                return "B done"

            t_a = asyncio.create_task(slow_a())
            t_b = asyncio.create_task(quick_b())
            await started_a.wait()
            await started_b.wait()

            running = {"call-a": t_a, "call-b": t_b}
            cancelled_ids: set[str] = set()

            # Cancel only call-a plus an already-completed ghost id
            cancelled = bot.cancel_tool_calls(["call-a", "call-already-done"], running, cancelled_ids)
            self.assertEqual(cancelled, ["call-a"])
            self.assertNotIn("call-a", running)
            self.assertIn("call-b", running)
            # Late cancellation for already-done tool must NOT leak into cancelled_ids
            self.assertNotIn("call-already-done", cancelled_ids)
            self.assertIn("call-a", cancelled_ids)

            res_b = await t_b
            self.assertEqual(res_b, "B done")
            with self.assertRaises(asyncio.CancelledError):
                await t_a

        asyncio.run(_run())


class TestDPAPIRuntimeEdgeCases(unittest.TestCase):
    def test_missing_and_corrupt_store_fail_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.json"
            s_missing = DPAPISecretStore(path=missing)
            self.assertIsNone(s_missing.get_secret("gemini_api_key"))

            corrupt = Path(tmp) / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            s_corrupt = DPAPISecretStore(path=corrupt)
            self.assertIsNone(s_corrupt.get_secret("gemini_api_key"))

            bad_blob = Path(tmp) / "bad_blob.json"
            bad_blob.write_text('{"gemini_api_key": "!!!not-base64!!!"}', encoding="utf-8")
            s_bad = DPAPISecretStore(path=bad_blob)
            self.assertIsNone(s_bad.get_secret("gemini_api_key"))

    def test_env_absent_falls_back_to_dpapi_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "secrets.dpapi.json"
            if sys.platform == "win32":
                store = DPAPISecretStore(path=p)
            else:
                store = DPAPISecretStore(
                    path=p,
                    protect_fn=lambda b: b[::-1],
                    unprotect_fn=lambda b: b[::-1],
                )
            store.set_secret("gemini_api_key", "dpapi-fallback-test-key")
            with patch.dict(os.environ, {}, clear=True):
                with patch("secrets_store.default_secret_store", store):
                    self.assertEqual(get_gemini_api_key(), "dpapi-fallback-test-key")


if __name__ == "__main__":
    unittest.main(verbosity=2)
