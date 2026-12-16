"""識別入口：合併規則、名單、上下文、表頭和可選小模型的命中。"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Callable

from ..normalize import normalize, normalize_with_map
from ..types import Hit
from . import names as _names
from . import rules

_PRIORITY = {"list": 0, "header": 1, "field": 1, "rule": 2, "context": 3, "abbrev": 3, "model": 4}
_NUMBERISH = re.compile(r"[\d\s.,\-+()%]+")
_ACCOUNTISH = re.compile(r"[\d\s-]+")
_PHONEISH = re.compile(r"[\d\s\-+()（）转轉]+")
_PUNCT_ONLY = re.compile(r"[\W_]+")
# 表格裡常見的佔位、合計字樣（已規範化：簡體、小寫）
_PLACEHOLDERS = {"无", "暂无", "没有", "不详", "未知", "未填", "待定", "空", "略", "n/a", "na", "none", "null", "nil",
                 "合计", "小计", "总计", "共计", "累计", "汇总", "总额", "本页小计", "本月合计", "本年累计", "合计金额",
                 "其他", "其它", "备注", "同上", "见附件", "详见附件"}
# 計量單位：「单位」列裡的值，不是公司
_UNITS = {"元", "万元", "亿元", "千元", "百万元", "美元", "%", "‰", "倍", "天", "次", "年", "月", "日", "周", "个", "件",
          "台", "套", "吨", "千克", "公斤", "克", "米", "平方米", "㎡", "小时", "人", "户", "家", "笔", "张", "份", "箱",
          "瓶", "包", "斤", "升", "万", "亿", "百分比", "人次", "万人", "万吨", "万件", "次/年", "天/次", "元/人"}
_SENTENCE_PUNCT = re.compile(r"[。？?！!；;…「」『』“”]")
_LIST_PUNCT = re.compile(r"[，,、]")
_CJK_NAME = re.compile(r"[一-鿿·]{2,6}")
_HAS_WORD = re.compile(r"[^\W\d_]")


def plausible(category: str, text: str) -> bool | None:
    """整格強制換之前看看這格像不像這一類：True 像；False 不像（交給普通識別）；None 根本不是（單位、純符號，不換）。"""
    n = normalize(text.strip())
    if n in _UNITS or not _HAS_WORD.search(n):
        return None
    if category == "address":
        return len(n) <= 100 and not _SENTENCE_PUNCT.search(n)
    if category in ("person", "company"):
        limit = 30 if category == "person" else 60
        if len(n) > limit or _SENTENCE_PUNCT.search(n) or (len(n) > 20 and _LIST_PUNCT.search(n)):
            return False
        if category == "person" and _CJK_NAME.fullmatch(n):    # 中文名字幾乎都以姓開頭（「入选顺序」不是人名）
            return any(n.startswith(x) for x in _names.surnames())
        return True
    return True


@dataclass
class DetectContext:
    enabled: set[str]
    names: dict[str, str]
    allow: set[str]
    header_keywords: dict[str, list[str]]
    ollama: Callable[[str], list[Hit]] | None = None
    abbrevs: dict[str, str] = field(default_factory=dict)     # 公司簡稱（規範化）→ "company"，命中只標黃
    abbrev_parent: dict[str, str | None] = field(default_factory=dict)   # 簡稱 → 全稱（兩家以上共用時為 None）
    abbrev_version: int = field(default=0, init=False, compare=False)
    _abbrev_trie: _names.Trie | None = field(default=None, init=False, repr=False, compare=False)
    _name_trie: _names.Trie | None = field(default=None, init=False, repr=False, compare=False)
    _allow_trie: _names.Trie | None = field(default=None, init=False, repr=False, compare=False)

    def name_trie(self) -> _names.Trie:
        if self._name_trie is None:
            self._name_trie = _names.Trie(self.names)
        return self._name_trie

    def allow_trie(self) -> _names.Trie:
        if self._allow_trie is None:
            self._allow_trie = _names.Trie({w: "allow" for w in self.allow})
        return self._allow_trie

    def abbrev_trie(self) -> _names.Trie:
        if self._abbrev_trie is None:
            self._abbrev_trie = _names.Trie(self.abbrevs)
        return self._abbrev_trie

    def add_abbrevs(self, pairs) -> set[str]:
        """pairs：(簡稱, 它的全稱)。返回新加的簡稱。同一個簡稱對應兩家以上公司時記為 None（不跟任何全稱掛鈎）。"""
        new: set[str] = set()
        for w, parent in pairs:
            if w in self.names or w in self.allow:
                continue
            if w in self.abbrevs:
                have = self.abbrev_parent.get(w)
                if have is not None and normalize(have) != normalize(parent):
                    self.abbrev_parent[w] = None
                continue
            self.abbrevs[w] = "company"
            self.abbrev_parent[w] = parent
            new.add(w)
        if new:
            self._abbrev_trie = None
            self.abbrev_version += 1
        return new

    def reset_cache(self) -> None:
        self._name_trie = self._allow_trie = self._abbrev_trie = None


def _forced(text: str, ctx: DetectContext, forced: str, forced_source: str) -> list[Hit] | None:
    """表頭列 / 文件屬性：整格當一個命中。返回 None 表示這格不按整格處理，改走普通識別。"""
    s = text.strip()
    n = normalize(s)
    if not s or len(n) < 2 or n in _PLACEHOLDERS or _PUNCT_ONLY.fullmatch(n):
        return []
    if n in ctx.allow or forced not in ctx.enabled:
        return []
    start = text.index(s)
    if forced in ("person", "company", "address"):
        if _NUMBERISH.fullmatch(s):
            return []
        ok = plausible(forced, s)
        if ok is None:
            return []
        if not ok:                       # 說明文字之類：不整格換，交給普通識別
            return None
        return [Hit(start, start + len(s), forced, s, forced_source, True)]
    # 號碼類：要像樣的號碼才整格換；不像就交給規則（規則找不到就不換）
    digits = re.sub(r"\D", "", s)
    if forced == "idcard":
        v = re.sub(r"\s", "", s)
        if rules.idcard_ok(v) and (len(v) == 18 or rules.region_ok(v)):
            return [Hit(start, start + len(s), forced, s, forced_source, True)]
        return None
    v = re.sub(r"\s", "", s)
    if forced in ("passport", "permit"):
        ok = re.fullmatch(r"[A-Za-z0-9]{8,11}", v) and re.search(r"\d", v)
        return [Hit(start, start + len(s), forced, s, forced_source, True)] if ok else None
    if forced == "plate":
        return [Hit(start, start + len(s), forced, s, forced_source, True)] if rules.PLATE_RE.fullmatch(s) else None
    if forced == "im":
        return [Hit(start, start + len(s), forced, s, forced_source, True)] if rules.IM_VALUE_RE.fullmatch(v) else None
    if forced == "account" and _ACCOUNTISH.fullmatch(s) and 12 <= len(digits) <= 22:
        return [Hit(start, start + len(s), forced, s, forced_source, True)]
    if forced == "phone" and _PHONEISH.fullmatch(s) and 7 <= len(digits) <= 16:
        return [Hit(start, start + len(s), forced, s, forced_source, True)]
    return None


def detect(text: str, ctx: DetectContext, forced: str | None = None, forced_source: str = "header",
           suggestions: list[Hit] | None = None) -> list[Hit]:
    """返回要換的命中。給了 suggestions 列表時才調本機小模型；模型的結果只放進 suggestions（只提示、不替換）。"""
    if not text:
        return []
    if forced:
        r = _forced(text, ctx, forced, forced_source)
        if r is not None:
            return r

    norm, nmap = normalize_with_map(text)
    hits: list[Hit] = []
    if ctx.names:
        hits += _names.list_hits(text, norm, nmap, ctx.name_trie(), ctx.enabled)
    hits += rules.find(text, ctx.enabled)
    if "company" in ctx.enabled:
        hits += _names.company_hits(text, norm, nmap)
        if ctx.abbrevs:                                      # 公司簡稱：照換，但標黃讓人確認
            hits += [Hit(h.start, h.end, "company", h.text, "abbrev", False)
                     for h in _names.list_hits(text, norm, nmap, ctx.abbrev_trie(), {"company"})]
    if "person" in ctx.enabled:
        hits += _names.context_hits(text, norm, nmap)
    model: list[Hit] = []
    if suggestions is not None and ctx.ollama is not None and len(text) >= 20:
        for h in ctx.ollama(text):
            if h.category in ctx.enabled and 0 <= h.start < h.end <= len(text):
                model.append(Hit(h.start, h.end, h.category, text[h.start:h.end], "model", False))

    if ctx.allow:
        spans = [(nmap[a], nmap[b - 1] + 1) for a, b, _ in ctx.allow_trie().scan(norm)]
        hits = [h for h in hits if normalize(h.text) not in ctx.allow
                and not any(a <= h.start and h.end <= b for a, b in spans)]

    hits.sort(key=lambda h: (-(h.end - h.start), _PRIORITY.get(h.source, 9), h.start))
    iv = Intervals()
    chosen = select_non_overlapping(hits, iv)
    if model:
        suggestions += [h for h in model if normalize(h.text) not in ctx.allow
                        and normalize(h.text) not in ctx.names and iv.add(h.start, h.end)]
    return chosen


def select_non_overlapping(hits: list[Hit], taken: "Intervals | None" = None) -> list[Hit]:
    """按給定順序挑互不重疊的命中（先到先得），返回按位置排序的結果。O(n log n)。"""
    iv = taken if taken is not None else Intervals()
    chosen = [h for h in hits if iv.add(h.start, h.end)]
    return sorted(chosen, key=lambda h: h.start)


class Intervals:
    """不重疊區間集合：add 成功返回 True，和已有區間重疊返回 False。"""

    def __init__(self):
        self.starts: list[int] = []
        self.ends: list[int] = []

    def add(self, a: int, b: int) -> bool:
        i = bisect.bisect_left(self.starts, a)
        if i > 0 and self.ends[i - 1] > a:
            return False
        if i < len(self.starts) and self.starts[i] < b:
            return False
        self.starts.insert(i, a)
        self.ends.insert(i, b)
        return True
