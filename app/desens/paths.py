"""數據目錄、工作區默認位置、同步文件夾檢查。"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "AI脫敏助手"

_SYNC_MARKERS = ("OneDrive", "BaiduNetdisk", "百度网盘", "百度網盤", "Dropbox", "Google Drive", "iCloudDrive",
                 "iCloud Drive", "坚果云", "堅果雲", "Nutstore", "WPS云盘", "WPS雲盤", "阿里云盘", "阿里雲盤")


def app_data_dir() -> Path:
    base = os.environ.get("DESENS_HOME")
    p = Path(base) if base else Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_workspace() -> Path:
    return Path.home() / "AI脫敏工作區"


def synced_folder_name(p: Path) -> str | None:
    """路徑在網盤同步文件夾裡時返回網盤名，否則 None。"""
    try:
        rp = Path(p).resolve()
    except OSError:
        rp = Path(p)
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = os.environ.get(var)
        if root:
            try:
                rp.relative_to(Path(root).resolve())
                return "OneDrive"
            except ValueError:
                pass
    for part in rp.parts:
        for mk in _SYNC_MARKERS:
            if mk.lower() in part.lower():
                return "OneDrive" if mk == "OneDrive" else mk
    return None
