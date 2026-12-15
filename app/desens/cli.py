"""命令行入口：右鍵菜單、桌面圖標、「發送到」都調用這裡。

    pythonw -m desens mask <文件或文件夾...>
    pythonw -m desens restore <文件或文件夾...>
    pythonw -m desens ui
    pythonw -m desens serve            （內部用：常駐服務）
    python  -m desens install | uninstall [--remove-data]
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from .paths import app_data_dir

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DETACHED = 0x00000008 | 0x00000200 | 0x08000000   # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW


def _message(text: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, "AI 脫敏助手", 0x40)
    except Exception:  # noqa: BLE001
        print(text)


def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def _run_file() -> Path:
    return app_data_dir() / "run" / "server.json"


def _status(info: dict) -> bool:
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/api/status",
                                 headers={"X-Desens-Token": info["token"]})
    try:
        with _OPENER.open(req, timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def _read_info() -> dict | None:
    try:
        return json.loads(_run_file().read_text("utf-8"))
    except (OSError, ValueError):
        return None


def ensure_server(timeout: float = 10) -> dict:
    info = _read_info()
    if info and _status(info):
        return info
    lock = app_data_dir() / "run" / "spawn.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    spawned = False
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        spawned = True
    except FileExistsError:
        if time.time() - lock.stat().st_mtime > 30:       # 上次拉起失敗留下的舊鎖
            lock.unlink(missing_ok=True)
    if spawned:
        subprocess.Popen([_pythonw(), "-m", "desens", "serve"], creationflags=_DETACHED, close_fds=True,
                         cwd=str(Path(__file__).resolve().parent.parent))
    try:
        end = time.time() + timeout
        while time.time() < end:
            info = _read_info()
            if info and _status(info):
                return info
            time.sleep(0.2)
    finally:
        if spawned:
            lock.unlink(missing_ok=True)
    raise RuntimeError("服務沒有啟動")


def _post(info: dict, path: str, body: dict) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}{path}", method="POST",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"X-Desens-Token": info["token"], "Content-Type": "application/json"})
    with _OPENER.open(req, timeout=10) as r:
        return json.loads(r.read())


def _fix_stdout() -> None:
    """英文版 Windows 上輸出被重定向時默認是 cp1252，打印中文會報錯；改成 UTF-8。pythonw 下沒有 stdout。"""
    for s in (sys.stdout, sys.stderr):
        if s is None or not hasattr(s, "reconfigure"):
            continue
        try:
            if not s.isatty():
                s.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _fix_stdout()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "serve":
        from .server import serve
        serve()
        return 0
    if cmd in ("install", "uninstall"):
        from . import install
        root = Path(__file__).resolve().parents[2]
        if cmd == "install":
            steps = install.install(root)
        else:
            remove = "--remove-data" in rest
            if "--ask" in rest:
                ans = input("要不要連「代號對照表」一起刪除？刪除後，以前交給 AI 的結果就再也還原不了。\n"
                            "輸入 YES 刪除；直接按回車保留：").strip()
                remove = ans == "YES"
            steps = install.uninstall(root, remove_data=remove)
        for s in steps:
            print(s)
        return 0
    if cmd in ("mask", "restore"):
        if not rest:
            _message("沒有收到文件。請在文件上右鍵，或把文件拖到桌面圖標上。")
            return 2
        paths = [str(Path(p).resolve()) for p in rest]
        try:
            info = ensure_server()
            _post(info, "/api/jobs", {"action": cmd, "paths": paths})
        except Exception:  # noqa: BLE001
            _message("AI 脫敏助手的後台服務沒能啟動，請稍後再試；如果一直這樣，請重新運行「安裝.cmd」。")
            return 1
        return 0
    if cmd == "ui":
        try:
            info = ensure_server()
        except Exception:  # noqa: BLE001
            _message("AI 脫敏助手的後台服務沒能啟動，請稍後再試。")
            return 1
        os.startfile(f"http://127.0.0.1:{info['port']}/?t={info['token']}#/home")  # noqa: S606
        return 0
    print(__doc__)
    return 2
