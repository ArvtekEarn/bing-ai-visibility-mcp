"""End to end: start the real `bing-ai-visibility-mcp` process over stdio, talk to it with a real MCP
client, against the fake Bing API and a folder of real-shaped exports. Also runs `--check`."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import fakebing

FIX = Path(__file__).parent / "fixtures"
CMD = [sys.executable, "-m", "bing_ai_mcp.server"]


def _env(base, exp, key=fakebing.KEY):
    e = dict(os.environ, BING_WEBMASTER_API_KEY=key, BING_WEBMASTER_BASE=base,
             BING_SITE_URL=fakebing.SITE, BING_AI_EXPORTS_DIR=str(exp))
    e["PYTHONPATH"] = str(Path(__file__).parent.parent)
    return e


def _text(res):
    return "".join(getattr(c, "text", "") for c in res.content)


async def _session(env):
    params = StdioServerParameters(command=CMD[0], args=CMD[1:], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as ses:
            await ses.initialize()
            tools = {t.name for t in (await ses.list_tools()).tools}
            sites = _text(await ses.call_tool("list_sites", {}))
            vs = json.loads(_text(await ses.call_tool("ai_vs_search", {"days": 28})))
            ex = json.loads(_text(await ses.call_tool("ai_exports", {})))
            bad = await ses.call_tool("top_queries", {"site_url": "https://other.com/"})
            return tools, sites, vs, ex, bad


def test_stdio_end_to_end(tmp_path):
    srv, base = fakebing.start()
    fakebing.SEEN.clear()
    exp = tmp_path / "exp"
    shutil.copytree(FIX, exp)
    try:
        tools, sites, vs, ex, bad = asyncio.run(_session(_env(base, exp)))
    finally:
        srv.shutdown()
    assert len(tools) == 16 and {"ai_vs_search", "ai_compare", "top_queries", "crawl_health"} <= tools
    assert fakebing.SITE in sites and "SECRET" not in sites
    assert vs["pages"]["counts"] == {"cited": 4, "cited_and_clicked": 1, "cited_no_clicks": 3, "clicked_never_cited": 1}
    assert sorted(f["kind"] for f in ex["files"]) == ["pages", "queries"]
    assert getattr(bad, "is_error", None) or getattr(bad, "isError", None)
    assert "NotAuthorized" in _text(bad), _text(bad)
    assert fakebing.SEEN and all(m == "GET" for m, _, _ in fakebing.SEEN)


def test_check_cli(tmp_path):
    srv, base = fakebing.start()
    exp = tmp_path / "exp"
    shutil.copytree(FIX, exp)
    try:
        ok = subprocess.run(CMD + ["--check"], env=_env(base, exp), capture_output=True, text=True, timeout=30)
        bad = subprocess.run(CMD + ["--check"], env=_env(base, exp, "nope"), capture_output=True, text=True, timeout=30)
    finally:
        srv.shutdown()
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "API key accepted; 1 site" in ok.stdout and "2 file(s)" in ok.stdout
    assert bad.returncode == 1 and "rejected the API key" in bad.stdout
