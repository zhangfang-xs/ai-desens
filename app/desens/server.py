"""本機服務：只聽 127.0.0.1；右鍵/拖拽交來的作業在這裡合併成批次、單線程處理；同時提供小窗口頁面和接口。"""
from __future__ import annotations

import ctypes
import http.cookies
import json
import logging
import logging.handlers
import os
import queue
import secrets
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, batch, importer, settings as settings_mod
from .masker import MaskSession, RestoreSession
from .paths import app_data_dir, synced_folder_name
from .types import ALL_CATEGORIES
from .vault import BackupConflict, Vault, VaultLocked, WrongPassword

log = logging.getLogger("desens")
STATIC = Path(__file__).with_name("static")
MERGE_WINDOW = 1.5
_MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png"}


class ApiError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status, self.msg = status, msg


def _notify(text: str) -> None:
    """彈一個提示框（不阻塞後台線程）。自動化測試時不彈。"""
    if os.environ.get("DESENS_NO_OPEN"):
        return
    threading.Thread(target=lambda: ctypes.windll.user32.MessageBoxW(None, text, "AI 脫敏助手", 0x30),
                     daemon=True).start()


def _open(target: str) -> None:
    try:
        os.startfile(target)  # noqa: S606 — 打開文件夾或本機網頁
    except OSError:
        pass


