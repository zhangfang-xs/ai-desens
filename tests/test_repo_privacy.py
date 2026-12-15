"""倉庫裡的文本文件不能含維護者的私人信息。私人詞放在倉庫外的 .privacy-words.txt（一行一個，不進 git），沒有就跳過。"""
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORDS = ROOT / ".privacy-words.txt"
TEXT = {".py", ".md", ".txt", ".json", ".js", ".css", ".html", ".ps1", ".cmd", ".ini", ".yml", ".yaml", ".toml", ""}


def _tracked() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("不是 git 倉庫")
    return [ROOT / p for p in out.decode("utf-8").split("\0") if p]


def test_no_private_words_in_repo():
    if not WORDS.exists():
        pytest.skip("沒有 .privacy-words.txt")
    words = [w.strip() for w in WORDS.read_text("utf-8-sig").splitlines() if w.strip() and not w.startswith("#")]
    hits = []
    for p in _tracked():
        if p.suffix.lower() not in TEXT or not p.is_file():
            continue
        text = p.read_text("utf-8", errors="ignore").lower()
        hits += [f"{p.relative_to(ROOT)}: {w}" for w in words if w.lower() in text]
        hits += [f"{p.relative_to(ROOT)}（文件名）: {w}" for w in words if w.lower() in str(p.relative_to(ROOT)).lower()]
    assert not hits, "倉庫裡有私人信息：\n" + "\n".join(hits)
