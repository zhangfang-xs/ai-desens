import ctypes
import threading
import time

import pytest

from desens import winui
from test_server import call, srv  # noqa: F401 — 夾具


def test_pick_api_uses_picker(srv):  # noqa: F811
    seen = []

    def picker(save, title, filters, default_name=""):
        seen.append((save, title, filters, default_name))
        return r"D:\x.bak"
    srv.app.picker = picker
    st, r = call(srv, "POST", "/api/pick", {"purpose": "backup_export"})
    assert st == 200 and r == {"path": r"D:\x.bak"}
    save, title, filters, name = seen[0]
    assert save is True and name.startswith("AI脫敏助手-對照表備份-") and name.endswith(".bak")
    call(srv, "POST", "/api/pick", {"purpose": "backup_import"})
    assert seen[1][0] is False
    call(srv, "POST", "/api/pick", {"purpose": "list_import"})
    assert seen[2][0] is False and any("xlsx" in f[1] for f in seen[2][2])


def test_pick_bad_purpose(srv):  # noqa: F811
    assert call(srv, "POST", "/api/pick", {"purpose": "x"})[0] == 400


def test_pick_one_at_a_time(srv):  # noqa: F811
    go, entered = threading.Event(), threading.Event()

    def picker(save, title, filters, default_name=""):
        entered.set()
        go.wait(10)
        return ""
    srv.app.picker = picker
    first = threading.Thread(target=call, args=(srv, "POST", "/api/pick", {"purpose": "backup_import"}))
    first.start()
    assert entered.wait(10)
    try:
        assert call(srv, "POST", "/api/pick", {"purpose": "backup_import"})[0] == 409
    finally:
        go.set()
        first.join(10)
    assert call(srv, "POST", "/api/pick", {"purpose": "backup_import"})[0] == 200


@pytest.mark.slow
def test_real_open_dialog(tmp_path):
    f = tmp_path / "選我.bak"
    f.write_bytes(b"x")
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("p", winui.pick_file(
        False, "測試選擇", [("備份文件", "*.bak")])), daemon=True)
    t.start()
    u32 = ctypes.windll.user32
    u32.FindWindowW.restype = ctypes.c_void_p
    hwnd = None
    end = time.time() + 20
    while time.time() < end and not hwnd:
        hwnd = u32.FindWindowW("#32770", "測試選擇")
        time.sleep(0.2)
    assert hwnd, "對話框沒有出來"
    owner = ctypes.windll.user32.GetWindow(ctypes.c_void_p(hwnd), 4)        # GW_OWNER
    assert owner and u32.GetWindowLongW(ctypes.c_void_p(owner), -20) & 0x8   # 主窗口置頂：對話框在瀏覽器上面
    end = time.time() + 30                       # 電腦忙時對話框要一會才準備好：重試到它關掉
    while t.is_alive() and time.time() < end:
        time.sleep(0.5)
        u32.SetDlgItemTextW(ctypes.c_void_p(hwnd), 0x47C, str(f))
        u32.PostMessageW(ctypes.c_void_p(hwnd), 0x0111, 1, 0)                # WM_COMMAND IDOK
        t.join(2)
    assert out.get("p") == str(f)
