"""Automated tests for JARVIS EVOLVE Phase D2:
  - Windows DPAPI Secret Store (secrets_store.py)
  - Fuzzy Wake-Word Matcher (wake_word.py)
  - Gemini Live Session Resumption config (bot.py)
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
from secrets_store import DPAPISecretStore, get_gemini_api_key
from wake_word import match_wake_phrase


class TestDPAPISecretStore(unittest.TestCase):
    def test_round_trip_and_no_plaintext_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "secrets.dpapi.json"
            if sys.platform == "win32":
                store = DPAPISecretStore(path=p)
            else:
                store = DPAPISecretStore(
                    path=p,
                    protect_fn=lambda b: bytes(x ^ 0x5A for x in b),
                    unprotect_fn=lambda b: bytes(x ^ 0x5A for x in b),
                )

            secret_val = "test_secret_value_not_real_12345"
            store.set_secret("gemini_api_key", secret_val)
            self.assertTrue(p.exists())
            raw_disk = p.read_text(encoding="utf-8")
            self.assertNotIn(secret_val, raw_disk)

            self.assertEqual(store.get_secret("gemini_api_key"), secret_val)
            self.assertEqual(store.list_keys(), ["gemini_api_key"])
            self.assertTrue(store.delete_secret("gemini_api_key"))
            self.assertIsNone(store.get_secret("gemini_api_key"))
            self.assertFalse(store.delete_secret("gemini_api_key"))

    def test_rejects_invalid_secret_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = DPAPISecretStore(path=Path(tmp) / "s.json")
            with self.assertRaises(ValueError):
                store.set_secret("../bad/name", "abc")

    def test_env_var_takes_precedence_over_store(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-key-123"}):
            self.assertEqual(get_gemini_api_key(), "env-key-123")


class TestFuzzyWakeWord(unittest.TestCase):
    def test_exact_and_fuzzy_matches(self):
        m1 = match_wake_phrase("Hey Jarvis, open chrome")
        self.assertTrue(m1.matched)
        self.assertEqual(m1.rest, "open chrome")
        self.assertEqual(m1.distance, 0)

        m2 = match_wake_phrase("Hey Jervis")
        self.assertTrue(m2.matched)
        self.assertEqual(m2.distance, 1)

        m3 = match_wake_phrase("Hi Jar vis what time is it")
        self.assertTrue(m3.matched)
        self.assertEqual(m3.rest, "what time is it")

        m4 = match_wake_phrase("Okay Jarvis, status batao")
        self.assertTrue(m4.matched)
        self.assertEqual(m4.rest, "status batao")

    def test_rejects_mid_sentence_and_wrong_initial(self):
        self.assertFalse(match_wake_phrase("Yesterday I told jarvis about the exam").matched)
        self.assertFalse(match_wake_phrase("Hey Marvis").matched)
        self.assertFalse(match_wake_phrase("Jarvis").matched)

    def test_custom_wake_name(self):
        m = match_wake_phrase("Hey Friday, check battery", wake_name="Friday")
        self.assertTrue(m.matched)
        self.assertEqual(m.rest, "check battery")


class TestLiveResumptionConfig(unittest.TestCase):
    def test_build_config_includes_session_resumption(self):
        cfg_fresh = bot.build_config("Puck", "Test", use_thinking=False)
        self.assertIsNotNone(cfg_fresh.session_resumption)
        self.assertIsNone(cfg_fresh.session_resumption.handle)

        cfg_resume = bot.build_config("Puck", "Test", use_thinking=False, resume_handle="handle-abc")
        self.assertIsNotNone(cfg_resume.session_resumption)
        self.assertEqual(cfg_resume.session_resumption.handle, "handle-abc")


if __name__ == "__main__":
    unittest.main(verbosity=2)
