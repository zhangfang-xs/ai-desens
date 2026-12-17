import json
import logging
import threading
import time
import urllib.error
import urllib.request

import pytest

from conftest import S
from desens import server, settings

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Srv:
    def __init__(self, httpd, token, app):
        self.httpd, self.token, self.app = httpd, token, app
        self.port = httpd.server_address[1]


def _start(tmp_path, monkeypatch, password=None):
    for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(v, raising=False)
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    settings.save(s)
    if password:
        from desens.vault import Vault
        v = Vault.open()
        v.set_password(password)
        v.save()
    httpd, token = server.make_server(open_results=False)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return Srv(httpd, token, httpd.app)


@pytest.fixture
def srv(tmp_path, monkeypatch):
    s = _start(tmp_path, monkeypatch)
    yield s
    s.httpd.app.stop()
    s.httpd.shutdown()


@pytest.fixture
def srv_locked(tmp_path, monkeypatch):
    s = _start(tmp_path, monkeypatch, password="pw")
    yield s
    s.httpd.app.stop()
    s.httpd.shutdown()


def call(srv, method, path, body=None, token="default", headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Desens-Token", srv.token if token == "default" else token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def wait_job(srv, jid, until=("done",), timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        st, j = call(srv, "GET", f"/api/jobs/{jid}")
        if j["state"] in until:
            return j
        time.sleep(0.2)
    raise TimeoutError(j)


def test_requires_token(srv):
    assert call(srv, "GET", "/api/status", token=None)[0] == 403
    assert call(srv, "GET", "/api/status", token="wrong")[0] == 403
    assert call(srv, "GET", "/api/status")[0] == 200


def test_rejects_foreign_host(srv):
    assert call(srv, "GET", "/api/status", headers={"Host": "evil.com"})[0] == 403


def test_rejects_foreign_origin(srv):
    assert call(srv, "POST", "/api/text/mask", {"text": "x"}, headers={"Origin": "http://evil.com"})[0] == 403


def test_cookie_login(srv):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}/?t={srv.token}")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    with pytest.raises(urllib.error.HTTPError) as e:
        op.open(req, timeout=5)
    assert e.value.code == 302
    assert "HttpOnly" in e.value.headers["Set-Cookie"] and srv.token in e.value.headers["Set-Cookie"]


def test_job_merging(srv, fx):
    ids = [call(srv, "POST", "/api/jobs", {"action": "mask", "paths": [str(fx[n])]})[1]["job_id"]
           for n in ("sample.csv", "sample.txt")]
    done = [wait_job(srv, i) for i in ids]
    assert done[0]["batch_id"] == done[1]["batch_id"]
    st, rep = call(srv, "GET", f"/api/reports/{done[0]['batch_id']}")
    assert st == 200 and len(rep["files"]) == 2


def test_bad_job_rejected(srv):
    assert call(srv, "POST", "/api/jobs", {"action": "delete", "paths": []})[0] == 400


def test_text_mask_restore(srv):
    st, out = call(srv, "POST", "/api/text/mask", {"text": S})
    assert st == 200 and "张三" not in out["text"] and out["replacements"]
    assert call(srv, "POST", "/api/text/restore", {"text": out["text"]})[1]["text"] == S


def test_lookup_both_ways(srv):
    call(srv, "POST", "/api/text/mask", {"text": S})
    code = call(srv, "GET", "/api/lookup?q=" + urllib.request.quote("张三"))[1][0]["code"]
    assert call(srv, "GET", "/api/lookup?q=" + urllib.request.quote(code))[1][0]["original"] == "张三"


def test_lists_and_settings(srv):
    assert call(srv, "POST", "/api/lists/names", {"category": "company", "names": ["宏达"]})[0] == 200
    assert call(srv, "GET", "/api/lists")[1]["names"]["company"] == ["宏达"]
    assert call(srv, "POST", "/api/lists/allow", {"word": "某某局"})[0] == 200
    assert "某某局" in call(srv, "GET", "/api/lists")[1]["allow"]
    st, s = call(srv, "PATCH", "/api/settings", {"label_style": "tc"})
    assert st == 200 and s["label_style"] == "tc"
    assert call(srv, "PATCH", "/api/settings", {"ollama_url": "http://8.8.8.8:1"})[0] == 400


