"""整體審查 C1、C2：佔位詞和猜測詞不能被永久記入名單。"""
from desens.masker import MaskSession


def test_placeholders_in_forced_columns_not_masked(vault, ctx):
    m = MaskSession(vault, ctx(), "sc")
    for v, cat in (("0", "phone"), ("-", "phone"), ("无", "mobile"), ("合计", "person"), ("小计", "person"),
                   ("N/A", "person"), ("暂无", "mobile"), ("张", "person"), ("—", "company"), ("不详", "person")):
        assert m.text(v, "a.csv", forced=cat) == v, v
    assert vault.entries() == []


def test_forced_structured_category_needs_valid_value(vault, ctx):
    m = MaskSession(vault, ctx(), "sc")
    assert m.text("12", "a.csv", forced="mobile") == "12"
    assert m.text("13800138000", "a.csv", forced="mobile").startswith("[手机_")
    assert m.text("见附件", "a.csv", forced="idcard") == "见附件"


def test_csv_with_placeholder_column_keeps_numbers(tmp_path, vault, ctx):
    from desens.formats import textfile
    src = tmp_path / "a.csv"
    src.write_text("姓名,电话,金额,日期\n张三,0,1200.50,2026-10-01\n合计,-,1200.50,\n", "utf-8")
    dst = tmp_path / "o.csv"
    textfile.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    t = dst.read_text("utf-8")
    assert "1200.50" in t and "2026-10-01" in t and "合计" in t and "张三" not in t


def test_unsure_hits_not_promoted_to_names(vault, ctx):
    m = MaskSession(vault, ctx(), "sc")
    m.text("这笔款是李建国经手的", "a.txt")        # 正文猜的人名，拿不準
    m.text("付给宏达公司", "a.txt")                # 弱後綴公司，拿不準
    m.text("联系人：王小明", "a.txt")              # 帶冒號的稱謂，確定
    kn = vault.known_names()
    assert "王小明" in kn and "李建国" not in kn and "宏达公司" not in kn


def test_short_entries_never_known_names(vault):
    vault.code_for("phone", "0")
    vault.code_for("person", "张")
    assert vault.known_names() == {}


def test_literal_ignores_one_char_originals(vault, ctx):
    m = MaskSession(vault, ctx(), "sc")
    m._record("0", "phone", True, "[电话_001]", "a")
    assert m.literal("1200.50 和 2026-10-01", "b") == "1200.50 和 2026-10-01"


def test_free_text_false_positives(vault, ctx):
    from desens.detect import detect
    for s in ("成本是金额的一部分", "这是高质量的产品", "周末的江湖", "黄金的温度", "程序来了"):
        assert [h.text for h in detect(s, ctx()) if h.category == "person"] == [], s


def test_generic_company_phrases_not_companies(vault, ctx):
    from desens.detect import detect
    for s in ("其他子公司的收入并入集团", "多家上市公司", "向保险公司索赔", "本公司"):
        assert [h.text for h in detect(s, ctx()) if h.category == "company"] == [], s
    assert [h.text for h in detect("付款给宏达集团", ctx()) if h.category == "company"] == ["宏达集团"]


def test_list_person_followed_by_cjk_is_unsure(vault, ctx):
    from desens.detect import detect
    h = [x for x in detect("师父张三丰教的太极", ctx(names={"张三": "person"})) if x.text == "张三"][0]
    assert h.sure is False
    h = [x for x in detect("张三的报销单", ctx(names={"张三": "person"})) if x.text == "张三"][0]
    assert h.sure is True
