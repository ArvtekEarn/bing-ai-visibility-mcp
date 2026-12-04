"""A fake Bing Webmaster API on localhost: answers like the real one ({"d": ...}, /Date()/ dates,
InvalidApiKey error), records every request, refuses anything but GET."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from helpers import ms

KEY = "k" * 32
SITE = "https://www.example.com/"
SEEN: list[tuple[str, str, dict]] = []


def _day(i):
    from datetime import date, timedelta
    return (date(2026, 12, 1) - timedelta(days=i)).isoformat()


DATA = {
    "GetUserSites": [{"__type": "Site:#Microsoft.Bing.Webmaster.Api", "Url": SITE, "IsVerified": True,
                      "AuthenticationCode": "SECRET", "DnsVerificationCode": "SECRET"}],
    # weekly buckets, as Bing returns them
    "GetPageStats": [
        {"Query": "https://www.example.com/guide/", "Date": ms(_day(0)), "Clicks": 30, "Impressions": 900, "AvgClickPosition": 3, "AvgImpressionPosition": 5},
        {"Query": "https://www.example.com/guide/", "Date": ms(_day(7)), "Clicks": 20, "Impressions": 600, "AvgClickPosition": 4, "AvgImpressionPosition": 6},
        {"Query": "https://www.example.com/pricing", "Date": ms(_day(0)), "Clicks": 0, "Impressions": 50, "AvgClickPosition": -1, "AvgImpressionPosition": 12},
        {"Query": "https://www.example.com/contact", "Date": ms(_day(0)), "Clicks": 9, "Impressions": 70, "AvgClickPosition": 2, "AvgImpressionPosition": 2},
        {"Query": "https://www.example.com/old", "Date": ms(_day(200)), "Clicks": 99, "Impressions": 999, "AvgClickPosition": 1, "AvgImpressionPosition": 1},
    ],
    "GetQueryStats": [
        {"Query": "Best Invoice Tool", "Date": ms(_day(0)), "Clicks": 5, "Impressions": 100, "AvgClickPosition": 4, "AvgImpressionPosition": 7},
        {"Query": "example login", "Date": ms(_day(3)), "Clicks": 40, "Impressions": 60, "AvgClickPosition": 1, "AvgImpressionPosition": 1},
    ],
    "GetRankAndTrafficStats": [{"Date": ms(_day(i)), "Clicks": 10 if i < 28 else 5, "Impressions": 100} for i in range(56)],
    "GetCrawlStats": [{"Date": ms(_day(i)), "CrawledPages": 50, "CrawlErrors": 1, "InIndex": 400} for i in range(20)],
    "GetCrawlIssues": [{"Url": "https://www.example.com/x", "Issues": 4, "HttpCode": 404, "InLinks": 3},
                       {"Url": "https://www.example.com/y", "Issues": 17, "HttpCode": 301, "InLinks": 0}],
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        method = u.path.rsplit("/", 1)[-1]
        SEEN.append(("GET", method, q))
        if q.get("apikey") != KEY:
            return self._send(400, {"ErrorCode": 3, "Message": "ERROR!!! InvalidApiKey"})
        if "siteUrl" in q and q["siteUrl"] != SITE:
            return self._send(400, {"ErrorCode": 14, "Message": "ERROR!!! NotAuthorized"})
        if method not in DATA:
            return self._send(404, {"Message": "unknown"})
        return self._send(200, {"d": DATA[method]})

    def _deny(self):
        SEEN.append((self.command, self.path, {}))
        self._send(405, {"Message": "write"})

    do_POST = do_PUT = do_DELETE = _deny


def start():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/webmaster/api.svc/json"
