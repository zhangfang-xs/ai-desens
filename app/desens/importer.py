"""從 Excel / CSV 的某一列讀出名單（給「名單 → 從表格導入」用）。"""
from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from pathlib import Path

from .formats import textfile
from .formats.xlsx import _CELL_RE, _REF_RE, _V_RE, _attrs, _rels, _sst_texts

_LETTERS = re.compile(r"[A-Za-z]{1,3}")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def _pick(rows: list[list[str]], column: str) -> list[str]:
    column = column.strip()
    for hi, row in enumerate(rows[:10]):
        for ci, v in enumerate(row):
            if (v or "").strip() == column:
                return [r[ci].strip() for r in rows[hi + 1:] if ci < len(r) and (r[ci] or "").strip()]
    if _LETTERS.fullmatch(column):
        ci = _col_index(column)
        return [r[ci].strip() for r in rows[1:] if ci < len(r) and (r[ci] or "").strip()]
    raise ValueError("找不到這一列（請填表頭文字或列字母，如 B）")


def _xlsx_rows(path: Path, sheet: str | None) -> list[list[str]]:
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    wb = parts["xl/workbook.xml"].decode("utf-8")
    rels = _rels(parts, "xl/workbook.xml")
    target = None
    for m in re.finditer(r"<sheet\b([^>]*)/?>", wb):
        a = _attrs(m.group(1))
        if sheet is None or html.unescape(a.get("name", "")) == sheet:
            target = rels.get(a.get("r:id", ""))
            break
    if not target:
        raise ValueError("找不到這個工作表")
    sst_name = next((n for n in parts if n.lower() == "xl/sharedstrings.xml"), None)
    sst = _sst_texts(parts[sst_name].decode("utf-8")) if sst_name else []
    grid: dict[int, dict[int, str]] = {}
    for c in _CELL_RE.finditer(parts[target].decode("utf-8")):
        a = _attrs(c.group("attrs"))
        ref = _REF_RE.match(a.get("r", ""))
        body = c.group("body") or ""
        if not ref:
            continue
        if a.get("t") == "s":
            v = _V_RE.search(body)
            val = sst[int(v.group(1))] if v and v.group(1).isdigit() and int(v.group(1)) < len(sst) else ""
        elif a.get("t") == "inlineStr":
            val = "".join(html.unescape(x) for x in re.findall(r"<t[^>]*>(.*?)</t>", body, re.S))
        else:
            v = _V_RE.search(body)
            val = html.unescape(v.group(1)) if v else ""
        grid.setdefault(int(ref.group(2)), {})[_col_index(ref.group(1))] = val
    rows = []
    for r in sorted(grid):
        width = max(grid[r]) + 1
        rows.append([grid[r].get(i, "") for i in range(width)])
    return rows


def read_column(path: Path, column: str, sheet: str | None = None) -> list[str]:
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        rows = _xlsx_rows(p, sheet)
    elif ext == ".xls":
        import xlrd
        book = xlrd.open_workbook(str(p))
        sh = book.sheet_by_name(sheet) if sheet else book.sheet_by_index(0)
        rows = [[str(sh.cell_value(r, c)) for c in range(sh.ncols)] for r in range(sh.nrows)]
    elif ext in (".csv", ".tsv", ".txt"):
        text = textfile.decode(p.read_bytes())[0]
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter="\t" if ext == ".tsv" else ","))
    else:
        raise ValueError("只支持 Excel 和 CSV 文件")
    return _pick(rows, column)
