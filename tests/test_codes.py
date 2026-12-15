import pytest

from desens.codes import find_codes, format_code


def test_format_code():
    assert format_code("person", 3) == "[人名_003]"
    assert format_code("mobile", 12, style="tc") == "[手機_012]"
    assert format_code("company", 7, bare=True) == "公司_007"
    assert format_code("person", 1234) == "[人名_1234]"


@pytest.mark.parametrize("s", ["[人名_003]", "【人名_003】", "［人名＿００３］", "人名_003",
                               "[人名 003]", "【人名-003】", "[人名003]"])
def test_find_codes_tolerant(s):
    assert [(c, n) for _, _, c, n in find_codes("见" + s + "表")] == [("person", 3)]


def test_find_codes_span_covers_brackets():
    t = "见【人名_003】表"
    s, e, _, _ = find_codes(t)[0]
    assert t[s:e] == "【人名_003】"


def test_find_codes_tc_label():
    assert find_codes("[身份證_002]")[0][2:] == ("idcard", 2)


def test_find_codes_ignores_plain_numbers():
    assert find_codes("人名单003页") == []
    assert find_codes("人名_03") == []


def test_find_codes_bare_sheet_name():
    assert [(c, n) for _, _, c, n in find_codes("公司_007")] == [("company", 7)]


def test_plain_text_with_numbers_is_not_a_code():
    for s in ("公司2026年利润", "电话13800138000", "日期20261001", "地址1001室", "手机 13800138000"):
        assert find_codes(s) == [], s
