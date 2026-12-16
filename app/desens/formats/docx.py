"""Word .docx：按段落改 XML 文字（Word 常把一個詞拆成好幾段 run），其他字節原樣保留。"""
from __future__ import annotations

import html
import re
import zipfile
from pathlib import Path

from ..detect.headers import category_for_header
from ..masker import LEAK_RULES, MaskSession, RestoreSession, leak_scan, xml_visible_text
from . import FileResult
from .ooxml import (embedded_note, is_encrypted_office, mask_text_nodes, read_parts, restore_office,
                    mask_embedded, rewrite_attr, rewrite_elements, rewrite_runs, strip_previews, write_parts)

_TEXT_PARTS = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes|comments|glossary/document)\.xml$")
_TBL_TAG = re.compile(r"<w:tbl(?=[\s>])[^>]*>|</w:tbl>")
_TR = re.compile(r"<w:tr(?=[\s>])[^>]*>.*?</w:tr>", re.S)
_TC = re.compile(r"<w:tc(?=[\s>])[^>]*>.*?</w:tc>", re.S)
_P_START = re.compile(r"<w:p(?=[\s>/])")
_T = re.compile(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", re.S)


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def _table_forced(xml: str, kw: dict[str, list[str]]) -> dict[int, str]:
    """表格裡表頭是「姓名、手機……」的列：這些列（表頭以下）每個段落開始位置 → 類別。"""
    out: dict[int, str] = {}
    depth, start = 0, 0
    for m in _TBL_TAG.finditer(xml):
        if m.group().startswith("</"):
            depth -= 1
            if depth == 0:
                _one_table(xml, start, m.end(), kw, out)
        else:
            if depth == 0:
                start = m.start()
            depth += 1
    return out


def _one_table(xml: str, a: int, b: int, kw: dict[str, list[str]], out: dict[int, str]) -> None:
    rows = list(_TR.finditer(xml, a, b))
    if len(rows) < 2:
        return
    head = [html.unescape("".join(_T.findall(c.group()))) for c in _TC.finditer(rows[0].group())]
    cols = {i: cat for i, h in enumerate(head) if (cat := category_for_header(h, kw))}
    if not cols:
        return
    for row in rows[1:]:
        for i, cell in enumerate(_TC.finditer(xml, row.start(), row.end())):
            if i in cols:
                for p in _P_START.finditer(xml, cell.start(), cell.end()):
                    out[p.start()] = cols[i]


def mask_file(src: Path, dst: Path, m: MaskSession, display_name: str | None = None, _depth: int = 0) -> FileResult:
    if is_encrypted_office(src):
        return FileResult("error", "文件設了密碼（加密的 Office 文件），不支持")
    try:
        infos, parts = read_parts(src)
    except (zipfile.BadZipFile, OSError):
        return FileResult("error", "文件損壞，打不開")
    if "word/document.xml" not in parts:
        return FileResult("error", "不是有效的 Word 文件")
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
            xml = rewrite_runs(xml, "w:p", "w:t",
                               lambda s, pos: m.edits(s, name, forced=forced.get(pos), check_source=False))
            xml = rewrite_elements(xml, "w:delText", text)      # 修訂裡刪掉的文字
            xml = rewrite_elements(xml, "w:instrText", text)    # 域代碼（超鏈接、郵件地址）
        elif low.endswith(".rels"):
            xml = rewrite_attr(xml, "Target", text)             # 外部鏈接：mailto、本機路徑
        elif low == "docprops/core.xml":
            for tag in ("dc:creator", "cp:lastModifiedBy"):
                xml = rewrite_elements(xml, tag, person)
            for tag in ("dc:title", "dc:subject", "cp:keywords", "dc:description", "cp:category"):
                xml = rewrite_elements(xml, tag, text)
        elif low == "docprops/app.xml":
            xml = rewrite_elements(xml, "Company", lambda s: m.text(s, name, forced="company", forced_source="field"))
            xml = rewrite_elements(xml, "Manager", person)
        else:
            xml = mask_text_nodes(xml, text)                    # 其他部件：每個文本節點過一遍識別
        if low.startswith("word/"):
            xml = rewrite_attr(xml, "w:author", person)          # 批註、修訂的作者
        parts[n] = xml.encode("utf-8")

    # 嵌入文件放在正文之後：正文裡認出的名字（表格姓名列、「联系人：」）嵌入的表格裡也要換
    emb_done, emb_leaks, emb_notes = mask_embedded(parts, m, name, _depth)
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
    return restore_office(src, dst, r, run_parts=_TEXT_PARTS, _depth=_depth)
