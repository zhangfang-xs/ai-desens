import re
import urllib.request

from test_server import OPENER, call, srv, wait_job  # noqa: F401
from desens.server import STATIC


def _get(srv, path):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", headers={"X-Desens-Token": srv.token})
    with OPENER.open(req, timeout=10) as r:
        return r.status, r.headers.get("Content-Type"), r.read().decode("utf-8")


def test_static_files_served(srv):
    for name, ctype in (("app.js", "javascript"), ("app.css", "css")):
        st, ct, body = _get(srv, f"/static/{name}")
        assert st == 200 and ctype in ct and body
    st, ct, body = _get(srv, "/")
    assert st == 200 and "text/html" in ct and "app.js" in body


def test_static_path_traversal_blocked(srv):
    assert call(srv, "GET", "/static/../server.py")[0] == 404


def test_no_external_urls():
    for f in STATIC.iterdir():
        text = f.read_text("utf-8")
        assert not [u for u in re.findall(r"https?://[^\s'\"<>)]+", text) if "127.0.0.1" not in u], f.name


def test_pages_present():
    text = "".join(f.read_text("utf-8") for f in STATIC.iterdir())
    for word in ("這次換了什麼", "查代號", "文字脫敏", "文字還原", "名單", "白名單", "設置", "備份", "重新生成",
                 "對話框裡打的字不會被脫敏", "只在脫敏工作區裡", "啟動密碼"):
        assert word in text, word


def test_no_inline_script():
    html = (STATIC / "index.html").read_text("utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)


def test_open_batch_folder(srv, fx, monkeypatch):
    from desens import server
    opened = []
    monkeypatch.setattr(server, "_open", lambda t: opened.append(t))
    jid = call(srv, "POST", "/api/jobs", {"action": "mask", "paths": [str(fx["sample.txt"])]})[1]["job_id"]
    bid = wait_job(srv, jid)["batch_id"]
    assert call(srv, "POST", "/api/open", {"batch_id": bid})[0] == 200
    assert opened and opened[-1].endswith(bid)
    assert call(srv, "POST", "/api/open", {"batch_id": "../../x"})[0] == 400


def test_app_js_syntax():
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
    if not __import__("os").path.exists(node):
        pytest.skip("沒有 node")
    r = subprocess.run([node, "--check", str(STATIC / "app.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_static_mentions_hotkeys():
    js = (STATIC / "app.js").read_text("utf-8")
    assert "hotkey_mask" in js and "hotkey_restore" in js and "剪貼板" in js


def test_static_has_pick_buttons():
    js = (STATIC / "app.js").read_text("utf-8")
    for purpose in ("backup_export", "backup_import", "list_import"):
        assert f'pickBtn(' in js and f'"{purpose}"' in js


def test_static_mirror_setting():
    js = (STATIC / "app.js").read_text("utf-8")
    assert "backup_mirror" in js and "mirror_error" in js and "只能在這台電腦" in js
