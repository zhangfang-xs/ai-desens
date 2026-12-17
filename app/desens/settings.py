"""非敏感設置（不含任何名字和號碼），明文 JSON。"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import hotkeys
from .paths import app_data_dir, default_workspace, synced_folder_name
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
    backup_at: str = ""                  # 上次導出備份的時間
    backup_ref_at: str = ""              # 備份提醒的起點：上次導出備份，或第一次用 1.3.0 的時候
    backup_ref_count: int = -1           # 起點時對照表裡的代號條數
    backup_mirror: str = ""              # 「另存一份自動備份到」（U 盤、另一個盤）；空＝不另存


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


REMIND_DAYS, REMIND_ADDED = 30, 200


def backup_due(s: Settings, count: int, now: datetime) -> dict | None:
    """要不要提醒備份：距起點超過 30 天且期間新增過代號，或起點以來新增代號超過 200 條。"""
    if not s.backup_ref_at or s.backup_ref_count < 0:
        return None
    try:
        days = (now - datetime.fromisoformat(s.backup_ref_at)).days
    except ValueError:
        return None
    added = count - s.backup_ref_count
    if (days > REMIND_DAYS and added > 0) or added > REMIND_ADDED:
        return {"days": days, "added": added}
    return None


def check_local_url(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Ollama 地址只能是本機（127.0.0.1 或 localhost）")


def _inside(p: Path, root: Path) -> bool:
    return p == root or root in p.parents or p in root.parents


def check_mirror(s: Settings) -> None:
    """設置「另存一份自動備份到」時檢查位置（只在改這一項時查；平時 U 盤拔著不影響保存設置）。"""
    m = Path(s.backup_mirror)
    if not m.is_absolute():
        raise ValueError("「另存一份自動備份到」要寫完整路徑，例如 E:\\脫敏備份")
    m = m.resolve()
    ws = Path(s.workspace).resolve()
    rr = Path(s.restore_dir).resolve() if s.restore_dir else ws.parent / "AI脫敏已還原"
    for root, what in ((ws, "脫敏工作區"), (rr, "還原結果文件夾"), (app_data_dir().resolve(), "程序數據文件夾")):
        if _inside(m, root):
            raise ValueError(f"「另存一份自動備份到」不能放在{what}裡面或和它重疊，請選 U 盤或另一個盤")
    synced = synced_folder_name(m)
    if synced:
        raise ValueError(f"「另存一份自動備份到」不能放在「{synced}」同步文件夾裡")
    try:
        m.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ValueError(f"「另存一份自動備份到」這個位置用不了：{e.strerror or e}") from None
    s.backup_mirror = str(m)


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
