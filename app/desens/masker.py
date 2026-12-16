"""脫敏、還原、字面兜底、洩漏掃描。"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable
from xml.sax.saxutils import escape

from .codes import find_codes, find_codes_ex
from .detect import DetectContext, detect
from .detect.abbrev import derive as derive_abbrev
from .normalize import normalize
from .vault import Vault

_XML_VISIBLE = re.compile(r'>([^<]+)<|="([^"]*)"')


@dataclass
class Replacement:
    original: str
    code: str
    category: str
    sure: bool
    count: int = 0
    files: set[str] = field(default_factory=set)
    by_file: dict[str, int] = field(default_factory=dict)     # 每個文件換了幾次（同一文件重做時要先扣掉）


def _xml_variants(s: str) -> set[str]:
    return {escape(s), escape(s, {'"': "&quot;"}), escape(s, {'"': "&quot;", "'": "&apos;"})}


def xml_visible_text(xml: str) -> str:
    """XML 裡人能看到的文字：文本節點和屬性值（已反轉義），用換行隔開。"""
    return "\n".join(html.unescape(a or b) for a, b in _XML_VISIBLE.findall(xml))


class LeakIndex:
    """在一大段文字裡一次掃出出現了哪些原文（比較時兩邊都規範化）。"""

    def __init__(self, originals: Iterable[str]):
        self.by_norm: dict[str, str] = {}
        for o in originals:
            n = normalize(o)
            if len(n) >= 2:
                self.by_norm.setdefault(n, o)
        self.lengths = sorted({len(n) for n in self.by_norm}, reverse=True)
        firsts = {n[0] for n in self.by_norm}
        self.rx = re.compile("[" + "".join(re.escape(c) for c in sorted(firsts)) + "]") if firsts else None

    def find(self, text: str) -> set[str]:
        if self.rx is None or not text:
            return set()
        t = normalize(text)
        found: set[str] = set()
        by_norm, lengths = self.by_norm, self.lengths
        for m in self.rx.finditer(t):
            i = m.start()
            for L in lengths:
                o = by_norm.get(t[i:i + L])
                if o is not None:
                    found.add(o)
                    break
        return found


class MaskSession:
    def __init__(self, vault: Vault, ctx: DetectContext, style: str = "sc"):
        self.vault, self.ctx, self.style = vault, ctx, style
        self._reps: dict[str, Replacement] = {}          # code -> Replacement
        self._literal: dict[str, str] = {}               # 原文（原樣）-> 代號
        self._index: LeakIndex | None = None
        self._cache: dict[tuple, list] = {}
        self.code_like_in_source: list[str] = []
        self.suggestions: list[tuple[str, str, str, str]] = []   # 可能漏掉的：(原文, 類別, 文件, 來源 model|guess)，不替換
        self.learned: list[str] = []      # 本會話先後學到的詞（換過的原文、推出的簡稱），判斷早處理的文件要不要重做

    def _record(self, original: str, category: str, sure: bool, code: str, file: str, count: bool = True) -> None:
        r = self._reps.get(code)
        if r is None:
            r = self._reps[code] = Replacement(original, code, category, sure)
        if count:
            r.count += 1
            r.files.add(file)
            r.by_file[file] = r.by_file.get(file, 0) + 1
        r.sure = r.sure or sure
        if original not in self._literal:      # 兜底替換一律用帶方括號的代號
            self._literal[original] = code
            self._index = None
            self.learned.append(original)

    def forget_file(self, file: str) -> None:
        """撤銷某個文件記下的次數（這個文件要整個重做時用）；代號本身留在對照表裡。"""
        for r in self._reps.values():
            n = r.by_file.pop(file, 0)
            if n:
                r.count -= n
            r.files.discard(file)

    def check_source(self, s: str, file: str) -> None:
        """原文本身就含代號樣式的文字時記下文件名（還原時可能被誤換）。"""
        if s and file not in self.code_like_in_source and find_codes(s):
            self.code_like_in_source.append(file)

    def _detect(self, s: str, file: str, forced: str | None, forced_source: str, use_model: bool) -> list:
        if use_model and self.ctx.ollama is not None and not forced:
            sugg: list = []
            hits = detect(s, self.ctx, forced, forced_source, suggestions=sugg)
            for h in sugg:
                item = (h.text, h.category, file, "model")
                if item not in self.suggestions:
                    self.suggestions.append(item)
        else:
            key = (s, forced, forced_source, self.ctx.abbrev_version)
            hits = self._cache.get(key)
            if hits is None:
                hits = detect(s, self.ctx, forced, forced_source)
                if len(self._cache) < 200_000:
                    self._cache[key] = hits
        return hits

    def _learn_abbrevs(self, hits) -> bool:
        """認出了公司全稱：推出簡稱，後面再出現就換成跟全稱掛鈎的代號、標黃。返回有沒有學到新簡稱。"""
        full = [h.text for h in hits if h.category == "company" and h.sure and h.source != "abbrev"]
        if not full:
            return False
        new = self.ctx.add_abbrevs({(a, f) for f in full for a in derive_abbrev(f)})
        self.learned.extend(sorted(new))
        return bool(new)

    def _code(self, h, sure: bool) -> str:
        if h.source == "abbrev":
            parent = self.ctx.abbrev_parent.get(normalize(h.text))
            if parent:
                code = self.vault.abbr_code_for(h.category, parent, h.text, self.style)
                if code:
                    return code
        return self.vault.code_for(h.category, h.text, self.style, sure=sure)

    def edits(self, s: str, file: str, forced: str | None = None, forced_source: str = "header",
              bare: bool = False, check_source: bool = True, use_model: bool = False,
              count: bool = True) -> list[tuple[int, int, str]]:
        """識別 s 裡要換的地方，返回 [(開始, 結束, 代號)]（按位置排序），並記入報告。
        count=False：只認詞、給代號，不計次數（真正替換時再計，免得同一處算兩次）。"""
        if not s:
            return []
        if check_source:
            self.check_source(s, file)
        hits = self._detect(s, file, forced, forced_source, use_model)
        if self._learn_abbrevs(hits) and not forced:   # 同一段裡全稱後面的簡稱也要換：帶上新簡稱再認一遍
            hits = self._detect(s, file, forced, forced_source, False)
        out = []
        for h in hits:
            sure = h.sure and h.source != "model"     # 拿不準的只換這一次，不升級成名單
            code = self._code(h, sure)
            self._record(h.text, h.category, h.sure, code, file, count)
            out.append((h.start, h.end, code[1:-1] if bare else code))
        return out

    def _apply(self, s: str, file: str, forced: str | None, forced_source: str, bare: bool,
               check_source: bool = True, use_model: bool = False) -> str:
        return apply_edits(s, self.edits(s, file, forced, forced_source, bare, check_source, use_model))

    def text(self, s: str, file: str, forced: str | None = None, forced_source: str = "header",
             check_source: bool = True, use_model: bool = False) -> str:
        """use_model=True 時（正文類文件）才問本機小模型，結果只進 suggestions。"""
        return self._apply(s, file, forced, forced_source, False, check_source, use_model)

    def learn(self, s: str, file: str, forced: str | None = None, forced_source: str = "header") -> None:
        """只認詞、給代號（後面的字面兜底會真正替換並計數）。CSV 的姓名列等用。"""
        self.edits(s, file, forced, forced_source, check_source=False, count=False)

    def bare(self, s: str, file: str, check_source: bool = True) -> str:
        return self._apply(s, file, None, "header", True, check_source)

    def index(self) -> LeakIndex:
        if self._index is None:
            self._index = LeakIndex(self._literal)
        return self._index

    def checkpoint(self) -> dict[str, tuple[int, set[str], dict[str, int]]]:
        return {c: (r.count, set(r.files), dict(r.by_file)) for c, r in self._reps.items()}

    def rollback(self, cp: dict[str, tuple[int, set[str], dict[str, int]]]) -> None:
        """撤銷 checkpoint 之後記的次數（同一個文件重做一遍時用）；代號本身已在對照表裡，不受影響。"""
        for c in list(self._reps):
            if c in cp:
                r = self._reps[c]
                r.count, r.files, r.by_file = cp[c][0], set(cp[c][1]), dict(cp[c][2])
            else:
                del self._reps[c]

    def literal(self, s: str, file: str | None = None, csv: bool = False, bare: bool = False) -> str:
        """把本會話已經換過的原文按字面再換一遍（兜底，不新增代號）。csv=True 時也認 CSV 裡雙寫的引號。
        bare=True 時換成不帶方括號的代號（工作表名用）。"""
        if not s or not self._literal:
            return s
        probe = s.replace('""', '"') if csv else s
        found = [o for o in self.index().find(probe) if o in probe]   # 索引只收規範化後 ≥2 字的原文
        if not found:
            return s
        mp = {o: self._literal[o] for o in found}
        if bare:
            mp = {o: code[1:-1] for o, code in mp.items()}
        if csv:
            mp.update({o.replace('"', '""'): self._literal[o] for o in found if '"' in o})
        return literal_sub(s, mp, lambda code: self._count(code, file))

    def _count(self, code: str, file: str | None) -> str:
        """兜底替換也計入報告的次數和文件。"""
        r = self._reps.get(code) or self._reps.get(f"[{code}]")
        if r is not None and file:
            r.count += 1
            r.files.add(file)
            r.by_file[file] = r.by_file.get(file, 0) + 1
        return code

    def literal_xml(self, s: str, file: str | None = None) -> str:
        """同 literal，但原文和代號都按 XML 轉義後替換（文本節點、屬性值都管）。"""
        if not s or not self._literal:
            return s
        found = self.index().find(xml_visible_text(s))
        if not found:
            return s
        mp: dict[str, str] = {}
        for o in found:
            for v in _xml_variants(o):
                mp.setdefault(v, self._literal[o])
        return literal_sub(s, mp, lambda code: self._count(code, file))

    def replacements(self) -> list[Replacement]:
        return sorted((r for r in self._reps.values() if r.count > 0), key=lambda r: (r.category, r.code))

    def originals(self) -> list[str]:
        return list(self._literal)


class RestoreSession:
    def __init__(self, vault: Vault):
        self.vault = vault
        self.unknown: dict[str, set[str]] = {}
        self.count = 0
        self.numbers: set[str] = set()        # 還原出來、原來在 Excel 裡是數字的原文

    def edits(self, s: str, file: str, xml: bool = False,
              esc: Callable[[str], str] | None = None) -> list[tuple[int, int, str]]:
        """s 裡每個認得出的代號 → (開始, 結束, 原文)；認不出的記進 unknown。"""
        out = []
        for start, end, cat, num, abbr in find_codes_ex(s) if s else []:
            orig = (self.vault.abbr_original_for(cat, num) if abbr else None) or self.vault.original_for(cat, num)
            if orig is None:
                self.unknown.setdefault(s[start:end], set()).add(file)
                continue
            if not abbr and self.vault.is_number(cat, num):
                self.numbers.add(orig)
            if esc is not None:
                orig = esc(orig)
            elif xml:
                orig = escape(orig, {'"': "&quot;"})
            out.append((start, end, orig))
            self.count += 1
        return out

    def text(self, s: str, file: str, xml: bool = False, esc: Callable[[str], str] | None = None) -> str:
        return apply_edits(s, self.edits(s, file, xml, esc))


def literal_sub(s: str, mapping: dict[str, str], on_hit: Callable[[str], str] = lambda c: c) -> str:
    """按字面把 mapping 裡的原文換成代號，最長優先、不重疊。一次掃描（上萬個原文也不慢）。"""
    if not mapping:
        return s
    if len(mapping) <= 50:
        rx = re.compile("|".join(map(re.escape, sorted(mapping, key=len, reverse=True))))
        return rx.sub(lambda m: on_hit(mapping[m.group()]), s)
    by_first: dict[str, list[int]] = {}
    for k in mapping:
        by_first.setdefault(k[0], [])
        if len(k) not in by_first[k[0]]:
            by_first[k[0]].append(len(k))
    for v in by_first.values():
        v.sort(reverse=True)
    starts = re.compile("[" + "".join(re.escape(c) for c in sorted(by_first)) + "]")
    out, last, pos = [], 0, 0
    while True:
        m = starts.search(s, pos)
        if not m:
            break
        i = m.start()
        for L in by_first[s[i]]:
            code = mapping.get(s[i:i + L])
            if code is not None:
                out.append(s[last:i])
                out.append(on_hit(code))
                last = pos = i + L
                break
        else:
            pos = i + 1
    out.append(s[last:])
    return "".join(out)


def apply_edits(s: str, edits: list[tuple[int, int, str]]) -> str:
    if not edits:
        return s
    parts, last = [], 0
    for a, b, rep in sorted(edits):
        parts.append(s[last:a])
        parts.append(rep)
        last = b
    parts.append(s[last:])
    return "".join(parts)


LEAK_RULES = {"idcard", "mobile", "uscc", "email", "account"}


def leak_scan(parts: Iterable[tuple[str, str]], originals, rules: set[str] | None = None) -> list[tuple[str, str]]:
    """找殘留：本批換過的原文（含寫法變體），以及（rules 給了時）規則認得出、但沒被換掉的號碼。"""
    from .detect import rules as _rules
    idx = originals if isinstance(originals, LeakIndex) else LeakIndex(originals)
    out: list[tuple[str, str]] = []
    for name, text in parts:
        found = set(idx.find(text))
        if rules:
            found |= {h.text for h in _rules.find(text, set(rules))}
        for o in sorted(found):
            out.append((name, o))
    return out
