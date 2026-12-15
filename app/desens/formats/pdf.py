"""帶文字的 PDF：抽出文字，生成「原名.脫敏.txt」。排版保不住；掃描件不支持。"""
from __future__ import annotations

from pathlib import Path

from ..masker import LEAK_RULES, MaskSession, leak_scan
from . import FileResult, write_atomic


def masked_suffix(src: Path) -> str:
    return ".脫敏.txt"


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(src))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    return FileResult("error", "PDF 設了打開密碼，不支持")
            except Exception:  # noqa: BLE001
                return FileResult("error", "PDF 設了打開密碼，不支持")
        pages = [(p.extract_text() or "") for p in reader.pages]
    except Exception:  # noqa: BLE001
        return FileResult("error", "PDF 打不開或已損壞")
    if not "".join(pages).strip():
        return FileResult("skipped", "這個 PDF 沒有可讀的文字（可能是掃描件），第一版不支持")
    text = "\n\n".join(f"--- 第 {i} 頁 ---\n{t}" for i, t in enumerate(pages, 1))
    name = Path(src).name
    masked = m.literal(m.text(text, name, use_model=True), name)
    write_atomic(Path(dst), masked.encode("utf-8"))
    leaks = leak_scan([(name, masked)], m.index(), LEAK_RULES & m.ctx.enabled)
    return FileResult("ok", "PDF 已轉成文本給 AI，原來的排版保不住", ["正文"] if leaks else [])
