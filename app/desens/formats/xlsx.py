"""Excel .xlsx / .xlsm：直接改 zip 裡 XML 的文字，格式、公式、圖表原樣保留。"""
from __future__ import annotations

import html
import posixpath
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from ..detect import plausible
from ..detect.blocks import block_index, category_at, find_blocks
from ..detect.headers import category_for_header, looks_like_header
from ..codes import find_codes
from ..masker import LEAK_RULES, MaskSession, RestoreSession, leak_scan, xml_visible_text
from . import FileResult
from .ooxml import (embedded_note, is_encrypted_office, mask_text_nodes, read_parts, restore_office, rewrite_attr,
                    mask_embedded, rewrite_elements, rewrite_text_groups, strip_previews, write_parts)

_CELL_RE = re.compile(r"<c(?=[\s>/])(?P<attrs>[^>]*?)(?:/>|>(?P<body>.*?)</c>)", re.S)
_ATTR_RE = re.compile(r'(\w+(?::\w+)?)="([^"]*)"')
_REF_RE = re.compile(r"([A-Z]+)(\d+)")
_V_RE = re.compile(r"<v>(.*?)</v>", re.S)
_F_RE = re.compile(r"(<f(?=[\s>/])[^>]*>)(.*?)(</f>)", re.S)
_IS_RE = re.compile(r"<is>.*?</is>", re.S)
_SIMPLE_IS = re.compile(r"<is><t((?:\s[^>]*)?)>([^<]*)</t></is>")
_HF_RE = re.compile(r"(<(oddHeader|oddFooter|evenHeader|evenFooter|firstHeader|firstFooter)>)(.*?)(</\2>)", re.S)
_STR_LIT = re.compile(r'"((?:[^"]|"")*)"')
_BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")
_SHEET_RE = re.compile(r'(<sheet\b[^>]*?\bname=")([^"]*)(")')
_DEFNAME_RE = re.compile(r"(<definedName\b[^>]*>)(.*?)(</definedName>)", re.S)
# 兜底字面替換不能碰的地方：工作表名、定義名、公式（換成帶方括號的代號 Excel 會判文件損壞）
_PROTECT = re.compile(r"<sheet\b[^>]*>|<definedName\b[^>]*>.*?</definedName>|<(c:)?f(?=[\s>])[^>]*>.*?</(c:)?f>"
                      r"|<(formula[12]?)\b[^>]*>.*?</\3>", re.S)


def _col_next(col: str) -> str:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    n += 1
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


_FORMULA_STR = re.compile(r'"(?:[^"]|"")*"|&quot;.*?&quot;', re.S)


def _literal_outside_protected(xml: str, m: MaskSession, name: str) -> str:
    out, last = [], 0
    for p in _PROTECT.finditer(xml):
        out.append(m.literal_xml(xml[last:p.start()], name))
        g = p.group(0)
        if g.startswith("<sheet"):
            out.append(g)
        else:              # 公式裡只換引號裡的文字，工作表名、定義名不動
            i = g.index(">") + 1
            out.append(g[:i] + _FORMULA_STR.sub(lambda q: m.literal_xml(">" + q.group(0) + "<", name)[1:-1], g[i:]))
        last = p.end()
    out.append(m.literal_xml(xml[last:], name))
    return "".join(out)


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def _attrs(s: str) -> dict[str, str]:
    return dict(_ATTR_RE.findall(s or ""))


def _rels(parts: dict[str, bytes], owner: str) -> dict[str, str]:
    d, base = posixpath.split(owner)
    rel = parts.get(posixpath.join(d, "_rels", base + ".rels"))
    out: dict[str, str] = {}
    if rel:
        for m in re.finditer(r"<Relationship\b([^>]*)/?>", rel.decode("utf-8")):
            a = _attrs(m.group(1))
            tgt = a.get("Target", "")
            out[a.get("Id", "")] = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join(d, tgt))
    return out


def _sst_texts(xml: str) -> list[str]:
    out: list[str] = []
    rewrite_text_groups(xml, "si", "t", lambda s: out.append(s) or s)
    return out


def _num_str(v: str) -> str:
    try:
        f = float(v)
    except ValueError:
        return v
    return str(int(f)) if f.is_integer() and abs(f) < 1e17 else v


