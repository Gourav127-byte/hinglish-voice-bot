"""JARVIS EVOLVE — Phase B: Centralized Lifecycle, State Manager & Reminder Service.

Provides:
  - AssistantState enum (10 authoritative states)
  - AssistantStateManager with valid-transition table, monotonic version guard
    (prevents stale async tasks from overwriting newer states), logging, and listeners
  - Sleep-phrase matcher (strict finalized-phrase matching to avoid partial triggers)
  - Stale asyncio.Queue audio drainer
  - Reconnect exponential backoff + jitter & permanent-vs-transient error classifier
  - Persistent ReminderService that runs continuously across STANDBY and ACTIVE states
"""

from __future__ import annotations

import asyncio
import enum
import random
import re
import threading
from typing import Callable, Optional

from memory import JarvisMemory


class AssistantState(str, enum.Enum):
    STANDBY = "STANDBY"
    CONNECTING = "CONNECTING"
    LISTENING = "LISTENING"
    SPEAKING = "SPEAKING"
    THINKING = "THINKING"
    EXECUTING_ACTION = "EXECUTING_ACTION"
    MUTED = "MUTED"
    RECONNECTING = "RECONNECTING"
    ERROR = "ERROR"
    SHUTTING_DOWN = "SHUTTING_DOWN"


