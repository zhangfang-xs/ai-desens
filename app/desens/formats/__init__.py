"""各種文件格式的脫敏和還原。每個模塊提供 mask_file / restore_file（PDF 沒有）/ masked_suffix。"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType


@dataclass
class FileResult:
    status: str                 # ok | skipped | error
    note: str = ""              # 給人看的說明，不含任何原文
    leaks: list[str] = field(default_factory=list)   # 有原文殘留的部件名


_MASK = {".xlsx": "xlsx", ".xlsm": "xlsx", ".xls": "xls", ".docx": "docx", ".csv": "textfile", ".tsv": "textfile",
         ".txt": "textfile", ".md": "textfile", ".pdf": "pdf",
         ".pptx": "pptx", ".potx": "pptx", ".json": "jsonfile",
         ".html": "htmlfile", ".htm": "htmlfile", ".xml": "htmlfile", ".eml": "eml",
         ".doc": "legacy", ".rtf": "legacy", ".wps": "legacy", ".ppt": "legacy", ".dps": "legacy", ".et": "legacy"}
_RESTORE = {".xlsx": "xlsx", ".xlsm": "xlsx", ".xltx": "xlsx", ".docx": "docx", ".dotx": "docx",
            ".pptx": "pptx", ".potx": "pptx", ".json": "jsonfile",
            ".pdf": "lookup", ".png": "lookup", ".jpg": "lookup", ".jpeg": "lookup", ".bmp": "lookup",
            ".gif": "lookup", ".tif": "lookup", ".tiff": "lookup"}
_RESTORE_TEXT = {".csv", ".tsv", ".txt", ".md", ".json", ".html", ".htm", ".py", ".sql", ".xml", ".log", ".js",
                 ".css", ".yaml", ".yml", ".ini", ".tex", ".r", ".ipynb"}


_IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}


def skip_note(path: Path) -> str | None:
    """不支持脫敏、但值得說清楚的文件。"""
    ext = Path(path).suffix.lower()
    if ext == ".msg":
        return "Outlook 的 .msg 不支持，請在 Outlook 裡另存為 .eml 再脫敏；沒有複製"
    if ext in _IMAGES:
        return "圖片裡的字沒處理，沒有複製（圖片要給 AI 的話，請先自己確認上面沒有真名真號）"
    return None


def handler_for(path: Path, for_restore: bool = False) -> ModuleType | None:
    ext = Path(path).suffix.lower()
    if for_restore:
        name = _RESTORE.get(ext) or ("textfile" if ext in _RESTORE_TEXT else None)
    else:
        name = _MASK.get(ext)
    return importlib.import_module(f"{__name__}.{name}") if name else None


def write_atomic(dst: Path, data: bytes) -> None:
    import os
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dst)
