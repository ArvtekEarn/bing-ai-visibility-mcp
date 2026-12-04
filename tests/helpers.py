import io
import zipfile
from xml.sax.saxutils import escape


def make_xlsx(rows: list[list]) -> bytes:
    """Minimal .xlsx (shared strings + numbers), like Excel writes it."""
    strings: list[str] = []
    sheet_rows = []
    for ri, row in enumerate(rows, 1):
        cells = []
        for ci, v in enumerate(row):
            ref = f"{chr(65 + ci)}{ri}"
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                if v not in strings:
                    strings.append(v)
                cells.append(f'<c r="{ref}" t="s"><v>{strings.index(v)}</v></c>')
        sheet_rows.append(f'<row r="{ri}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", f"<workbook {ns}/>")
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{escape(s)}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(sheet_rows)}</sheetData></worksheet>')
    return buf.getvalue()


def ms(d: str) -> str:
    """ISO date -> Bing's /Date(ms-0800)/ string (midnight Pacific = 08:00 UTC)."""
    from datetime import datetime, timezone
    t = datetime.fromisoformat(d).replace(hour=8, tzinfo=timezone.utc).timestamp()
    return f"/Date({int(t * 1000)}-0800)/"