class _XlsxMasker:
    def __init__(self, m: MaskSession, name: str):
        self.m, self.name = m, name
        self.renames: dict[str, str] = {}
        self.notes: list[str] = []

    def text(self, s: str, forced: str | None = None, source: str = "header") -> str:
        return self.m.text(s, self.name, forced=forced, forced_source=source)

    def formula(self, f: str) -> str:
        for old, new in sorted(self.renames.items(), key=lambda kv: -len(kv[0])):
            q_old = old.replace("'", "''")
            f = f.replace(f"'{q_old}'!", f"'{new}'!")
            plain = new if re.fullmatch(r"[^\W\d][\w.]*", new) else f"'{new}'"   # 原來沒加引號的，盡量也不加
            f = re.sub(r"(?<![\w'\]])" + re.escape(old) + "!", lambda _m: f"{plain}!", f)

        def lit(mm: re.Match) -> str:
            inner = mm.group(1).replace('""', '"')
            return '"' + self.text(inner).replace('"', '""') + '"'
        return _STR_LIT.sub(lit, f)

    def sheet_name(self, old: str, idx: int) -> str:
        new = self.m.bare(old, self.name)
        if new == old:                      # 識別不出、但這個文件後面已經換過的（第二遍時才會用到）
            new = self.m.literal(old, self.name, bare=True)
        new = _BAD_SHEET_CHARS.sub("", new)
        if len(new) > 31:
            new = f"表{idx}"
            self.notes.append(f"第 {idx} 個工作表名太長，已改為「{new}」，還原時不會恢復")
        return new


_HF_CODE = re.compile(r'(&"[^"]*"|&\d+|&[A-Za-z&])')     # 頁眉頁腳的排版控制碼，如 &C &P &"宋体,加粗" &12


def mask_header_footer(text: str, xm: "_XlsxMasker") -> str:
    """只脫敏控制碼之間的文字，控制碼原樣保留。"""
    return "".join(p if _HF_CODE.fullmatch(p) or not p else xm.text(p) for p in _HF_CODE.split(text))


