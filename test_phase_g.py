"""Automated tests for JARVIS EVOLVE Phase G (G1–G4 Adaptive Intelligence)."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
import tools
from context_manager import EpisodicTurnBuffer
from memory import JarvisMemory


class TestPhaseG1EpisodicContinuity(unittest.TestCase):
    def test_ring_buffer_caps_turns_redacts_secrets_and_formats(self):
        buf = EpisodicTurnBuffer(max_turns=3)
        for i in range(5):
            buf.record_turn(
                f"Turn {i} with AIzaSySecretKey1234567890",
                f"Reply {i}",
                tools_used=["get_system_status"] if i == 4 else [],
            )
        self.assertEqual(len(buf), 3)
        ctx = buf.format_context()
        self.assertNotIn("AIzaSySecretKey1234567890", ctx)
        self.assertIn("[REDACTED_KEY]", ctx)
        self.assertIn("Turn 4", ctx)
        self.assertNotIn("Turn 0", ctx)
        self.assertIn("[tools: get_system_status]", ctx)

        # Injected into build_system_instruction
        sys_txt = bot.build_system_instruction("Base", episodic_buffer=buf)
        self.assertIn("Recent conversation", sys_txt)


class TestPhaseG2PromptAndToolEnvelope(unittest.TestCase):
    def test_system_instruction_mentions_all_key_new_tools(self):
        for name in (
            "close_app",
            "search_second_brain",
            "summarize_knowledge",
            "index_second_brain",
            "schedule_job",
            "list_jobs",
            "manage_job",
            "enter_standby",
        ):
            self.assertIn(name, bot.DEFAULT_SYSTEM_INSTRUCTION)

    def test_structured_tool_response_payload_classification(self):
        p_ok = bot.build_tool_response_payload("Opened notepad.")
        self.assertTrue(p_ok["ok"])
        self.assertEqual(p_ok["status"], "ok")

        p_blk = bot.build_tool_response_payload("Blocked for safety (secret_access): nope")
        self.assertFalse(p_blk["ok"])
        self.assertEqual(p_blk["status"], "blocked")

        p_ask = bot.build_tool_response_payload("Confirmation required (ref=abc): approve?")
        self.assertFalse(p_ask["ok"])
        self.assertEqual(p_ask["status"], "needs_confirmation")

        p_err = bot.build_tool_response_payload("Could not open https://example.com in the default browser.")
        self.assertFalse(p_err["ok"])
        self.assertEqual(p_err["status"], "error")

    def test_open_website_checks_webbrowser_return_bool(self):
        with patch("webbrowser.open", return_value=False):
            out = tools.open_website("https://example.com")
            self.assertTrue(out.startswith("Could not open"))


class TestPhaseG3AndG4MemoryAndPreferences(unittest.TestCase):
    def test_tokenized_multiword_recall_and_preferences_in_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = JarvisMemory(db_path=Path(tmp) / "g_mem.db")
            mem.remember_fact("college_name", "SVVV Indore")
            mem.remember_fact("favorite_language", "Python")
            mem.remember_fact("pref_language", "English")
            mem.remember_fact("pref_depth", "detailed")

            # Multi-word query that previously failed single-string LIKE '%q%'
            res = mem.recall_fact("Indore college")
            self.assertIn("college_name = SVVV Indore", res)

            # Preferences separated cleanly in build_context_summary
            ctx = mem.build_context_summary()
            self.assertIn("User preferences:", ctx)
            self.assertIn("pref_language=English", ctx)
            self.assertIn("Long-term user memory:", ctx)


if __name__ == "__main__":
    unittest.main(verbosity=2)
