"""整體審查 C5、C6、I3、I4、I5：密碼保護、大文件速度、備份衝突、對照表損壞、作業合併。"""
import time

import pytest

from conftest import NOW
from desens import batch, settings
from desens.masker import MaskSession
from desens.vault import Vault, WrongPassword
from desens.winsec import dpapi_unprotect


@pytest.fixture
def ws_settings(tmp_path):
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    return s


def test_reports_need_password_when_set(tmp_path, vault, ws_settings, fx, _desens_home):
    vault.set_password("pw")
    r = batch.mask_paths([fx["sample.txt"]], vault, ws_settings, NOW)
    raw = (_desens_home / "reports" / f"{r.batch_id}.dat").read_bytes()
    assert "张三".encode() not in dpapi_unprotect(raw)          # 只有 DPAPI 解不開
    assert any(x.original == "张三" for x in batch.load_report(r.batch_id, vault).replacements)


def test_password_change_rewraps_reports(tmp_path, vault, ws_settings, fx):
    r = batch.mask_paths([fx["sample.txt"]], vault, ws_settings, NOW)
    batch.change_password(vault, None, "pw")
    assert vault.has_password
    assert batch.load_report(r.batch_id, vault).batch_id == r.batch_id
    with pytest.raises(WrongPassword):
        batch.change_password(vault, "bad", None)


def test_setting_password_removes_old_backups(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    for i in range(3):
        v.code_for("person", f"人{i}")
        v.save()
    assert list(tmp_path.glob("v.dat.bak*"))
    v.set_password("pw")
    v.save()
    assert not list(tmp_path.glob("v.dat.bak*"))


def test_server_relocks_after_absolute_timeout(tmp_path, monkeypatch):
    from desens import server
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    settings.save(s)
    v = Vault.open()
    v.set_password("pw")
    v.save()
    app = server.App(open_results=False)
    app.unlock("pw")
    assert not app.locked
    app.check_relock(now=time.time() + 3600 * 5)
    assert app.locked
    app.stop()


def test_large_csv_is_linear(tmp_path, vault, ctx):
    from desens.formats import textfile
    rows = ["编号,内容"] + [f"{i},客户来电139{i:08d}" for i in range(30_000)]
    src = tmp_path / "big.csv"
    src.write_text("\n".join(rows), "utf-8")
    t = time.time()
    textfile.mask_file(src, tmp_path / "o.csv", MaskSession(vault, ctx(), "sc"))
    assert time.time() - t < 20


def test_backup_conflict_refuses_merge(tmp_path):
    from desens.vault import BackupConflict
    a = Vault.open(tmp_path / "a.dat")
    a.code_for("person", "张三丰")
    a.export_backup(tmp_path / "b.bak", "pw")
    w = Vault.open(tmp_path / "w.dat")
    w.code_for("person", "李四")
    with pytest.raises(BackupConflict) as e:
        w.import_backup(tmp_path / "b.bak", "pw")
    assert e.value.conflicts and w.lookup("张三丰") == []          # 什麼都沒改
    changed = w.import_backup(tmp_path / "b.bak", "pw", mode="replace")
    assert w.original_for("person", 1) == "张三丰"                  # 備份為準：舊文件能還原
    assert ("person", "李四", "[人名_001]", "[人名_002]") in changed


def test_corrupt_vault_falls_back_to_backup(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    v.code_for("person", "张三")
    v.save()
    v.code_for("person", "李四")
    v.save()
    (tmp_path / "v.dat").write_bytes(b"DSV1\x00garbage")
    w = Vault.open(tmp_path / "v.dat")
    assert w.recovered_from == "v.dat.bak1" and w.original_for("person", 1) == "张三"


def test_jobs_queued_behind_running_batch_still_merge(tmp_path, monkeypatch, fx):
    from desens import server
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    settings.save(s)
    app = server.App(open_results=False)
    gate = __import__("threading").Event()
    real = batch.mask_paths

    def slow(paths, *a, **k):
        gate.wait(10)
        return real(paths, *a, **k)
    monkeypatch.setattr(batch, "mask_paths", slow)
    j0 = app.submit("mask", [str(fx["sample.txt"])])
    time.sleep(2)                                  # 第一個批次在跑（卡在 gate）
    js = [app.submit("mask", [str(fx[n])]) for n in ("sample.csv", "sample.md", "sample.docx")]
    time.sleep(2.5)
    gate.set()
    for _ in range(100):
        if all(app.jobs[j]["state"] == "done" for j in [j0] + js):
            break
        time.sleep(0.2)
    assert len({app.jobs[j]["batch_id"] for j in js}) == 1
    app.stop()
