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


def _restore_value(v, r: RestoreSession, name: str):
    if isinstance(v, dict):
        return {k: _restore_value(x, r, name) for k, x in v.items()}
    if isinstance(v, list):
        return [_restore_value(x, r, name) for x in v]
    if isinstance(v, str):
        whole = _whole_code(v)
        out = r.text(v, name)
        if whole and r.vault.is_number(whole[2], whole[3]) and out.isdigit():
            return int(out)                         # 原來是數字的號碼：變回數字
        return out
    return v


def restore_file(src: Path, dst: Path, r: RestoreSession) -> FileResult:
    try:
        text, enc, bom = textfile.decode(Path(src).read_bytes())
    except ValueError as e:
        return FileResult("error", str(e))
    try:
        obj = json.loads(text)
    except ValueError:
        return textfile.restore_file(src, dst, r)         # AI 寫壞了的 JSON：按文本還原（原文會正確轉義）
    out = _dump(_restore_value(obj, r, Path(src).name), text)
    try:
        data = textfile.encode(out, enc, bom)
    except UnicodeEncodeError:
        data = textfile.encode(out, "utf-8", True)
    write_atomic(Path(dst), data)
    return FileResult("ok")
