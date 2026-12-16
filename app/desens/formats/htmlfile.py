"""HTML / XML：只換標籤之間的文字、注釋，和 title、alt 屬性；<script>、<style> 的內容和鏈接地址原樣保留。
沒有變化的片段一個字節都不動；換過的片段按原來的轉義規則寫回，頁面照樣能打開。"""
from __future__ import annotations

import html
import re
from pathlib import Path

from ..masker import LEAK_RULES, MaskSession, leak_scan
from . import FileResult, textfile, write_atomic

_TOKEN = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<(script|style)\b[^>]*>.*?</\1\s*>|<[^>]*>", re.S | re.I)
_ATTR = re.compile(r"""(\b(?:title|alt)\s*=\s*)("([^"]*)"|'([^']*)')""", re.I)


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def mask_markup(text: str, m: MaskSession, name: str) -> tuple[str, list[str]]:
    """返回（換好的 HTML/XML, 人能看到的文字片段——查殘留用）。郵件的 html 部分也用這個。"""
    visible: list[str] = []

    def plain(raw: str) -> str:
        un = html.unescape(raw)
        new = m.literal(m.text(un, name), name)
        visible.append(new)
        return raw if new == un else html.escape(new, quote=False)

    def attr(mm: re.Match) -> str:
        quote = '"' if mm.group(3) is not None else "'"
        raw = mm.group(3) if mm.group(3) is not None else mm.group(4)
        un = html.unescape(raw)
        new = m.literal(m.text(un, name), name)
        visible.append(new)
        return mm.group(0) if new == un else f"{mm.group(1)}{quote}{html.escape(new, quote=True)}{quote}"

    out, pos = [], 0
    for t in _TOKEN.finditer(text):
        out.append(plain(text[pos:t.start()]))
        tok = t.group()
        if t.group(1):                                   # <script>、<style>：原樣
            out.append(tok)
        elif tok.startswith("<!--"):
            out.append("<!--" + plain(tok[4:-3]) + "-->")
        elif tok.startswith("<![CDATA["):
            inner = tok[9:-3]
            new = m.literal(m.text(inner, name), name)
            visible.append(new)
            out.append("<![CDATA[" + new + "]]>")
        else:
            out.append(_ATTR.sub(attr, tok))
        pos = t.end()
    out.append(plain(text[pos:]))
    return "".join(out), visible


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    try:
        text, enc, bom = textfile.decode(Path(src).read_bytes())
    except ValueError as e:
        return FileResult("error", str(e))
    name = Path(src).name
    m.check_source(text, name)
    out, visible = mask_markup(text, m, name)
    try:
        data = textfile.encode(out, enc, bom)
    except UnicodeEncodeError:
        data = textfile.encode(out, "utf-8", True)
    write_atomic(Path(dst), data)
    leaks = leak_scan([(name, "\n".join(visible))], m.index(), LEAK_RULES & m.ctx.enabled)
    return FileResult("ok", "", ["正文"] if leaks else [])
