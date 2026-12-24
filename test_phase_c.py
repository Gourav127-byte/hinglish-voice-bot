"""Automated tests for JARVIS EVOLVE — Phase C: Live Intelligence & Research Engine."""

import pathlib
import tempfile

import bot
import memory
import research
import tools


class FakeProvider:
    def __init__(self, responses=None, fail=False):
        self.responses = responses or {}
        self.fail = fail
        self.calls = []

    def search(self, query: str, limit: int = 5):
        self.calls.append(query)
        if self.fail:
            raise ConnectionError("Simulated search outage")
        if callable(self.responses):
            return self.responses(query)
        return self.responses.get(query, [])


def _make_engine(td: str, provider, max_rpm: int = 10, clock=None):
    mem = memory.JarvisMemory(pathlib.Path(td) / "phase_c.db")
    kwargs = {"provider": provider, "memory": mem, "max_requests_per_min": max_rpm}
    if clock is not None:
        kwargs["rate_clock"] = clock
    return research.ResearchEngine(**kwargs), mem


def test_latest_ai_model_query():
    with tempfile.TemporaryDirectory() as td:
        def respond(_q):
            return [
                research.SearchResult(
                    title="Random Blog Post",
                    url="https://example-blog.com/ai-news",
                    snippet="Some rumor about a model.",
                    domain="example-blog.com",
                    authority_score=35,
                    is_official=False,
                ),
                research.SearchResult(
                    title="Gemini API Release Notes",
                    url="https://ai.google.dev/gemini-api/docs/release-notes",
                    snippet="Announced on 2026-10-01 and generally available released on 2026-11-12.",
                    domain="ai.google.dev",
                    authority_score=120,
                    is_official=True,
                    announcement_date="2026-10-01",
                    release_date="2026-11-12",
                ),
            ]

        eng, mem = _make_engine(td, FakeProvider(responses=respond))
        report = eng.research("latest Gemini AI model release date 2026", force=False)
        assert report.verified is True
        assert report.confidence == "high"
        assert report.sources[0].is_official is True
        assert report.sources[0].announcement_date == "2026-10-01"
        assert report.sources[0].release_date == "2026-11-12"
        formatted = report.format_for_model()
        assert "[OFFICIAL]" in formatted and "https://ai.google.dev/" in formatted
        assert len(mem.get_recent_research("Gemini")) == 1


def test_current_technology_docs_query():
    with tempfile.TemporaryDirectory() as td:
        def respond(_q):
            return [
                research.SearchResult(
                    title="Python 3.14 Docs",
                    url="https://docs.python.org/3/whatsnew/3.14.html",
                    snippet="Official Python 3.14 documentation.",
                    domain="docs.python.org",
                    authority_score=120,
                    is_official=True,
                )
            ]

        eng, _ = _make_engine(td, FakeProvider(responses=respond))
        plan = research.plan_research("current Python official docs")
        assert plan.needs_search is True
        assert len(plan.queries) >= 2
        report = eng.research("current Python official docs", force=False)
        assert report.verified is True and report.sources[0].domain == "docs.python.org"


def test_historical_and_casual_no_unnecessary_search():
    with tempfile.TemporaryDirectory() as td:
        prov = FakeProvider()
        eng, _ = _make_engine(td, prov)
        for q in (
            "capital of France",
            "who invented the telephone in 1876",
            "kaise ho bhai",
            "explain recursion",
        ):
            r = eng.research(q, force=False)
            assert "skipped" in r.summary.lower()
        assert prov.calls == [], f"Unexpected search calls: {prov.calls}"


def test_provider_unavailable_disclosed_and_not_cached():
    with tempfile.TemporaryDirectory() as td:
        eng, mem = _make_engine(td, FakeProvider(fail=True))
        report = eng.research("latest Python version", force=False)
        assert report.verified is False
        assert report.confidence == "unverified"
        assert "could not verify" in report.summary.lower()
        assert mem.get_recent_research("Python") == []
        assert "No saved memories" in mem.list_memories()


def test_conflicting_sources_and_snippet_only_high_impact():
    with tempfile.TemporaryDirectory() as td:
        conflict_items = [
            research.SearchResult(
                title="Site A",
                url="https://blog-a.example/post",
                snippet="Released 2026-05-01",
                domain="blog-a.example",
                authority_score=35,
                is_official=False,
                release_date="2026-05-01",
            ),
            research.SearchResult(
                title="Site B",
                url="https://blog-b.example/post",
                snippet="Released 2026-06-15",
                domain="blog-b.example",
                authority_score=35,
                is_official=False,
                release_date="2026-06-15",
            ),
        ]
        eng, mem = _make_engine(td, FakeProvider(responses=lambda _q: conflict_items))
        report = eng.research("latest model release date", force=False)
        assert report.verified is False
        assert report.confidence == "low"
        assert report.conflicts, "Expected conflict warning"
        assert mem.get_recent_research("model") == []

        # High-impact query with only secondary snippets (no official source) -> unverified
        single_secondary = [
            research.SearchResult(
                title="Rumor",
                url="https://rumor.example/news",
                snippet="Possible new price announced.",
                domain="rumor.example",
                authority_score=35,
                is_official=False,
            )
        ]
        eng2, _ = _make_engine(td, FakeProvider(responses=lambda _q: single_secondary))
        rep2 = eng2.research("latest breaking price update", force=False)
        assert rep2.verified is False
        assert "snippet-only" in rep2.summary.lower()


def test_rate_limit_and_date_extraction_and_tool_wiring():
    t = [100.0]
    with tempfile.TemporaryDirectory() as td:
        prov = FakeProvider(
            responses=lambda _q: [
                research.SearchResult(
                    title="Official",
                    url="https://developers.google.com/docs",
                    snippet="Updated 2026-12-01",
                    domain="developers.google.com",
                    authority_score=120,
                    is_official=True,
                )
            ]
        )
        eng, _ = _make_engine(td, prov, max_rpm=1, clock=lambda: t[0])
        assert eng.research("latest Google API", force=True).verified is True
        r_limited = eng.research("latest Google API again", force=True)
        assert r_limited.verified is False and "rate limit" in r_limited.summary.lower()

    dates = research.extract_dates("Model announced on 2026-03-10 and released on 2026-04-22.")
    assert dates["announcement_date"] == "2026-03-10"
    assert dates["release_date"] == "2026-04-22"

    assert len(tools.JARVIS_TOOL_DECLARATIONS) >= 17
    assert len(bot.ALL_TOOL_DECLARATIONS) >= 18
    assert any(d.name == "web_search" for d in bot.ALL_TOOL_DECLARATIONS)
    assert "web_search" in research.RESEARCH_TOOL_FUNCTIONS


def main():
    test_latest_ai_model_query()
    test_current_technology_docs_query()
    test_historical_and_casual_no_unnecessary_search()
    test_provider_unavailable_disclosed_and_not_cached()
    test_conflicting_sources_and_snippet_only_high_impact()
    test_rate_limit_and_date_extraction_and_tool_wiring()
    print("PHASE_C_TESTS_PASSED | checks=all_passed | existing_tools=17 | total_live_tools=18")


if __name__ == "__main__":
    main()
