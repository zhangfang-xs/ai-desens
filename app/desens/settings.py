"""非敏感設置（不含任何名字和號碼），明文 JSON。"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .paths import app_data_dir, default_workspace
from .types import CATEGORIES

_KW_FILE = Path(__file__).with_name("data") / "header_keywords.json"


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
    return s


def check_local_url(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Ollama 地址只能是本機（127.0.0.1 或 localhost）")


def save(s: Settings) -> None:
    check_local_url(s.ollama_url)
    if s.label_style not in ("sc", "tc"):
        raise ValueError("標籤樣式只能是 sc 或 tc")
    if s.restore_dir:
        ws, rd = Path(s.workspace).resolve(), Path(s.restore_dir).resolve()
        if rd == ws or ws in rd.parents:
            raise ValueError("還原結果不能放在工作區裡面，否則智能體能讀到還原出來的真數據")
    d = asdict(s)
    d["enabled"] = sorted(s.enabled)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, _file())
