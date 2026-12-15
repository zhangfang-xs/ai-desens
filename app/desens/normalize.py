"""寫法統一：全角半角、繁簡、大小寫、多餘空白。帶位置映射，方便在規範化文本上匹配後找回原文位置。"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).with_name("data") / "t2s.txt"
_WS_RE = re.compile(r"\s+")


@lru_cache(maxsize=1)
def _t2s() -> dict[str, str]:
    table: dict[str, str] = {}
    for line in _DATA.read_text("utf-8").splitlines():
        if not line or line.startswith("#") or "\t" not in line:
            continue
        k, v = line.split("\t", 1)
        if len(k) == 1:
            table[k] = v.split(" ")[0]
    return table


def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return 0x2E80 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or 0x20000 <= o <= 0x3FFFF


def normalize_with_map(s: str) -> tuple[str, list[int]]:
    t2s = _t2s()
    chars: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(s):
        for c in unicodedata.normalize("NFKC", ch):
            c = t2s.get(c, c).lower()
            for cc in c:
                chars.append(" " if cc.isspace() else cc)
                idx.append(i)
    out: list[str] = []
    out_idx: list[int] = []
    n = len(chars)
    i = 0
    while i < n:
        if chars[i] != " ":
            out.append(chars[i]); out_idx.append(idx[i]); i += 1
            continue
        j = i
        while j < n and chars[j] == " ":
            j += 1
        prev = out[-1] if out else None
        nxt = chars[j] if j < n else None
        if prev is not None and nxt is not None and not _is_cjk(prev) and not _is_cjk(nxt):
            out.append(" "); out_idx.append(idx[i])
        i = j
    return "".join(out), out_idx


@lru_cache(maxsize=1)
def _t2s_table() -> dict[int, str]:
    return {ord(k): v for k, v in _t2s().items()}


def _ws(m: "re.Match") -> str:
    s, a, b = m.string, m.start(), m.end()
    if a == 0 or b == len(s) or _is_cjk(s[a - 1]) or _is_cjk(s[b]):
        return ""
    return " "


def normalize(s: str) -> str:
    """與 normalize_with_map(s)[0] 相同的結果，但整串處理，快得多（大文件掃描用）。"""
    if s.isascii():
        t = s.lower()
    else:
        t = unicodedata.normalize("NFKC", s).translate(_t2s_table()).lower()
    return _WS_RE.sub(_ws, t)
