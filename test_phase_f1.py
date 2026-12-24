"""Automated tests for JARVIS EVOLVE Phase F1: Provider Abstraction & Ollama."""

import json
import unittest
from unittest.mock import MagicMock, patch

import bot
from providers import (
    GroqProvider,
    OllamaProvider,
    ProviderResponse,
    ToolCallRequest,
    declarations_to_openai_tools,
    run_provider_turn,
)


class _FakeURLResp:
    def __init__(self, payload: dict, status: int = 200):
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestProviders(unittest.TestCase):
    def test_declarations_convert_all_24_tools(self):
        tools = declarations_to_openai_tools(bot.ALL_TOOL_DECLARATIONS)
        self.assertEqual(len(tools), len(bot.ALL_TOOL_DECLARATIONS))
        self.assertGreaterEqual(len(tools), 24)
        names = [t["function"]["name"] for t in tools]
        self.assertIn("get_system_status", names)
        self.assertIn("search_second_brain", names)
        self.assertIn("enter_standby", names)
        self.assertIn("close_app", names)
        # Ensure schema types normalized to lowercase
        open_app = next(t for t in tools if t["function"]["name"] == "open_app")
        self.assertEqual(open_app["function"]["parameters"]["type"], "object")
        self.assertEqual(open_app["function"]["parameters"]["properties"]["app_name"]["type"], "string")

    def test_ollama_provider_parses_tool_calls(self):
        fake = _FakeURLResp(
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": "get_system_status", "arguments": {}}}
                    ],
                }
            }
        )
        p = OllamaProvider(model="qwen2.5:1.5b")
        with patch("urllib.request.urlopen", return_value=fake):
            resp = p.generate([{"role": "user", "content": "status"}], "sys")
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].name, "get_system_status")
        self.assertEqual(resp.provider, "ollama")

    def test_run_provider_turn_enforces_safety_gate_and_loop_guard(self):
        seq = [
            ProviderResponse(
                text="",
                tool_calls=[ToolCallRequest(id="c1", name="open_website", args={"url_or_name": "javascript:alert(1)"})],
                provider="ollama",
                model="qwen2.5:1.5b",
                latency_ms=10,
            ),
            ProviderResponse(
                text="Safety gate ne block kar diya.",
                tool_calls=[],
                provider="ollama",
                model="qwen2.5:1.5b",
                latency_ms=8,
            ),
        ]
        mock_prov = MagicMock()
        mock_prov.name = "ollama"
        mock_prov.model = "qwen2.5:1.5b"
        mock_prov.generate.side_effect = seq

        res = run_provider_turn(
            mock_prov,
            "Open javascript link",
            system_instruction="sys",
            tools=[],
            executor=bot.execute_any_tool,
            context_id="f1-test",
        )
        self.assertEqual(res.answer, "Safety gate ne block kar diya.")
        self.assertEqual(len(res.tool_events), 1)
        self.assertIn("Blocked for safety", res.tool_events[0]["result"])
        self.assertEqual(res.total_latency_ms, 18)

    def test_groq_unavailable_without_key(self):
        with patch.dict("os.environ", {}, clear=True):
            g = GroqProvider(api_key=None)
            self.assertFalse(g.is_available())


if __name__ == "__main__":
    unittest.main(verbosity=2)
