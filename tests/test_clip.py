import os
import time

import pytest

from desens import cli, winui
from test_server import call, srv  # noqa: F401 — 夾具


class Board:
    def __init__(self, text):
        self.text, self.put_calls, self.said = text, [], []

    def get(self):
        if isinstance(self.text, Exception):
            raise self.text
        return self.text

    def put(self, t):
        self.put_calls.append(t)
        self.text = t

    def say(self, t, ms=2000):
        self.said.append(t)


def _post(srv):
    def post(path, body):
        return call(srv, "POST", path, body)
    return post


def run(srv, b, action):
    return cli.clip(action, get=b.get, put=b.put, say=b.say, post=_post(srv))


def test_clip_mask_message(srv):  # noqa: F811
    b = Board("张三的手机13800138000")
    msg = run(srv, b, "mask")
    assert "13800138000" not in b.text and "[" in b.text
    assert msg.startswith("已脫敏，換了") and msg.endswith("可以粘貼了") and b.said == [msg]


def test_clip_restore_roundtrip(srv):  # noqa: F811
    b = Board("联系人：张三，手机13800138000")
    assert run(srv, b, "mask").startswith("已脫敏，換了 2 處")
    msg = run(srv, b, "restore")
    assert b.text == "联系人：张三，手机13800138000"
    assert msg == "已還原 2 處，可以粘貼了"


def test_clip_unknown_code(srv):  # noqa: F811
    b = Board("见[人名_999]")
    msg = run(srv, b, "restore")
    assert "1 個代號認不出" in msg


def test_clip_nothing_to_do(srv):  # noqa: F811
    b = Board("今天天气不错")
    assert run(srv, b, "mask") == "沒有找到要換的內容，剪貼板沒改"
    assert run(srv, b, "restore") == "沒有找到代號，剪貼板沒改"
    assert b.put_calls == []


def test_clip_no_text(srv):  # noqa: F811
    b = Board(None)
    assert run(srv, b, "mask") == "剪貼板裡沒有文字"
    assert b.put_calls == []


def test_clip_busy(srv):  # noqa: F811
    b = Board(winui.ClipboardBusy())
    assert run(srv, b, "mask") == "剪貼板被別的程序佔著，請再按一次"


def test_clip_unsure_count(srv):  # noqa: F811
    b = Board("付给宏达公司")
    msg = run(srv, b, "mask")
    assert "其中 1 處拿不準" in msg and "宏达公司" not in b.text


def test_clip_locked_opens_unlock(monkeypatch):
    opened = []
    monkeypatch.setattr(cli, "_open_ui", lambda frag: opened.append(frag) or True)
    b = Board("张三")
    msg = cli.clip("mask", get=b.get, put=b.put, say=b.say, post=lambda p, body: (423, {"error": "x"}))
    assert opened == ["unlock"] and "啟動密碼" in msg and b.put_calls == []


def test_clip_server_down():
    b = Board("张三")

    def post(p, body):
        raise RuntimeError("服務沒有啟動")
    assert "沒能啟動" in cli.clip("mask", get=b.get, put=b.put, say=b.say, post=post)


def test_main_clip_bad_action():
    assert cli.main(["clip", "x"]) == 2


@pytest.mark.slow
def test_real_clipboard_roundtrip():
    old = winui.get_text()
    try:
        winui.set_text("中文 abc\r\n第二行")
        assert winui.get_text() == "中文 abc\r\n第二行"
    finally:
        if old is not None:
            winui.set_text(old)


@pytest.mark.slow
def test_real_toast_returns(monkeypatch):
    monkeypatch.delenv("DESENS_NO_OPEN", raising=False)
    t = time.time()
    hwnd = winui.toast("測試提示", 800)
    assert hwnd and 0.5 < time.time() - t < 3


def test_clip_while_batch_running(srv):  # noqa: F811
    srv.app.lock.acquire()                     # 模擬正在處理一批文件
    try:
        b = Board("联系人：张三")
        t = time.time()
        msg = run(srv, b, "mask")
    finally:
        srv.app.lock.release()
    assert "正在處理文件" in msg and time.time() - t < 20 and b.put_calls == []


def test_clip_too_long(srv):  # noqa: F811
    b = Board("x")
    msg = cli.clip("mask", get=b.get, put=b.put, say=b.say, post=lambda p, body: (413, {"error": "內容太大"}))
    assert "太長" in msg
