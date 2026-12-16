"""一張表裡可能有好幾塊數據，每塊有自己的表頭：找出每個表頭行和它管的列，下面的格子按列整列換。"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Iterable

from ..normalize import normalize
from .headers import category_for_header, looks_like_header

_DIGIT = re.compile(r"\d")
_WORD = re.compile(r"[^\W\d_]")
# 合計、小計這類行不是表頭（「供应商｜小计」）
_TOTALS = {"合计", "小计", "总计", "共计", "累计", "汇总", "合計", "小計", "總計", "共計", "累計", "匯總"}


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
    if any(normalize(v).strip() in _TOTALS for v in row.values() if v):
        return False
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
            prev = blocks[-1]
            prev.end_row = r - 1
            # 新表頭這一行沒寫的列（空格子）沿用上一塊：「客户」這種單獨一格的分組標籤不能讓聯繫人列失去整列換
            cols = {c: cat for c, cat in prev.cols.items() if not str(row.get(c, "")).strip()}
            cols.update(matched)
            blocks.append(Block(r, None, cols))
    return _Blocks(blocks)


class _Blocks(list):
    """按表頭行排好的塊；查某一行屬於哪塊用二分查找（表頭重複上千次的導出表也快）。"""

    def __init__(self, items):
        super().__init__(items)
        self.starts = [b.header_row for b in items]


def block_index(blocks: list[Block], row: int) -> int | None:
    """row 屬於哪一塊（表頭行之下、塊結束之前）；不屬於任何塊返回 None。"""
    starts = getattr(blocks, "starts", None) or [b.header_row for b in blocks]
    i = bisect.bisect_left(starts, row) - 1
    if i < 0:
        return None
    b = blocks[i]
    return i if b.end_row is None or row <= b.end_row else None


def category_at(blocks: list[Block], row: int, col: str) -> str | None:
    i = block_index(blocks, row)
    return None if i is None else blocks[i].cols.get(col)
