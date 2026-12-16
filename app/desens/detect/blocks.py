"""一張表裡可能有好幾塊數據，每塊有自己的表頭：找出每個表頭行和它管的列，下面的格子按列整列換。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from ..normalize import normalize
from .headers import category_for_header, looks_like_header

_DIGIT = re.compile(r"\d")
_WORD = re.compile(r"[^\W\d_]")


@dataclass
class Block:
    header_row: int
    end_row: int | None              # None：一直到表尾
    cols: dict[str, str] = field(default_factory=dict)


class _Cats:
    """category_for_header 帶緩存，並先用關鍵詞粗篩（大表裡絕大多數格子不含任何表頭詞）。"""

    def __init__(self, kw: dict[str, list[str]]):
        self.kw = kw
        words = sorted({normalize(w) for ws in kw.values() for w in ws if normalize(w)}, key=len, reverse=True)
        self.rx = re.compile("|".join(map(re.escape, words))) if words else None
        self.cache: dict[str, str | None] = {}

    def __call__(self, v: str) -> str | None:
        if v in self.cache:
            return self.cache[v]
        c = None
        # category_for_header 本來就不認：太長、帶 3 個以上數字、沒有字母漢字的（先篩掉，省掉規範化）
        if (self.rx is not None and len(v) <= 40 and _WORD.search(v) and sum(ch.isdigit() for ch in v) < 3
                and self.rx.search(normalize(v))):
            c = category_for_header(v, self.kw)
        if len(self.cache) < 200_000:
            self.cache[v] = c
        return c


def _strict_header(row: dict[str, str], matched: dict[str, str], kw: dict[str, list[str]]) -> bool:
    """後面幾塊的表頭要求更嚴：兩格以上是表頭詞；或只有一格是，同行其他格也都像表頭（短、沒數字）。"""
    if len(matched) >= 2:
        return True
    if len(matched) != 1:
        return False
    others = [v for c, v in row.items() if v and c not in matched]
    return all(len(normalize(v)) <= 8 and not _DIGIT.search(v) and looks_like_header(v, kw) for v in others)


def find_blocks(rows: Iterable[tuple[int, dict[str, str]]], kw: dict[str, list[str]],
                first_within: int = 10) -> list[Block]:
    """rows：按行號升序的（行號, {列鍵: 文本}）。第一塊照舊：前 first_within 行裡第一個有表頭詞的行；
    之後每遇到一個「嚴格表頭行」就開新的一塊，上一塊到它的前一行為止。"""
    cat = _Cats(kw)
    blocks: list[Block] = []
    for k, (r, row) in enumerate(rows):
        matched = {c: x for c, v in row.items() if isinstance(v, str) and v.strip() and (x := cat(v))}
        if not matched:
            continue
        if not blocks:
            if k < first_within:
                blocks.append(Block(r, None, matched))
            continue
        if _strict_header(row, matched, kw):
            blocks[-1].end_row = r - 1
            blocks.append(Block(r, None, matched))
    return blocks


def category_at(blocks: list[Block], row: int, col: str) -> str | None:
    for b in reversed(blocks):
        if row > b.header_row and (b.end_row is None or row <= b.end_row):
            return b.cols.get(col)
        if row > b.header_row:
            return None
    return None
