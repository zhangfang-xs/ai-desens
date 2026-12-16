"""升級到 1.1.0：新類別默認打開、表頭詞補齊、舊版誤記的單號不再到處換（舊代號照樣能還原）。"""
import json

from conftest import NOW
from desens import settings
from desens.batch import mask_paths
from desens.paths import app_data_dir

OLD9 = ["person", "company", "mobile", "phone", "idcard", "account", "uscc", "email", "address"]
NEW4 = {"passport", "permit", "plate", "im"}
ORDER16 = "2026121500001235"
CARD62 = "6222021234567890128"


def _write_settings(d):
    p = app_data_dir() / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False), "utf-8")


def test_old_settings_get_new_categories():
    old_kw = {"person": ["姓名", "我的列"], "company": ["客户"]}
    _write_settings({"enabled": [c for c in OLD9 if c != "address"], "header_keywords": old_kw})
    s = settings.load()
    assert NEW4 <= s.enabled and "address" not in s.enabled
    assert "passport" in s.header_keywords and "plate" in s.header_keywords
    assert s.header_keywords["person"] == ["姓名", "我的列"]          # 用戶改過的不動


def test_user_turned_off_new_category_stays_off():
    _write_settings({"enabled": OLD9 + ["passport", "permit", "im"],
                     "known_categories": OLD9 + sorted(NEW4)})
    assert "plate" not in settings.load().enabled


def test_old_order_number_demoted(vault):
    c1 = vault.code_for("account", ORDER16, "sc", sure=True)
    c2 = vault.code_for("idcard", "990105491231002", "sc", sure=True)
    vault.code_for("account", CARD62, "sc", sure=True)
    assert vault.migrate_numbers_v11() == 2
    known = vault.known_names()
    assert ORDER16 not in known and "990105491231002" not in known and CARD62 in known
    num1 = int(c1.strip("[]").split("_")[1])
    num2 = int(c2.strip("[]").split("_")[1])
    assert vault.original_for("account", num1) == ORDER16 and vault.original_for("idcard", num2) == "990105491231002"
    assert vault.migrate_numbers_v11() == 0


def test_migration_survives_save(tmp_path):
    from desens.vault import Vault
    v = Vault.open(tmp_path / "m.dat")
    v.code_for("account", ORDER16, "sc", sure=True)
    v.migrate_numbers_v11()
    v.save()
    assert Vault.open(tmp_path / "m.dat").migrate_numbers_v11() == 0


def test_mask_runs_migration(tmp_path, vault):
    vault.code_for("account", ORDER16, "sc", sure=True)
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    f = tmp_path / "a.txt"
    f.write_text(f"订单 {ORDER16} 已发货", "utf-8")
    r = mask_paths([f], vault, s, NOW)
    assert ORDER16 in __import__("pathlib").Path(r.files[0].output).read_text("utf-8")
