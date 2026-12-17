"""非敏感設置（不含任何名字和號碼），明文 JSON。"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from . import hotkeys
from .paths import app_data_dir, default_workspace
from .types import CATEGORIES

_KW_FILE = Path(__file__).with_name("data") / "header_keywords.json"
# 1.1.0 以前就有的類別（舊 settings.json 沒有 known_categories 時按這個算）
_PRE_V11 = ("person", "company", "mobile", "phone", "idcard", "account", "uscc", "email", "address")


def _default_keywords() -> dict[str, list[str]]:
    return json.loads(_KW_FILE.read_text("utf-8"))


@dataclass
class Settings:
    enabled: set[str] = field(default_factory=lambda: set(CATEGORIES))
    label_style: str = "sc"
    workspace: str = field(default_factory=lambda: str(default_workspace()))
    restore_dir: str = ""                # 還原結果放哪；空＝工作區旁邊的「AI脫敏已還原」（不能放在工作區裡面）
    mask_dates: bool = False
    ollama_enabled: bool = False
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    idle_minutes: float = 30
    relock_minutes: float = 240          # 設了啟動密碼時，解鎖後最多保持 4 小時
    header_keywords: dict[str, list[str]] = field(default_factory=_default_keywords)
    tips_seen: bool = False
    backup_reminded: bool = False
    known_categories: list[str] = field(default_factory=lambda: list(CATEGORIES))   # 用戶見過的類別（升級時新類別默認打開）
    hotkey_mask: str = "Ctrl+Alt+D"      # 開始菜單「剪貼板脫敏」的快捷鍵；空＝不要
    hotkey_restore: str = "Ctrl+Alt+R"


def _file() -> Path:
    return app_data_dir() / "settings.json"


def load() -> Settings:
    s = Settings()
    try:
        d = json.loads(_file().read_text("utf-8"))
    except (OSError, ValueError):
        return s
    for k, v in d.items():
        if hasattr(s, k):
            setattr(s, k, set(v) if k == "enabled" else v)
    known = set(d.get("known_categories") or _PRE_V11)
    s.enabled |= {c for c in CATEGORIES if c not in known}     # 新版本加的類別默認打開；用戶關掉過的保持關
    s.known_categories = list(CATEGORIES)
    for cat, words in _default_keywords().items():              # 新類別的表頭詞補上；用戶改過的類別不動
        s.header_keywords.setdefault(cat, words)
    return s


def check_local_url(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Ollama 地址只能是本機（127.0.0.1 或 localhost）")


def save(s: Settings) -> None:
    check_local_url(s.ollama_url)
    if s.label_style not in ("sc", "tc"):
        raise ValueError("標籤樣式只能是 sc 或 tc")
    s.hotkey_mask, s.hotkey_restore = hotkeys.normalize(s.hotkey_mask), hotkeys.normalize(s.hotkey_restore)
    if s.hotkey_mask and s.hotkey_mask == s.hotkey_restore:
        raise ValueError("剪貼板脫敏和剪貼板還原的快捷鍵不能一樣")
    if s.restore_dir:
        ws, rd = Path(s.workspace).resolve(), Path(s.restore_dir).resolve()
        if rd == ws or ws in rd.parents:
            raise ValueError("還原結果不能放在工作區裡面，否則智能體能讀到還原出來的真數據")
    d = asdict(s)
    d["enabled"] = sorted(s.enabled)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, _file())
