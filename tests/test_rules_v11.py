"""1.1.0 號碼規則：15 位身份證、過 Luhn 的長數字收緊；新增護照、通行證、車牌、微信/QQ。"""
from desens.detect import detect, rules
from desens.types import CATEGORIES

ALL = set(CATEGORIES)
ORDER16 = "2026121500001235"          # 以年月開頭的單號，碰巧過 Luhn
CARD62 = "6222021234567890128"        # 銀聯卡號樣子，過 Luhn


def cats(text):
    return [(h.category, h.text) for h in rules.find(text, ALL)]


# ---------- 收緊 ----------
def test_15_digit_needs_context():
    assert ("idcard", "110105491231002") not in cats("订单 110105491231002")
    assert ("idcard", "110105491231002") in cats("身份证 110105491231002")
    assert not any(c == "idcard" for c, _ in cats("身份证 990105491231002"))      # 區劃不合法


def test_18_digit_unchanged():
    assert ("idcard", "11010519491231002X") in cats("号码11010519491231002X")


def test_luhn_order_number_not_card():
    assert rules.luhn_ok(ORDER16)
    assert not any(c == "account" for c, _ in cats("订单 " + ORDER16))
    assert ("account", ORDER16) in cats("卡号 " + ORDER16)


def test_card_by_bin():
    assert ("account", CARD62) in cats("转入 " + CARD62)
    assert ("account", "4111111111111111") in cats("4111111111111111")


def test_forced_idcard_15_in_header_column(ctx):
    hits = detect("110105491231002", ctx(), forced="idcard")
    assert [(h.category, h.text) for h in hits] == [("idcard", "110105491231002")]


# ---------- 新類別 ----------
from desens.codes import find_codes, format_code  # noqa: E402


def test_passport():
    assert ("passport", "E12345678") in cats("护照号 E12345678")
    assert ("passport", "EA1234567") in cats("護照：EA1234567")
    assert not any(c == "passport" for c, _ in cats("型号 E12345678"))


def test_permit():
    assert ("permit", "C12345678") in cats("港澳通行证 C12345678")
    assert ("permit", "H1234567801") in cats("回乡证 H1234567801")
    assert not any(c == "permit" for c, _ in cats("编号 C12345678"))


def test_plate():
    assert ("plate", "京A12345") in cats("车牌京A12345")
    assert ("plate", "粤B·D12345") in cats("粤B·D12345 新能源")
    assert ("plate", "滬A 12345") in cats("滬A 12345")
    assert not any(c == "plate" for c, _ in cats("京A1234"))
    assert not any(c == "plate" for c, _ in cats("京I12345"))
    assert not any(c == "plate" for c, _ in cats("京A12O45"))


def test_im():
    assert ("im", "zhang_san88") in cats("微信：zhang_san88")
    assert ("im", "123456789") in cats("QQ号 123456789")
    assert not any(c == "im" for c, _ in cats("订单 123456789"))


def test_forced_new_categories(ctx):
    c = ctx()
    assert [h.category for h in detect("E12345678", c, forced="passport")] == ["passport"]
    assert [h.category for h in detect("京A12345", c, forced="plate")] == ["plate"]
    assert [h.category for h in detect("wxid_abc123", c, forced="im")] == ["im"]


def test_new_codes_roundtrip_labels():
    assert format_code("plate", 1, "sc") == "[车牌_001]"
    assert format_code("im", 1, "tc") == "[社交_001]"
    assert [x[2] for x in find_codes("[車牌_002] [护照_003] [通行證_004] [社交_005]")] == \
        ["plate", "passport", "permit", "im"]


def test_old_codes_unchanged():
    assert format_code("person", 3, "sc") == "[人名_003]" and format_code("account", 1, "tc") == "[賬號_001]"
