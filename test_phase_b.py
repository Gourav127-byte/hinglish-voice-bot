"""Automated tests for JARVIS EVOLVE — Phase B: Lifecycle & Reliability Engine."""

import asyncio
import pathlib
import tempfile
import threading

import bot
import hud
import lifecycle
import memory
import tools


def test_state_transitions_and_terminal_shutdown():
    log = []
    seen_hud = []
    sm = lifecycle.AssistantStateManager(
        initial=lifecycle.AssistantState.STANDBY,
        logger=log.append,
    )
    sm.subscribe(lambda _old, new, _r: seen_hud.append(new.value.lower()))

    # 1. STANDBY -> CONNECTING -> LISTENING
    assert sm.transition(lifecycle.AssistantState.CONNECTING, "wake")
    assert sm.transition(lifecycle.AssistantState.LISTENING, "connected")
    assert sm.state == lifecycle.AssistantState.LISTENING

    # Reject invalid transition directly STANDBY -> SPEAKING after returning to STANDBY
    assert sm.transition(lifecycle.AssistantState.STANDBY, "sleep")
    assert not sm.transition(lifecycle.AssistantState.SPEAKING, "invalid")
    assert sm.state == lifecycle.AssistantState.STANDBY

    # 2. Wake again after standby (cycle 2)
    assert sm.transition(lifecycle.AssistantState.CONNECTING, "wake 2")
    assert sm.transition(lifecycle.AssistantState.LISTENING, "connected 2")

    # 3. Stale-version guard prevents old async task from overwriting newer state
    assert sm.transition(lifecycle.AssistantState.EXECUTING_ACTION, "tool start")
    _, old_ver = sm.snapshot()
    assert sm.transition(lifecycle.AssistantState.SPEAKING, "model started speaking")
    assert not sm.transition_if_version(old_ver, lifecycle.AssistantState.LISTENING, "stale tool done")
    assert sm.state == lifecycle.AssistantState.SPEAKING

    # 4. Graceful SHUTTING_DOWN is terminal
    assert sm.transition(lifecycle.AssistantState.SHUTTING_DOWN, "user close")
    assert not sm.transition(lifecycle.AssistantState.LISTENING, "cannot revive")
    assert not sm.transition(lifecycle.AssistantState.STANDBY, "cannot revive", force=True)
    assert sm.state == lifecycle.AssistantState.SHUTTING_DOWN

    # 5. All synced HUD states exist in hud.STATE_COLORS
    assert seen_hud, "Expected HUD state notifications"
    for key in seen_hud:
        assert key in hud.STATE_COLORS, f"Missing HUD state color: {key}"


def test_sleep_phrase_matching():
    for ok in (
        "Sleep Jarvis",
        "sleep jarvis.",
        "So ja Jarvis",
        "ok so ja jarvis now",
        "Go to standby",
        "Jarvis standby",
    ):
        assert lifecycle.matches_sleep_phrase(ok), f"Should match sleep phrase: {ok}"

    for bad in (
        "sleep",
        "standby",
        "jarvis",
        "I need to sleep early today because I have college tomorrow morning",
        "please explain how computers go to sleep mode in Windows",
        "",
    ):
        assert not lifecycle.matches_sleep_phrase(bad), f"Should NOT match sleep phrase: {bad}"


def test_reconnect_classification_and_backoff():
    assert lifecycle.is_permanent_error(ValueError("bad config"))
    assert lifecycle.is_permanent_error(RuntimeError("401 UNAUTHENTICATED api key invalid"))
    assert lifecycle.is_permanent_error(RuntimeError("404 model not found"))
    assert not lifecycle.is_permanent_error(ConnectionError("WebSocket closed unexpectedly"))
    assert not lifecycle.is_permanent_error(TimeoutError("network timeout"))

    d1 = lifecycle.compute_backoff_delay(1, base=1.0, cap=15.0, jitter=0.2)
    d2 = lifecycle.compute_backoff_delay(2, base=1.0, cap=15.0, jitter=0.2)
    d5 = lifecycle.compute_backoff_delay(5, base=1.0, cap=15.0, jitter=0.2)
    assert 0.75 <= d1 <= 1.25
    assert 1.5 <= d2 <= 2.5
    assert d5 <= 18.0


async def test_async_reminders_queue_and_wake_cleanup():
    # 1. Stale mic_queue draining
    q: asyncio.Queue[bytes] = asyncio.Queue()
    for _ in range(5):
        q.put_nowait(b"\x00\x01")
    dropped = lifecycle.drain_queue(q)
    assert dropped == 5 and q.empty()

    # 2. Persistent reminder notification during STANDBY + duplicate prevention
    fired = []
    with tempfile.TemporaryDirectory() as td:
        mem = memory.JarvisMemory(pathlib.Path(td) / "rem_test.db")
        mem.add_reminder(5, "Revise OS deadlock")
        with mem._connect() as conn:
            conn.execute("UPDATE reminders SET due_at = ?", ("2000-01-01T00:00:00",))
            conn.commit()

        svc = lifecycle.ReminderService(mem, poll_interval=0.05, on_due=fired.append)
        svc.start()
        await asyncio.sleep(0.18)
        await svc.stop()

        assert fired == ["Revise OS deadlock"], f"Unexpected reminders fired: {fired}"
        assert svc.check_once() == [], "Duplicate reminder fired!"

    # 3. wait_for_standby_wake manual wake + clean task cancellation
    sm = lifecycle.AssistantStateManager(initial=lifecycle.AssistantState.STANDBY)
    manual_wake = asyncio.Event()
    stop_evt = asyncio.Event()
    wake_cancel = threading.Event()

    async def trigger_wake():
        await asyncio.sleep(0.05)
        manual_wake.set()

    asyncio.create_task(trigger_wake())
    res = await bot.wait_for_standby_wake(
        sm, wake_detector=None, wake_avail=False,
        wake_cancel=wake_cancel, manual_wake_event=manual_wake,
        stop_event=stop_evt, hud=None,
    )
    assert res is True


def test_reconnect_exhaustion_returns_to_standby():
    sm = lifecycle.AssistantStateManager(initial=lifecycle.AssistantState.LISTENING)
    for attempt in range(1, bot.MAX_RECONNECT_ATTEMPTS + 1):
        assert sm.transition(lifecycle.AssistantState.RECONNECTING, f"attempt {attempt}")
        assert sm.transition(lifecycle.AssistantState.CONNECTING, "retry")
    assert sm.transition(lifecycle.AssistantState.ERROR, "exhausted")
    assert sm.transition(lifecycle.AssistantState.STANDBY, "fallback standby")
    assert sm.state == lifecycle.AssistantState.STANDBY


def main():
    test_state_transitions_and_terminal_shutdown()
    test_sleep_phrase_matching()
    test_reconnect_classification_and_backoff()
    test_reconnect_exhaustion_returns_to_standby()
    asyncio.run(test_async_reminders_queue_and_wake_cleanup())
    assert len(tools.JARVIS_TOOL_DECLARATIONS) >= 17
    print("PHASE_B_TESTS_PASSED | checks=all_passed | tools=17 | states=10")


if __name__ == "__main__":
    main()