class App:
    def __init__(self, open_results: bool = True):
        self.open_results = open_results and not os.environ.get("DESENS_NO_OPEN")   # 自動化測試時不彈窗
        self.token = secrets.token_urlsafe(24)
        self.port = 0
        self.settings = settings_mod.load()
        self.lock = threading.RLock()
        self.vault: Vault | None = None
        try:
            self.vault = Vault.open()
        except VaultLocked:
            self.vault = None
        self._apply_mirror()
        self.backup_snoozed = False          # 首頁備份提醒按了「知道了」：這次運行裡不再提醒
        self._backup_reference()
        self.jobs: dict[str, dict] = {}
        self.q: "queue.Queue[str]" = queue.Queue()
        self.unlocked = threading.Event()
        if self.vault is not None:
            self.unlocked.set()
        self.last_activity = time.time()
        self.unlocked_at = time.time()
        self.busy = False
        self._stop = threading.Event()
        self.picker = None                   # 測試時換成假的；None＝真的 Windows 對話框
        self._picking = threading.Lock()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    # ---------- 基本 ----------
    @property
    def locked(self) -> bool:
        return self.vault is None

    def url(self, frag: str = "home") -> str:
        return f"http://127.0.0.1:{self.port}/?t={self.token}#/{frag}"

    def touch(self) -> None:
        self.last_activity = time.time()

    def _apply_mirror(self) -> None:
        if self.vault is not None:
            self.vault.mirror_dir = Path(self.settings.backup_mirror) if self.settings.backup_mirror else None

    def _backup_reference(self) -> None:
        """第一次用帶備份提醒的版本時，從現在開始算。"""
        if self.vault is None or self.settings.backup_ref_at:
            return
        s = settings_mod.load()
        s.backup_ref_at = datetime.now().isoformat(timespec="seconds")
        s.backup_ref_count = self.vault.entry_count()
        try:
            settings_mod.save(s)
        except (OSError, ValueError):
            return
        self.settings = s

    def backup_exported(self) -> None:
        s = settings_mod.load()
        s.backup_at = s.backup_ref_at = datetime.now().isoformat(timespec="seconds")
        s.backup_ref_count = self.need_vault().entry_count()
        s.backup_reminded = True
        self._save_settings(s)

    def backup_imported(self, added: int) -> None:
        """從備份恢復進來的代號本來就在那份備份裡，不算「新加了沒備份的」。"""
        s = settings_mod.load()
        if s.backup_ref_count >= 0 and added > 0:
            s.backup_ref_count += added
            self._save_settings(s)

    def _save_settings(self, s) -> None:
        try:
            settings_mod.save(s)
        except (OSError, ValueError):
            log.warning("save settings failed")
            return
        self.settings = s

    def _locked(self):
        """文字脫敏/還原：後台正在處理一批文件時不要一直等，直接告訴用戶。"""
        app = self

        class _Ctx:
            def __enter__(self):
                if not app.lock.acquire(timeout=8):
                    raise ApiError(409, "後台正在處理文件，等處理完再試")

            def __exit__(self, *a):
                app.lock.release()
        return _Ctx()

    def need_vault(self) -> Vault:
        if self.vault is None:
            raise ApiError(423, "對照表設了啟動密碼，請先在小窗口裡輸入密碼")
        return self.vault

    def stop(self) -> None:
        self._stop.set()
        self.q.put("")

    def unlock(self, password: str) -> None:
        with self.lock:
            if self.vault is not None:
                return
            try:
                self.vault = Vault.open(password=password)
            except WrongPassword:
                raise ApiError(403, "密碼不對") from None
            self.unlocked.set()
            self.unlocked_at = time.time()
            self._apply_mirror()
            log.info("vault unlocked")
        self._backup_reference()

    def check_relock(self, now: float | None = None) -> None:
        """設了啟動密碼時，解鎖後最多保持 relock_minutes 分鐘（不管有沒有在用），到時重新上鎖。"""
        now = time.time() if now is None else now
        with self.lock:
            if (self.vault is not None and self.vault.has_password and not self.busy
                    and now - self.unlocked_at > self.settings.relock_minutes * 60):
                self.vault = None
                self.unlocked.clear()
                log.info("vault relocked")

    # ---------- 作業 ----------
    def submit(self, action: str, paths: list[str]) -> str:
        if action not in ("mask", "restore") or not isinstance(paths, list) or not paths:
            raise ApiError(400, "作業參數不對")
        jid = uuid.uuid4().hex[:12]
        self.jobs[jid] = {"id": jid, "action": action, "paths": [str(p) for p in paths], "state": "waiting",
                          "batch_id": None, "t": time.time()}
        self.q.put(jid)
        self.touch()
        return jid

    def _work(self) -> None:
        while not self._stop.is_set():
            jid = self.q.get()
            if not jid or self._stop.is_set():
                continue
            first = self.jobs[jid]
            group = [first]
            # 從現在開始等：前一個批次跑的時候排隊的作業也能合成一批；每來一個新的再等一會（最多 10 秒）
            began = time.time()
            deadline = began + MERGE_WINDOW
            pending: list[str] = []
            while True:
                left = min(deadline, began + 10) - time.time()
                if left <= 0:
                    break
                try:
                    nj = self.q.get(timeout=left)
                except queue.Empty:
                    break
                if not nj:
                    continue
                if self.jobs[nj]["action"] == first["action"]:
                    group.append(self.jobs[nj])
                    deadline = time.time() + MERGE_WINDOW
                else:
                    pending.append(nj)
            for p in pending:
                self.q.put(p)
            self._run(group)

    def _run(self, group: list[dict]) -> None:
        if self.vault is None:
            for j in group:
                j["state"] = "locked"
            if self.open_results:
                _open(self.url("unlock"))
            while not self.unlocked.wait(timeout=1):
                if self._stop.is_set():
                    return
        for j in group:
            j["state"] = "running"
        self.busy = True
        paths = [Path(p) for j in group for p in j["paths"]]
        try:
            with self.lock:
                fn = batch.mask_paths if group[0]["action"] == "mask" else batch.restore_paths
                rep = fn(paths, self.vault, self.settings, datetime.now())
            for j in group:
                j["state"], j["batch_id"] = "done", rep.batch_id
            if self.open_results:
                _open(rep.out_dir)
                if group[0]["action"] == "mask" or rep.unknown_codes or any(f.result.status != "ok" for f in rep.files):
                    _open(self.url(f"report/{rep.batch_id}"))
        except Exception as e:  # noqa: BLE001
            log.error("batch failed: %s", type(e).__name__)
            _notify(("脫敏" if group[0]["action"] == "mask" else "還原") +
                    f"沒有完成（{type(e).__name__}）。請稍後再試；如果一直這樣，請打開桌面上的「AI 脫敏助手」看看設置。")
            for j in group:
                j["state"] = "failed"
        finally:
            self.busy = False
            self.touch()

    # ---------- 接口 ----------
    def status(self) -> dict:
        ws = Path(self.settings.workspace)
        return {"version": __version__, "locked": self.locked, "busy": self.busy,
                "idle_seconds": round(time.time() - self.last_activity),
                "has_password": bool(self.vault and self.vault.has_password),
                "tips_seen": self.settings.tips_seen, "backup_reminded": self.settings.backup_reminded,
                "hotkey_mask": self.settings.hotkey_mask, "hotkey_restore": self.settings.hotkey_restore,
                "backup_at": self.settings.backup_at,
                "mirror_error": self.vault.mirror_error if self.vault else None,
                "backup_due": None if (self.vault is None or self.backup_snoozed) else
                settings_mod.backup_due(self.settings, self.vault.entry_count(), datetime.now()),
                "workspace": str(ws), "synced": synced_folder_name(ws),
                "restore_root": str(batch.restore_root(self.settings))}

    def settings_dict(self) -> dict:
        d = asdict(self.settings)
        d["enabled"] = sorted(self.settings.enabled)
        d["synced"] = synced_folder_name(Path(self.settings.workspace))
        root = batch.restore_root(self.settings)
        d["restore_root"] = str(root)
        d["restore_synced"] = synced_folder_name(root)
        d["categories"] = list(ALL_CATEGORIES[:-1])
        return d

    def patch_settings(self, body: dict) -> dict:
        allowed = {"enabled", "label_style", "workspace", "restore_dir", "mask_dates", "ollama_enabled", "ollama_url",
                   "ollama_model", "idle_minutes", "header_keywords", "tips_seen", "backup_reminded",
                   "hotkey_mask", "hotkey_restore", "backup_mirror"}
        s = settings_mod.load()
        old_keys = (s.hotkey_mask, s.hotkey_restore)
        old_mirror = s.backup_mirror
        for k, v in body.items():
            if k not in allowed:
                raise ApiError(400, f"不能改 {k}")
            setattr(s, k, set(v) if k == "enabled" else v)
        try:
            if s.backup_mirror and s.backup_mirror != old_mirror:
                settings_mod.check_mirror(s)
            settings_mod.save(s)
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        self.settings = s
        self._apply_mirror()
        if (s.hotkey_mask, s.hotkey_restore) != old_keys:
            from . import install
            try:
                install.apply_hotkeys(s.hotkey_mask, s.hotkey_restore)
            except OSError:
                log.warning("rewrite hotkey shortcuts failed")
                raise ApiError(500, "快捷鍵已保存，但開始菜單裡的快捷方式沒能更新，請重新運行「安裝.cmd」") from None
        return self.settings_dict()

    _PICK = {
        "backup_export": (True, "把備份保存到", [("脫敏助手備份", "*.bak")]),
        "backup_import": (False, "選擇備份文件", [("脫敏助手備份", "*.bak;*.dat")]),
        "list_import": (False, "選擇名單表格", [("表格", "*.xlsx;*.xls;*.csv")]),
    }

    def pick(self, purpose: str) -> str:
        if purpose not in self._PICK:
            raise ApiError(400, "參數不對")
        save, title, filters = self._PICK[purpose]
        name = f"AI脫敏助手-對照表備份-{datetime.now():%Y%m%d}.bak" if purpose == "backup_export" else ""
        if not self._picking.acquire(blocking=False):
            raise ApiError(409, "已經打開了一個選擇窗口，請先在那個窗口裡選好或取消")
        try:
            if self.picker is not None:
                return self.picker(save, title, filters, name)
            from . import winui
            return winui.pick_file(save, title, filters, name)
        finally:
            self._picking.release()

    def text_mask(self, text: str) -> dict:
        v = self.need_vault()
        with self._locked():
            m = MaskSession(v, batch.build_context(v, self.settings), self.settings.label_style)
            out = m.text(text or "", "粘貼的文字")
            v.save()
        log.info("text mask: %d replacements", len(m.replacements()))
        return {"text": out, "replacements": [
            {"original": r.original, "code": r.code, "category": r.category, "sure": r.sure, "count": r.count}
            for r in m.replacements()], "code_like": bool(m.code_like_in_source)}

    def text_restore(self, text: str) -> dict:
        r = RestoreSession(self.need_vault())
        with self._locked():
            out = r.text(text or "", "粘貼的文字")
        return {"text": out, "count": r.count, "unknown": sorted(r.unknown)}


