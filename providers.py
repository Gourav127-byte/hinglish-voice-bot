"""JARVIS EVOLVE — Phase F1: Pluggable AI Brain Provider Abstraction.

Zero extra dependencies (pure Python stdlib for Ollama/Groq HTTP APIs).
Guarantees that switching between Gemini, Ollama (local), and Groq (cloud)
preserves JARVIS's existing 24 tools, SQLite memory, Second Brain,
Safety Gate, and Tool Loop Guard.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from memory import default_memory

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "qwen2.5:1.5b"
DEFAULT_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "llama-3.1-8b-instant"


@dataclass
class ToolCallRequest:
    id: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderResponse:
    text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    latency_ms: int = 0


def _schema_types_lower(schema: Any) -> Any:
    """Convert google.genai upper-case JSON schema types (OBJECT/STRING) to standard lowercase."""
    if isinstance(schema, dict):
        out: dict[str, Any] = {}
        for k, v in schema.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.lower()
            else:
                out[k] = _schema_types_lower(v)
        return out
    if isinstance(schema, list):
        return [_schema_types_lower(x) for x in schema]
    return schema


def declarations_to_openai_tools(declarations: list[Any]) -> list[dict[str, Any]]:
    """Reuse existing FunctionDeclarations directly for Ollama/Groq tool calling."""
    tools: list[dict[str, Any]] = []
    for d in declarations:
        params = getattr(d, "parameters", None)
        if hasattr(params, "model_dump"):
            params_dict = params.model_dump(exclude_none=True)
        elif isinstance(params, dict):
            params_dict = dict(params)
        else:
            params_dict = {"type": "object", "properties": {}}
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": d.name,
                    "description": getattr(d, "description", "") or "",
                    "parameters": _schema_types_lower(params_dict),
                },
            }
        )
    return tools


class BaseBrainProvider(ABC):
    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this provider is configured/reachable right now."""

    @abstractmethod
    def generate(
        self,
        messages: list[dict[str, Any]],
        system_instruction: str,
        tools: Optional[list[dict[str, Any]]] = None,
    ) -> ProviderResponse:
        """Run one completion turn and return text and/or tool calls."""


class OllamaProvider(BaseBrainProvider):
    """Local offline open-source LLM provider via Ollama REST API."""

    name = "ollama"

    def __init__(
        self,
        model: str = DEFAULT_OLLAMA_MODEL,
        base_url: str = DEFAULT_OLLAMA_URL,
        timeout: float = 45.0,
    ):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def is_available(self) -> bool:
        req = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                return getattr(resp, "status", 200) == 200
        except Exception:
            return False

    def list_models(self) -> list[str]:
        req = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return [m.get("name", "") for m in data.get("models", []) if m.get("name")]

    def generate(
        self,
        messages: list[dict[str, Any]],
        system_instruction: str,
        tools: Optional[list[dict[str, Any]]] = None,
    ) -> ProviderResponse:
        full_msgs = [{"role": "system", "content": system_instruction}, *messages]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": full_msgs,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools

        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        latency_ms = int((time.monotonic() - t0) * 1000)

        msg = data.get("message") or {}
        text = (msg.get("content") or "").strip()
        calls: list[ToolCallRequest] = []
        for idx, tc in enumerate(msg.get("tool_calls") or [], start=1):
            fn = tc.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"ollama-call-{idx}",
                    name=fn.get("name", ""),
                    args=dict(args) if isinstance(args, dict) else {},
                )
            )
        return ProviderResponse(
            text=text,
            tool_calls=calls,
            provider=self.name,
            model=self.model,
            latency_ms=latency_ms,
        )


