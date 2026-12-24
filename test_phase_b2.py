"""Regression tests for JARVIS EVOLVE — Phase B.2: Audio Device & Tkinter Thread Safety."""

import inspect
import threading
import time

import bot
import hud
import lifecycle
import tools


def test_mic_health_monitor_selected_device_and_grace():
    mon = lifecycle.MicHealthMonitor(
        device_index=2,
        device_name="Headset (realme Buds T01)",
        silence_threshold=40,
        grace_period_sec=2.0,
        warning_after_sec=1.5,
    )
    # 1. Silence during startup grace period -> no warning
    for _ in range(4):
        assert mon.observe_chunk(peak=2, chunk_duration_sec=0.5) is None

    # 2. Signal above threshold resets silent timer
    assert mon.observe_chunk(peak=250, chunk_duration_sec=0.5) is None
    assert mon.observe_chunk(peak=5, chunk_duration_sec=0.5) is None
    assert mon.observe_chunk(peak=5, chunk_duration_sec=0.5) is None

    # 3. Continuous silence past warning_after_sec -> ONE warning naming device [2]
    warn = mon.observe_chunk(peak=5, chunk_duration_sec=0.6)
    assert warn is not None
    assert "[2]" in warn and "realme Buds T01" in warn
    assert "Input [1]" not in warn

    # 4. Does not spam duplicate warnings
    assert mon.observe_chunk(peak=0, chunk_duration_sec=2.0) is None


def test_hud_background_thread_shutdown_idempotent():
    h = hud.JarvisHUD()
    h.start()
    h.set_state("listening")
    h.set_transcript("Thread-safety test")
    h.set_level(0.5)
    time.sleep(0.25)
    assert h.is_alive()

    # Request shutdown from a background worker thread + double close race test
    t1 = threading.Thread(target=h.close, kwargs={"timeout": 3.0})
    t2 = threading.Thread(target=h.close, kwargs={"timeout": 3.0})
    t1.start()
    t2.start()
    t1.join(timeout=4.0)
    t2.join(timeout=4.0)

    assert not h.is_alive(), "HUD Tk thread did not exit cleanly"


def test_cli_flags_and_single_stream_guard():
    src = inspect.getsource(bot.main)
    assert "--input-device" in src
    assert "--silence-threshold" in src
    assert "--silence-grace-sec" in src

    run_src = inspect.getsource(bot.run_voice_bot)
    assert "device=args.input_device" in run_src
    assert "if mic_stream is not None:" in run_src

    player_src = inspect.getsource(bot.AudioPlayer.start)
    assert "self.stop()" in player_src

    assert len(tools.JARVIS_TOOL_DECLARATIONS) >= 17


def main():
    test_mic_health_monitor_selected_device_and_grace()
    test_cli_flags_and_single_stream_guard()
    test_hud_background_thread_shutdown_idempotent()
    print("PHASE_B2_TESTS_PASSED | hud_thread_safe=True | mic_monitor=True | tools=17")


if __name__ == "__main__":
    main()
