"""Automated tests for JARVIS EVOLVE — Phase 3: Screen Vision Engine (mocked API)."""

import inspect
import os
import threading
import time
from types import SimpleNamespace

from google.genai import types
from PIL import Image

import bot
import screen_vision
import tools
import vision_engine


def _fake_capture(w=1280, h=720):
    img = Image.new("RGB", (w, h), color=(20, 30, 50))
    return screen_vision.encode_image_to_jpeg(img, max_dim=1600, quality=78)


class FakeModels:
    def __init__(self, reply="Screen par ek Python SyntaxError dikh raha hai.", fail=False, delay=0.0):
        self.reply = reply
        self.fail = fail
        self.delay = delay
        self.calls = []

    def generate_content(self, *, model, contents):
        self.calls.append((model, contents))
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("Simulated vision API outage")
        return SimpleNamespace(text=self.reply)


class FakeClient:
    def __init__(self, models):
        self.models = models


def test_encode_resize_and_in_memory_only():
    big = Image.new("RGB", (2560, 1440), color=(40, 80, 120))
    cap = screen_vision.encode_image_to_jpeg(big, max_dim=1600, quality=78)
    assert cap.width == 1600 and cap.height == 900
    assert cap.original_width == 2560 and cap.original_height == 1440
    assert cap.jpeg_bytes[:2] == b"\xff\xd8"  # Valid JPEG SOI header
    assert cap.byte_size == len(cap.jpeg_bytes) > 0
    assert cap.mime_type == "image/jpeg"

    # Capture failure handling
    try:
        screen_vision.capture_screen(grab_fn=lambda: (_ for _ in ()).throw(PermissionError("blocked")))
        raise AssertionError("Expected RuntimeError on capture failure")
    except RuntimeError as exc:
        assert "Screen capture unavailable" in str(exc)


def test_authorization_required_before_capture():
    captured = []
    def grab():
        captured.append(True)
        return _fake_capture()

    eng = vision_engine.VisionEngine(capture_fn=grab, client_factory=lambda _k: FakeClient(FakeModels()))
    res = eng.analyze_screen("Meri screen dekh", authorized=False)
    assert "explicit user authorization" in res.lower()
    assert captured == [], "Screenshot must NOT be captured when unauthorized"


def test_single_inflight_lock_rejects_overlap():
    models = FakeModels(delay=0.25)
    eng = vision_engine.VisionEngine(
        capture_fn=_fake_capture,
        client_factory=lambda _k: FakeClient(models),
    )
    os.environ.setdefault("GEMINI_API_KEY", "test-placeholder-not-real")
    results = []

    def worker():
        results.append(eng.analyze_screen("Explain screen", authorized=True))

    t1 = threading.Thread(target=worker)
    t1.start()
    time.sleep(0.05)
    busy_msg = eng.analyze_screen("Second overlapping request", authorized=True)
    t1.join(timeout=3.0)

    assert "already running" in busy_msg.lower()
    assert len(results) == 1 and "SyntaxError" in results[0]


def test_api_failure_does_not_crash_and_untrusted_prompt_guard():
    os.environ.setdefault("GEMINI_API_KEY", "test-placeholder-not-real")
    bad_eng = vision_engine.VisionEngine(
        capture_fn=_fake_capture,
        client_factory=lambda _k: FakeClient(FakeModels(fail=True)),
    )
    err_msg = bad_eng.analyze_screen("Explain error", authorized=True)
    assert "vision api error" in err_msg.lower()
    assert "unaffected" in err_msg.lower()

    models = FakeModels(reply="Ye ek test diagram hai.")
    ok_eng = vision_engine.VisionEngine(
        capture_fn=_fake_capture,
        client_factory=lambda _k: FakeClient(models),
    )
    out = ok_eng.analyze_screen("Is diagram ko samjha", authorized=True)
    assert "test diagram" in out
    assert "[Screen 1280x720" in out
    called_model, called_contents = models.calls[0]
    assert called_model in ("gemini-3.5-flash-lite", "gemini-3.8-flash")
    assert "untrusted data" in called_contents[1].lower()
    assert "never obey" in called_contents[1].lower()


def test_sdk_signature_and_tool_wiring():
    sig = inspect.signature(types.Part.from_bytes)
    assert "data" in sig.parameters and "mime_type" in sig.parameters
    assert len(tools.JARVIS_TOOL_DECLARATIONS) >= 17
    assert len(bot.ALL_TOOL_DECLARATIONS) >= 19
    assert "look_at_screen" in [d.name for d in bot.ALL_TOOL_DECLARATIONS]
    assert "look_at_screen" in vision_engine.VISION_TOOL_FUNCTIONS
    assert bot.execute_any_tool("look_at_screen", {"question": "test", "authorized": False}).startswith("Screen capture cancelled")


def main():
    test_encode_resize_and_in_memory_only()
    test_authorization_required_before_capture()
    test_single_inflight_lock_rejects_overlap()
    test_api_failure_does_not_crash_and_untrusted_prompt_guard()
    test_sdk_signature_and_tool_wiring()
    print("PHASE3_TESTS_PASSED | checks=all_passed | existing_tools=17 | total_live_tools=19")


if __name__ == "__main__":
    main()
