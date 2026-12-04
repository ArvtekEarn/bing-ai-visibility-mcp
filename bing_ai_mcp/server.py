"""MCP tools. Read-only: nothing here submits URLs, changes sitemaps, blocks pages or edits settings."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Literal

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import exports as ex
from .client import BingClient, BingError

mcp = _Server(
    "bing-ai-visibility",
    instructions=(
        "Read-only access to the user's own sites in Bing Webmaster Tools, plus the Copilot / Bing AI "
        "citation data from Bing's 'AI Performance' report. Search tools (top_queries, top_pages, "
        "search_overview, crawl_health...) call the Bing Webmaster API. AI tools (ai_*) read the CSV/Excel "
        "files the user exported from AI Performance into BING_AI_EXPORTS_DIR, because Bing's API has no "
        "AI citation data. A citation means a Microsoft AI answer named the page as a source; it is not a "
        "click or a visit, and Bing says the data is sampled. Each export covers one period: never add two "
        "exports together. Positions are as reported by Bing."
    ),
)

_client: BingClient | None = None


def client() -> BingClient:
    global _client
    if _client is None:
        _client = BingClient()
    return _client


def _site(site_url: str | None) -> str:
    return client().site(site_url)


def _rows(x) -> list[dict]:
    return x if isinstance(x, list) else []


def _window(rows: list[dict], days: int) -> tuple[list[dict], str | None, str | None]:
    dates = [r.get("Date") for r in rows if isinstance(r.get("Date"), str)]
    if not dates:
        return rows, None, None
    end = date.fromisoformat(max(dates))
    start = end - timedelta(days=days - 1)
    return [r for r in rows if r.get("Date") and r["Date"] >= start.isoformat()], start.isoformat(), end.isoformat()


def aggregate(rows: list[dict], key: str, days: int) -> tuple[dict[str, dict], str | None, str | None]:
    """Sum Clicks/Impressions per key over the last `days` days of data; positions weighted by
    impressions (clicks for click position); Bing's -1 'no data' positions ignored."""
    win, start, end = _window(rows, days)
    acc: dict[str, dict] = defaultdict(lambda: {"clicks": 0, "impressions": 0, "_ip": 0.0, "_iw": 0, "_cp": 0.0, "_cw": 0})
    for r in win:
        k = r.get(key)
        if not k:
            continue
        a = acc[k]
        c, i = int(r.get("Clicks") or 0), int(r.get("Impressions") or 0)
        a["clicks"] += c
        a["impressions"] += i
        ip, cp = r.get("AvgImpressionPosition"), r.get("AvgClickPosition")
        if isinstance(ip, (int, float)) and ip >= 0 and i:
            a["_ip"] += ip * i
            a["_iw"] += i
        if isinstance(cp, (int, float)) and cp >= 0 and c:
            a["_cp"] += cp * c
            a["_cw"] += c
    out = {}
    for k, a in acc.items():
        out[k] = {"clicks": a["clicks"], "impressions": a["impressions"],
                  "ctr": round(a["clicks"] / a["impressions"], 4) if a["impressions"] else None,
                  "avg_impression_position": round(a["_ip"] / a["_iw"], 1) if a["_iw"] else None,
                  "avg_click_position": round(a["_cp"] / a["_cw"], 1) if a["_cw"] else None}
    return out, start, end


def _top(agg: dict[str, dict], name: str, limit: int, sort: str, contains: str | None) -> list[dict]:
    items = [{name: k, **v} for k, v in agg.items() if not contains or contains.lower() in k.lower()]
    items.sort(key=lambda d: (d.get(sort) or 0), reverse=True)
    return items[:max(1, min(limit, 500))]


# ---------------- Bing Webmaster API (search) ----------------

@mcp.tool()
def list_sites() -> list[dict]:
    """The sites this API key can see, with whether each is verified. Use the Url exactly as site_url."""
    return [{"url": s.get("Url"), "verified": s.get("IsVerified")} for s in _rows(client().get("GetUserSites"))]


