"""Automated tests for JARVIS Reliability Hardening Batch 1."""

import asyncio
import fnmatch
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import bot
import tools
from safety_gate import SafetyDecision, evaluate_tool_action
from screen_vision import CaptureResult
from vision_engine import VisionEngine
from wake_word import WakeWordDetector, validate_input_device


class TestGitignoreSecurity(unittest.TestCase):
    def test_gitignore_protects_secrets_and_allows_env_example(self):
        gi = Path(__file__).resolve().parent / ".gitignore"
        self.assertTrue(gi.exists())
        lines = [ln.strip() for ln in gi.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self.assertIn(".env", lines)
        self.assertIn(".env.*", lines)
        self.assertIn("!.env.example", lines)
        self.assertIn("secrets.dpapi.json", lines)
        self.assertIn("second_brain_config.json", lines)
        self.assertIn("*.db", lines)
        self.assertIn("_backup_*/", lines)
        self.assertIn("*.gguf", lines)


class TestWakeWordDeviceSelection(unittest.TestCase):
    def test_default_device_preserved(self):
        ok, desc = validate_input_device(None)
        self.assertTrue(ok)
        self.assertEqual(desc, "default")
        det = WakeWordDetector()
        self.assertIsNone(det.input_device)

    def test_explicit_and_invalid_and_output_only_devices(self):
        with patch("sounddevice.query_devices", return_value={"name": "realme Buds T01", "max_input_channels": 1}):
            ok, desc = validate_input_device(2)
            self.assertTrue(ok)
            self.assertIn("realme", desc)

        with patch("sounddevice.query_devices", return_value={"name": "Speakers", "max_input_channels": 0}):
            ok, desc = validate_input_device(4)
            self.assertFalse(ok)
            self.assertIn("no input channels", desc)

        with patch("sounddevice.query_devices", side_effect=ValueError("Invalid device")):
            ok, desc = validate_input_device(99)
            self.assertFalse(ok)
            self.assertIn("unavailable", desc)

    def test_disconnected_stream_handled_gracefully(self):
        det = WakeWordDetector(input_device=2)
        fake_proc = MagicMock()
        fake_proc.stdin = MagicMock()
        with patch("wake_word.validate_input_device", return_value=(True, "Headset")), \
             patch("sounddevice.RawInputStream", side_effect=OSError("Device disconnected")):
            self.assertFalse(det._start_audio_pump(fake_proc))
            self.assertIsNone(det._audio_stream)


class TestVisionCancellationLifecycle(unittest.TestCase):
    def _dummy_capture(self):
        return CaptureResult(jpeg_bytes=b"\xff\xd8\xff", width=1280, height=720, original_width=1920, original_height=1080, byte_size=3)

    def test_pre_capture_cancellation_skips_capture_and_api(self):
        cap_fn = MagicMock(side_effect=self._dummy_capture)
        cli_fn = MagicMock()
        eng = VisionEngine(capture_fn=cap_fn, client_factory=cli_fn)
        ev = threading.Event()
        ev.set()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            out = eng.analyze_screen("test", authorized=True, cancel_event=ev)
        self.assertIn("cancelled", out.lower())
        cap_fn.assert_not_called()
        cli_fn.assert_not_called()
        self.assertFalse(eng._in_flight_lock.locked())

    def test_mid_flight_cancellation_discards_stale_result_and_releases_lock(self):
        ev = threading.Event()

        class _SlowClient:
            class models:
                @staticmethod
                def generate_content(**kwargs):
                    ev.set()  # simulate cancellation arriving during HTTP call
                    return MagicMock(text="Stale screen description")

        eng = VisionEngine(capture_fn=self._dummy_capture, client_factory=lambda _k: _SlowClient())
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            out = eng.analyze_screen("test", authorized=True, cancel_event=ev)
        self.assertIn("stale result discarded", out.lower())
        self.assertFalse(eng._in_flight_lock.locked())

    def test_timeout_releases_lock_cleanly(self):
        class _TimeoutClient:
            class models:
                @staticmethod
                def generate_content(**kwargs):
                    raise TimeoutError("HTTP 20s timeout")

        eng = VisionEngine(capture_fn=self._dummy_capture, client_factory=lambda _k: _TimeoutClient())
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            out = eng.analyze_screen("test", authorized=True)
        self.assertIn("Vision API error", out)
        self.assertFalse(eng._in_flight_lock.locked())

    def test_503_unavailable_falls_back_to_secondary_model(self):
        called_models = []

        class _FallbackClient:
            class models:
                @staticmethod
                def generate_content(model=None, contents=None):
                    called_models.append(model)
                    if model == "gemini-3.5-flash-lite":
                        raise RuntimeError("503 UNAVAILABLE. high demand")
                    return MagicMock(text="Fallback model saw VS Code.")

        eng = VisionEngine(capture_fn=self._dummy_capture, client_factory=lambda _k: _FallbackClient())
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            out = eng.analyze_screen("test", authorized=True)
        self.assertEqual(called_models, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])
        self.assertIn("Fallback model saw VS Code.", out)
        self.assertFalse(eng._in_flight_lock.locked())

    def test_cancel_tool_calls_signals_cancel_event(self):
        async def _run():
            t = asyncio.create_task(asyncio.sleep(5))
            ev = threading.Event()
            running = {"c1": t}
            events = {"c1": ev}
            cids = set()
            res = bot.cancel_tool_calls(["c1"], running, cids, events)
            self.assertEqual(res, ["c1"])
            self.assertTrue(ev.is_set())
            self.assertNotIn("c1", running)
            self.assertNotIn("c1", events)
            try:
                await t
            except asyncio.CancelledError:
                pass

        asyncio.run(_run())


class TestToolRegistryAndBrowserGuard(unittest.TestCase):
    def test_24_unique_tools_and_close_app_and_browser_checks(self):
        names = [d.name for d in bot.ALL_TOOL_DECLARATIONS]
        self.assertGreaterEqual(len(names), 24)
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(evaluate_tool_action("close_app", {"app_name": "explorer"}).decision, SafetyDecision.BLOCK)
        self.assertEqual(evaluate_tool_action("close_app", {"app_name": "notepad"}).decision, SafetyDecision.SAFE)
        with patch("subprocess.Popen") as mp:
            out = tools.open_website("linkedin", browser="brave")
            self.assertIn("in brave", out)
            mp.assert_called_once_with(["brave", "https://www.linkedin.com"], shell=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
