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