@mcp.tool()
def search_overview(site_url: str | None = None, days: int = 28) -> dict:
    """Bing web search clicks and impressions for the whole site: the last `days` days vs the `days`
    before, plus weekly totals (GetRankAndTrafficStats, daily data, ~6 months kept by Bing)."""
    rows = sorted(_rows(client().get("GetRankAndTrafficStats", {"siteUrl": _site(site_url)})),
                  key=lambda r: r.get("Date") or "")
    if not rows:
        return {"note": "No traffic data for this site yet."}
    end = date.fromisoformat(rows[-1]["Date"])

    def tot(a: date, b: date) -> dict:
        sel = [r for r in rows if a.isoformat() <= r["Date"] <= b.isoformat()]
        c = sum(int(r.get("Clicks") or 0) for r in sel)
        i = sum(int(r.get("Impressions") or 0) for r in sel)
        return {"from": a.isoformat(), "to": b.isoformat(), "days_with_data": len(sel), "clicks": c,
                "impressions": i, "ctr": round(c / i, 4) if i else None}

    cur = tot(end - timedelta(days=days - 1), end)
    prev = tot(end - timedelta(days=2 * days - 1), end - timedelta(days=days))
    weeks = defaultdict(lambda: [0, 0])
    for r in rows:
        d = date.fromisoformat(r["Date"])
        wk = (d - timedelta(days=d.weekday())).isoformat()
        weeks[wk][0] += int(r.get("Clicks") or 0)
        weeks[wk][1] += int(r.get("Impressions") or 0)
    change = {k: (round((cur[k] - prev[k]) / prev[k] * 100, 1) if prev[k] else None) for k in ("clicks", "impressions")}
    return {"current": cur, "previous": prev, "change_percent": change,
            "weekly": [{"week_of": w, "clicks": c, "impressions": i} for w, (c, i) in sorted(weeks.items())][-26:]}


@mcp.tool()
def top_queries(site_url: str | None = None, days: int = 28, limit: int = 50,
                sort: Literal["clicks", "impressions", "ctr"] = "clicks", contains: str | None = None) -> dict:
    """Search queries that showed the site on Bing, summed over the last `days` days (GetQueryStats)."""
    agg, start, end = aggregate(_rows(client().get("GetQueryStats", {"siteUrl": _site(site_url)})), "Query", days)
    return {"from": start, "to": end, "queries_total": len(agg), "queries": _top(agg, "query", limit, sort, contains)}


@mcp.tool()
def top_pages(site_url: str | None = None, days: int = 28, limit: int = 50,
              sort: Literal["clicks", "impressions", "ctr"] = "clicks", contains: str | None = None) -> dict:
    """Pages of the site shown in Bing search, summed over the last `days` days (GetPageStats)."""
    agg, start, end = aggregate(_rows(client().get("GetPageStats", {"siteUrl": _site(site_url)})), "Query", days)
    return {"from": start, "to": end, "pages_total": len(agg), "pages": _top(agg, "page", limit, sort, contains)}


@mcp.tool()
def query_pages(query: str, site_url: str | None = None, days: int = 90) -> dict:
    """Which pages Bing showed for one search query (GetQueryPageStats)."""
    agg, start, end = aggregate(_rows(client().get("GetQueryPageStats", {"siteUrl": _site(site_url), "query": query})), "Query", days)
    return {"query": query, "from": start, "to": end, "pages": _top(agg, "page", 100, "impressions", None)}


@mcp.tool()
def page_queries(page: str, site_url: str | None = None, days: int = 90) -> dict:
    """Which search queries showed one page on Bing (GetPageQueryStats)."""
    agg, start, end = aggregate(_rows(client().get("GetPageQueryStats", {"siteUrl": _site(site_url), "page": page})), "Query", days)
    return {"page": page, "from": start, "to": end, "queries": _top(agg, "query", 200, "impressions", None)}


