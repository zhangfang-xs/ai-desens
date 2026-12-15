from pathlib import Path

from desens import cli


def test_cli_mask_starts_server_and_posts(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "ensure_server", lambda timeout=10: calls.append("ensure") or
                        {"port": 1, "token": "t"})
    posted = []
    monkeypatch.setattr(cli, "_post", lambda info, path, body: posted.append((path, body)) or {"job_id": "1"})
    f = tmp_path / "a b.txt"
    f.write_text("x", "utf-8")
    assert cli.main(["mask", str(f)]) == 0
    assert calls == ["ensure"]
    assert posted == [("/api/jobs", {"action": "mask", "paths": [str(f.resolve())]})]


def test_cli_restore_action(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "ensure_server", lambda timeout=10: {"port": 1, "token": "t"})
    posted = []
    monkeypatch.setattr(cli, "_post", lambda info, path, body: posted.append(body) or {"job_id": "1"})
    cli.main(["restore", str(tmp_path)])
    assert posted[0]["action"] == "restore"


def test_cli_no_paths_is_error(monkeypatch):
    shown = []
    monkeypatch.setattr(cli, "_message", lambda text: shown.append(text))
    assert cli.main(["mask"]) == 2 and shown


def test_cli_server_unreachable_shows_message(tmp_path, monkeypatch):
    def fail(timeout=10):
        raise RuntimeError("x")
    monkeypatch.setattr(cli, "ensure_server", fail)
    shown = []
    monkeypatch.setattr(cli, "_message", lambda text: shown.append(text))
    assert cli.main(["mask", str(tmp_path)]) == 1 and "啟動" in shown[0]


def test_pythonw_path():
    assert Path(cli._pythonw()).name.lower() in ("pythonw.exe", "python.exe")


def test_uninstall_ask_keeps_data_by_default(monkeypatch):
    from desens import install
    got = []
    monkeypatch.setattr(install, "uninstall", lambda root, remove_data=False: got.append(remove_data) or ["ok"])
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    assert cli.main(["uninstall", "--ask"]) == 0 and got == [False]
    monkeypatch.setattr("builtins.input", lambda prompt="": "YES")
    cli.main(["uninstall", "--ask"])
    assert got[-1] is True


def test_stdout_safe_on_english_windows(monkeypatch):
    import io
    import sys
    buf = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(buf, encoding="cp1252"))
    cli._fix_stdout()
    print("已加右鍵菜單")
    sys.stdout.flush()
    assert "已加右鍵菜單".encode("utf-8") in buf.getvalue()


def test_fix_stdout_tolerates_none(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    cli._fix_stdout()
