import pytest

from desens.detect import rules
from desens.types import CATEGORIES

ALL = set(CATEGORIES)


@pytest.mark.parametrize("text,cat,val", [
    ("手机13800138000。", "mobile", "13800138000"),
    ("电话+86 138-0013-8000", "mobile", "+86 138-0013-8000"),
    ("座机(010)8888-6666转123", "phone", "(010)8888-6666转123"),
    ("电话0755-88886666", "phone", "0755-88886666"),
    ("身份证号 11010519491231002X", "idcard", "11010519491231002X"),
    ("身份证440306199001011236", "idcard", "440306199001011236"),
    ("卡号6222020200112233446", "account", "6222020200112233446"),
    ("开户账号：110012345678901", "account", "110012345678901"),
    ("统一社会信用代码91110000100000000R", "uscc", "91110000100000000R"),
    ("代码 91440300MA5ABCDE1H 已登记", "uscc", "91440300MA5ABCDE1H"),
    ("邮箱 zhang.san@example.com", "email", "zhang.san@example.com"),
    ("地址：北京市朝阳区建国路88号3号楼1201室", "address", "北京市朝阳区建国路88号3号楼1201室"),
])
def test_rule_hits(text, cat, val):
    hits = [h for h in rules.find(text, ALL) if h.category == cat]
    assert [h.text for h in hits] == [val]
    h = hits[0]
    assert text[h.start:h.end] == val


def test_amounts_and_dates_untouched():
    assert rules.find("10月采购额为120000元，2026-10-31入账，订单号20261031000123", ALL) == []


def test_bad_checksum_idcard_absent():
    assert all(h.category != "idcard" for h in rules.find("110105194912310021", ALL))


def test_bad_checksum_uscc_absent():
    assert rules.find("91110000100000000X", ALL) == []


def test_long_number_without_context_and_bad_luhn_ignored():
    assert rules.find("流水号6222020200112233445", ALL) == []


def test_number_inside_longer_number_ignored():
    assert rules.find("编号1138001380001", ALL) == []


def test_disabled_category():
    assert rules.find("13800138000", {"email"}) == []


def test_date_only_when_enabled():
    assert rules.find("2026-10-31入账", ALL) == []
    assert [h.text for h in rules.find("2026年10月31日入账", ALL | {"date"})] == ["2026年10月31日"]
    assert [h.text for h in rules.find("于2026-10-31入账", ALL | {"date"})] == ["2026-10-31"]


def test_address_not_sure():
    h = [x for x in rules.find("地址：上海市浦东新区世纪大道100号", ALL) if x.category == "address"][0]
    assert h.sure is False


def test_validators():
    assert rules.idcard_ok("11010519491231002X") and not rules.idcard_ok("110105194912310021")
    assert rules.luhn_ok("6222020200112233446") and not rules.luhn_ok("6222020200112233445")
    assert rules.uscc_ok("91110000100000000R") and not rules.uscc_ok("91110000100000000X")
