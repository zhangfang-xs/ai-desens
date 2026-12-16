"""「可能漏掉的」：在副本文字裡找看起來像人名、但沒被換掉的詞。只用來提示，不替換。

做法：常見姓＋1～2 個字，左邊是句首、標點或「和、跟、找、请、由……」，右邊是「说、负责、表示……」或標點。
寧可少報：報多了大家就不看了。準確度用 tests/fixtures/guess_corpus.json 量（召回 ≥80%，每千字誤報 ≤3）。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from ..normalize import normalize
from .names import _NAME_STOP, surnames

_DATA = Path(__file__).resolve().parent.parent / "data"
_LEFT = "和跟找请讓让由给給向与與对對把被叫问問要请"
_PUNCT = r"，。、；：！？,.;:!?\s“”‘’（）()「」【】《》"
# 名字後面常跟的詞（動詞、稱謂）；長的放前面
_RIGHT = sorted(["说", "說", "讲", "講", "表示", "提出", "负责", "負責", "认为", "認為", "建议", "建議", "汇报", "匯報",
                 "补充", "補充", "发现", "發現", "已经", "已經", "明天", "配合", "寄发", "寄發", "对接", "對接", "跟进",
                 "跟進", "审批", "審批", "确认", "確認", "签字", "簽字", "统计", "統計", "测算", "測算", "重新", "同意",
                 "反映", "提醒", "安排", "核对", "核對", "联系", "聯繫", "处理", "處理", "牵头", "牽頭"], key=len, reverse=True)
_GIVEN_BAD = set(_NAME_STOP) | set("总總经經理长長部司处處科组組元万萬亿億年月日天个個号號")
_MAX = 30


@lru_cache(maxsize=1)
def _common() -> frozenset[str]:
    p = _DATA / "common_words.txt"
    words = p.read_text("utf-8").split() if p.exists() else []
    return frozenset(normalize(w) for w in words)


@lru_cache(maxsize=1)
def _rx() -> re.Pattern:
    sn = "|".join(re.escape(s) for s in surnames())
    given = r"[一-鿿]"
    right = "|".join(map(re.escape, _RIGHT))
    return re.compile(rf"(?:(?<=[{_PUNCT}{_LEFT}])|^)((?:{sn}){given}{{1,2}}?)(?=(?:{right})|[{_PUNCT}]|$)")


def guess_names(text: str, allow: set[str], known: set[str]) -> list[tuple[str, int]]:
    """返回（候選詞, 出現次數），按次數從多到少，最多 30 個。allow、known 是已規範化或原樣的詞都可以。"""
    if not text:
        return []
    skip = {normalize(w) for w in allow | known} | _common()
    counts: dict[str, int] = {}
    for m in _rx().finditer(text):
        w = m.group(1)
        if any(ch in _GIVEN_BAD for ch in w[1:]) or normalize(w) in skip:
            continue
        if m.start() > 0 and text[m.start() - 1] in "[［【_":
            continue
        counts[w] = counts.get(w, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], text.find(kv[0])))[:_MAX]