class GroqProvider(BaseBrainProvider):
    """Optional fast open-source cloud adapter (Step 5 placeholder, stdlib HTTP)."""

    name = "groq"

    def __init__(
        self,
        model: str = DEFAULT_GROQ_MODEL,
        api_key: Optional[str] = None,
        endpoint: str = DEFAULT_GROQ_URL,
        timeout: float = 20.0,
    ):
        self.model = model
        self._api_key = api_key
        self.endpoint = endpoint
        self.timeout = timeout

    def _key(self) -> Optional[str]:
        from secrets_store import get_secret_or_env

        return self._api_key or get_secret_or_env("groq_api_key", "GROQ_API_KEY")

    def is_available(self) -> bool:
        return bool(self._key())

    def generate(
        self,
        messages: list[dict[str, Any]],
        system_instruction: str,
        tools: Optional[list[dict[str, Any]]] = None,
    ) -> ProviderResponse:
        key = self._key()
        if not key:
            raise RuntimeError("GROQ_API_KEY is not configured.")
        full_msgs = [{"role": "system", "content": system_instruction}, *messages]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": full_msgs,
        }
        if tools:
            payload["tools"] = tools

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            method="POST",
        )
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        latency_ms = int((time.monotonic() - t0) * 1000)

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        text = (msg.get("content") or "").strip()
        calls: list[ToolCallRequest] = []
        for idx, tc in enumerate(msg.get("tool_calls") or [], start=1):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                args = {}
            calls.append(
                ToolCallRequest(
                    id=tc.get("id") or f"groq-call-{idx}",
                    name=fn.get("name", ""),
                    args=args,
                )
            )
        return ProviderResponse(
            text=text,
            tool_calls=calls,
            provider=self.name,
            model=self.model,
            latency_ms=latency_ms,
        )


def create_provider(engine: str = "ollama", model: Optional[str] = None) -> BaseBrainProvider:
    eng = (engine or "ollama").strip().lower()
    if eng == "ollama":
        return OllamaProvider(model=model or DEFAULT_OLLAMA_MODEL)
    if eng == "groq":
        return GroqProvider(model=model or DEFAULT_GROQ_MODEL)
    raise ValueError(f"Unsupported text engine '{engine}'. Choose: ollama, groq.")


@dataclass
class TurnResult:
    answer: str
    tool_events: list[dict[str, Any]]
    total_latency_ms: int
    provider: str
    model: str


def run_provider_turn(
    provider: BaseBrainProvider,
    user_text: str,
    *,
    system_instruction: str,
    tools: list[dict[str, Any]],
    executor: Callable[..., str],
    history: Optional[list[dict[str, Any]]] = None,
    context_id: str = "text-turn",
    max_tool_rounds: int = 3,
) -> TurnResult:
    """Execute one full user turn with memory context + safe tool-calling loop."""
    mem_ctx = default_memory.build_context_summary()
    full_sys = f"{system_instruction}\n\n{mem_ctx}" if mem_ctx else system_instruction

    msgs: list[dict[str, Any]] = list(history or [])
    msgs.append({"role": "user", "content": user_text})
    tool_events: list[dict[str, Any]] = []
    total_ms = 0
    final_text = ""

    for _ in range(max_tool_rounds + 1):
        resp = provider.generate(msgs, system_instruction=full_sys, tools=tools)
        total_ms += resp.latency_ms

        if not resp.tool_calls:
            final_text = resp.text
            break

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": resp.text or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.args},
                }
                for tc in resp.tool_calls
            ],
        }
        msgs.append(assistant_msg)

        for tc in resp.tool_calls:
            t_exec = time.monotonic()
            # Always routes through bot.execute_any_tool -> Loop Guard + Safety Gate!
            out = executor(tc.name, tc.args, context_id=context_id)
            exec_ms = int((time.monotonic() - t_exec) * 1000)
            tool_events.append({"name": tc.name, "args": tc.args, "result": out, "exec_ms": exec_ms})
            msgs.append({"role": "tool", "name": tc.name, "content": str(out)})
    else:
        final_text = "Stopped after maximum tool rounds."

    return TurnResult(
        answer=final_text,
        tool_events=tool_events,
        total_latency_ms=total_ms,
        provider=provider.name,
        model=getattr(provider, "model", ""),
    )