def mask_file(src: Path, dst: Path, m: MaskSession, _retry: bool = False, display_name: str | None = None,
              _depth: int = 0) -> FileResult:
    if is_encrypted_office(src):
        return FileResult("error", "文件設了密碼（加密的 Office 文件），不支持")
    try:
        infos, parts = read_parts(src)
    except (zipfile.BadZipFile, OSError):
        return FileResult("error", "文件損壞，打不開")
    if "xl/workbook.xml" not in parts:
        return FileResult("error", "不是有效的 Excel 文件")
    name = display_name or Path(src).name
    xm = _XlsxMasker(m, name)
    kw = m.ctx.header_keywords
    checkpoint = m.checkpoint()
    m.check_source("\n".join(b.decode("utf-8", "ignore") for n, b in parts.items() if n.endswith(".xml")), name)

    def get(n: str) -> str:
        return parts[n].decode("utf-8")

    def put(n: str, s: str) -> None:
        parts[n] = s.encode("utf-8")

    # 1. 工作表名（先算好改名表，公式要用）
    wb = get("xl/workbook.xml")
    wb_rels = _rels(parts, "xl/workbook.xml")
    sheet_paths: list[str] = []
    sheet_names: list[str] = []
    for i, sm in enumerate(re.finditer(r"<sheet\b([^>]*)/?>", wb), 1):
        a = _attrs(sm.group(1))
        old = html.unescape(a.get("name", ""))
        sheet_names.append(old)
        new = xm.sheet_name(old, i)
        if new != old:
            xm.renames[old] = new
        p = wb_rels.get(a.get("r:id", ""))
        if p in parts:
            sheet_paths.append(p)
    wb = _SHEET_RE.sub(lambda mm: mm.group(1) + escape(xm.renames.get(html.unescape(mm.group(2)), html.unescape(mm.group(2))),
                                                         {'"': "&quot;"}) + mm.group(3), wb)
    wb = _DEFNAME_RE.sub(lambda mm: mm.group(1) + escape(xm.formula(html.unescape(mm.group(2)))) + mm.group(3), wb)
    put("xl/workbook.xml", wb)

    # 2. 讀共享字符串，找各表的表頭列和「標籤｜值」格（如「公司名称｜宏达」只換右邊那格）
    sst_name = next((n for n in parts if n.lower() == "xl/sharedstrings.xml"), None)
    sst = _sst_texts(get(sst_name)) if sst_name else []
    sst_forced: dict[int, str] = {}
    sheet_forced: dict[str, tuple[int, dict[str, str], dict[str, str]]] = {}

    def cell_text(a: dict, body: str) -> str:
        if a.get("t") == "s":
            v = _V_RE.search(body)
            if v and v.group(1).isdigit() and int(v.group(1)) < len(sst):
                return sst[int(v.group(1))]
        elif a.get("t") == "inlineStr":
            return "".join(html.unescape(x) for x in re.findall(r"<t[^>]*>(.*?)</t>", body, re.S))
        return ""

    for sp in sheet_paths:
        cells = list(_CELL_RE.finditer(get(sp)))
        rows: dict[int, dict[str, str]] = {}
        texts: list[tuple[int, str, str]] = []           # (行, 列, 文字)：每格只讀一次
        for c in cells:
            a = _attrs(c.group("attrs"))
            ref = _REF_RE.match(a.get("r", ""))
            if not ref:
                continue
            r, col = int(ref.group(2)), ref.group(1)
            v = cell_text(a, c.group("body") or "")
            rows.setdefault(r, {})[col] = v
            texts.append((r, col, v))
        kv: dict[str, str] = {}
        labels: set[str] = set()
        for r in sorted(rows)[:30]:                       # 「標籤｜值」排版只在表的開頭找
            row = rows[r]
            filled = sum(1 for v in row.values() if v)
            for col, v in row.items():
                cat = category_for_header(v, kw) if v else None
                right = row.get(_col_next(col), "")
                if cat and filled <= 4 and right and not looks_like_header(right, kw):
                    kv[f"{_col_next(col)}{r}"] = cat
                    labels.add(f"{col}{r}")
        blocks = find_blocks(((r, {col: v for col, v in rows[r].items() if f"{col}{r}" not in labels})
                              for r in sorted(rows)), kw)
        if blocks:     # 每塊表頭下面的值大多不像這一類（如「单位」列裡是「倍」「%」）就不按整列換
            seen: dict[tuple[int, str], list[bool]] = {}
            for r, col, v in texts:
                bi = block_index(blocks, r)
                if bi is not None and col in blocks[bi].cols:
                    v = v.strip()
                    if v:
                        seen.setdefault((bi, col), []).append(bool(plausible(blocks[bi].cols[col], v)))
            for bi, blk in enumerate(blocks):
                blk.cols = {col: cat for col, cat in blk.cols.items()
                            if not seen.get((bi, col)) or sum(seen[(bi, col)]) >= len(seen[(bi, col)]) / 2}
        sheet_forced[sp] = (blocks, kv)
        if blocks or kv:
            for c in cells:
                a = _attrs(c.group("attrs"))
                ref = _REF_RE.match(a.get("r", ""))
                if not ref or a.get("t") != "s":
                    continue
                cat = kv.get(a.get("r", "")) or category_at(blocks, int(ref.group(2)), ref.group(1))
                v = _V_RE.search(c.group("body") or "")
                if cat and v and v.group(1).isdigit():
                    sst_forced.setdefault(int(v.group(1)), cat)

    # 3. 共享字符串
    if sst_name:
        counter = iter(range(len(sst) + 1))
        put(sst_name, rewrite_text_groups(get(sst_name), "si", "t",
                                          lambda s: xm.text(s, sst_forced.get(next(counter)))))

    # 4. 各工作表
    for sp in sheet_paths:
        blocks, kv = sheet_forced[sp]

        def cell(c: re.Match) -> str:
            body = c.group("body")
            if body is None:
                return c.group(0)
            a = _attrs(c.group("attrs"))
            ref = _REF_RE.match(a.get("r", ""))
            cat = kv.get(a.get("r", "")) or (category_at(blocks, int(ref.group(2)), ref.group(1)) if ref else None)
            t = a.get("t", "n")
            new_body = _F_RE.sub(lambda f: f.group(1) + escape(xm.formula(html.unescape(f.group(2)))) + f.group(3), body)
            if t == "inlineStr":
                simple = _SIMPLE_IS.fullmatch(new_body)
                if simple:    # 最常見的 <is><t>文字</t></is>，走快路
                    old = html.unescape(simple.group(2))
                    new = xm.text(old, cat)
                    if new != old:
                        attrs = simple.group(1) if "xml:space" in simple.group(1) else simple.group(1) + ' xml:space="preserve"'
                        new_body = f"<is><t{attrs}>{escape(new)}</t></is>"
                else:
                    new_body = _IS_RE.sub(lambda i: rewrite_text_groups(i.group(0), "is", "t",
                                                                        lambda s: xm.text(s, cat)), new_body)
            elif t == "str":
                new_body = rewrite_elements(new_body, "v", lambda s: xm.text(s))
            elif t == "n" and "<f" not in body:
                v = _V_RE.search(body)
                if v:
                    s = _num_str(v.group(1))
                    if cat or len(s) >= 7:
                        ms = xm.text(s, cat)
                        if ms != s:
                            whole = find_codes(ms)
                            if len(whole) == 1 and whole[0][0] == 0 and whole[0][1] == len(ms):
                                m.vault.mark_number(whole[0][2], whole[0][3])
                            attrs = re.sub(r'\s+t="[^"]*"', "", c.group("attrs"))
                            return f'<c{attrs} t="inlineStr"><is><t xml:space="preserve">{escape(ms)}</t></is></c>'
            return c.group(0) if new_body == body else f"<c{c.group('attrs')}>{new_body}</c>"

        xml = _CELL_RE.sub(cell, get(sp))
        xml = _HF_RE.sub(lambda h: h.group(1) + escape(mask_header_footer(html.unescape(h.group(3)), xm)) + h.group(4), xml)
        for tag in ("formula", "formula1", "formula2"):        # 數據驗證、條件格式裡的引用
            xml = rewrite_elements(xml, tag, xm.formula)
        xml = rewrite_attr(xml, "location", xm.formula)          # 工作表內超鏈接
        put(sp, xml)

    # 5. 批註、圖表、繪圖、文件屬性、其他部件
    processed = {"xl/workbook.xml", sst_name, *sheet_paths}
    for n in list(parts):
        low = n.lower()
        if n in processed or not low.endswith((".xml", ".rels", ".vml")) or low == "[content_types].xml":
            continue
        if re.match(r"xl/comments\d*\.xml$", low):
            x = rewrite_elements(get(n), "author", lambda s: xm.text(s, "person", "field"))
            put(n, rewrite_text_groups(x, "comment", "t", lambda s: xm.text(s)))
        elif low.startswith("xl/threadedcomments/"):
            put(n, rewrite_elements(get(n), "text", lambda s: xm.text(s)))
        elif low.startswith("xl/persons/"):
            put(n, rewrite_attr(get(n), "displayName", lambda s: xm.text(s, "person", "field")))
        elif (low.startswith("xl/charts/") or low.startswith("xl/drawings/")) and low.endswith(".xml"):
            x = rewrite_elements(get(n), "f", xm.formula)                # 圖表數據引用（c:f 或默認命名空間的 f）跟著工作表改名
            x = rewrite_text_groups(x, "a:p", "a:t", lambda s: xm.text(s), skip_tags=())
            put(n, rewrite_elements(x, "c:v", lambda s: s if _num_str(s) != s or s.replace(".", "").isdigit()
                                    else xm.text(s)))
        elif low.startswith("xl/pivotcache/"):
            x = rewrite_attr(get(n), "sheet", lambda s: xm.renames.get(s, s))  # 透視表數據源的工作表名
            put(n, rewrite_attr(x, "v", lambda s: xm.text(s)))                   # 透視表緩存裡的值
        elif low.endswith(".rels"):
            put(n, rewrite_attr(get(n), "Target", lambda s: "#" + xm.formula(s[1:]) if s.startswith("#")
                                else xm.text(s)))
        elif low == "docprops/core.xml":
            x = get(n)
            for tag in ("dc:creator", "cp:lastModifiedBy"):
                x = rewrite_elements(x, tag, lambda s: xm.text(s, "person", "field"))
            for tag in ("dc:title", "dc:subject", "cp:keywords", "dc:description", "cp:category"):
                x = rewrite_elements(x, tag, lambda s: xm.text(s))
            put(n, x)
        elif low == "docprops/app.xml":
            x = rewrite_elements(get(n), "Company", lambda s: xm.text(s, "company", "field"))
            x = rewrite_elements(x, "Manager", lambda s: xm.text(s, "person", "field"))
            x = rewrite_elements(x, "vt:lpstr", lambda s: xm.renames.get(s, s))
            put(n, x)
        else:
            put(n, mask_text_nodes(get(n), lambda s: xm.text(s)))       # 其他部件：每個文本節點過一遍識別

    # 工作表名裡的名字是這個文件後面才認出來的：從頭再做一遍，這次第一步就會改名（次數不重複算）
    if not _retry and any(old not in xm.renames and m.index().find(old) for old in sheet_names):
        m.rollback(checkpoint)
        return mask_file(src, dst, m, _retry=True, display_name=display_name, _depth=_depth)

    # 嵌入文件放在表格之後：表裡認出的名字嵌入的文件裡也要換
    emb_done, emb_leaks, emb_notes = mask_embedded(parts, m, name, _depth)
    # 6. 兜底：所有 XML 再按字面把本批已換過的原文換掉（工作表名、定義名、公式除外）
    for n in list(parts):
        if n.endswith((".xml", ".rels", ".vml")):
            put(n, _literal_outside_protected(get(n), m, name))

    infos, thumbs, previews = strip_previews(infos, parts)
    write_parts(dst, infos, parts)
    rules = LEAK_RULES & m.ctx.enabled
    leaks = sorted({p for p, _ in leak_scan(
        [(n, xml_visible_text(b.decode("utf-8", "ignore"))) for n, b in parts.items()
         if n.endswith((".xml", ".rels", ".vml"))], m.index(), rules)})
    emb = embedded_note(parts, thumbs, previews, emb_done, emb_notes)
    notes = xm.notes + ([emb] if emb else [])
    return FileResult("ok", "；".join(notes), leaks + emb_leaks)


