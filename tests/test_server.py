import shutil
from pathlib import Path

import pytest

import fakebing
from bing_ai_mcp import server as s
from bing_ai_mcp.client import BingClient, BingError, parse_dates

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture()
def bing(monkeypatch, tmp_path):
    srv, base = fakebing.start()
    fakebing.SEEN.clear()
    exp = tmp_path / "exports"
    exp.mkdir()
    for f in FIX.iterdir():
        shutil.copy(f, exp / f.name)
    monkeypatch.setenv("BING_AI_EXPORTS_DIR", str(exp))
    monkeypatch.setattr(s, "_client", BingClient(fakebing.KEY, base))
    s._client.default_site = fakebing.SITE
    yield exp
    srv.shutdown()


def test_parse_dates():
    assert parse_dates({"Date": "/Date(1764576000000-0800)/", "__type": "x"}) == {"Date": "2025-12-01"}


def test_list_sites_hides_verification_codes(bing):
    assert s.list_sites() == [{"url": fakebing.SITE, "verified": True}]


def test_top_pages_window_and_weighted_position(bing):
    r = s.top_pages(days=28)
    assert r["to"] == "2026-12-01" and r["from"] == "2026-11-04"
    g = next(p for p in r["pages"] if p["page"].endswith("/guide/"))
    assert g["clicks"] == 50 and g["impressions"] == 1500
    assert g["avg_impression_position"] == 5.4  # (5*900+6*600)/1500
    assert not any(p["page"].endswith("/old") for p in r["pages"])
    pr = next(p for p in r["pages"] if p["page"].endswith("/pricing"))
    assert pr["avg_click_position"] is None  # -1 ignored


def test_search_overview_change(bing):
    r = s.search_overview(days=28)
    assert r["current"]["clicks"] == 280 and r["previous"]["clicks"] == 140
    assert r["change_percent"]["clicks"] == 100.0


def test_crawl_health_decodes_flags(bing):
    r = s.crawl_health(days=7)
    assert len(r["daily"]) == 7 and r["urls_with_issues"] == 2
    assert set(r["issues"]) == {"4xx error", "301 redirect", "blocked by robots.txt"}


def test_ai_vs_search_joins_across_www_and_slashes(bing):
    r = s.ai_vs_search(days=28)
    p = r["pages"]
    both = {d["page"]: d for d in p["cited_and_clicked"]}
    assert both["https://www.example.com/guide/"]["search_clicks"] == 50
    assert both["https://www.example.com/guide/"]["citations_per_click"] == 2.4
    no_clicks = [d["page"] for d in p["cited_but_no_search_clicks"]]
    assert no_clicks[0] == "https://example.com/blog/a" and "https://example.com/pricing" in no_clicks
    assert [d["page"] for d in p["clicked_but_never_cited"]] == ["https://www.example.com/contact"]
    q = r["queries"]
    assert q["also_in_search"][0]["grounding_query"] == "best invoice tool"
    assert q["also_in_search"][0]["search_impressions"] == 100
    assert {d["grounding_query"] for d in q["ai_only_no_search_impressions"]} == {"how to send an invoice", "what is a vat number"}


def test_ai_grounding_queries_group(bing):
    r = s.ai_grounding_queries(group_by="intent")
    assert r["groups"][0] == {"intent": "Commercial", "queries": 1, "citations": 80}
    r = s.ai_grounding_queries(topic="invoic")
    assert r["matching"] == 2


def test_ai_compare(bing):
    import os, time
    old = bing / "older.csv"
    old.write_text("Page,Citations\nhttps://example.com/guide,100\nhttps://example.com/pricing,60\nhttps://example.com/gone,9\n")
    past = time.time() - 86400 * 30
    os.utime(old, (past, past))
    r = s.ai_compare("pages")
    assert r["older"]["file"] == "older.csv" and r["newer"]["file"] == "AIPageStatsReport.csv"
    assert {d["page"] for d in r["new"]} == {"https://example.com/blog/a", "https://example.com/new"}
    assert r["lost"] == [{"page": "https://example.com/gone", "citations_before": 9}]
    assert r["rising"][0]["change"] == 20 and r["falling"][0]["change"] == -15


def test_ai_tools_explain_missing_exports(bing, monkeypatch):
    monkeypatch.delenv("BING_AI_EXPORTS_DIR")
    with pytest.raises(BingError, match="AI Performance"):
        s.ai_overview()
    assert s.ai_exports()["folder"] is None


def test_errors_are_plain(bing, monkeypatch):
    with pytest.raises(BingError, match="NotAuthorized"):
        s.top_queries(site_url="https://other.com/")
    monkeypatch.setattr(s._client, "api_key", "wrong")
    with pytest.raises(BingError, match="rejected the API key"):
        s.list_sites()


def test_only_get_methods(bing):
    with pytest.raises(BingError, match="only read"):
        s.client().get("SubmitUrl", {"url": "x"})
    for name in dir(s):
        assert not name.lower().startswith(("submit", "add_", "remove", "block"))
    assert all(m == "GET" for m, _, _ in fakebing.SEEN)
