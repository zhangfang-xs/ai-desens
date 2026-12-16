"""JSON：鍵名不換、字符串值換、整個是號碼的數字值換成代號（還原時變回數字）。"""
import json

from desens.formats import handler_for, jsonfile
from desens.masker import MaskSession, RestoreSession


def _mask(tmp_path, vault, ctx, data, raw=None):
    src = tmp_path / "a.json"
    src.write_text(raw if raw is not None else json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    dst = tmp_path / "m.json"
    r = jsonfile.mask_file(src, dst, MaskSession(vault, ctx()))
    return r, dst


def test_json_strings_masked_keys_kept(tmp_path, vault, ctx):
    r, dst = _mask(tmp_path, vault, ctx, {"客户": "北京宏达餐饮管理有限公司", "联系人": "张三"})
    out = json.loads(dst.read_text("utf-8"))
    assert set(out) == {"客户", "联系人"} and out["客户"].startswith("[公司_") and out["联系人"].startswith("[人名_")
    assert r.status == "ok" and r.leaks == []


def test_json_number_phone(tmp_path, vault, ctx):
    _, dst = _mask(tmp_path, vault, ctx, {"tel": 13800138000, "amount": 12580})
    out = json.loads(dst.read_text("utf-8"))
    assert out["tel"].startswith("[手机_") and out["amount"] == 12580
    back = tmp_path / "r.json"
    jsonfile.restore_file(dst, back, RestoreSession(vault))
    assert json.loads(back.read_text("utf-8")) == {"tel": 13800138000, "amount": 12580}


def test_json_invalid_falls_back(tmp_path, vault, ctx):
    r, dst = _mask(tmp_path, vault, ctx, None, raw='{"联系人": "张三",}')
    assert r.status == "ok" and "不是合法的 JSON" in r.note and "张三" not in dst.read_text("utf-8")


def test_json_nested_list(tmp_path, vault, ctx):
    _, dst = _mask(tmp_path, vault, ctx, {"rows": [{"姓名": "张三", "手机": "13800138000"}, ["联系人：王小明"]]})
    t = dst.read_text("utf-8")
    assert "张三" not in t and "13800138000" not in t and "王小明" not in t


def test_json_restore_text_inside_strings(tmp_path, vault, ctx):
    _, dst = _mask(tmp_path, vault, ctx, {"note": "联系人：张三"})
    ai = tmp_path / "ai.json"
    code = json.loads(dst.read_text("utf-8"))["note"].split("：")[1]
    ai.write_text(json.dumps({"summary": f"由{code}负责"}, ensure_ascii=False), "utf-8")
    back = tmp_path / "r.json"
    jsonfile.restore_file(ai, back, RestoreSession(vault))
    assert json.loads(back.read_text("utf-8")) == {"summary": "由张三负责"}


def test_json_handler():
    from pathlib import Path
    assert handler_for(Path("a.json")) is jsonfile and handler_for(Path("a.json"), for_restore=True) is jsonfile
