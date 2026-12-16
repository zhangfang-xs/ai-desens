"""AI 生成的 PDF、圖片沒法直接改回去：還原時在旁邊生成「原文件名.代號對照.txt」，列出裡面出現的代號和原文。

PDF 先讀文字層，沒有文字的頁面才用 Windows 自帶的文字識別；圖片直接識別。
識別出來的文字常把「[人名_003]」讀成「[人 名 003]」「人名003」：先去掉字間空格再找；
不帶方括號、也沒有下劃線的「標籤＋3 位數字」讀得不準，單獨列一節。"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from ..codes import _LABEL_ALT, _LABEL_TO_CAT, find_codes_ex, format_code
from ..masker import RestoreSession
from . import FileResult, ocr, write_atomic

_CJK = "㐀-鿿"
_SQUEEZE = re.compile(rf"(?<=[{_CJK}\[\]【】［］_＿])[ \t　]+(?=[{_CJK}\[\]【】［］_＿0-9０-９])")
_LOOSE = re.compile(rf"(?<![\[【［_＿])({_LABEL_ALT})(\d{{3}})(?!\d)")
NO_OCR = "這台電腦沒裝中文文字識別（設置 → 時間和語言 → 語言 → 添加中文），圖片沒法生成代號對照清單"


def restored_name(name: str) -> str:
    return f"{name}.代號對照.txt"


def build_lookup(text: str, vault, style: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """返回（[(代號, 原文)]、[(讀得不準的寫法, 原文)]、[對照表裡沒有的代號]），都按出現順序去重。"""
    t = _SQUEEZE.sub("", unicodedata.normalize("NFKC", text or ""))   # NFKC：PDF 抽出的部首「⼈」→「人」
    found: list[tuple[str, str]] = []
    unknown: list[str] = []
    spans: list[tuple[int, int]] = []
    for s, e, cat, num, abbr in find_codes_ex(t):
        spans.append((s, e))
        code = format_code(cat, num, style, abbr=abbr)
        orig = (vault.abbr_original_for(cat, num) if abbr else None) or vault.original_for(cat, num)
        if orig is None:
            if code not in unknown:
                unknown.append(code)
        elif (code, orig) not in found:
            found.append((code, orig))
    loose: list[tuple[str, str]] = []
    for mm in _LOOSE.finditer(t):
        if any(a <= mm.start() < b for a, b in spans):
            continue
        orig = vault.original_for(_LABEL_TO_CAT[mm.group(1)], int(mm.group(2)))
        if orig is not None and (mm.group(), orig) not in loose:
            loose.append((mm.group(), orig))
    return found, loose, unknown


def _image_text(path: Path) -> tuple[str | None, str | None]:
    lang = ocr.available_language()
    if not lang:
        return None, NO_OCR
    t = ocr.ocr_image(path, lang)
    return (t, None) if t is not None else (None, "文字識別失敗（圖片打不開或太大）")


def _pdf_text(path: Path) -> tuple[str | None, list[str]]:
    from pypdf import PdfReader
    notes: list[str] = []
    try:
        reader = PdfReader(str(path))
        pages = [(p.extract_text() or "") for p in reader.pages]
    except Exception:  # noqa: BLE001
        return None, ["PDF 打不開或已損壞"]
    empty = [i for i, p in enumerate(pages) if not p.strip()]
    if empty:
        lang = ocr.available_language()
        if lang:
            got = ocr.ocr_pdf(path, empty, lang)
            for i in empty:
                pages[i] = got.get(i, "")
            failed = [i for i in empty if i not in got]
            if failed:
                notes.append(f"有 {len(failed)} 頁文字識別失敗或超時（第 {'、'.join(str(i + 1) for i in failed[:10])} 頁），"
                             "這些頁沒有檢查，請對照原文件")
        else:
            notes.append(f"有 {len(empty)} 頁沒有文字層，這台電腦沒裝中文文字識別，這些頁沒有檢查")
    return "\n".join(pages), notes


def restore_file(src: Path, dst: Path, r: RestoreSession, _depth: int = 0) -> FileResult:
    src = Path(src)
    if src.suffix.lower() == ".pdf":
        text, notes = _pdf_text(src)
        if text is None:
            return FileResult("error", "；".join(notes))
    else:
        text, err = _image_text(src)
        if text is None:
            return FileResult("skipped", err or "")
        notes = []
    style = "tc" if re.search(r"[\[【［]\s*(?:手機|電話|身份證|賬號|郵箱|信用代碼|護照|通行證|車牌)", text or "") else "sc"
    found, loose, unknown = build_lookup(text, r.vault, style)
    for code in unknown:
        r.unknown.setdefault(code, set()).add(src.name)
    r.count += len(found) + len(loose)
    lines = ["這個文件沒法直接改回去，請對照下面的清單看。", f"原文件：{src.name}", ""]
    lines += ["代號 → 原文"] + ([f"{c}  →  {o}" for c, o in found] or ["（沒有找到代號）"])
    if loose:
        lines += ["", "可能是代號（讀得不準，請對照原文件）"] + [f"{c}  →  {o}" for c, o in loose]
    if unknown:
        lines += ["", "對照表裡沒有（多半是 AI 自己編的或寫歪了）"] + unknown
    if notes:
        lines += ["", "說明"] + notes
    write_atomic(Path(dst), ("﻿" + "\r\n".join(lines) + "\r\n").encode("utf-8"))
    return FileResult("ok", "生成了代號對照清單（原文件沒有改）" + (f"；{'；'.join(notes)}" if notes else ""))