CRAWL_ISSUE_FLAGS = {  # Microsoft.Bing.Webmaster.Api.Interfaces.CrawlIssues (flags enum)
    1: "301 redirect", 2: "302 redirect", 4: "4xx error", 8: "5xx error", 16: "blocked by robots.txt",
    32: "contains malware", 64: "important URL blocked by robots.txt", 128: "DNS error", 256: "timeout",
}


def decode_issues(v) -> list[str]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return [str(v)] if v else []
    names = [name for bit, name in CRAWL_ISSUE_FLAGS.items() if n & bit]
    rest = n & ~sum(CRAWL_ISSUE_FLAGS)
    return names + ([f"other ({rest})"] if rest else [])


@mcp.tool()
def crawl_health(site_url: str | None = None, days: int = 14, sample: int = 25) -> dict:
    """Bingbot crawl stats for the last `days` days (pages crawled, errors, pages in index, status
    codes) and the URLs with crawl issues grouped by issue (GetCrawlStats + GetCrawlIssues)."""
    s = _site(site_url)
    stats = sorted(_rows(client().get("GetCrawlStats", {"siteUrl": s})), key=lambda r: r.get("Date") or "")[-days:]
    issues = _rows(client().get("GetCrawlIssues", {"siteUrl": s}))
    by = defaultdict(list)
    for u in issues:
        for name in decode_issues(u.get("Issues")) or ["unknown"]:
            by[name].append({"url": u.get("Url"), "http_code": u.get("HttpCode"), "inlinks": u.get("InLinks")})
    return {"daily": stats, "urls_with_issues": len(issues),
            "issues": {k: {"count": len(v), "examples": v[:sample]} for k, v in sorted(by.items(), key=lambda kv: -len(kv[1]))}}


@mcp.tool()
def url_info(url: str, site_url: str | None = None) -> dict:
    """What Bing knows about one URL: HTTP status, discovery and last crawl date, size, anchors (GetUrlInfo)."""
    return client().get("GetUrlInfo", {"siteUrl": _site(site_url), "url": url})


@mcp.tool()
def sitemaps(site_url: str | None = None) -> list[dict]:
    """Sitemaps / feeds Bing has for the site, with status, URL count and last crawl (GetFeeds)."""
    return _rows(client().get("GetFeeds", {"siteUrl": _site(site_url)}))


@mcp.tool()
def keyword_volume(q: str, country: str = "", language: str = "") -> list[dict]:
    """Bing search impressions over time for a keyword, any site (GetKeywordStats). country like 'be',
    language like 'fr-BE'; empty = all."""
    return _rows(client().get("GetKeywordStats", {"q": q, "country": country, "language": language}))


# ---------------- AI Performance exports (Copilot / Bing AI citations) ----------------

HOW_TO_EXPORT = (
    "Bing Webmaster Tools → AI Performance → pick the date range → Export (CSV or Excel) on the "
    "chart (overview), the Pages tab and the Grounding queries tab. Save the files in the folder "
    "set as BING_AI_EXPORTS_DIR; add a new set each month to compare periods."
)


def _snaps(kind: str | None = None) -> list[ex.Snapshot]:
    s = ex.load_all()
    return [x for x in s if kind is None or x.kind == kind]


def _pick(kind: str, file: str | None) -> ex.Snapshot:
    snaps = _snaps(kind)
    if file:
        snaps = [s for s in snaps if s.file == file]
    if not snaps:
        d = ex.exports_dir()
        where = f"in {d}" if d else "(BING_AI_EXPORTS_DIR is not set)"
        raise BingError(f"No AI Performance '{kind}' export found {where}. {HOW_TO_EXPORT}")
    return snaps[0]


