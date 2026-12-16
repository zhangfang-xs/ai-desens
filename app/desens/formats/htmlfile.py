"""HTML / XML：換標籤之間的文字、注釋、CDATA 和 title、alt 屬性；其他屬性裡本批已經認出的原文按字面換掉；
XML 的所有屬性值都換（屬性式導出很常見）。<script>、<style> 的內容原樣保留，但殘留檢查照樣看它們。
沒有變化的片段一個字節都不動；換過的片段按原來的轉義規則寫回，頁面照樣能打開。"""
from __future__ import annotations

import html
import re
from pathlib import Path

from ..detect.headers import category_for_header
from ..masker import LEAK_RULES, MaskSession, leak_scan
from . import FileResult, textfile, write_atomic

# 標籤必須以字母、!、/、? 開頭：「if a < b then」裡的 < 不是標籤
_TOKEN = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<(script|style)\b[^>]*>.*?</\1\s*>|<[A-Za-z!/?][^>]*>",
                    re.S | re.I)
_ATTR = re.compile(r"""(\b([\w:.-]+)\s*=\s*)("([^"]*)"|'([^']*)')""")
_FULL_ATTRS = {"title", "alt"}
# XML 屬性名多是英文：按屬性名整個值換（中文屬性名走表頭詞）
_EN_KEYS = {"name": "person", "fullname": "person", "username": "person", "contact": "person", "contactname": "person",
            "person": "person", "owner": "person", "author": "person", "manager": "person",
            "company": "company", "companyname": "company", "customer": "company", "customername": "company",
            "supplier": "company", "vendor": "company", "client": "company", "org": "company", "organization": "company",
            "phone": "phone", "tel": "phone", "telephone": "phone", "mobile": "mobile", "cell": "mobile",
            "email": "email", "mail": "email", "address": "address", "addr": "address", "idcard": "idcard",
            "idno": "idcard", "account": "account", "accountno": "account", "bankaccount": "account", "cardno": "account"}


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def mask_markup(text: str, m: MaskSession, name: str, xml: bool = False) -> tuple[str, list[str]]:
    """返回（換好的 HTML/XML, 人能看到的文字片段）。郵件的 html 部分也用這個。xml=True 時所有屬性值都按內容換。"""
    visible: list[str] = []

    def plain(raw: str) -> str:
        un = html.unescape(raw)
        new = m.literal(m.text(un, name), name)
        visible.append(new)
        return raw if new == un else html.escape(new, quote=False)

    def attr(mm: re.Match) -> str:
        key = mm.group(2).lower()
        if key.startswith("xmlns") or key in ("version", "encoding", "standalone"):
            return mm.group(0)
        quote = '"' if mm.group(4) is not None else "'"
        raw = mm.group(4) if mm.group(4) is not None else mm.group(5)
        un = html.unescape(raw)
        if xml:
            k = re.sub(r"[^a-z]", "", key.split(":")[-1])
            cat = _EN_KEYS.get(k) or category_for_header(mm.group(2), m.ctx.header_keywords)
            new = m.text(un, name, forced=cat)
        elif key in _FULL_ATTRS:
            new = m.text(un, name)
        else:
            new = un                                     # 其他屬性：只按字面換已認出的原文
        new = m.literal(new, name)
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
    return _final_literal("".join(out), m, name), visible


def _final_literal(text: str, m: MaskSession, name: str) -> str:
    """兜底：後面才認出的名字（比如頁頭 <meta> 裡的作者，正文裡才認出來），前面的文字和屬性裡也按字面換掉。"""
    def lit(raw: str, quote: bool) -> str:
        un = html.unescape(raw)
        new = m.literal(un, name)
        return raw if new == un else html.escape(new, quote=quote)

    def attr(mm: re.Match) -> str:
        key = mm.group(2).lower()
        if key.startswith("xmlns") or key in ("version", "encoding", "standalone"):
            return mm.group(0)
        q = '"' if mm.group(4) is not None else "'"
        raw = mm.group(4) if mm.group(4) is not None else mm.group(5)
        new = lit(raw, True)
        return mm.group(0) if new == raw else f"{mm.group(1)}{q}{new}{q}"

    out, pos = [], 0
    for t in _TOKEN.finditer(text):
        out.append(lit(text[pos:t.start()], False))
        tok = t.group()
        if t.group(1):
            out.append(tok)
        elif tok.startswith("<!--"):
            out.append("<!--" + lit(tok[4:-3], False) + "-->")
        elif tok.startswith("<![CDATA["):
            out.append("<![CDATA[" + m.literal(tok[9:-3], name) + "]]>")
        else:
            out.append(_ATTR.sub(attr, tok))
        pos = t.end()
    out.append(lit(text[pos:], False))
    return "".join(out)


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    try:
        text, enc, bom = textfile.decode(Path(src).read_bytes())
    except ValueError as e:
        return FileResult("error", str(e))
    name = Path(src).name
    m.check_source(text, name)
    out, visible = mask_markup(text, m, name, xml=Path(src).suffix.lower() == ".xml")
    try:
        data = textfile.encode(out, enc, bom)
    except UnicodeEncodeError:
        data = textfile.encode(out, "utf-8", True)
    write_atomic(Path(dst), data)
    # 整個輸出都查（腳本、樣式、鏈接裡沒換的原文也要報出來）
    leaks = leak_scan([(name, html.unescape(out))], m.index(), LEAK_RULES & m.ctx.enabled)
    return FileResult("ok", "", ["正文"] if leaks else [])
