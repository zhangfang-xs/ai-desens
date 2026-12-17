import pytest

from desens import settings
from desens.vault import Vault, VaultLocked, WrongPassword
from test_server import call, srv  # noqa: F401 — 夾具

PAT = "AI脫敏助手-對照表-*.dat"


def _v(tmp_path, mirror):
    v = Vault.open(tmp_path / "data" / "vault.dat")
    v.mirror_dir = mirror
    return v


def test_mirror_written_and_kept_5(tmp_path):
    m = tmp_path / "U盤"
    v = _v(tmp_path, m)
    for i in range(7):
        v.add_names("person", [f"张{i}丰"])
        v.save()
    files = sorted(m.glob(PAT))
    assert len(files) == 5 and v.mirror_error is None
    newest = max(files, key=lambda p: p.stat().st_mtime_ns)
    assert newest.read_bytes() == v.path.read_bytes()
    assert "张6丰" in Vault.open(newest).names()["person"]


def test_mirror_missing_drive_does_not_break_save(tmp_path):
    bad = tmp_path / "不是文件夾"
    bad.write_bytes(b"x")
    v = _v(tmp_path, bad)
    v.add_names("person", ["李四"])
    v.save()
    assert v.path.exists() and "李四" in Vault.open(v.path).names()["person"]
    assert v.mirror_error and "沒能另存" in v.mirror_error
    bad.unlink()
    v.save()                                    # 位置好了以後自己恢復
    assert v.mirror_error is None and list(bad.glob(PAT))


def test_password_change_purges_mirror(tmp_path):
    m = tmp_path / "U盤"
    v = _v(tmp_path, m)
    v.save()
    v.save()
    assert len(list(m.glob(PAT))) == 2
    v.set_password("pw")
    v.save()
    files = list(m.glob(PAT))
    assert len(files) == 1
    with pytest.raises(VaultLocked):
        Vault.open(files[0])


def test_import_mirror_copy(tmp_path):
    m = tmp_path / "U盤"
    v = _v(tmp_path, m)
    v.add_names("company", ["甲乙贸易有限公司"])
    v.code_for("person", "王五")
    v.save()
    copy = next(m.glob(PAT))
    fresh = Vault.open(tmp_path / "new" / "vault.dat")
    fresh.import_backup(copy, "")
    assert fresh.lookup("王五", "sc") and "甲乙贸易有限公司" in fresh.names()["company"]


def test_import_mirror_with_password(tmp_path):
    m = tmp_path / "U盤"
    v = _v(tmp_path, m)
    v.set_password("pw")
    v.code_for("person", "王五")
    v.save()
    copy = next(m.glob(PAT))
    fresh = Vault.open(tmp_path / "new" / "vault.dat")
    with pytest.raises(WrongPassword):
        fresh.import_backup(copy, "")
    with pytest.raises(WrongPassword):
        fresh.import_backup(copy, "bad")
    fresh.import_backup(copy, "pw")
    assert fresh.lookup("王五", "sc")


def test_import_foreign_dpapi_copy(tmp_path):
    f = tmp_path / "別人的.dat"
    f.write_bytes(b"DSV1\x00" + b"garbage" * 10)
    with pytest.raises(ValueError, match="那台電腦"):
        Vault.open(tmp_path / "new" / "vault.dat").import_backup(f, "")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(v, raising=False)
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    settings.save(s)
    return s


def test_settings_rejects_mirror_in_workspace(ws, tmp_path):
    for bad in (tmp_path / "ws", tmp_path / "ws" / "bak", tmp_path / "OneDrive" / "bak",
                tmp_path / "AI脫敏已還原", tmp_path / "home"):
        ws.backup_mirror = str(bad)
        with pytest.raises(ValueError):
            settings.check_mirror(ws)
    ws.backup_mirror = str(tmp_path / "另一個盤" / "脫敏備份")
    settings.check_mirror(ws)
    assert (tmp_path / "另一個盤" / "脫敏備份").is_dir()


