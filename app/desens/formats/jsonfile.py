"""JSON：鍵名不換（但當表頭用：「联系人」下的值按人名整個換）；字符串值照常換；整個是號碼的數字值（手機、身份證、卡號……）換成代號字符串，還原時變回數字。
不是合法 JSON 時按普通文本處理。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..codes import find_codes
from ..detect.headers import category_for_header
from ..masker import LEAK_RULES, MaskSession, RestoreSession, leak_scan
from . import FileResult, textfile, write_atomic


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def _whole_code(s: str):
    c = find_codes(s)
    return c[0] if len(c) == 1 and c[0][0] == 0 and c[0][1] == len(s) else None


_PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _mask_value(v, m: MaskSession, name: str, cat: str | None = None):
    if isinstance(v, dict):
        kw = m.ctx.header_keywords
        return {k: _mask_value(x, m, name, category_for_header(k, kw) if isinstance(k, str) else None)
                for k, x in v.items()}
    if isinstance(v, list):
        return [_mask_value(x, m, name, cat) for x in v]
    if isinstance(v, str):
        return m.literal(m.text(v, name, forced=cat), name)
    if isinstance(v, int) and not isinstance(v, bool):
        s = str(v)
        ms = m.text(s, name, forced=cat)
        whole = _whole_code(ms) if ms != s else None
        if whole:                                   # 存成數字的號碼：換成代號字符串，記下來還原時變回數字
            m.vault.mark_number(whole[2], whole[3])
            return ms
    return v


def _dump(obj, original: str) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2 if "\n" in original.strip() else None)


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    try:
        text, enc, bom = textfile.decode(Path(src).read_bytes())
    except ValueError as e:
        return FileResult("error", str(e))
    name = Path(src).name
    m.check_source(text, name)
    try:
        obj = json.loads(text)
    except ValueError:
        kw = m.ctx.header_keywords
        for k, v in _PAIR.findall(text):        # 寫壞了的 JSON：「"联系人": "张三"」這種鍵值對照樣按鍵名認
            cat = category_for_header(k, kw)
            if cat and v.strip():
                m.learn(v, name, forced=cat)
        r = textfile.mask_file(src, dst, m)
        if r.status == "ok":
            r.note = "不是合法的 JSON，按普通文本處理" + (f"；{r.note}" if r.note else "")
        return r
    out = _dump(_mask_value(obj, m, name), text)
    try:
        data = textfile.encode(out, enc, bom)
    except UnicodeEncodeError:
        data = textfile.encode(out, "utf-8", True)
    write_atomic(Path(dst), data)
    leaks = leak_scan([(name, out), (name, json.dumps(json.loads(out), ensure_ascii=False))], m.index(),
                      LEAK_RULES & m.ctx.enabled)
    return FileResult("ok", "", ["正文"] if leaks else [])


def restore_file(src: Path, dst: Path, r: RestoreSession, _depth: int = 0) -> FileResult:
    """在 AI 的原文上直接換：鍵名、字符串值裡的代號都換回（原文按 JSON 轉義），AI 的排版原樣保留；
    整個字符串值就是一個代號、而且原來是數字的號碼，連引號一起換回數字。"""
    from ..codes import find_codes_ex
    try:
        text, enc, bom = textfile.decode(Path(src).read_bytes())
    except ValueError as e:
        return FileResult("error", str(e))
    name = Path(src).name
    out, pos = [], 0
    for s, e, cat, num, abbr in find_codes_ex(text):
        orig = (r.vault.abbr_original_for(cat, num) if abbr else None) or r.vault.original_for(cat, num)
        if orig is None:
            r.unknown.setdefault(text[s:e], set()).add(name)
            continue
        r.count += 1
        quoted = s > 0 and text[s - 1] == '"' and e < len(text) and text[e] == '"'
        if quoted and not abbr and r.vault.is_number(cat, num) and orig.isdigit():
            out.append(text[pos:s - 1])
            out.append(orig)                         # 原來是數字：連引號一起換回數字
            pos = e + 1
        else:
            out.append(text[pos:s])
            out.append(json.dumps(orig, ensure_ascii=False)[1:-1])
            pos = e
    out.append(text[pos:])
    result = "".join(out)
    try:
        data = textfile.encode(result, enc, bom)
    except UnicodeEncodeError:
        data = textfile.encode(result, "utf-8", True)
    write_atomic(Path(dst), data)
    return FileResult("ok")
