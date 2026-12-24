"""Local offline wake-word detector for Windows (zero extra pip dependencies).

Uses Windows built-in `System.Speech.Recognition.SpeechRecognitionEngine` in a
lightweight PowerShell subprocess to listen locally for exact phrases:
  "hey jarvis", "jarvis", "hello jarvis", "ok jarvis"

While in standby, NO microphone audio is sent to Gemini Live.
Gracefully reports unavailability if Windows Speech Recognition isn't present.
"""

import re
import subprocess
import threading
from dataclasses import dataclass
from typing import Optional

WAKE_PHRASES = ("hey jarvis", "jarvis", "hello jarvis", "ok jarvis")
WAKE_GREETINGS = ("hey", "hi", "hay", "heya", "hiya", "hello", "ok", "okay")
DEFAULT_WAKE_NAME = "jarvis"


def _edit_distance(a: str, b: str) -> int:
    """Standard Levenshtein edit distance (clean-room iterative DP)."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _allowed_edits_for(name: str) -> int:
    n = len(name)
    if n >= 8:
        return 2
    if n >= 6:
        return 1
    return 0


@dataclass(frozen=True)
class WakeMatch:
    matched: bool
    rest: str = ""
    distance: Optional[int] = None
    matched_phrase: str = ""


def match_wake_phrase(text: str, wake_name: str = DEFAULT_WAKE_NAME) -> WakeMatch:
    """Fuzzy greeting + wake-name matcher for STT near-misses.

    Matches examples like:
      - "Hey Jarvis, open chrome" -> rest="open chrome"
      - "Hey Jervis" -> rest="" (1 edit allowed for 6+ char name)
      - "Hi Jar vis what time is it" -> rest="what time is it"
      - "Okay Jarvis" -> rest=""
    Rejects:
      - "I told jarvis yesterday" (no greeting at utterance/sentence start)
      - "Hey Marvis" (different first letter)
    """
    target = "".join(ch for ch in (wake_name or DEFAULT_WAKE_NAME).lower() if ch.isalpha())
    if not target:
        target = DEFAULT_WAKE_NAME

    tokens = [(m.group(0).lower().replace("'", ""), m.start(), m.end()) for m in re.finditer(r"[A-Za-z']+", text or "")]
    if len(tokens) < 2:
        return WakeMatch(matched=False)

    max_edits = _allowed_edits_for(target)
    best_dist: Optional[int] = None

    for i in range(len(tokens) - 1):
        word, start_idx, end_idx = tokens[i]
        if word not in WAKE_GREETINGS:
            continue

        # Must be near utterance start (up to 2 filler words) or right after sentence punctuation
        between_before = (text[tokens[i - 1][2]:start_idx] if i > 0 else text[:start_idx])
        at_start = i <= 2 or any(p in between_before for p in (".", "?", "!"))
        if not at_start:
            continue

        # Allow only spaces or a comma between greeting and wake name
        sep = text[end_idx:tokens[i + 1][1]]
        if any(ch not in (" ", ",") for ch in sep):
            continue

        candidates = [(tokens[i + 1][0], tokens[i + 1][2], max_edits)]
        # Handle split two-token STT output like "jar vis" with a stricter edit budget
        if i + 2 < len(tokens):
            candidates.append((tokens[i + 1][0] + tokens[i + 2][0], tokens[i + 2][2], max_edits - 1))

        for cand, cand_end, allowed in candidates:
            dist = _edit_distance(cand, target)
            best_dist = dist if best_dist is None else min(best_dist, dist)
            plausible = bool(cand) and cand[0] == target[0] and (len(cand) + 1 >= len(target))
            if dist <= allowed and plausible:
                rest = (text[cand_end:] or "").lstrip(" ,.!?;:-").strip()
                return WakeMatch(
                    matched=True,
                    rest=rest,
                    distance=dist,
                    matched_phrase=f"{word} {cand}",
                )

    return WakeMatch(matched=False, distance=best_dist)

_PS_SCRIPT_DEFAULT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$choices = New-Object System.Speech.Recognition.Choices
$choices.Add([string[]]@('hey jarvis','jarvis','hello jarvis','ok jarvis'))
$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices)
$gram = New-Object System.Speech.Recognition.Grammar($gb)
$rec.LoadGrammar($gram)
$rec.SetInputToDefaultAudioDevice()
[Console]::Out.WriteLine('WAKE_READY')
[Console]::Out.Flush()
while ($true) {
    $res = $rec.Recognize([TimeSpan]::FromSeconds(2))
    if ($null -ne $res -and $res.Confidence -ge 0.55) {
        [Console]::Out.WriteLine("WAKE_HIT:$($res.Text):$($res.Confidence)")
        [Console]::Out.Flush()
        break
    }
}
"""

