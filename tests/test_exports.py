import os
from pathlib import Path

from bing_ai_mcp import exports as ex
from helpers import make_xlsx

FIX = Path(__file__).parent / "fixtures"


def test_numbers_and_urls():
    assert ex.number("1,234") == 1234 and ex.number("12,5 %") == 12.5 and ex.number("1.234,5") == 1234.5
    assert ex.number("0,25") == 0.25 and ex.number("") is None and ex.number(7) == 7
    assert ex.norm_url("HTTPS://www.Example.com:443/a/?x=1#f") == "example.com/a?x=1"
    assert ex.norm_url("http://example.com/") == ex.norm_url("https://www.example.com")
    assert ex.norm_query("Best  Invoice-Tool?") == "best invoice tool"


def test_csv_pages_with_bom_and_thousands():
    s = ex.load_file(FIX / "AIPageStatsReport.csv")
    assert s.kind == "pages" and len(s.rows) == 4
    assert s.rows[0] == {"page": "https://www.example.com/guide/", "citations": 120}
    assert s.rows[2]["citations"] == 1234


def test_csv_queries_semicolon_decimal_comma():
    s = ex.load_file(FIX / "AISearchQueriesReport.csv")
    assert s.kind == "queries"
    r = s.rows[0]
    assert r["query"] == "best invoice tool" and r["intent"] == "Commercial" and r["topic"] == "Invoicing"
    assert r["citations"] == 80 and r["citation_share"] == 12.5
    assert s.rows[2]["citation_share"] is None


def test_xlsx_overview_with_title_row_and_excel_dates(tmp_path):
    p = tmp_path / "AIPerformanceOverviewStats.xlsx"
    p.write_bytes(make_xlsx([["AI Performance - example.com"], ["Date", "Citations", "Cited Pages", "Extra"],
                             [46357, 10, 3, "x"], ["12/02/2026", 12, 4, "y"]]))
    s = ex.load_file(p)
    assert s.kind == "overview"
    assert s.rows[0]["date"] == "2026-12-01" and s.rows[1]["date"] == "2026-12-02"
    assert s.rows[1]["citations"] == 12 and s.rows[1]["cited_pages"] == 4
    assert s.unknown_columns == ["Extra"] and s.rows[0]["Extra"] == "x"
    assert s.summary()["period"] == ["2026-12-01", "2026-12-02"]


def test_load_all_recognises_and_flags_unknown(tmp_path, monkeypatch):
    (tmp_path / "a.csv").write_bytes((FIX / "AIPageStatsReport.csv").read_bytes())
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "q.csv").write_bytes((FIX / "AISearchQueriesReport.csv").read_bytes())
    (tmp_path / "other.csv").write_text("foo,bar\n1,2\n")
    (tmp_path / "broken.xlsx").write_bytes(b"PK\x03\x04garbage")
    (tmp_path / "notes.md").write_text("ignored")
    monkeypatch.setenv("BING_AI_EXPORTS_DIR", str(tmp_path))
    kinds = sorted(s.kind for s in ex.load_all())
    assert kinds == ["pages", "queries", "unknown", "unreadable"]
