import os
import shutil
from pathlib import Path

import pytest

from conftest import NOW
from desens import batch, settings
from desens.batch import load_report, mask_paths, regenerate, restore_paths


@pytest.fixture
def settings_ws(tmp_path, monkeypatch):
    for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(v, raising=False)
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    return s


def test_batch_dir_naming(vault, settings_ws, fx):
    r1 = mask_paths([fx["sample.txt"]], vault, settings_ws, NOW)
    r2 = mask_paths([fx["sample.txt"]], vault, settings_ws, NOW)
    assert Path(r1.out_dir).name == "2026-12-04_01" and Path(r2.out_dir).name == "2026-12-04_02"
    assert r1.batch_id == "2026-12-04_01"


def test_output_filename_masked(tmp_path, vault, settings_ws):
    src = tmp_path / "宏达餐饮10月采购.csv"
    src.write_text("姓名\n张三\n", "utf-8")
    vault.add_names("company", ["宏达餐饮"])
    out = Path(mask_paths([src], vault, settings_ws, NOW).files[0].output)
    assert "宏达" not in out.name and out.name.endswith("10月采购.csv") and out.exists()


def test_pdf_output_name(vault, settings_ws, fx):
    out = Path(mask_paths([fx["sample.pdf"]], vault, settings_ws, NOW).files[0].output)
    assert out.name == "sample.脫敏.txt"


def test_folder_recursion_skips_unsupported_without_copy(tmp_path, vault, settings_ws, fx):
    d = tmp_path / "in"
    (d / "sub").mkdir(parents=True)
    shutil.copy(fx["sample.txt"], d / "sub" / "a.txt")
    (d / "pic.png").write_bytes(b"x")
    r = mask_paths([d], vault, settings_ws, NOW)
    assert sorted(e.result.status for e in r.files) == ["ok", "skipped"]
    assert not list(Path(r.out_dir).rglob("*.png"))
    assert (Path(r.out_dir) / "in" / "sub" / "a.txt").exists()


def test_one_bad_file_does_not_stop_batch(vault, settings_ws, fx):
    r = mask_paths([fx["encrypted.xlsx"], fx["broken.docx"], fx["empty.txt"], fx["sample.csv"]], vault, settings_ws, NOW)
    assert [e.result.status for e in r.files] == ["error", "error", "ok", "ok"]
    out = Path(r.out_dir)
    assert not (out / "encrypted.xlsx").exists() and not (out / "broken.docx").exists()


def test_locked_file_reported(vault, settings_ws, fx, monkeypatch):
    from desens.formats import textfile
    real = textfile.mask_file

    def boom(src, dst, m):
        if src.name == "sample.txt":
            raise PermissionError("locked")
        return real(src, dst, m)
    monkeypatch.setattr(textfile, "mask_file", boom)
    r = mask_paths([fx["sample.txt"], fx["sample.csv"]], vault, settings_ws, NOW)
    assert r.files[0].result.status == "error" and "佔用" in r.files[0].result.note
    assert r.files[1].result.status == "ok"


def test_sources_never_modified(vault, settings_ws, fx):
    before = {n: (p.read_bytes(), os.stat(p).st_mtime_ns) for n, p in fx.items()}
    mask_paths(list(fx.values()), vault, settings_ws, NOW)
    assert {n: (p.read_bytes(), os.stat(p).st_mtime_ns) for n, p in fx.items()} == before


def test_restore_goes_to_restored_folder(vault, settings_ws, fx):
    m = mask_paths([fx["sample.csv"]], vault, settings_ws, NOW)
    out = Path(m.files[0].output)
    r = restore_paths([out], vault, settings_ws, NOW)
    assert Path(r.out_dir) == batch.restore_root(settings_ws) / m.batch_id
    assert Path(settings_ws.workspace).resolve() not in Path(r.out_dir).resolve().parents
    restored = Path(r.files[0].output)
    assert restored.name == "sample.csv" and restored.read_bytes() == fx["sample.csv"].read_bytes()
    assert r.action == "restore"


def test_restore_outside_workspace(tmp_path, vault, settings_ws):
    vault.code_for("person", "张三")
    f = tmp_path / "ai_out.md"
    f.write_text("负责人：[人名_001]，还有[人名_099]", "utf-8")
    r = restore_paths([f], vault, settings_ws, NOW)
    assert Path(r.out_dir).name == "2026-12-04_還原"
    assert Path(r.files[0].output).read_text("utf-8").startswith("负责人：张三")
    assert "[人名_099]" in r.unknown_codes


def test_report_on_disk_encrypted(vault, settings_ws, fx, _desens_home):
    r = mask_paths([fx["sample.txt"]], vault, settings_ws, NOW)
    raw = (_desens_home / "reports" / f"{r.batch_id}.dat").read_bytes()
    assert "张三".encode() not in raw
    back = load_report(r.batch_id)
    assert any(x.original == "张三" for x in back.replacements)
    assert back.files[0].result.status == "ok"


def test_list_reports(vault, settings_ws, fx):
    mask_paths([fx["sample.txt"]], vault, settings_ws, NOW)
    lst = batch.list_reports()
    assert lst[0]["batch_id"] == "2026-12-04_01" and lst[0]["file_count"] == 1


def test_regenerate_uncheck_and_add(tmp_path, vault, settings_ws):
    src = tmp_path / "note.txt"
    src.write_text("付给宏达公司，另外财务部小李经手", "utf-8")
    r = mask_paths([src], vault, settings_ws, NOW)
    assert "宏达公司" not in Path(r.files[0].output).read_text("utf-8")
    r2 = regenerate(r.batch_id, ["宏达公司"], [("财务部小李", "person")], vault, settings_ws)
    text = Path(r2.files[0].output).read_text("utf-8")
    assert "宏达公司" in text and "财务部小李" not in text
    assert r2.batch_id == r.batch_id and "宏达公司" in vault.allow_display()


def test_regenerate_keeps_other_files_in_batch_dir(tmp_path, vault, settings_ws):
    src = tmp_path / "a.txt"
    src.write_text("联系人：王小明", "utf-8")
    r = mask_paths([src], vault, settings_ws, NOW)
    ai = Path(r.out_dir) / "AI结果.md"
    ai.write_text("x", "utf-8")
    regenerate(r.batch_id, [], [], vault, settings_ws)
    assert ai.exists()


def test_synced_workspace_warned(tmp_path, vault, fx, monkeypatch):
    s = settings.load()
    s.workspace = str(tmp_path / "OneDrive" / "ws")
    r = mask_paths([fx["sample.txt"]], vault, s, NOW)
    assert r.synced_warning == "OneDrive"


def test_path_with_spaces_and_chinese(tmp_path, vault, settings_ws):
    d = tmp_path / "我的 文件"
    d.mkdir()
    f = d / "客户 名单.csv"
    f.write_text("姓名,手机\n欧阳娜娜,13912345678\n", "utf-8")
    r = mask_paths([f], vault, settings_ws, NOW)
    assert r.files[0].result.status == "ok"
    assert "欧阳娜娜" not in Path(r.files[0].output).read_text("utf-8")


def test_vault_saved_after_batch(vault, settings_ws, fx):
    mask_paths([fx["sample.txt"]], vault, settings_ws, NOW)
    assert vault.path.exists()
