"""Read Bing Webmaster Tools "AI Performance" exports (CSV or Excel), the only way to get Copilot /
Bing AI citation data: the Webmaster API has no method for it (checked Dec 2026).

Bing does not publish a fixed export schema, so files are recognised by their header row, not their
name, and unknown columns are kept as-is. Observed shapes (Nov 2026):
  pages    : Page, Citations                      (e.g. AIPageStatsReport.csv)
  overview : Date, Citations, Cited Pages         (e.g. AIPerformanceOverviewStats.csv)
  queries  : Grounding Query, Intent, Topic, Citations, Citation Share  (e.g. AISearchQueriesReport.csv)
Each file is one snapshot of one period: files are never summed together.
"""
from __future__ import annotations

import csv
import io
import os
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET


def _norm(h: str) -> str:
    return re.sub(r"[^a-z]", "", (h or "").lower())


# canonical field -> accepted normalised header spellings
ALIASES = {
    "page": {"page", "pages", "url", "pageurl", "citedpage", "citedurl"},
    "query": {"groundingquery", "groundingqueries", "query", "queries"},
    "date": {"date", "day"},
    "citations": {"citations", "totalcitations", "citationcount"},
    "cited_pages": {"citedpages", "averagecitedpages", "avgcitedpages", "numberofcitedpages"},
    "intent": {"intent"},
    "topic": {"topic"},
    "citation_share": {"citationshare", "share"},
}


def number(v) -> float | None:
    """'1,234' / '1 234' / '12.5%' / '12,5 %' / '' → float (percent stays in percent units)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace(" ", "").replace("%", "")
    if not s or s in {"-", "--", "n/a", "N/A"}:
        return None
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", "") if len(tail) == 3 and head.replace("-", "").isdigit() else s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def iso_date(v) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):  # Excel serial date
        return datetime.fromordinal(datetime(1899, 12, 30).toordinal() + int(v)).date().isoformat()
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y",
                "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return s


def norm_url(u: str) -> str:
    """For joining: no scheme, lower-case host without www. or default port, no fragment,
    no trailing slash on the path. http/https and www/non-www count as the same page."""
    u = (u or "").strip()
    m = re.match(r"^(?:(https?)://)?([^/?#]+)([^?#]*)(\?[^#]*)?", u, re.I)
    if not m:
        return u.rstrip("/").lower()
    host = m.group(2).lower().removesuffix(":443").removesuffix(":80").removeprefix("www.")
    path = (m.group(3) or "").rstrip("/")
    return f"{host}{path}{m.group(4) or ''}"


def norm_query(q: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (q or "").lower())).strip()


# ---------- file readers ----------

def _read_csv(raw: bytes) -> list[list[str]]:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in row)]


_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _read_xlsx(raw: bytes) -> list[list]:
    """First worksheet of an .xlsx, stdlib only."""
    z = zipfile.ZipFile(io.BytesIO(raw))
    shared: list[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", _NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
    sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    if not sheets:
        return []
    rows = []
    for r in ET.fromstring(z.read(sheets[0])).iter(f"{{{_NS['m']}}}row"):
        cells: dict[int, object] = {}
        for c in r.findall("m:c", _NS):
            ref = re.match(r"([A-Z]+)", c.get("r", "A"))
            col = 0
            for ch in ref.group(1):
                col = col * 26 + ord(ch) - 64
            t = c.get("t")
            v = c.find("m:v", _NS)
            if t == "s" and v is not None:
                val = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{_NS['m']}}}t"))
            elif v is not None:
                val = v.text
                try:
                    f = float(val)
                    val = int(f) if f.is_integer() else f
                except (TypeError, ValueError):
                    pass
            else:
                val = ""
            cells[col] = val
        if cells:
            rows.append([cells.get(i, "") for i in range(1, max(cells) + 1)])
    return [r for r in rows if any(str(c).strip() for c in r)]


# ---------- snapshots ----------

@dataclass
class Snapshot:
    file: str
    kind: str  # pages | overview | queries | unknown
    modified: str
    headers: list[str]
    rows: list[dict] = field(default_factory=list)
    unknown_columns: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        d = {"file": self.file, "kind": self.kind, "modified": self.modified, "rows": len(self.rows),
             "headers": self.headers}
        if self.unknown_columns:
            d["extra_columns_kept"] = self.unknown_columns
        if self.kind == "overview" and self.rows:
            dates = [r["date"] for r in self.rows if r.get("date")]
            if dates:
                d["period"] = [min(dates), max(dates)]
        return d


def _kind(canon: set[str]) -> str:
    if "query" in canon:
        return "queries"
    if "page" in canon:
        return "pages"
    if "date" in canon and ("citations" in canon or "cited_pages" in canon):
        return "overview"
    return "unknown"


def parse_table(name: str, table: list[list], modified: str = "") -> Snapshot:
    # header = first row that names at least one known column (Excel exports may have a title row)
    hdr_i = 0
    for i, row in enumerate(table[:10]):
        if any(_norm(str(c)) in s for c in row for s in ALIASES.values()):
            hdr_i = i
            break
    headers = [str(c).strip() for c in (table[hdr_i] if table else [])]
    mapping: dict[int, str] = {}
    unknown = []
    for i, h in enumerate(headers):
        n = _norm(h)
        for canon, spellings in ALIASES.items():
            if n in spellings and canon not in mapping.values():
                mapping[i] = canon
                break
        else:
            unknown.append(h)
    snap = Snapshot(name, _kind(set(mapping.values())), modified, headers, unknown_columns=unknown)
    for row in table[hdr_i + 1:]:
        rec: dict = {}
        for i, cell in enumerate(row):
            key = mapping.get(i)
            if key in ("citations", "cited_pages", "citation_share"):
                rec[key] = number(cell)
            elif key == "date":
                rec[key] = iso_date(cell)
            elif key:
                rec[key] = str(cell).strip()
            elif i < len(headers) and headers[i]:
                rec[headers[i]] = cell
        if rec.get("query") or rec.get("page") or rec.get("date"):
            snap.rows.append(rec)
    return snap


def load_file(path: Path) -> Snapshot:
    raw = path.read_bytes()
    mod = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
    table = _read_xlsx(raw) if raw[:2] == b"PK" else _read_csv(raw)
    return parse_table(path.name, table, mod)


def exports_dir() -> Path | None:
    d = os.environ.get("BING_AI_EXPORTS_DIR", "").strip()
    return Path(d).expanduser() if d else None


def load_all(directory: Path | None = None) -> list[Snapshot]:
    d = directory or exports_dir()
    if not d or not d.is_dir():
        return []
    out = []
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.suffix.lower() in (".csv", ".xlsx", ".tsv", ".txt"):
            try:
                out.append(load_file(p))
            except (OSError, zipfile.BadZipFile, ET.ParseError, IndexError, ValueError):
                out.append(Snapshot(p.name, "unreadable", "", []))
    # newest first
    out.sort(key=lambda s: s.modified, reverse=True)
    return out