def report_dict(r: batch.BatchReport) -> dict:
    return batch._to_dict(r)


class Handler(BaseHTTPRequestHandler):
    server_version = "AIDesens"
    app: App

    def log_message(self, *a) -> None:      # 不把網址（可能含查詢文字）寫進日誌
        pass

    # ---------- 安全檢查 ----------
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in (f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}")

    def _origin_ok(self) -> bool:
        o = self.headers.get("Origin")
        return o is None or o in (f"http://127.0.0.1:{self.app.port}", f"http://localhost:{self.app.port}")

    def _token_ok(self) -> bool:
        if secrets.compare_digest(self.headers.get("X-Desens-Token", ""), self.app.token):
            return True
        c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return "desens" in c and secrets.compare_digest(c["desens"].value, self.app.token)

    # ---------- 輸出 ----------
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20_000_000:
            raise ApiError(413, "內容太大")
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise ApiError(400, "請求格式不對") from None
        if not isinstance(d, dict):
            raise ApiError(400, "請求格式不對")
        return d

    # ---------- 路由 ----------
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        app = self.app
        if not self._host_ok():
            return self._json(403, {"error": "forbidden"})
        u = urlparse(self.path)
        try:
            if method == "GET" and u.path in ("/", "/index.html"):
                q = parse_qs(u.query)
                t = (q.get("t") or [""])[0]
                if t and secrets.compare_digest(t, app.token):
                    return self._send(302, b"", "text/plain", {
                        "Location": "/", "Set-Cookie": f"desens={app.token}; HttpOnly; SameSite=Strict; Path=/"})
                if not self._token_ok():
                    return self._send(403, "請從右鍵菜單或桌面圖標「AI 脫敏助手」打開。".encode("utf-8"),
                                      "text/plain; charset=utf-8")
                return self._static("index.html")
            if method == "GET" and u.path.startswith("/static/"):
                return self._static(u.path[len("/static/"):])
            if not u.path.startswith("/api/"):
                return self._json(404, {"error": "not found"})
            if not self._token_ok() or (method != "GET" and not self._origin_ok()):
                return self._json(403, {"error": "forbidden"})
            app.touch()
            self._json(200, self._api(method, u.path[5:], parse_qs(u.query)))
        except ApiError as e:
            self._json(e.status, {"error": e.msg})
        except (ValueError, FileNotFoundError, KeyError) as e:
            self._json(400, {"error": str(e) if isinstance(e, ValueError) else "找不到"})
        except Exception as e:  # noqa: BLE001
            log.error("api error: %s", type(e).__name__)
            self._json(500, {"error": "內部錯誤"})

    def _static(self, name: str) -> None:
        p = (STATIC / name).resolve()
        if STATIC.resolve() not in p.parents or not p.is_file():
            return self._json(404, {"error": "not found"})
        self._send(200, p.read_bytes(), _MIME.get(p.suffix, "application/octet-stream"))

    def _api(self, method: str, path: str, q: dict):  # noqa: C901 — 路由表
        app = self.app
        parts = path.strip("/").split("/")
        body = self._body() if method in ("POST", "PATCH", "DELETE") else {}
        if path == "status":
            return app.status()
        if path == "unlock" and method == "POST":
            app.unlock(body.get("password") or "")
            return {"ok": True}
        if path == "jobs" and method == "POST":
            return {"job_id": app.submit(body.get("action"), body.get("paths"))}
        if parts[0] == "jobs" and len(parts) == 2:
            j = app.jobs.get(parts[1])
            if not j:
                raise ApiError(404, "沒有這個作業")
            return {k: j[k] for k in ("id", "action", "state", "batch_id")}
        if path == "reports":
            app.need_vault()
            return batch.list_reports(vault=app.vault)
        if parts[0] == "reports" and len(parts) == 2:
            app.need_vault()
            return report_dict(batch.load_report(parts[1], app.vault))
        if parts[0] == "reports" and len(parts) == 3 and parts[2] == "regenerate" and method == "POST":
            v = app.need_vault()
            with app.lock:
                rep = batch.regenerate(parts[1], body.get("uncheck") or [],
                                       [tuple(x) for x in body.get("add") or []], v, app.settings)
            return report_dict(rep)
        if path == "open" and method == "POST":
            if body.get("batch_id"):
                target = batch.load_report(body["batch_id"], app.need_vault()).out_dir     # 只能打開報告裡記下的文件夾
            elif body.get("what") == "workspace":
                target = app.settings.workspace
            else:
                raise ApiError(400, "參數不對")
            if Path(target).exists():
                _open(target)
            return {"ok": True}
        if path == "pick" and method == "POST":
            return {"path": app.pick(body.get("purpose") or "")}
        if path == "text/mask" and method == "POST":
            return app.text_mask(body.get("text", ""))
        if path == "text/restore" and method == "POST":
            return app.text_restore(body.get("text", ""))
        if path == "lookup":
            v = app.need_vault()
            return [{"category": c, "original": o, "code": code}
                    for c, o, code in v.lookup((q.get("q") or [""])[0], app.settings.label_style)]
        if path == "lists":
            v = app.need_vault()
            return {"names": v.names(), "learned": v.learned_names(), "allow": v.allow_display()}
        if path == "lists/names":
            v = app.need_vault()
            with app.lock:
                if method == "POST":
                    n = v.add_names(body["category"], body.get("names") or [])
                elif method == "DELETE":
                    v.remove_name(body["category"], body["name"])
                    n = 0
                else:
                    raise ApiError(405, "不支持")
                v.save()
            return {"added": n}
        if path == "lists/allow":
            v = app.need_vault()
            with app.lock:
                if method == "POST":
                    v.add_allow(body["word"])
                elif method == "DELETE":
                    v.remove_allow(body["word"])
                else:
                    raise ApiError(405, "不支持")
                v.save()
            return {"ok": True}
        if path == "lists/import" and method == "POST":
            v = app.need_vault()
            values = importer.read_column(Path(body["path"]), body["column"], body.get("sheet") or None)
            with app.lock:
                n = v.add_names(body["category"], values)
                v.save()
            log.info("import list: %d added", n)
            return {"added": n, "read": len(values)}
        if path == "settings":
            if method == "GET":
                return app.settings_dict()
            if method == "PATCH":
                return app.patch_settings(body)
        if path == "password" and method == "POST":
            v = app.need_vault()
            try:
                with app.lock:
                    batch.change_password(v, body.get("old"), body.get("new") or None)
            except WrongPassword:
                raise ApiError(403, "原密碼不對") from None
            app.unlocked_at = time.time()
            return {"ok": True, "has_password": v.has_password}
        if path == "backup/export" and method == "POST":
            v = app.need_vault()
            v.export_backup(Path(body["path"]), body.get("password") or "")
            app.backup_exported()
            return {"ok": True}
        if path == "backup/snooze" and method == "POST":
            app.backup_snoozed = True
            return {"ok": True}
        if path == "backup/import" and method == "POST":
            v = app.need_vault()
            before = v.entry_count()
            try:
                with app.lock:
                    changed = v.import_backup(Path(body["path"]), body.get("password") or "",
                                              mode="replace" if body.get("mode") == "replace" else "merge")
                    v.save()
            except WrongPassword:
                raise ApiError(403, "備份密碼不對") from None
            except BackupConflict as e:
                return {"ok": False, "conflicts": [list(x) for x in e.conflicts]}
            app.backup_imported(v.entry_count() - before)
            return {"ok": True, "changed": [list(x) for x in changed]}
        raise ApiError(404, "沒有這個接口")