def test_import_column(srv, tmp_path):
    f = tmp_path / "名单.csv"
    f.write_text("序号,客户名称\n1,甲乙贸易有限公司\n2,丙丁商行\n", "utf-8")
    st, r = call(srv, "POST", "/api/lists/import", {"path": str(f), "column": "客户名称", "category": "company"})
    assert st == 200 and r["added"] == 2


def test_password_and_backup(srv, tmp_path):
    call(srv, "POST", "/api/text/mask", {"text": S})
    assert call(srv, "POST", "/api/backup/export", {"path": str(tmp_path / "b.bak"), "password": "x"})[0] == 200
    assert call(srv, "POST", "/api/password", {"old": None, "new": "pw2"})[0] == 200
    assert call(srv, "GET", "/api/status")[1]["has_password"] is True
    assert call(srv, "POST", "/api/password", {"old": "bad", "new": None})[0] == 403


def test_locked_vault_job_waits(srv_locked, fx):
    assert call(srv_locked, "GET", "/api/status")[1]["locked"] is True
    assert call(srv_locked, "POST", "/api/text/mask", {"text": "x"})[0] == 423
    jid = call(srv_locked, "POST", "/api/jobs", {"action": "mask", "paths": [str(fx["sample.txt"])]})[1]["job_id"]
    wait_job(srv_locked, jid, until=("locked",))
    assert call(srv_locked, "POST", "/api/unlock", {"password": "bad"})[0] == 403
    assert call(srv_locked, "POST", "/api/unlock", {"password": "pw"})[0] == 200
    assert wait_job(srv_locked, jid)["batch_id"]


def test_idle_exit(tmp_path, monkeypatch):
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    s.idle_minutes = 1 / 60          # 1 秒
    settings.save(s)
    t = threading.Thread(target=server.serve, kwargs={"open_results": False}, daemon=True)
    t.start()
    t.join(timeout=15)
    assert not t.is_alive()


def test_logs_have_no_originals(srv, fx, caplog):
    caplog.set_level(logging.DEBUG, logger="desens")
    jid = call(srv, "POST", "/api/jobs", {"action": "mask", "paths": [str(fx["sample.csv"])]})[1]["job_id"]
    wait_job(srv, jid)
    call(srv, "POST", "/api/text/mask", {"text": S})
    assert caplog.text and "张三" not in caplog.text and "13800138000" not in caplog.text


def test_lists_show_learned_names(srv):
    call(srv, "POST", "/api/text/mask", {"text": "联系人：王建军"})
    assert call(srv, "GET", "/api/lists")[1]["learned"]["person"] == ["王建军"]
    assert call(srv, "DELETE", "/api/lists/names", {"category": "person", "name": "王建军"})[0] == 200
    assert "person" not in call(srv, "GET", "/api/lists")[1]["learned"]


def test_settings_restore_dir(srv, tmp_path):
    s = call(srv, "GET", "/api/settings")[1]
    assert s["restore_dir"] == "" and s["restore_root"].endswith("AI脫敏已還原")
    assert call(srv, "PATCH", "/api/settings", {"restore_dir": str(tmp_path / "ws" / "x")})[0] == 400
    st, s = call(srv, "PATCH", "/api/settings", {"restore_dir": str(tmp_path / "out")})
    assert st == 200 and s["restore_root"] == str(tmp_path / "out")


def test_server_patch_hotkey_rewrites(srv, monkeypatch):
    from desens import install
    calls = []
    monkeypatch.setattr(install, "apply_hotkeys", lambda m, r, programs=None: calls.append((m, r)) or True)
    st, s = call(srv, "PATCH", "/api/settings", {"hotkey_mask": "ctrl+shift+m"})
    assert st == 200 and s["hotkey_mask"] == "Ctrl+Shift+M" and calls == [("Ctrl+Shift+M", "Ctrl+Alt+R")]
    assert call(srv, "PATCH", "/api/settings", {"hotkey_mask": "Ctrl+M"})[0] == 400
    call(srv, "PATCH", "/api/settings", {"label_style": "tc"})
    assert len(calls) == 1                  # 沒改快捷鍵就不重寫快捷方式
