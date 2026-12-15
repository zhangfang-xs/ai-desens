"""2026-12-15 審查發現的 5 個問題：跨文件漏換、公司簡稱、名單刪除、重新生成、已還原位置。"""
from pathlib import Path

import pytest

from conftest import NOW
from desens import batch, settings
from desens.batch import mask_paths, regenerate, restore_paths
from desens.masker import MaskSession, RestoreSession
from desens.vault import Vault


@pytest.fixture
def s(tmp_path, monkeypatch):
    for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(v, raising=False)
    st = settings.load()
    st.workspace = str(tmp_path / "ws")
    return st


def _out(r, i=0) -> str:
    return Path(r.files[i].output).read_text("utf-8")


# ---------- 1. 同一批裡，排在前面的文件也要換掉後面才學到的名字 ----------
def test_earlier_file_masked_with_names_learned_later(tmp_path, vault, s):
    a = tmp_path / "a_说明.txt"
    a.write_text("下周张伟去北京出差，费用找刘洋确认。", "utf-8")
    b = tmp_path / "b_名单.csv"
    b.write_text("姓名,金额\n张伟,3000\n刘洋,2000\n", "utf-8")
    r = mask_paths([a, b], vault, s, NOW)
    text = _out(r, 0)
    assert "张伟" not in text and "刘洋" not in text
    assert r.files[0].result.leaks == []
    reps = {x.original: x for x in r.replacements}
    assert reps["张伟"].files == {"a_说明.txt", "b_名单.csv"} and reps["张伟"].by_file["a_说明.txt"] == 1


def test_earlier_file_redo_also_fixes_file_name(tmp_path, vault, s):
    a = tmp_path / "张伟出差.txt"
    a.write_text("出差三天。", "utf-8")
    b = tmp_path / "b.csv"
    b.write_text("姓名\n张伟\n", "utf-8")
    r = mask_paths([a, b], vault, s, NOW)
    out = Path(r.files[0].output)
    assert "张伟" not in out.name and out.exists()
    assert sorted(p.name for p in Path(r.out_dir).iterdir() if p.suffix == ".txt") == [out.name]


def test_earlier_docx_masked_with_names_learned_later(tmp_path, vault, s, fx):
    import shutil
    import zipfile
    d = tmp_path / "a.docx"
    shutil.copy(fx["sample.docx"], d)
    with zipfile.ZipFile(d) as z:
        doc = z.read("word/document.xml").decode("utf-8")
    assert "<w:t" in doc
    b = tmp_path / "b.csv"
    b.write_text("姓名\n欧阳修远\n", "utf-8")
    # 往 Word 正文裡塞一段只有名字、沒有提示詞的文字
    doc = doc.replace("</w:body>", "<w:p><w:r><w:t>周末欧阳修远值班</w:t></w:r></w:p></w:body>")
    parts = {}
    with zipfile.ZipFile(d) as z:
        for n in z.namelist():
            parts[n] = z.read(n)
    parts["word/document.xml"] = doc.encode("utf-8")
    with zipfile.ZipFile(d, "w") as z:
        for n, data in parts.items():
            z.writestr(n, data)
    r = mask_paths([d, b], vault, s, NOW)
    with zipfile.ZipFile(r.files[0].output) as z:
        assert "欧阳修远" not in z.read("word/document.xml").decode("utf-8")


# ---------- 2. 公司簡稱：同一段裡也要換；代號跟全稱掛鈎；還原原樣 ----------
def test_abbrev_after_full_name_in_same_text(ctx, vault):
    m = MaskSession(vault, ctx(), "sc")
    src = "北京宏达餐饮管理有限公司本月采购额最高，宏达的账期是60天。"
    out = m.text(src, "c.txt")
    assert "宏达" not in out
    full = vault.lookup("北京宏达餐饮管理有限公司")[0][2]
    assert out == f"{full}本月采购额最高，{full[:-1]}简称]的账期是60天。"
    assert RestoreSession(vault).text(out, "x") == src


def test_abbrev_before_full_name_in_same_txt(tmp_path, vault, s):
    f = tmp_path / "c.txt"
    src = "宏达本月送货三次。供应商全称是北京宏达餐饮管理有限公司。"
    f.write_text(src, "utf-8")
    r = mask_paths([f], vault, s, NOW)
    out = _out(r)
    assert "宏达" not in out and r.files[0].result.leaks == []
    assert RestoreSession(vault).text(out, "x") == src


def test_abbrev_code_stable_across_batches(tmp_path, vault, s):
    f = tmp_path / "c.txt"
    f.write_text("北京宏达餐饮管理有限公司；宏达", "utf-8")
    o1 = _out(mask_paths([f], vault, s, NOW))
    o2 = _out(mask_paths([f], vault, s, NOW))
    assert o1 == o2 == "[公司_001]；[公司_001简称]"