def make_server(open_results: bool = True, host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    app = App(open_results)
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    app.port = httpd.server_address[1]
    httpd.app = app  # type: ignore[attr-defined]
    return httpd, app.token


def _setup_logging() -> None:
    d = app_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(d / "desens.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def _single_instance() -> object | None:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    h = k32.CreateMutexW(None, False, "Local\\AIDesensServer_" + str(app_data_dir()).replace("\\", "/"))
    if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
        return None
    return h


def run_file() -> Path:
    d = app_data_dir() / "run"
    d.mkdir(parents=True, exist_ok=True)
    return d / "server.json"


def serve(host: str = "127.0.0.1", port: int = 0, open_results: bool = True) -> None:
    mutex = _single_instance()
    if mutex is None:
        return
    _setup_logging()
    httpd, token = make_server(open_results, host, port)
    app: App = httpd.app  # type: ignore[attr-defined]
    rf = run_file()
    tmp = rf.with_suffix(".tmp")
    tmp.write_text(json.dumps({"port": app.port, "token": token, "pid": os.getpid(), "version": __version__}), "utf-8")
    os.replace(tmp, rf)
    log.info("server started v%s", __version__)
    try:
        batch.migrate_restored(app.settings)      # 舊版放在工作區裡的「已還原」搬出去
    except OSError:
        log.warning("migrate restored failed")

    def watchdog() -> None:
        while True:
            time.sleep(0.5)
            app.check_relock()
            idle = time.time() - app.last_activity
            if not app.busy and app.q.empty() and idle > app.settings.idle_minutes * 60:
                break
        httpd.shutdown()

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        httpd.serve_forever(poll_interval=0.3)
    finally:
        app.stop()
        httpd.server_close()
        try:
            if json.loads(rf.read_text("utf-8")).get("pid") == os.getpid():
                rf.unlink()
        except (OSError, ValueError):
            pass
        log.info("server stopped")
        if mutex:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(mutex))
