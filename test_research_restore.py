"""Offline mocked tests for JARVIS Research Engine Provider Restoration (Tavily)."""

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import bot
from memory import JarvisMemory
from research import (
    DefaultSearchProvider,
    ResearchEngine,
    SearchResult,
    TavilySearchProvider,
)


class _FakeHTTPResp:
    def __init__(self, payload: dict, status: int = 200):
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestTavilySearchProvider(unittest.TestCase):
    def test_successful_search_extracts_official_and_dates(self):
        fake = _FakeHTTPResp(
            {
                "results": [
                    {
                        "title": "Python 3.14.6 Release Notes",
                        "url": "https://docs.python.org/3/whatsnew/3.14.html",
                        "content": "Released on 2026-10-15 with free-threaded improvements.",
                        "published_date": "2026-10-15",
                    },
                    {
                        "title": "Python Insider Blog",
                        "url": "https://www.python.org/downloads/",
                        "content": "Download latest stable Python release.",
                    },
                ]
            }
        )
        p = TavilySearchProvider(api_key="tvly-test-secret-do-not-leak")
        with patch("urllib.request.urlopen", return_value=fake) as m_open:
            results = p.search("latest version of Python", limit=5)
        self.assertEqual(len(results), 2)
        self.assertTrue(results[0].is_official)
        self.assertEqual(results[0].published_date, "2026-10-15")
        self.assertEqual(results[0].release_date, "2026-10-15")
        # Ensure API key travels in Authorization header, never URL
        sent_req = m_open.call_args[0][0]
        self.assertNotIn("tvly-test-secret", sent_req.full_url)
        self.assertIn("Bearer tvly-test-secret-do-not-leak", sent_req.get_header("Authorization"))

    def test_empty_results(self):
        p = TavilySearchProvider(api_key="tvly-test")
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResp({"results": []})):
            self.assertEqual(p.search("xyznonexistent"), [])

    def test_invalid_api_key_fails_fast_without_leaking_key(self):
        secret = "tvly-SUPER-SECRET-KEY-999"
        p = TavilySearchProvider(api_key=secret, max_retries=2)
        err = urllib.error.HTTPError("https://api.tavily.com/search", 401, "Unauthorized", {}, io.BytesIO(b""))
        with patch("urllib.request.urlopen", side_effect=err) as m_open:
            with self.assertRaises(ConnectionError) as ctx:
                p.search("python release")
        self.assertEqual(m_open.call_count, 1)  # no retries on 401
        self.assertIn("authentication failed", str(ctx.exception).lower())
        self.assertNotIn(secret, str(ctx.exception))

    def test_rate_limit_fails_fast(self):
        p = TavilySearchProvider(api_key="tvly-test", max_retries=2)
        err = urllib.error.HTTPError("https://api.tavily.com/search", 429, "Too Many Requests", {}, io.BytesIO(b""))
        with patch("urllib.request.urlopen", side_effect=err) as m_open:
            with self.assertRaises(ConnectionError) as ctx:
                p.search("python release")
        self.assertEqual(m_open.call_count, 1)
        self.assertIn("429", str(ctx.exception))

    def test_network_timeout_bounded_retry(self):
        p = TavilySearchProvider(api_key="tvly-test", max_retries=1)
        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")) as m_open:
            with self.assertRaises(ConnectionError) as ctx:
                p.search("python release")
        self.assertEqual(m_open.call_count, 2)  # initial + 1 retry
        self.assertIn("timeout", str(ctx.exception).lower())

    def test_all_providers_unavailable_reports_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = JarvisMemory(db_path=Path(tmp) / "m.db")
            failing = DefaultSearchProvider()
            with patch.object(failing._tavily, "is_configured", return_value=True), \
                 patch.object(failing._tavily, "search", side_effect=ConnectionError("Tavily 429")), \
                 patch.object(failing._grounded, "search", side_effect=ConnectionError("Gemini 429")), \
                 patch.object(failing._ddg, "search", side_effect=ConnectionError("DDG 202")):
                eng = ResearchEngine(provider=failing, memory=mem)
                rep = eng.research("latest Python release")
            self.assertFalse(rep.verified)
            self.assertEqual(rep.confidence, "unverified")
            self.assertIn("Tavily", rep.error or "")
            self.assertIn("Gemini", rep.error or "")
            self.assertIn("Could not verify online", rep.summary)

    def test_partial_evidence_single_unofficial_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = JarvisMemory(db_path=Path(tmp) / "m.db")

            class _OneBlog:
                def search(self, query, limit=5):
                    return [
                        SearchResult(
                            title="Random Blog",
                            url="https://example-blog.test/python",
                            snippet="Maybe Python 3.14.",
                            domain="example-blog.test",
                            authority_score=35,
                            is_official=False,
                        )
                    ]

            eng = ResearchEngine(provider=_OneBlog(), memory=mem)
            rep = eng.research("latest Python release")
            self.assertFalse(rep.verified)
            formatted = rep.format_for_model().lower()
            self.assertIn("verified: false", formatted)
            self.assertIn("no official source verified", formatted)

    def test_preserves_24_plus_live_tools(self):
        self.assertGreaterEqual(len(bot.ALL_TOOL_DECLARATIONS), 24)


if __name__ == "__main__":
    unittest.main(verbosity=2)