def test_abbrev_tc_style(ctx, vault):
    m = MaskSession(vault, ctx(), "tc")
    assert m.text("北京宏达餐饮管理有限公司与宏达", "a") == "[公司_001]与[公司_001簡稱]"


@pytest.mark.parametrize("code", ["[公司_001简称]", "【公司_001簡稱】", "[公司 001 简称]", "[公司_001_简称]",
                                  "公司_001简称"])
def test_restore_tolerates_abbrev_variants(ctx, vault, code):
    MaskSession(vault, ctx(), "sc").text("北京宏达餐饮管理有限公司，宏达", "a")
    assert RestoreSession(vault).text(f"见{code}表", "x") == "见宏达表"


def test_abbrev_shared_by_two_companies_gets_own_code(ctx, vault):
    m = MaskSession(vault, ctx(), "sc")
    out = m.text("北京宏达餐饮管理有限公司和上海宏达物流有限公司，宏达", "a")
    assert "宏达" not in out and "简称" not in out
    assert RestoreSession(vault).text(out, "x") == "北京宏达餐饮管理有限公司和上海宏达物流有限公司，宏达"


def test_abbrev_in_sheet_name_is_bare(ctx, vault):
    m = MaskSession(vault, ctx(), "sc")
    m.text("北京宏达餐饮管理有限公司", "a")
    assert m.bare("宏达明细", "a") == "公司_001简称明细"


def test_abbrev_lookup_both_ways(ctx, vault):
    MaskSession(vault, ctx(), "sc").text("北京宏达餐饮管理有限公司，宏达", "a")
    assert vault.lookup("宏达") == [("company", "宏达", "[公司_001简称]")]
    assert vault.lookup("[公司_001简称]") == [("company", "宏达", "[公司_001简称]")]


def test_abbrev_survives_save_and_backup(ctx, tmp_path):
    v = Vault.open(tmp_path / "v.dat")
    MaskSession(v, ctx(), "sc").text("北京宏达餐饮管理有限公司，宏达", "a")
    v.save()
    v2 = Vault.open(tmp_path / "v.dat")
    assert RestoreSession(v2).text("[公司_001简称]", "x") == "宏达"
    v.export_backup(tmp_path / "b.bak", "pw")
    v3 = Vault.open(tmp_path / "v3.dat")
    v3.import_backup(tmp_path / "b.bak", "pw")
    assert RestoreSession(v3).text("[公司_001简称]", "x") == "宏达"


def test_abbrev_backup_replace_mode_follows_renumbered_parent(ctx, tmp_path):
    a = Vault.open(tmp_path / "a.dat")
    a.code_for("company", "甲乙贸易有限公司")
    a.export_backup(tmp_path / "a.bak", "pw")
    b = Vault.open(tmp_path / "b.dat")
    MaskSession(b, ctx(), "sc").text("北京宏达餐饮管理有限公司，宏达", "x")    # 本機 [公司_001] 是宏达
    changed = b.import_backup(tmp_path / "a.bak", "pw", mode="replace")
    new = changed[0][3]
    assert RestoreSession(b).text(new[:-1] + "简称]", "x") == "宏达"


# ---------- 3. 名單裡刪掉的名字，以後不再自動到處換 ----------
def test_removed_name_no_longer_replaced(ctx, vault):
    vault.add_names("person", ["欧阳娜娜"])
    out = MaskSession(vault, ctx(names=vault.known_names()), "sc").text("欧阳娜娜明天到", "a")
    assert out == "[人名_001]明天到"
    vault.remove_name("person", "欧阳娜娜")
    assert "欧阳娜娜" not in vault.known_names()
    assert MaskSession(vault, ctx(names=vault.known_names()), "sc").text("欧阳娜娜明天到", "a") == "欧阳娜娜明天到"
    assert RestoreSession(vault).text(out, "x") == "欧阳娜娜明天到"          # 舊代號照樣能還原


def test_learned_names_listed_and_removable(tmp_path, vault, s):
    f = tmp_path / "b.csv"
    f.write_text("姓名\n王建军\n", "utf-8")
    mask_paths([f], vault, s, NOW)
    assert vault.learned_names()["person"] == ["王建军"]
    vault.remove_name("person", "王建军")
    assert "person" not in vault.learned_names() and "王建军" not in vault.known_names()


# ---------- 4. 原文件找不到時，重新生成不能悄悄刪掉副本 ----------
def test_regenerate_keeps_copy_when_source_missing(tmp_path, vault, s):
    e = tmp_path / "e.txt"
    e.write_text("联系人：王小明", "utf-8")
    c = tmp_path / "c.txt"
    c.write_text("联系人：李大海", "utf-8")
    r = mask_paths([e, c], vault, s, NOW)
    old = Path(r.files[0].output)
    e.rename(tmp_path / "moved.txt")
    r2 = regenerate(r.batch_id, [], [], vault, s)
    assert old.exists()
    kept = [f for f in r2.files if f.source == str(e)]
    assert kept and kept[0].output == str(old) and kept[0].result.status == "skipped"
    assert "找不到" in kept[0].result.note


