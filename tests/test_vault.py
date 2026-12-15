import pytest

from desens.vault import Vault, VaultLocked, WrongPassword


def test_same_name_same_code_across_variants(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    assert v.code_for("person", "張三") == v.code_for("person", "张三 ") == "[人名_001]"
    assert v.code_for("person", "李四") == "[人名_002]"
    assert v.code_for("company", "甲公司") == "[公司_001]"


def test_code_style_and_bare(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    assert v.code_for("mobile", "13800138000", style="tc") == "[手機_001]"
    assert v.code_for("mobile", "13800138000", bare=True) == "手机_001"


def test_display_keeps_first_seen(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    v.code_for("person", "張三")
    v.code_for("person", "张三")
    assert v.original_for("person", 1) == "張三"
    assert v.original_for("person", 2) is None


def test_persist_and_reopen(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    v.code_for("person", "張三")
    v.save()
    w = Vault.open(tmp_path / "v.dat")
    assert w.original_for("person", 1) == "張三"
    raw = (tmp_path / "v.dat").read_bytes()
    assert "張三".encode() not in raw and "张".encode() not in raw


def test_password_lock(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    v.set_password("pw")
    v.save()
    with pytest.raises(VaultLocked):
        Vault.open(tmp_path / "v.dat")
    with pytest.raises(WrongPassword):
        Vault.open(tmp_path / "v.dat", "bad")
    w = Vault.open(tmp_path / "v.dat", "pw")
    assert w.has_password
    w.set_password(None)
    w.save()
    assert not Vault.open(tmp_path / "v.dat").has_password


def test_backup_export_import_restores_codes(tmp_path):
    v = Vault.open(tmp_path / "a.dat")
    v.code_for("person", "張三")
    v.add_names("company", ["宏达"])
    v.export_backup(tmp_path / "b.bak", "pw")
    w = Vault.open(tmp_path / "new.dat")
    w.import_backup(tmp_path / "b.bak", "pw")
    assert w.original_for("person", 1) == "張三"
    assert w.known_names()["宏达"] == "company"
    with pytest.raises(WrongPassword):
        w.import_backup(tmp_path / "b.bak", "bad")


def test_import_merge_conflict_renumbers(tmp_path):
    a = Vault.open(tmp_path / "a.dat")
    a.code_for("person", "張三")
    a.export_backup(tmp_path / "b.bak", "pw")
    w = Vault.open(tmp_path / "w.dat")
    w.code_for("person", "王五")          # 本機的 [人名_001] 是王五
    changed = w.import_backup(tmp_path / "b.bak", "pw", mode="replace")   # 以備份為準
    assert w.original_for("person", 1) == "張三"
    assert w.lookup("王五")[0][2] == "[人名_002]"
    assert changed == [("person", "王五", "[人名_001]", "[人名_002]")]


def test_save_keeps_five_backups(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    for i in range(7):
        v.code_for("person", f"人{i}")
        v.save()
    assert sorted(p.name for p in tmp_path.glob("v.dat.bak*")) == [f"v.dat.bak{i}" for i in range(1, 6)]


def test_names_and_allowlist(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    assert v.add_names("person", ["張三", "李四", "张三"]) == 2
    v.code_for("company", "甲公司")
    kn = v.known_names()
    assert kn["张三"] == "person" and kn["甲公司"] == "company"
    v.remove_name("person", "李四")
    assert "李四" not in v.known_names()
    v.add_allow("財政部")
    assert "财政部" in v.allowlist()
    v.remove_allow("财政部")
    assert "财政部" not in v.allowlist()


def test_lookup_both_ways(tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    v.code_for("person", "張三")
    assert v.lookup("张三") == [("person", "張三", "[人名_001]")]
    assert v.lookup("【人名_001】") == [("person", "張三", "[人名_001]")]
    assert v.lookup("沒有") == []


def test_default_path(_desens_home):
    v = Vault.open()
    v.code_for("person", "x")
    v.save()
    assert (_desens_home / "vault.dat").exists()