_PS_SCRIPT_STREAM = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$choices = New-Object System.Speech.Recognition.Choices
$choices.Add([string[]]@('hey jarvis','jarvis','hello jarvis','ok jarvis'))
$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices)
$gram = New-Object System.Speech.Recognition.Grammar($gb)
$rec.LoadGrammar($gram)
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$stdin = [Console]::OpenStandardInput()
$rec.SetInputToAudioStream($stdin, $fmt)
[Console]::Out.WriteLine('WAKE_READY')
[Console]::Out.Flush()
while ($true) {
    $res = $rec.Recognize([TimeSpan]::FromSeconds(2))
    if ($null -ne $res -and $res.Confidence -ge 0.55) {
        [Console]::Out.WriteLine("WAKE_HIT:$($res.Text):$($res.Confidence)")
        [Console]::Out.Flush()
        break
    }
}
"""


def validate_input_device(device_index: int | None) -> tuple[bool, str]:
    """Validate an explicit sounddevice input index cleanly without opening a stream."""
    if device_index is None:
        return True, "default"
    try:
        import sounddevice as sd

        info = sd.query_devices(device_index)
        if not info or int(info.get("max_input_channels", 0)) <= 0:
            return False, f"Device {device_index} has no input channels."
        return True, str(info.get("name", f"Device {device_index}"))
    except Exception as exc:
        return False, f"Input device {device_index} unavailable: {exc}"


class WakeWordDetector:
    """Listens locally for a wake phrase once and calls stop() cleanly."""

    def __init__(self, input_device: int | None = None):
        self.input_device = input_device
        self._proc = None
        self._audio_stream = None
        self._stopped = False

    def is_available(self) -> bool:
        try:
            res = subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Speech; "
                    "$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
                    "Write-Output 'OK'"
                ],
                capture_output=True, text=True, timeout=6,
            )
            return res.returncode == 0 and "OK" in (res.stdout or "")
        except Exception:
            return False

    def _start_audio_pump(self, proc: subprocess.Popen) -> bool:
        """Stream 16kHz int16 mono PCM from `self.input_device` to PowerShell stdin."""
        try:
            import sounddevice as sd
        except Exception:
            return False

        ok, msg = validate_input_device(self.input_device)
        if not ok:
            print(f"[Wake Word] {msg} — falling back to default audio device.", flush=True)
            return False

        def _cb(indata, frames, time_info, status):
            if self._stopped or status or proc.stdin is None:
                return
            try:
                proc.stdin.write(bytes(indata))
                proc.stdin.flush()
            except Exception:
                self._stopped = True

        try:
            self._audio_stream = sd.RawInputStream(
                samplerate=16000,
                channels=1,
                dtype="int16",
                blocksize=1024,
                device=self.input_device,
                callback=_cb,
            )
            self._audio_stream.start()
            return True
        except Exception as exc:
            print(f"[Wake Word] Could not open device {self.input_device}: {exc}", flush=True)
            self._close_audio_stream()
            return False

    def _close_audio_stream(self):
        st = self._audio_stream
        self._audio_stream = None
        if st is not None:
            try:
                st.stop()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass

    def wait_for_wake(self, cancel_event: threading.Event | None = None) -> str | None:
        """Blocks until a wake phrase is heard or cancel_event is set.

        Returns matched phrase (e.g. 'hey jarvis') or None if cancelled/failed.
        """
        self._stopped = False
        use_stream = False
        if self.input_device is not None:
            ok, msg = validate_input_device(self.input_device)
            if ok:
                use_stream = True
            else:
                print(f"[Wake Word] {msg} — using default input device.", flush=True)

        script = _PS_SCRIPT_STREAM if use_stream else _PS_SCRIPT_DEFAULT
        try:
            self._proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", script],
                stdin=subprocess.PIPE if use_stream else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
        except Exception:
            return None

        if use_stream and not self._start_audio_pump(self._proc):
            self.stop()
            return None

        try:
            while not self._stopped:
                if cancel_event and cancel_event.is_set():
                    return None
                raw_line = self._proc.stdout.readline()
                if not raw_line:
                    return None
                clean = raw_line.decode("utf-8", errors="replace").strip()
                if clean.startswith("WAKE_HIT:"):
                    parts = clean.split(":", 2)
                    return parts[1] if len(parts) > 1 else "hey jarvis"
        finally:
            self.stop()
        return None

    def stop(self):
        self._stopped = True
        self._close_audio_stream()
        proc = self._proc
        self._proc = None
        if proc is not None:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
