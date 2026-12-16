"""PowerPoint .pptx：按段落改幻燈片、備註、版式、母版裡的文字（一個詞常被拆成好幾段 run），其他字節原樣保留。"""
from __future__ import annotations

import html
import re
import zipfile
from pathlib import Path

from ..detect.headers import category_for_header
from ..masker import LEAK_RULES, MaskSession, RestoreSession, leak_scan, xml_visible_text
from . import FileResult
from .ooxml import (embedded_note, is_encrypted_office, mask_embedded, mask_text_nodes, read_parts, restore_office,
                    rewrite_attr, rewrite_elements, rewrite_runs, strip_previews, write_parts)

_TEXT_PARTS = re.compile(r"ppt/(slides|notesSlides|slideLayouts|slideMasters|handoutMasters|notesMasters)/[^/]+\.xml$")
_TBL_TAG = re.compile(r"<a:tbl(?=[\s>])[^>]*>|</a:tbl>")
_TR = re.compile(r"<a:tr(?=[\s>])[^>]*>.*?</a:tr>", re.S)
_TC = re.compile(r"<a:tc(?=[\s>])[^>]*>.*?</a:tc>", re.S)
_P_START = re.compile(r"<a:p(?=[\s>/])")
_T = re.compile(r"<a:t(?:\s[^>]*)?>(.*?)</a:t>", re.S)
_SENTINELS = (("a:br", "\n"),)


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def _table_forced(xml: str, kw: dict[str, list[str]]) -> dict[int, str]:
    """表格第一行是「姓名、手機……」這類表頭時：下面這些列每個段落的開始位置 → 類別。"""
    out: dict[int, str] = {}
    depth, start = 0, 0
    for m in _TBL_TAG.finditer(xml):
        if m.group().startswith("</"):
            depth -= 1
            if depth == 0:
                rows = list(_TR.finditer(xml, start, m.end()))
                if len(rows) < 2:
                    continue
                head = [html.unescape("".join(_T.findall(c.group()))) for c in _TC.finditer(rows[0].group())]
                cols = {i: cat for i, h in enumerate(head) if (cat := category_for_header(h, kw))}
                for row in rows[1:] if cols else []:
                    for i, cell in enumerate(_TC.finditer(xml, row.start(), row.end())):
                        if i in cols:
                            for p in _P_START.finditer(xml, cell.start(), cell.end()):
                                out[p.start()] = cols[i]
        else:
            if depth == 0:
                start = m.start()
            depth += 1
    return out


def mask_file(src: Path, dst: Path, m: MaskSession, display_name: str | None = None, _depth: int = 0) -> FileResult:
    if is_encrypted_office(src):
        return FileResult("error", "文件設了密碼（加密的 Office 文件），不支持")
    try:
        infos, parts = read_parts(src)
    except (zipfile.BadZipFile, OSError):
        return FileResult("error", "文件損壞，打不開")
    if "ppt/presentation.xml" not in parts:
        return FileResult("error", "不是有效的 PowerPoint 文件")
    name = display_name or Path(src).name
    kw = m.ctx.header_keywords
    m.check_source("\n".join(b.decode("utf-8", "ignore") for n, b in parts.items() if n.endswith(".xml")), name)

    def person(s: str) -> str:
        return m.text(s, name, forced="person", forced_source="field")

    def text(s: str) -> str:
        return m.text(s, name)

    for n in list(parts):
        low = n.lower()
        if not low.endswith((".xml", ".rels", ".vml")) or low == "[content_types].xml":
            continue
        xml = parts[n].decode("utf-8")
        if _TEXT_PARTS.match(n):
            forced = _table_forced(xml, kw)
            xml = rewrite_runs(xml, "a:p", "a:t",
                               lambda s, pos: m.edits(s, name, forced=forced.get(pos), check_source=False),
                               sentinels=_SENTINELS)
        elif low.endswith(".rels"):
            xml = rewrite_attr(xml, "Target", text)             # 外部鏈接：mailto、本機路徑
        elif low in ("ppt/commentauthors.xml", "ppt/authors.xml"):
            xml = rewrite_attr(xml, "name", person)             # 批註作者
        elif low == "docprops/core.xml":
            for tag in ("dc:creator", "cp:lastModifiedBy"):
                xml = rewrite_elements(xml, tag, person)
            for tag in ("dc:title", "dc:subject", "cp:keywords", "dc:description", "cp:category"):
                xml = rewrite_elements(xml, tag, text)
        elif low == "docprops/app.xml":
            xml = rewrite_elements(xml, "Company", lambda s: m.text(s, name, forced="company", forced_source="field"))
            xml = rewrite_elements(xml, "Manager", person)
        else:
            xml = mask_text_nodes(xml, text)                    # 批註、圖表、其他部件：每個文本節點過一遍
        parts[n] = xml.encode("utf-8")

    emb_done, emb_leaks, emb_notes = mask_embedded(parts, m, name, _depth)   # 正文之後：正文認出的名字也要換
    for n in list(parts):        # 兜底
        if n.endswith((".xml", ".rels", ".vml")):
            parts[n] = m.literal_xml(parts[n].decode("utf-8"), name).encode("utf-8")

    infos, thumbs, previews = strip_previews(infos, parts)
    write_parts(dst, infos, parts)
    rules = LEAK_RULES & m.ctx.enabled
    leaks = sorted({p for p, _ in leak_scan(
        [(n, xml_visible_text(b.decode("utf-8", "ignore"))) for n, b in parts.items()
         if n.endswith((".xml", ".rels", ".vml"))], m.index(), rules)})
    return FileResult("ok", embedded_note(parts, thumbs, previews, emb_done, emb_notes), leaks + emb_leaks)


def restore_file(src: Path, dst: Path, r: RestoreSession, _depth: int = 0) -> FileResult:
    return restore_office(src, dst, r, run_parts=_TEXT_PARTS, run_tags=("a:p", "a:t"), _depth=_depth)