_SHEET_NAME_ATTR = re.compile(r'(<sheet\b[^>]*?\bname=")([^"]*)(")')


def _fix_sheet_names(parts: dict[str, bytes]) -> list[str]:
    """還原出來的工作表名可能超過 31 字或帶 []:*?/\\ ，Excel 會要求修復：改成合法的並說明。"""
    wb = parts.get("xl/workbook.xml")
    if not wb:
        return []
    notes: list[str] = []

    def fix(m: re.Match) -> str:
        name = html.unescape(m.group(2))
        new = _BAD_SHEET_CHARS.sub("_", name)[:31]
        if new != name:
            notes.append(f"工作表名「{name}」在 Excel 裡不合法，已改為「{new}」")
        return m.group(1) + escape(new, {'"': "&quot;"}) + m.group(3)
    parts["xl/workbook.xml"] = _SHEET_NAME_ATTR.sub(fix, wb.decode("utf-8")).encode("utf-8")
    return notes


_NUM_TEXT = re.compile(r"-?(?:0|[1-9]\d{0,16})")
_IS_CELL = re.compile(r'<c(?P<attrs>[^>]*?)\st="inlineStr"(?P<rest>[^>]*)><is><t(?:\s[^>]*)?>(?P<t>[^<]*)</t></is></c>')
_S_CELL = re.compile(r'<c(?P<attrs>[^>]*?)\st="s"(?P<rest>[^>]*)><v>(?P<i>\d+)</v></c>')