@mcp.tool()
def ai_exports() -> dict:
    """The AI Performance export files found, what each one is (pages / queries / overview), their
    rows and columns. Start here for any AI-citation question."""
    d = ex.exports_dir()
    snaps = ex.load_all()
    return {"folder": str(d) if d else None, "files": [s.summary() for s in snaps],
            "how_to_export": HOW_TO_EXPORT}


@mcp.tool()
def ai_overview(file: str | None = None) -> dict:
    """Copilot / Bing AI citations over time from the newest overview export: total, daily average,
    first half vs second half of the period, weekly totals."""
    s = _pick("overview", file)
    rows = sorted([r for r in s.rows if r.get("date")], key=lambda r: r["date"])
    cit = [r.get("citations") or 0 for r in rows]
    half = len(rows) // 2
    a, b = sum(cit[:half]), sum(cit[half:])
    weeks = defaultdict(float)
    for r in rows:
        try:
            d = date.fromisoformat(r["date"])
            weeks[(d - timedelta(days=d.weekday())).isoformat()] += r.get("citations") or 0
        except ValueError:
            pass
    cp = [r["cited_pages"] for r in rows if r.get("cited_pages") is not None]
    return {"file": s.file, "from": rows[0]["date"] if rows else None, "to": rows[-1]["date"] if rows else None,
            "days": len(rows), "citations_total": sum(cit),
            "citations_per_day": round(sum(cit) / len(rows), 1) if rows else None,
            "cited_pages_per_day_avg": round(sum(cp) / len(cp), 1) if cp else None,
            "first_half_vs_second_half": {"first": a, "second": b,
                                          "change_percent": round((b - a) / a * 100, 1) if a else None},
            "weekly": [{"week_of": w, "citations": c} for w, c in sorted(weeks.items())],
            "note": "Citations are sampled and are not clicks."}


@mcp.tool()
def ai_cited_pages(limit: int = 50, contains: str | None = None, file: str | None = None) -> dict:
    """Pages most cited by Copilot / Bing AI answers, from the newest pages export."""
    s = _pick("pages", file)
    rows = [r for r in s.rows if not contains or contains.lower() in (r.get("page") or "").lower()]
    rows.sort(key=lambda r: r.get("citations") or 0, reverse=True)
    total = sum(r.get("citations") or 0 for r in s.rows)
    return {"file": s.file, "pages_total": len(s.rows), "citations_total": total,
            "pages": [{**r, "share_of_site_citations": round((r.get("citations") or 0) / total * 100, 1) if total else None}
                      for r in rows[:max(1, min(limit, 500))]]}


@mcp.tool()
def ai_grounding_queries(limit: int = 50, contains: str | None = None, intent: str | None = None,
                         topic: str | None = None, group_by: Literal["none", "intent", "topic"] = "none",
                         file: str | None = None) -> dict:
    """Grounding queries (the phrases Bing's AI used when it cited the site) from the newest queries
    export, with Intent / Topic / Citation Share when the export has them. group_by sums citations
    per intent or topic. A grounding query is not the user's exact prompt."""
    s = _pick("queries", file)
    rows = [r for r in s.rows
            if (not contains or contains.lower() in (r.get("query") or "").lower())
            and (not intent or intent.lower() == (r.get("intent") or "").lower())
            and (not topic or topic.lower() in (r.get("topic") or "").lower())]
    if group_by != "none":
        g = defaultdict(lambda: {"queries": 0, "citations": 0.0})
        for r in rows:
            k = r.get(group_by) or "(no label)"
            g[k]["queries"] += 1
            g[k]["citations"] += r.get("citations") or 0
        groups = sorted(({group_by: k, **v} for k, v in g.items()), key=lambda d: -d["citations"])
        return {"file": s.file, "groups": groups[:max(1, min(limit, 500))]}
    rows.sort(key=lambda r: r.get("citations") or 0, reverse=True)
    return {"file": s.file, "queries_total": len(s.rows), "matching": len(rows), "queries": rows[:max(1, min(limit, 500))]}


