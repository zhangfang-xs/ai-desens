from desens.detect import DetectContext, detect
from desens.detect.headers import category_for_header
from desens.detect.names import default_allowlist
from desens.detect.ollama import make_client
from desens.settings import _default_keywords
from desens.types import CATEGORIES, Hit

S = "请帮我计算：北京宏达餐饮管理有限公司的采购员张三（手机号13800138000），10月采购额为120000元"
DEFAULT_KW = _default_keywords()


def ctx(**kw):
    base = dict(enabled=set(CATEGORIES), names={}, allow=default_allowlist(), header_keywords=DEFAULT_KW)
    base.update(kw)
    return DetectContext(**base)


def test_spec_example():
    got = {(h.category, h.text) for h in detect(S, ctx())}
    assert got == {("company", "北京宏达餐饮管理有限公司"), ("person", "张三"), ("mobile", "13800138000")}


def test_hits_sorted_and_positions_match():
    hs = detect(S, ctx())
    assert [h.start for h in hs] == sorted(h.start for h in hs)
    assert all(S[h.start:h.end] == h.text for h in hs)


def test_list_longest_match_wins():
    c = ctx(names={"张三": "person", "张三丰": "person"})
    assert [h.text for h in detect("张三丰和张三", c)] == ["张三丰", "张三"]


def test_company_contains_list_name_takes_longer():
    c = ctx(names={"宏达": "company"})
    assert [h.text for h in detect("北京宏达餐饮管理有限公司", c)] == ["北京宏达餐饮管理有限公司"]


def test_allowlist_blocks():
    assert detect("国家税务总局北京市税务局", ctx()) == []


def test_allowlist_blocks_list_name():
    c = ctx(names={"金蝶": "company"})
    assert detect("用金蝶记账", c) == []


def test_variant_spelling_hits_list():
    assert [h.text for h in detect("經辦人：張 三", ctx(names={"张三": "person"}))] == ["張 三"]


def test_label_colon_person_sure():
    h = detect("联系人：王小明，", ctx())[0]
    assert (h.text, h.sure) == ("王小明", True)


def test_label_colon_traditional_text():
    h = detect("聯繫人：陳大文。", ctx())[0]
    assert (h.category, h.text) == ("person", "陳大文")


def test_free_text_surname_guess_not_sure():
    h = [x for x in detect("这笔款是李建国经手的", ctx()) if x.category == "person"][0]
    assert h.text == "李建国" and h.sure is False


def test_weak_company_suffix_not_sure():
    h = [x for x in detect("付给宏达公司", ctx()) if x.category == "company"][0]
    assert h.text == "宏达公司" and h.sure is False


def test_forced_header_column():
    assert [(h.category, h.text) for h in detect(" 赵六 ", ctx(), forced="person")] == [("person", "赵六")]
    assert detect("12345", ctx(), forced="person") == []
    assert detect("", ctx(), forced="person") == []
    assert detect("财政部", ctx(), forced="company") == []
    h = detect("赵六", ctx(), forced="person", forced_source="field")[0]
    assert h.source == "field" and h.sure


def test_header_keywords():
    assert category_for_header("供应商名称", DEFAULT_KW) == "company"
    assert category_for_header("经办人", DEFAULT_KW) == "person"
    assert category_for_header(" 經辦人 ", DEFAULT_KW) == "person"
    assert category_for_header("金额", DEFAULT_KW) is None
    assert category_for_header("", DEFAULT_KW) is None
    assert category_for_header("计量单位", DEFAULT_KW) is None
    assert category_for_header("客户编号", DEFAULT_KW) is None
    assert category_for_header("员工人数", DEFAULT_KW) is None


def test_ollama_failure_is_silent():
    assert make_client("http://127.0.0.1:9", "x", timeout=0.5)("张三" * 20) == []


def test_model_hits_only_suggested_and_only_long_text():
    calls = []

    def fake(t):
        calls.append(t)
        i = t.find("某某")
        return [Hit(i, i + 2, "person", "某某", "model", True)] if i >= 0 else []
    c = ctx(ollama=fake)
    sugg = []
    assert detect("某某来了", c, suggestions=sugg) == [] and calls == []        # 太短不調模型
    long = "今天开会的时候某某来了，大家讨论了下季度的预算安排"
    assert [h for h in detect(long, c, suggestions=sugg) if h.source == "model"] == []   # 不直接換
    assert [h.text for h in sugg] == ["某某"] and not sugg[0].sure
    detect(long, c)                                                             # 不給 suggestions 就不調模型
    assert len(calls) == 1


def _people(t):
    return [h.text for h in detect(t, ctx()) if h.category == "person"]


def test_function_word_not_taken_as_surname():
    assert "由王" not in _people("本月共支出3.5万元，由王经理审批")


def test_name_stops_at_space():
    assert _people("联系人：李娜 电话：021-66668888") == ["李娜"]


def test_free_text_after_ba():
    assert "张伟" in _people("请把张伟报销的单据给出纳刘芳")


def test_cost_center_not_company():
    assert [h for h in detect("成本中心编码为CC1001，计量单位为千克", ctx()) if h.category == "company"] == []


def test_disabled_person_category():
    c = ctx(enabled=set(CATEGORIES) - {"person"})
    assert all(h.category != "person" for h in detect(S, c))


def test_generic_author_names_allowed():
    for s in ("openpyxl", "Administrator", "Microsoft Office User"):
        assert detect(s, ctx(), forced="person") == []


def test_data_row_is_not_a_header():
    assert category_for_header("客户来电13900000001", DEFAULT_KW) is None
    assert category_for_header("这是一段很长的说明文字其中提到了客户和供应商", DEFAULT_KW) is None