VALID_TRANSITIONS: dict[AssistantState, set[AssistantState]] = {
    AssistantState.STANDBY: {
        AssistantState.CONNECTING,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.CONNECTING: {
        AssistantState.LISTENING,
        AssistantState.RECONNECTING,
        AssistantState.STANDBY,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.LISTENING: {
        AssistantState.SPEAKING,
        AssistantState.THINKING,
        AssistantState.EXECUTING_ACTION,
        AssistantState.MUTED,
        AssistantState.RECONNECTING,
        AssistantState.STANDBY,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.SPEAKING: {
        AssistantState.LISTENING,
        AssistantState.THINKING,
        AssistantState.EXECUTING_ACTION,
        AssistantState.MUTED,
        AssistantState.RECONNECTING,
        AssistantState.STANDBY,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.THINKING: {
        AssistantState.LISTENING,
        AssistantState.SPEAKING,
        AssistantState.EXECUTING_ACTION,
        AssistantState.MUTED,
        AssistantState.RECONNECTING,
        AssistantState.STANDBY,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.EXECUTING_ACTION: {
        AssistantState.LISTENING,
        AssistantState.SPEAKING,
        AssistantState.THINKING,
        AssistantState.MUTED,
        AssistantState.RECONNECTING,
        AssistantState.STANDBY,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.MUTED: {
        AssistantState.LISTENING,
        AssistantState.SPEAKING,
        AssistantState.RECONNECTING,
        AssistantState.STANDBY,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.RECONNECTING: {
        AssistantState.CONNECTING,
        AssistantState.LISTENING,
        AssistantState.STANDBY,
        AssistantState.ERROR,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.ERROR: {
        AssistantState.STANDBY,
        AssistantState.CONNECTING,
        AssistantState.RECONNECTING,
        AssistantState.SHUTTING_DOWN,
    },
    AssistantState.SHUTTING_DOWN: set(),  # Terminal state
}


class AssistantStateManager:
    """Thread-safe single source of truth for JARVIS runtime state."""

    def __init__(self, initial: AssistantState = AssistantState.STANDBY, logger: Optional[Callable[[str], None]] = None):
        self._lock = threading.Lock()
        self._state = initial
        self._version = 0
        self._listeners: list[Callable[[AssistantState, AssistantState, str], None]] = []
        self._logger = logger or (lambda msg: print(msg, flush=True))

    @property
    def state(self) -> AssistantState:
        with self._lock:
            return self._state

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def snapshot(self) -> tuple[AssistantState, int]:
        with self._lock:
            return self._state, self._version

    def subscribe(self, fn: Callable[[AssistantState, AssistantState, str], None]):
        with self._lock:
            self._listeners.append(fn)

    def transition(self, target: AssistantState, reason: str = "", force: bool = False) -> bool:
        with self._lock:
            old = self._state
            if old == AssistantState.SHUTTING_DOWN:
                return False
            if target == old:
                return True
            if not force and target not in VALID_TRANSITIONS.get(old, set()):
                self._logger(f"[STATE IGNORED] {old.value} -> {target.value} ({reason or 'invalid'})")
                return False
            self._state = target
            self._version += 1
            listeners = list(self._listeners)

        suffix = f" ({reason})" if reason else ""
        self._logger(f"[STATE] {old.value} -> {target.value}{suffix}")
        for fn in listeners:
            try:
                fn(old, target, reason)
            except Exception:
                pass
        return True

    def transition_if_version(self, expected_version: int, target: AssistantState, reason: str = "") -> bool:
        """Prevents stale async tasks from overwriting a newer state."""
        with self._lock:
            if self._version != expected_version:
                return False
            old = self._state
            if old == AssistantState.SHUTTING_DOWN or target == old:
                return False
            if target not in VALID_TRANSITIONS.get(old, set()):
                return False
            self._state = target
            self._version += 1
            listeners = list(self._listeners)

        suffix = f" ({reason})" if reason else ""
        self._logger(f"[STATE] {old.value} -> {target.value}{suffix}")
        for fn in listeners:
            try:
                fn(old, target, reason)
            except Exception:
                pass
        return True


# ---------- Sleep Phrase Recognition ----------

SLEEP_PHRASES = (
    "sleep jarvis",
    "so ja jarvis",
    "soja jarvis",
    "so ja zara",
    "soja zara",
    "sleep zara",
    "go to standby",
    "jarvis standby",
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")


def matches_sleep_phrase(text: str) -> bool:
    """Strict finalized-utterance matcher to avoid accidental triggers on partial speech."""
    if not text:
        return False
    norm = " ".join(_NON_ALNUM_RE.sub(" ", text.lower()).split())
    if not norm:
        return False
    # Exact phrase or short utterance containing full phrase (avoids long unrelated sentences)
    for phrase in SLEEP_PHRASES:
        if norm == phrase:
            return True
        if phrase in norm and len(norm.split()) <= len(phrase.split()) + 3:
            return True
    return False


# ---------- Audio Queue Safety ----------

def drain_queue(q: asyncio.Queue) -> int:
    """Synchronously drops all buffered stale items from an asyncio.Queue."""
    dropped = 0
    while True:
        try:
            q.get_nowait()
            dropped += 1
        except asyncio.QueueEmpty:
            break
    return dropped


# ---------- Microphone Health Monitor ----------

class MicHealthMonitor:
    """Tracks silence on the SELECTED input device with startup grace period."""

    def __init__(
        self,
        device_index: Optional[int],
        device_name: str,
        silence_threshold: int = 30,
        grace_period_sec: float = 5.0,
        warning_after_sec: float = 4.0,
    ):
        self.device_index = device_index
        self.device_name = device_name
        self.silence_threshold = max(1, int(silence_threshold))
        self.grace_period_sec = max(0.0, float(grace_period_sec))
        self.warning_after_sec = max(0.5, float(warning_after_sec))
        self._elapsed_sec = 0.0
        self._silent_sec = 0.0
        self._warned = False

    def reset(self):
        self._elapsed_sec = 0.0
        self._silent_sec = 0.0
        self._warned = False

    def observe_chunk(self, peak: int, chunk_duration_sec: float) -> Optional[str]:
        """Returns a one-time warning string if selected mic stays silent past grace + threshold."""
        self._elapsed_sec += chunk_duration_sec
        if self._elapsed_sec < self.grace_period_sec:
            return None
        if peak >= self.silence_threshold:
            self._silent_sec = 0.0
            return None
        if self._warned:
            return None
        self._silent_sec += chunk_duration_sec
        if self._silent_sec >= self.warning_after_sec:
            self._warned = True
            return (
                f"Input [{self.device_index}] ({self.device_name}) appears silent "
                f"(peak < {self.silence_threshold} for {self._silent_sec:.1f}s). "
                "Check Windows Privacy -> Microphone or pass --input-device <index>."
            )
        return None


# ---------- Safe Reconnection Helpers ----------

_PERMANENT_ERROR_MARKERS = (
    "api_key",
    "api key",
    "invalid_argument",
    "permission_denied",
    "unauthenticated",
    "unauthorized",
    "401",
    "403",
    "404",
    "not found",
    "model",
)


def is_permanent_error(exc: Exception) -> bool:
    """Classifies configuration/auth/model errors that should not be retried blindly."""
    msg = str(exc).lower()
    if isinstance(exc, (KeyError, ValueError)):
        return True
    return any(marker in msg for marker in _PERMANENT_ERROR_MARKERS)


def compute_backoff_delay(
    attempt: int,
    base: float = 1.0,
    cap: float = 15.0,
    jitter: float = 0.25,
) -> float:
    """Bounded exponential backoff with jitter for safe WebSocket reconnection."""
    raw = min(cap, base * (2 ** max(0, attempt - 1)))
    spread = raw * jitter
    return max(0.1, raw + random.uniform(-spread, spread))


# ---------- Continuous Persistent Reminder Service ----------

class ReminderService:
    """Monitors SQLite reminders continuously across STANDBY and ACTIVE states."""

    def __init__(
        self,
        memory: JarvisMemory,
        poll_interval: float = 2.0,
        on_due: Optional[Callable[[str], None]] = None,
    ):
        self.memory = memory
        self.poll_interval = poll_interval
        self.on_due = on_due
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    def start(self):
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="jarvis-reminder-service")

    async def stop(self):
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def check_once(self) -> list[str]:
        """Atomically fetches & notifies any due reminders once."""
        due = self.memory.pop_due_reminders()
        for msg in due:
            if callable(self.on_due):
                try:
                    self.on_due(msg)
                except Exception:
                    pass
        return due

    async def _loop(self):
        while not self._stop.is_set():
            try:
                # Run SQLite pop and synchronous notifications (e.g. winsound.Beep) off the event loop
                await asyncio.to_thread(self.check_once)
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                continue