@mcp.tool()
def ai_vs_search(site_url: str | None = None, days: int = 90, limit: int = 25) -> dict:
    """Joins Copilot/Bing AI citations (newest pages + queries exports) with Bing search data from the
    API for the last `days` days. Shows: pages AI cites but search rarely clicks, pages search clicks
    but AI never cites, and grounding queries where the site has no Bing search impressions (topics
    where AI trusts the site but search doesn't show it), or the reverse. Use the same period for the
    export and `days` when possible."""
    s = _site(site_url)
    out: dict = {"site": s, "search_days": days}
    pages = _snaps("pages")
    if pages:
        snap = pages[0]
        agg, start, end = aggregate(_rows(client().get("GetPageStats", {"siteUrl": s})), "Query", days)
        search = {ex.norm_url(k): (k, v) for k, v in agg.items()}
        cited = {}
        for r in snap.rows:
            cited[ex.norm_url(r.get("page", ""))] = (r.get("page"), r.get("citations") or 0)
        both, ai_only, search_only = [], [], []
        for k, (url, c) in cited.items():
            if k in search and search[k][1]["clicks"] > 0:
                v = search[k][1]
                both.append({"page": url, "ai_citations": c, "search_clicks": v["clicks"],
                             "search_impressions": v["impressions"],
                             "citations_per_click": round(c / v["clicks"], 2)})
            else:
                v = search.get(k, (None, {"clicks": 0, "impressions": 0}))[1]
                ai_only.append({"page": url, "ai_citations": c, "search_clicks": v["clicks"],
                                "search_impressions": v["impressions"]})
        for k, (url, v) in search.items():
            if k not in cited and v["clicks"] > 0:
                search_only.append({"page": url, "search_clicks": v["clicks"], "search_impressions": v["impressions"]})
        both.sort(key=lambda d: -d["ai_citations"])
        ai_only.sort(key=lambda d: -d["ai_citations"])
        search_only.sort(key=lambda d: -d["search_clicks"])
        out["pages"] = {"ai_export": snap.file, "search_from": start, "search_to": end,
                        "cited_and_clicked": both[:limit], "cited_but_no_search_clicks": ai_only[:limit],
                        "clicked_but_never_cited": search_only[:limit],
                        "counts": {"cited": len(cited), "cited_and_clicked": len(both),
                                   "cited_no_clicks": len(ai_only), "clicked_never_cited": len(search_only)}}
    queries = _snaps("queries")
    if queries:
        snap = queries[0]
        agg, start, end = aggregate(_rows(client().get("GetQueryStats", {"siteUrl": s})), "Query", days)
        search = {ex.norm_query(k): (k, v) for k, v in agg.items()}
        matched, unmatched = [], []
        for r in snap.rows:
            k = ex.norm_query(r.get("query", ""))
            if k in search:
                q, v = search[k]
                matched.append({"grounding_query": r.get("query"), "ai_citations": r.get("citations"),
                                "search_impressions": v["impressions"], "search_clicks": v["clicks"],
                                "avg_impression_position": v["avg_impression_position"]})
            else:
                unmatched.append({"grounding_query": r.get("query"), "ai_citations": r.get("citations"),
                                  "intent": r.get("intent"), "topic": r.get("topic")})
        matched.sort(key=lambda d: -(d["ai_citations"] or 0))
        unmatched.sort(key=lambda d: -(d["ai_citations"] or 0))
        out["queries"] = {"ai_export": snap.file, "search_from": start, "search_to": end,
                          "also_in_search": matched[:limit], "ai_only_no_search_impressions": unmatched[:limit],
                          "counts": {"grounding_queries": len(snap.rows), "also_in_search": len(matched),
                                     "ai_only": len(unmatched)},
                          "note": "Exact match after lower-casing and removing punctuation. Grounding "
                                  "queries are grouped phrases, so real overlap is higher than shown."}
    if len(out) == 2:
        raise BingError(f"No pages or queries export found. {HOW_TO_EXPORT}")
    return out


