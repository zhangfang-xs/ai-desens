"""純文本類：.csv .tsv .txt .md（脫敏）；還原時還支持 .json .html 等文本。編碼、BOM、換行符原樣保留。"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from ..detect.headers import category_for_header
from ..codes import find_codes
from ..masker import LEAK_RULES, MaskSession, RestoreSession, leak_scan
from . import FileResult, write_atomic

_BOM = b"\xef\xbb\xbf"


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def decode(raw: bytes) -> tuple[str, str, bool]:
    """返回 (文字, 編碼, 是否帶 BOM)；不是文本時拋 ValueError。"""
    if b"\x00" in raw[:4096]:
        raise ValueError("不是文本文件")
    if raw.startswith(_BOM):
        return raw[3:].decode("utf-8"), "utf-8", True
    try:
        return raw.decode("utf-8"), "utf-8", False
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("gb18030"), "gb18030", False
    except UnicodeDecodeError:
        raise ValueError("無法識別文字編碼") from None


def encode(text: str, enc: str, bom: bool) -> bytes:
    return (_BOM if bom else b"") + text.encode(enc)


def _forced_cells(text: str, delim: str, keywords: dict[str, list[str]]) -> list[tuple[str, str]]:
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
    except csv.Error:
        return []
    for hi, row in enumerate(rows[:10]):
        cols = {i: c for i, h in enumerate(row) if (c := category_for_header(h, keywords))}
        if cols:
            out = []
            for r in rows[hi + 1:]:
                for i, cat in cols.items():
                    if i < len(r) and r[i].strip():
                        out.append((r[i], cat))
            return out
    return []


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    try:
        text, enc, bom = decode(Path(src).read_bytes())
    except ValueError as e:
        return FileResult("error", str(e))
    name = Path(src).name
    ext = Path(src).suffix.lower()
    is_csv = ext in (".csv", ".tsv")
    m.check_source(text, name)
    if is_csv:
        for value, cat in _forced_cells(text, "\t" if ext == ".tsv" else ",", m.ctx.header_keywords):
            m.learn(value, name, forced=cat)
        text = m.literal(text, name, csv=True)
    masked = m.text(text, name, check_source=False, use_model=not is_csv)
    masked = m.literal(masked, name, csv=is_csv)     # 兜底：本批已換過的原文（別的文件裡認出的名字）也換掉
    try:
        data = encode(masked, enc, bom)
    except UnicodeEncodeError:
        data = encode(masked, "utf-8", True)
    write_atomic(Path(dst), data)
    probes = [(name, masked)] + ([(name, masked.replace('""', '"'))] if is_csv else [])
    leaks = leak_scan(probes, m.index(), LEAK_RULES & m.ctx.enabled)
    return FileResult("ok", "", ["正文"] if leaks else [])


def _restore_csv(text: str, r: RestoreSession, name: str, delim: str) -> str:
    """CSV 按單元格還原：原文裡有逗號、引號、換行也不會把列弄亂。"""
    if not find_codes(text):
        return text
    nl = "\r\n" if "\r\n" in text else "\n"
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
    buf = io.StringIO(newline="")
    w = csv.writer(buf, delimiter=delim, lineterminator=nl)
    for row in rows:
        w.writerow([r.text(c, name) for c in row])
    out = buf.getvalue()
    return out if text.endswith(("\n", "\r")) else out[: -len(nl)]


def restore_file(src: Path, dst: Path, r: RestoreSession) -> FileResult:
    try:
        text, enc, bom = decode(Path(src).read_bytes())
    except ValueError as e:
        return FileResult("error", str(e))
    name = Path(src).name
    ext = Path(src).suffix.lower()
    if ext in (".csv", ".tsv"):
        out = _restore_csv(text, r, name, "\t" if ext == ".tsv" else ",")
    elif ext in (".json", ".ipynb"):
        out = r.text(text, name, esc=lambda o: json.dumps(o, ensure_ascii=False)[1:-1])   # 原文放進 JSON 字符串要轉義
    else:
        out = r.text(text, name)
    try:
        data = encode(out, enc, bom)
    except UnicodeEncodeError:
        data = encode(out, "utf-8", True)
    write_atomic(Path(dst), data)
    return FileResult("ok")