# ---------- 5. 還原結果不放在工作區裡（智能體在工作區裡讀不到真數據） ----------
def test_restore_dir_outside_workspace(vault, s, fx):
    m = mask_paths([fx["sample.csv"]], vault, s, NOW)
    r = restore_paths([Path(m.files[0].output)], vault, s, NOW)
    ws = Path(s.workspace).resolve()
    out = Path(r.out_dir).resolve()
    assert ws not in out.parents and out == batch.restore_root(s).resolve() / m.batch_id
    assert Path(r.files[0].output).read_bytes() == fx["sample.csv"].read_bytes()


def test_default_restore_root_is_sibling_of_workspace(s):
    assert batch.restore_root(s) == Path(s.workspace).parent / "AI脫敏已還原"


def test_restore_dir_setting_inside_workspace_rejected(s):
    s.restore_dir = str(Path(s.workspace) / "x")
    with pytest.raises(ValueError):
        settings.save(s)


def test_old_restored_folder_moved_out(vault, s):
    old = Path(s.workspace) / "已還原" / "2026-12-01_01"
    old.mkdir(parents=True)
    (old / "a.txt").write_text("真数据", "utf-8")
    batch.migrate_restored(s)
    assert not (Path(s.workspace) / "已還原").exists()
    assert (batch.restore_root(s) / "2026-12-01_01" / "a.txt").read_text("utf-8") == "真数据"


# ---------- 端到端測試（12-15）發現的 3 個小問題 ----------
def test_csv_name_column_counted_once(tmp_path, vault, s):
    b = tmp_path / "b.csv"
    b.write_text("姓名,电话\n张三,13800138000\n", "utf-8")
    r = mask_paths([b], vault, s, NOW)
    reps = {x.original: x for x in r.replacements}
    assert reps["张三"].count == 1 and reps["张三"].by_file == {"b.csv": 1}
    assert reps["13800138000"].count == 1


def test_regenerate_keeps_rows_of_kept_copy(tmp_path, vault, s):
    e = tmp_path / "e.txt"
    e.write_text("联系人：王小明，联系人：王小明", "utf-8")
    c = tmp_path / "c.txt"
    c.write_text("联系人：李大海", "utf-8")
    r = mask_paths([e, c], vault, s, NOW)
    e.rename(tmp_path / "moved.txt")
    r2 = regenerate(r.batch_id, [], [], vault, s)
    reps = {x.original: x for x in r2.replacements}
    assert "王小明" in reps and reps["王小明"].files == {"e.txt"} and reps["王小明"].count == 2
    assert reps["李大海"].count == 1


def test_migrate_updates_old_restore_reports(vault, s, fx):
    m = mask_paths([fx["sample.csv"]], vault, s, NOW)
    old_dir = Path(s.workspace) / "已還原" / m.batch_id          # 模擬舊版：還原結果放在工作區裡
    old_dir.mkdir(parents=True)
    out = old_dir / "sample.csv"
    out.write_bytes(fx["sample.csv"].read_bytes())
    rep = batch.BatchReport(f"{m.batch_id}_R1", "restore", "2026-12-01T00:00:00", str(old_dir),
                            [batch.FileEntry(str(fx["sample.csv"]), str(out), batch.FileResult("ok"))])
    batch.save_report(rep, vault)
    batch.migrate_restored(s)
    r = batch.load_report(rep.batch_id, vault)
    assert Path(r.out_dir) == batch.restore_root(s) / m.batch_id and Path(r.out_dir).is_dir()
    assert Path(r.files[0].output) == batch.restore_root(s) / m.batch_id / "sample.csv"


def test_restore_several_batches_at_once_keeps_them_apart(tmp_path, vault, s):
    a = tmp_path / "a.txt"
    a.write_text("联系人：王小明", "utf-8")
    b = tmp_path / "b.txt"
    b.write_text("联系人：李大海", "utf-8")
    m1 = mask_paths([a], vault, s, NOW)
    m2 = mask_paths([b], vault, s, NOW)
    r = restore_paths([Path(m1.out_dir), Path(m2.out_dir)], vault, s, NOW)
    root = batch.restore_root(s)
    assert (root / m1.batch_id / "a.txt").read_text("utf-8") == "联系人：王小明"
    assert (root / m2.batch_id / "b.txt").read_text("utf-8") == "联系人：李大海"
    assert not (root / m1.batch_id / "b.txt").exists()
    assert Path(r.out_dir) == root
