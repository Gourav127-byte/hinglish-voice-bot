"""JARVIS EVOLVE — Phase D1: Tool Loop Guard (clean-room Python implementation).

Prevents repeated, stuck, or unnecessary tool execution within a conversation
turn while permitting legitimate retries when arguments or context change.

Design guarantees:
  - Per-context execution tracking (reset cleanly at turn/session boundaries).
  - Stable SHA-256 hashing of normalized JSON arguments.
  - Detects:
      1. identical_call_repeat  — same tool + same normalized args >= threshold
      2. unchanged_result_loop  — repeated calls yielding the same result digest
      3. repeated_failure_loop  — repeated non-transient failures with same args
      4. cycle_loop             — alternating short call cycles (e.g., A->B->A->B)
  - Never blocks a legitimate retry after a transient network error unless the
    same call repeats excessively.
  - Redacts sensitive keys (api_key, token, password, secret, etc.) from logs.
  - Thread-safe via RLock for async/to_thread tool dispatch.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

DEFAULT_REPEAT_THRESHOLD = 3
DEFAULT_MAX_HISTORY = 32

SENSITIVE_KEY_RE = re.compile(
    r"^(?:.*[_-])?(api[_-]?key|secret|token|password|passwd|pwd|auth|authorization|auth[_-]?token|cookie|credential|private[_-]?key)$",
    re.IGNORECASE,
)

TRANSIENT_ERROR_RE = re.compile(
    r"\b(timeout|timed out|connection reset|connection error|temporarily unavailable|"
    r"network|dns|502|503|504|429|rate[_ -]?limit)\b",
    re.IGNORECASE,
)

FAILURE_PREFIX_RE = re.compile(
    r"^(error|could not|failed|invalid arguments|vision api error|blocked|denied|cancelled)\b",
    re.IGNORECASE,
)


def redact_sensitive(value: Any, _depth: int = 0) -> Any:
    """Recursively redact sensitive fields before logging or reporting."""
    if _depth > 6:
        return "[truncated]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if SENSITIVE_KEY_RE.search(ks):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = redact_sensitive(v, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_sensitive(item, _depth + 1) for item in value[:20]]
    if isinstance(value, str):
        # Also mask obvious API key / bearer token shapes in string values
        s = re.sub(r"\b(AIza[0-9A-Za-z_\-]{12,}|AQ\.[0-9A-Za-z_\-]{12,}|sk-[0-9A-Za-z_\-]{12,}|ghp_[0-9A-Za-z]{12,})\b", "[REDACTED_KEY]", value)
        return s[:200] + ("..." if len(s) > 200 else "")
    return value


def _normalize_value(value: Any) -> Any:
    """Normalize arguments deterministically for stable hashing."""
    if isinstance(value, dict):
        return {str(k).strip().lower(): _normalize_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]).lower())}
    if isinstance(value, (list, tuple)):
        return [_normalize_value(v) for v in value]
    if isinstance(value, str):
        return " ".join(value.strip().split())
    if isinstance(value, float):
        return round(value, 6)
    return value


def compute_args_hash(tool_name: str, arguments: Optional[dict[str, Any]]) -> str:
    """Return a stable SHA-256 hex digest for (tool_name, normalized arguments)."""
    payload = {
        "tool": (tool_name or "").strip().lower(),
        "args": _normalize_value(arguments or {}),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def _compute_result_hash(result_text: str) -> str:
    normalized = " ".join((result_text or "").strip().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def _is_failure_result(result_text: str) -> tuple[bool, bool]:
    """Return (is_failure, is_transient)."""
    txt = (result_text or "").strip()
    is_fail = bool(FAILURE_PREFIX_RE.search(txt))
    is_transient = is_fail and bool(TRANSIENT_ERROR_RE.search(txt))
    return is_fail, is_transient


@dataclass
class LoopCheckResult:
    allowed: bool
    call_id: str
    reason: str = ""
    loop_type: Optional[str] = None
    repeat_count: int = 0
    message: str = ""
    sanitized_args: dict[str, Any] = field(default_factory=dict)


@dataclass
class _CallRecord:
    call_id: str
    context_id: str
    tool_name: str
    args_hash: str
    timestamp: float
    result_hash: Optional[str] = None
    is_failure: bool = False
    is_transient: bool = False


class ToolLoopGuard:
    """Tracks tool calls per context/turn and blocks stuck execution loops."""

    def __init__(
        self,
        repeat_threshold: int = DEFAULT_REPEAT_THRESHOLD,
        max_history: int = DEFAULT_MAX_HISTORY,
    ):
        if repeat_threshold < 2:
            raise ValueError("repeat_threshold must be >= 2")
        self.repeat_threshold = repeat_threshold
        self.max_history = max_history
        self._lock = threading.RLock()
        self._history: dict[str, list[_CallRecord]] = {}
        self._by_call_id: dict[str, _CallRecord] = {}

    def check_tool_call(
        self,
        tool_name: str,
        arguments: Optional[dict[str, Any]] = None,
        context_id: str = "default",
    ) -> LoopCheckResult:
        """Evaluate whether a tool call should proceed or be stopped as a loop."""
        norm_tool = (tool_name or "").strip().lower()
        ctx = str(context_id or "default")
        args_dict = dict(arguments or {})
        sanitized = redact_sensitive(args_dict)
        args_hash = compute_args_hash(norm_tool, args_dict)
        call_id = uuid.uuid4().hex[:16]

        with self._lock:
            hist = self._history.setdefault(ctx, [])

            # 1. Check identical calls in this context
            matching = [r for r in hist if r.args_hash == args_hash]
            # Exclude a single transient network failure from counting against a retry
            non_transient_matches = [r for r in matching if not r.is_transient]

            if len(non_transient_matches) >= self.repeat_threshold:
                # Classify the loop precisely
                completed_hashes = [r.result_hash for r in non_transient_matches if r.result_hash is not None]
                all_failed = bool(non_transient_matches) and all(r.is_failure for r in non_transient_matches)

                if all_failed:
                    loop_type = "repeated_failure_loop"
                    reason = (
                        f"'{tool_name}' failed {len(non_transient_matches)} times with identical "
                        "arguments and no meaningful change."
                    )
                elif completed_hashes and len(set(completed_hashes[-self.repeat_threshold:])) == 1:
                    loop_type = "unchanged_result_loop"
                    reason = (
                        f"'{tool_name}' returned the exact same unchanged result "
                        f"{len(completed_hashes)} times."
                    )
                else:
                    loop_type = "identical_call_repeat"
                    reason = (
                        f"'{tool_name}' was called {len(non_transient_matches)} times "
                        "with identical arguments in the same turn."
                    )

                msg = (
                    f"Loop guard stopped '{tool_name}': {reason} "
                    "Try a different query/argument or ask the user for clarification."
                )
                return LoopCheckResult(
                    allowed=False,
                    call_id=call_id,
                    reason=reason,
                    loop_type=loop_type,
                    repeat_count=len(non_transient_matches),
                    message=msg,
                    sanitized_args=sanitized,
                )

            # 2. Check excessive transient network retries (threshold + 1 to allow real retries)
            if len(matching) >= self.repeat_threshold + 1 and all(r.is_transient for r in matching[-self.repeat_threshold:]):
                reason = (
                    f"'{tool_name}' hit {len(matching)} repeated transient/network failures "
                    "with identical arguments."
                )
                return LoopCheckResult(
                    allowed=False,
                    call_id=call_id,
                    reason=reason,
                    loop_type="repeated_failure_loop",
                    repeat_count=len(matching),
                    message=f"Loop guard stopped '{tool_name}': {reason} Please retry later.",
                    sanitized_args=sanitized,
                )

            # 3. Check short repeating cycle (e.g., A, B, A, B, A, B)
            if len(hist) >= self.repeat_threshold * 2 - 1:
                for cycle_len in (2, 3):
                    needed = cycle_len * self.repeat_threshold - 1
                    if len(hist) < needed:
                        continue
                    candidate = [r.args_hash for r in hist[-(cycle_len):]]
                    # If the upcoming call starts the next repetition of the cycle
                    projected = [r.args_hash for r in hist[-needed:]] + [args_hash]
                    if all(projected[i] == projected[i % cycle_len] for i in range(len(projected))):
                        if len(set(candidate)) > 1:
                            reason = f"Detected repeating {cycle_len}-step tool cycle ending with '{tool_name}'."
                            return LoopCheckResult(
                                allowed=False,
                                call_id=call_id,
                                reason=reason,
                                loop_type="cycle_loop",
                                repeat_count=self.repeat_threshold,
                                message=(
                                    f"Loop guard stopped '{tool_name}': {reason} "
                                    "Break the cycle with a different action or ask the user."
                                ),
                                sanitized_args=sanitized,
                            )

            rec = _CallRecord(
                call_id=call_id,
                context_id=ctx,
                tool_name=norm_tool,
                args_hash=args_hash,
                timestamp=time.monotonic(),
            )
            hist.append(rec)
            self._by_call_id[call_id] = rec

            # Bound history length
            if len(hist) > self.max_history:
                evicted = hist.pop(0)
                self._by_call_id.pop(evicted.call_id, None)

        return LoopCheckResult(
            allowed=True,
            call_id=call_id,
            repeat_count=len(non_transient_matches) + 1,
            sanitized_args=sanitized,
        )

    def record_tool_result(self, call_id: str, result: Any) -> None:
        """Record the outcome of a previously checked call."""
        if not call_id:
            return
        text = str(result if result is not None else "")
        is_fail, is_transient = _is_failure_result(text)
        res_hash = _compute_result_hash(text)
        with self._lock:
            rec = self._by_call_id.get(call_id)
            if rec is None:
                return
            rec.result_hash = res_hash
            rec.is_failure = is_fail
            rec.is_transient = is_transient

    def reset_context(self, context_id: str) -> None:
        """Clear loop-tracking history for a finished turn or session."""
        ctx = str(context_id or "default")
        with self._lock:
            records = self._history.pop(ctx, [])
            for r in records:
                self._by_call_id.pop(r.call_id, None)

    def active_count(self, context_id: str = "default") -> int:
        with self._lock:
            return len(self._history.get(str(context_id or "default"), []))


# Default module-level guard instance + convenience functions matching the API spec
default_loop_guard = ToolLoopGuard()


def check_tool_call(
    tool_name: str,
    arguments: Optional[dict[str, Any]] = None,
    context_id: str = "default",
) -> LoopCheckResult:
    return default_loop_guard.check_tool_call(tool_name, arguments, context_id)


def record_tool_result(call_id: str, result: Any) -> None:
    default_loop_guard.record_tool_result(call_id, result)


def reset_context(context_id: str) -> None:
    default_loop_guard.reset_context(context_id)