def test_server_applies_mirror(srv, tmp_path):  # noqa: F811
    m = tmp_path / "E盤備份"
    st, s = call(srv, "PATCH", "/api/settings", {"backup_mirror": str(m)})
    assert st == 200 and s["backup_mirror"] == str(m)
    call(srv, "POST", "/api/text/mask", {"text": "联系人：张三"})
    assert list(m.glob(PAT))
    assert call(srv, "GET", "/api/status")[1]["mirror_error"] is None
    call(srv, "PATCH", "/api/settings", {"backup_mirror": ""})
    n = len(list(m.glob(PAT)))
    call(srv, "POST", "/api/text/mask", {"text": "联系人：李四"})
    assert len(list(m.glob(PAT))) == n          # 清空以後不再另存


def test_server_import_mirror_copy(srv, tmp_path):  # noqa: F811
    m = tmp_path / "E盤備份"
    call(srv, "PATCH", "/api/settings", {"backup_mirror": str(m)})
    call(srv, "POST", "/api/text/mask", {"text": "联系人：张三"})
    copy = next(m.glob(PAT))
    st, r = call(srv, "POST", "/api/backup/import", {"path": str(copy), "password": ""})
    assert st == 200 and r["ok"] is True


# ---------- 整支審閱後補的 ----------
def test_password_change_while_mirror_unplugged(tmp_path):
    m = tmp_path / "U盤" / "備份"
    (tmp_path / "U盤").mkdir()
    v = _v(tmp_path, m)
    v.save()
    v.save()
    hidden = tmp_path / "抽屜"
    (tmp_path / "U盤").rename(hidden)                      # 拔掉 U 盤
    v.set_password("pw")
    v.save()
    assert v.mirror_error
    hidden.rename(tmp_path / "U盤")                        # 插回來
    v.save()
    files = list(m.glob(PAT))
    assert len(files) == 1
    with pytest.raises(VaultLocked):
        Vault.open(files[0])


def test_pending_purge_survives_restart(tmp_path):
    m = tmp_path / "U盤" / "備份"
    (tmp_path / "U盤").mkdir()
    v = _v(tmp_path, m)
    v.save()
    hidden = tmp_path / "抽屜"
    (tmp_path / "U盤").rename(hidden)
    v.set_password("pw")
    v.save()
    hidden.rename(tmp_path / "U盤")
    v2 = Vault.open(v.path, password="pw")                  # 服務重啟過
    v2.mirror_dir = m
    v2.save()
    assert all(_locked(p) for p in m.glob(PAT))


def _locked(p):
    try:
        Vault.open(p)
    except VaultLocked:
        return True
    return False


def test_old_mirror_folder_purged_on_password_change(tmp_path):
    old, new = tmp_path / "舊位置", tmp_path / "新位置"
    v = _v(tmp_path, old)
    v.save()
    v.mirror_dir = new
    v.save()
    v.set_password("pw")
    v.save()
    assert not list(old.glob(PAT))
    assert len(list(new.glob(PAT))) == 1


def test_leftover_tmp_copies_removed(tmp_path):
    m = tmp_path / "U盤"
    v = _v(tmp_path, m)
    v.save()
    (m / "AI脫敏助手-對照表-20260101-000000.dat.tmp").write_bytes(v.path.read_bytes())
    v.save()
    assert not list(m.glob("*.tmp"))


def test_clearing_mirror_clears_error(tmp_path):
    bad = tmp_path / "不是文件夾"
    bad.write_bytes(b"x")
    v = _v(tmp_path, bad)
    v.save()
    assert v.mirror_error
    v.mirror_dir = None
    v.save()
    assert v.mirror_error is None


def _missing_drive():
    import os
    return next(f"{c}:\\" for c in "QRSTUVWXYZ" if not os.path.exists(f"{c}:\\"))


def test_unplugged_mirror_does_not_break_settings_or_export(srv, tmp_path):  # noqa: F811
    s = settings.load()
    s.backup_mirror = _missing_drive() + "脫敏備份"          # U 盤拔掉了：盤符不存在
    settings.save(s)
    srv.app.settings = s
    srv.app._apply_mirror()
    assert call(srv, "PATCH", "/api/settings", {"label_style": "tc"})[0] == 200
    call(srv, "POST", "/api/text/mask", {"text": "联系人：张三"})
    assert call(srv, "POST", "/api/backup/export", {"path": str(tmp_path / "b.bak"), "password": "x"})[0] == 200
    assert settings.load().backup_at
    assert call(srv, "PATCH", "/api/settings", {"backup_mirror": str(tmp_path / "Z" / "x" / "\0")})[0] == 400