@mcp.tool()
def ai_compare(kind: Literal["pages", "queries"] = "pages", newer_file: str | None = None,
               older_file: str | None = None, limit: int = 25) -> dict:
    """Compare two AI Performance exports of the same kind (default: the two newest by file date):
    new, lost, rising and falling pages or grounding queries. Only meaningful if both exports cover
    periods of the same length."""
    snaps = _snaps(kind)
    new = next((s for s in snaps if s.file == newer_file), None) if newer_file else (snaps[0] if snaps else None)
    rest = [s for s in snaps if new and s.file != new.file]
    old = next((s for s in rest if s.file == older_file), None) if older_file else (rest[0] if rest else None)
    if not new or not old:
        raise BingError(f"Need two '{kind}' exports to compare; found {len(snaps)}. {HOW_TO_EXPORT}")
    key = "page" if kind == "pages" else "query"
    norm = ex.norm_url if kind == "pages" else ex.norm_query

    def idx(s):
        d = {}
        for r in s.rows:
            k = norm(r.get(key, ""))
            label, c = d.get(k, (r.get(key), 0))
            d[k] = (label, c + (r.get("citations") or 0))
        return d

    a, b = idx(old), idx(new)
    added = [{key: b[k][0], "citations": b[k][1]} for k in b.keys() - a.keys()]
    lost = [{key: a[k][0], "citations_before": a[k][1]} for k in a.keys() - b.keys()]
    moved = [{key: b[k][0], "before": a[k][1], "now": b[k][1], "change": b[k][1] - a[k][1]} for k in a.keys() & b.keys()]
    added.sort(key=lambda d: -d["citations"])
    lost.sort(key=lambda d: -d["citations_before"])
    up = sorted([m for m in moved if m["change"] > 0], key=lambda d: -d["change"])
    down = sorted([m for m in moved if m["change"] < 0], key=lambda d: d["change"])
    ta, tb = sum(v for _, v in a.values()), sum(v for _, v in b.values())
    return {"older": old.summary(), "newer": new.summary(),
            "citations_total": {"older": ta, "newer": tb, "change_percent": round((tb - ta) / ta * 100, 1) if ta else None},
            "new": added[:limit], "lost": lost[:limit], "rising": up[:limit], "falling": down[:limit]}


# ---------------- CLI ----------------

def check() -> int:
    """`bing-ai-visibility-mcp --check`: test the key and the exports folder without the AI."""
    ok = True
    try:
        sites = list_sites()
        print(f"OK: API key accepted; {len(sites)} site(s): " + ", ".join(str(s['url']) for s in sites[:10]))
    except BingError as e:
        print(f"API: FAILED: {e}")
        ok = False
    d = ex.exports_dir()
    if not d:
        print("Exports: BING_AI_EXPORTS_DIR not set (AI citation tools off). " + HOW_TO_EXPORT)
    elif not d.is_dir():
        print(f"Exports: FAILED: folder {d} does not exist.")
        ok = False
    else:
        snaps = ex.load_all(d)
        kinds = defaultdict(int)
        for s in snaps:
            kinds[s.kind] += 1
        print(f"Exports: {len(snaps)} file(s) in {d}: " + (", ".join(f"{n} {k}" for k, n in kinds.items()) or "none yet"))
        for s in snaps:
            if s.kind in ("unknown", "unreadable"):
                print(f"  ? {s.file}: not recognised (headers: {s.headers[:6]})")
    return 0 if ok else 1


def main() -> None:
    import sys
    if "--check" in sys.argv[1:]:
        raise SystemExit(check())
    if "--version" in sys.argv[1:]:
        from . import __version__
        print(__version__)
        return
    mcp.run()


if __name__ == "__main__":
    main()
