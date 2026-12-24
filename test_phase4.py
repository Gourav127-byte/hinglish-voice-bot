"""Automated verification tests for JARVIS Phase 4 (Memory, Wake Word, HUD, Tools)."""

import pathlib
import tempfile

import bot
import hud
import memory
import tools
import wake_word


def run_tests():
    with tempfile.TemporaryDirectory() as td:
        db = pathlib.Path(td) / "test_memory.db"
        mem = memory.JarvisMemory(db)

        # 1. Long-term facts CRUD
        assert "Remembered" in mem.remember_fact("user_name", "Gourav")
        assert "Gourav" in mem.recall_fact("user_name")
        assert "Gourav" in mem.recall_fact("gour")
        assert "user_name = Gourav" in mem.list_memories()
        assert "user_name=Gourav" in mem.build_context_summary()

        # 2. Notes CRUD
        assert "Saved note" in mem.add_note("Revise DSA arrays")
        assert "Revise DSA arrays" in mem.list_notes()

        # 3. Persistent reminders + atomic pop_due
        assert "Reminder set" in mem.add_reminder(5, "Drink water")
        assert "Drink water" in mem.list_reminders()
        with mem._connect() as conn:
            conn.execute("UPDATE reminders SET due_at = ?", ("2000-01-01T00:00:00",))
            conn.commit()
        assert mem.pop_due_reminders() == ["Drink water"]
        assert mem.pop_due_reminders() == []

        # 4. Forget fact
        assert "Forgot" in mem.forget_fact("user_name")
        assert "No memory found" in mem.recall_fact("user_name")

    # 5. LiveConnectConfig + Tools + HUD + Wake Word modules
    cfg_std = bot.build_config("Puck", bot.DEFAULT_SYSTEM_INSTRUCTION, use_thinking=False)
    cfg_thk = bot.build_config("Puck", bot.DEFAULT_SYSTEM_INSTRUCTION, use_thinking=True)
    assert cfg_std.tools and len(tools.JARVIS_TOOL_DECLARATIONS) >= 17
    assert cfg_thk.thinking_config is not None
    assert "standby" in hud.STATE_COLORS
    assert "hey jarvis" in wake_word.WAKE_PHRASES

    print(
        f"PHASE4_TESTS_PASSED | tools={len(tools.JARVIS_TOOL_DECLARATIONS)} "
        f"| hud_states={len(hud.STATE_COLORS)} | wake_phrases={len(wake_word.WAKE_PHRASES)}"
    )


if __name__ == "__main__":
    run_tests()
