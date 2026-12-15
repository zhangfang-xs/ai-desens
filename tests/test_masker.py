import pytest

from desens.detect import DetectContext
from desens.detect.names import default_allowlist
from desens.masker import MaskSession, RestoreSession, leak_scan
from desens.settings import _default_keywords
from desens.types import CATEGORIES
from desens.vault import Vault

S = "请帮我计算：北京宏达餐饮管理有限公司的采购员张三（手机号13800138000），10月采购额为120000元"


@pytest.fixture
def vault(tmp_path):
    return Vault.open(tmp_path / "v.dat")


def ctx(**kw):
    base = dict(enabled=set(CATEGORIES), names={}, allow=default_allowlist(), header_keywords=_default_keywords())
    base.update(kw)
    return DetectContext(**base)


def test_mask_then_restore_roundtrip(vault):
    m = MaskSession(vault, ctx(), "sc")
    out = m.text(S, "a.txt")
    assert "张三" not in out and "13800138000" not in out and "宏达" not in out and "120000" in out
    assert RestoreSession(vault).text(out, "a.txt") == S


def test_replacements_recorded(vault):
    m = MaskSession(vault, ctx(), "sc")
    m.text(S, "a.txt")
    m.text("采购员张三", "b.txt")
    r = {x.original: x for x in m.replacements()}
    assert r["张三"].code == "[人名_001]" and r["张三"].count == 2 and r["张三"].files == {"a.txt", "b.txt"}
    assert r["13800138000"].category == "mobile"


def test_same_code_across_files(vault):
    m = MaskSession(vault, ctx(), "sc")
    assert m.text("采购员张三", "a").replace("采购员", "") == m.text("经办人：张三", "b").replace("经办人：", "")


def test_restore_tolerates_ai_rewrites(vault):
    vault.code_for("person", "张三")
    r = RestoreSession(vault)
    assert r.text("【人名_001】、人名_001、[人名 001]、［人名＿００１］", "x") == "张三、张三、张三、张三"
    assert r.count == 4


def test_restore_unknown_code_listed(vault):
    r = RestoreSession(vault)
    assert r.text("[人名_999]", "x") == "[人名_999]"
    assert r.unknown == {"[人名_999]": {"x"}}


def test_no_half_replacement(vault):
    m = MaskSession(vault, ctx(names={"张三": "person"}), "sc")
    assert "丰" not in m.text("这笔款是张三丰经手的", "a")


def test_literal_catches_leftovers(vault):
    m = MaskSession(vault, ctx(), "sc")
    m.text("联系人：王小明", "a")
    assert m.literal("备注写着王小明") == "备注写着[人名_001]"
    assert m.literal("王小明明") == "[人名_001]明"


def test_literal_xml_escapes(vault):
    m = MaskSession(vault, ctx(names={"a&b贸易有限公司": "company"}), "sc")
    m.text("A&B贸易有限公司", "a")
    assert m.literal_xml("<t>A&amp;B贸易有限公司</t>") == "<t>[公司_001]</t>"
    assert RestoreSession(vault).text("<t>[公司_001]</t>", "x", xml=True) == "<t>A&amp;B贸易有限公司</t>"


def test_source_already_has_code_text_flagged(vault):
    m = MaskSession(vault, ctx(), "sc")
    m.text("模板里写着[人名_001]", "t.docx")
    assert m.code_like_in_source == ["t.docx"]


def test_leak_scan_finds_variant():
    assert leak_scan([("word/document.xml", "…張 三…")], ["张三"]) == [("word/document.xml", "张三")]
    assert leak_scan([("a", "干净")], ["张三"]) == []


def test_bare_for_sheet_names(vault):
    assert MaskSession(vault, ctx(names={"宏达": "company"}), "sc").bare("宏达", "a") == "公司_001"


def test_forced_cell(vault):
    m = MaskSession(vault, ctx(), "sc")
    assert m.text("欧阳娜娜", "a", forced="person") == "[人名_001]"


def test_tc_style(vault):
    m = MaskSession(vault, ctx(), "tc")
    assert m.text("手机13800138000", "a") == "手机[手機_001]"


def test_literal_counts_in_report(vault):
    m = MaskSession(vault, ctx(), "sc")
    m.text("联系人：王小明", "a.docx")
    m.literal("备注王小明", "b.csv")
    m.literal_xml("<t>王小明</t>", "c.xlsx")
    r = {x.original: x for x in m.replacements()}["王小明"]
    assert r.count == 3 and r.files == {"a.docx", "b.csv", "c.xlsx"}


def test_literal_sub_many_originals_longest_first():
    from desens.masker import literal_sub
    mp = {f"客户{i:04d}号": f"[公司_{i:03d}]" for i in range(300)}
    mp["张三"] = "[人名_001]"
    mp["张三丰"] = "[人名_002]"
    s = "客户0007号和张三丰、张三，客户0299号"
    assert literal_sub(s, mp) == "[公司_007]和[人名_002]、[人名_001]，[公司_299]"