def _fix_numbers(parts: dict[str, bytes], numbers: set[str]) -> None:
    """脫敏時從數字格子換下來的號碼，還原後整格就是這個號碼的，改回數字格子（不然 Excel 當文本、顯示綠三角）。"""
    nums = {n for n in numbers if _NUM_TEXT.fullmatch(n)}
    if not nums:
        return
    sst = parts.get("xl/sharedStrings.xml")
    texts = _sst_texts(sst.decode("utf-8")) if sst else []
    for name in [n for n in parts if n.startswith("xl/worksheets/") and n.endswith(".xml")]:
        x = parts[name].decode("utf-8")

        def inline(c: re.Match) -> str:
            t = html.unescape(c.group("t"))
            return f'<c{c.group("attrs")}{c.group("rest")}><v>{t}</v></c>' if t in nums else c.group(0)

        def shared(c: re.Match) -> str:
            i = int(c.group("i"))
            t = texts[i] if i < len(texts) else None
            return f'<c{c.group("attrs")}{c.group("rest")}><v>{t}</v></c>' if t in nums else c.group(0)
        y = _S_CELL.sub(shared, _IS_CELL.sub(inline, x))
        if y != x:
            parts[name] = y.encode("utf-8")


def restore_file(src: Path, dst: Path, r: RestoreSession, _depth: int = 0) -> FileResult:
    def post(parts: dict[str, bytes]) -> list[str]:
        _fix_numbers(parts, r.numbers)
        return _fix_sheet_names(parts)
    return restore_office(src, dst, r, post=post, _depth=_depth)
