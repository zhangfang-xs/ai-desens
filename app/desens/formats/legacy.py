"""老格式和 WPS 文件：先讓本機 Office/WPS 另存為新格式，再按新格式脫敏。副本是新格式。

.doc .rtf .wps → .docx；.ppt .dps → .pptx；.et → .xlsx（.xls 另有 xls.py，沒有 Office 時還能兜底）。
"""
from __future__ import annotations

import importlib
import tempfile
from pathlib import Path

from ..masker import MaskSession
from . import FileResult, convert

_KIND = {".doc": ("word", ".docx", "docx"), ".rtf": ("word", ".docx", "docx"), ".wps": ("word", ".docx", "docx"),
         ".ppt": ("powerpoint", ".pptx", "pptx"), ".dps": ("powerpoint", ".pptx", "pptx"),
         ".et": ("excel", ".xlsx", "xlsx")}
NO_APP = "這種格式要用本機的 Office 或 WPS 先轉換，這台電腦上沒有"
FAILED = "用本機的 Office/WPS 轉換失敗：文件可能設了打開密碼、已損壞，或者程序彈出了對話框、超時了"


def masked_suffix(src: Path) -> str:
    return _KIND[Path(src).suffix.lower()][1]


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    kind, suffix, module = _KIND[Path(src).suffix.lower()]
    with tempfile.TemporaryDirectory(prefix="desens-legacy-", ignore_cleanup_errors=True) as td:
        conv = Path(td) / (Path(src).stem + suffix)
        if not convert.available(kind):
            return FileResult("error", NO_APP)
        if not convert.convert(Path(src), conv, kind):
            return FileResult("error", FAILED)
        h = importlib.import_module(f"{__package__}.{module}")
        r = h.mask_file(conv, dst, m, display_name=Path(src).name)
    if r.status == "ok":
        r.note = f"老格式已用本機 Office/WPS 轉成 {suffix}" + (f"；{r.note}" if r.note else "")
    return r
