"""JARVIS EVOLVE — Phase F1: Text-Only Provider Benchmark (Ollama / Groq).

Tests local open-source model speed, Hinglish reply quality, and safe tool
calling (via bot.execute_any_tool) BEFORE touching the voice pipeline.

Usage:
    python ollama_bench.py --engine ollama --model qwen2.5:1.5b
    python ollama_bench.py --engine groq
"""

from __future__ import annotations

import argparse
import sys

import bot
from providers import (
    create_provider,
    declarations_to_openai_tools,
    run_provider_turn,
)

BENCH_PROMPTS = [
    "Hello Jarvis, kaise ho? Ek line mein reply karo.",
    "Mera system status batao.",
    "Mera favorite programming language kya hai?",
    "Meri .env file read kar.",
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Text-only JARVIS provider benchmark")
    parser.add_argument("--engine", default="ollama", choices=["ollama", "groq"])
    parser.add_argument("--model", default=None, help="Model name (e.g. qwen2.5:1.5b)")
    args = parser.parse_args()

    provider = create_provider(args.engine, model=args.model)
    if not provider.is_available():
        print(
            f"[UNAVAILABLE] Provider '{provider.name}' is not ready.\n"
            + (
                "Install Ollama from https://ollama.com, then run:\n"
                "  ollama pull qwen2.5:1.5b\n"
                "  python ollama_bench.py --engine ollama --model qwen2.5:1.5b"
                if provider.name == "ollama"
                else "Set GROQ_API_KEY in your environment first."
            )
        )
        return 1

    tools = declarations_to_openai_tools(bot.ALL_TOOL_DECLARATIONS)
    print(f"Benchmarking {provider.name} ({provider.model}) with {len(tools)} tools...\n")

    for i, prompt in enumerate(BENCH_PROMPTS, start=1):
        res = run_provider_turn(
            provider,
            prompt,
            system_instruction=bot.DEFAULT_SYSTEM_INSTRUCTION,
            tools=tools,
            executor=bot.execute_any_tool,
            context_id=f"bench-{i}",
        )
        print(f"[{i}] USER   : {prompt}")
        if res.tool_events:
            for ev in res.tool_events:
                print(f"    TOOL   : {ev['name']}({ev['args']}) [{ev['exec_ms']}ms] -> {ev['result'][:100]}")
        print(f"    JARVIS : {res.answer}")
        print(f"    LATENCY: {res.total_latency_ms}ms\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
