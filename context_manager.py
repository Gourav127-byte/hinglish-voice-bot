"""JARVIS EVOLVE — Phase G1: Bounded Episodic Turn Buffer.

Maintains a lightweight, privacy-safe rolling buffer of recent finalized
conversation turns (<= 6 turns, ~700 chars max) so reconnects, goAway
resumptions, and STANDBY wakes preserve conversational follow-up context.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Iterable, Optional

from loop_guard import redact_sensitive

MAX_EPISODIC_TURNS = 6
MAX_TURN_CHARS = 120
MAX_CONTEXT_CHARS = 700


@dataclass(frozen=True)
class EpisodicTurn:
    user_text: str
    jarvis_text: str
    tools_used: tuple[str, ...] = field(default_factory=tuple)


def _clip(text: str, limit: int = MAX_TURN_CHARS) -> str:
    clean = " ".join(str(redact_sensitive(text or "")).split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


class EpisodicTurnBuffer:
    """Thread-safe ring buffer of recent conversation turns."""

    def __init__(self, max_turns: int = MAX_EPISODIC_TURNS):
        self._turns: deque[EpisodicTurn] = deque(maxlen=max_turns)
        self._lock = threading.Lock()

    def record_turn(
        self,
        user_text: str,
        jarvis_text: str,
        tools_used: Optional[Iterable[str]] = None,
    ) -> None:
        u = _clip(user_text)
        j = _clip(jarvis_text)
        if not u and not j:
            return
        tools = tuple(str(t) for t in (tools_used or ()) if t)
        with self._lock:
            self._turns.append(EpisodicTurn(user_text=u, jarvis_text=j, tools_used=tools))

    def clear(self) -> None:
        with self._lock:
            self._turns.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._turns)

    def format_context(self, max_chars: int = MAX_CONTEXT_CHARS) -> str:
        with self._lock:
            snapshot = list(self._turns)
        if not snapshot:
            return ""
        lines = ["Recent conversation (for follow-up continuity):"]
        for t in snapshot:
            tool_note = f" [tools: {', '.join(t.tools_used)}]" if t.tools_used else ""
            if t.user_text:
                lines.append(f"- User: {t.user_text}")
            if t.jarvis_text or tool_note:
                lines.append(f"- JARVIS{tool_note}: {t.jarvis_text}")
        joined = "\n".join(lines)
        if len(joined) <= max_chars:
            return joined
        # Keep most recent turns if over budget
        kept = [lines[0]]
        total = len(kept[0])
        for ln in reversed(lines[1:]):
            if total + len(ln) + 1 > max_chars:
                break
            kept.insert(1, ln)
            total += len(ln) + 1
        return "\n".join(kept)


default_episodic_buffer = EpisodicTurnBuffer()
