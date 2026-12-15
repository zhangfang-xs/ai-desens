"""PowerPoint：第一版只支持還原（AI 常常生成演示文稿），不支持脫敏。"""
from __future__ import annotations

import re
from pathlib import Path

from ..masker import RestoreSession
from . import FileResult
from .ooxml import restore_office

_TEXT_PARTS = re.compile(r"ppt/(slides|notesSlides|slideLayouts|slideMasters|handoutMasters|notesMasters)/[^/]+\.xml$")


def masked_suffix(src: Path) -> str:
    return Path(src).suffix


def restore_file(src: Path, dst: Path, r: RestoreSession) -> FileResult:
    return restore_office(src, dst, r, run_parts=_TEXT_PARTS, run_tags=("a:p", "a:t"))
