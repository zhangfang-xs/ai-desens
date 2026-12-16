"""規則層：證件號、手機、座機、卡號/賬號、統一社會信用代碼、郵箱、地址、（可選）日期。"""
from __future__ import annotations

import re

from ..types import Hit

_NB = r"(?<![0-9A-Za-z])(?<!\d\.)"   # 左邊不是數字字母，也不是小數點後面（0.4609929078… 不是卡號）
_NA = r"(?![0-9A-Za-z])(?!\.\d)"    # 右邊不是數字字母，也不是小數的整數部分

_ID_W = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_USCC_A = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_USCC_W = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)


def _date_ok(y: int, m: int, d: int) -> bool:
    return 1 <= m <= 12 and 1 <= d <= 31 and 1900 <= y <= 2100


def idcard_ok(s: str) -> bool:
    s = s.upper()
    if len(s) == 18 and s[:17].isdigit():
        if not _date_ok(int(s[6:10]), int(s[10:12]), int(s[12:14])):
            return False
        return "10X98765432"[sum(int(c) * w for c, w in zip(s[:17], _ID_W)) % 11] == s[17]
    if len(s) == 15 and s.isdigit():
        return _date_ok(1900 + int(s[6:8]), int(s[8:10]), int(s[10:12]))
    return False


_PROVINCES = {"11", "12", "13", "14", "15", "21", "22", "23", "31", "32", "33", "34", "35", "36", "37", "41", "42",
              "43", "44", "45", "46", "50", "51", "52", "53", "54", "61", "62", "63", "64", "65", "71", "81", "82",
              "83"}
_ID_CTX = ("身份证", "身份證", "证件", "證件", "id")


def region_ok(s: str) -> bool:
    """身份證前兩位是省級行政區劃代碼。"""
    return s[:2] in _PROVINCES


def order_like(d: str) -> bool:
    """像單號：以 19xx/20xx 年加 01–12 月開頭。"""
    return len(d) >= 6 and d[:2] in ("19", "20") and d[4:6].isdigit() and 1 <= int(d[4:6]) <= 12


def bin_ok(d: str) -> bool:
    """常見發卡行前綴：銀聯 62、Visa 4、萬事達 51–55 和 2221–2720、運通 34/37、JCB 35。"""
    return (d.startswith(("62", "60", "4", "34", "37", "35", "9558", "9559")) or (d[:2].isdigit() and 51 <= int(d[:2]) <= 55)
            or (d[:4].isdigit() and 2221 <= int(d[:4]) <= 2720))


def _ctx_before(text: str, start: int, words, n: int = 8) -> bool:
    ctx = text[max(0, start - n):start].lower()
    return any(k in ctx for k in words)


def luhn_ok(s: str) -> bool:
    if not s.isdigit():
        return False
    total = 0
    for i, c in enumerate(reversed(s)):
        d = int(c)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def uscc_ok(s: str) -> bool:
    if len(s) != 18 or any(c not in _USCC_A for c in s):
        return False
    return _USCC_A[(31 - sum(_USCC_A.index(c) * w for c, w in zip(s[:17], _USCC_W)) % 31) % 31] == s[17]


_ID_RE = re.compile(_NB + r"(?:\d{17}[\dXx]|\d{15})" + _NA)
_USCC_RE = re.compile(_NB + r"[0-9A-HJ-NP-RTUWXY]{2}\d{6}[0-9A-HJ-NP-RTUWXY]{10}" + _NA)
_NUM_RE = re.compile(_NB + r"(?:\d{4}(?:[ -]\d{4}){2,4}(?:[ -]\d{1,4})?|\d{12,22})" + _NA)
_MOBILE_RE = re.compile(r"(?<![0-9A-Za-z+])(?:\+?86[\s-]?)?1[3-9]\d(?:[\s-]?\d{4}){2}" + _NA)
_PHONE_RE = re.compile(_NB + r"(?:\(0\d{2,3}\)\s*|（0\d{2,3}）\s*|0\d{2,3}[-\s])\d{3,4}[-\s]?\d{4}"
                       r"(?:\s*(?:转|轉|ext\.?|分机|分機|-)\s*\d{1,6})?" + _NA)
_EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])")
_DATE_RE = re.compile(_NB + r"(?:\d{4}年\d{1,2}月\d{1,2}日|\d{4}[-/.]\d{1,2}[-/.]\d{1,2})" + _NA)

_ACCT_CTX = ("账号", "帐号", "賬號", "帳號", "账户", "帐户", "賬戶", "帳戶", "开户", "開戶", "卡号", "卡號",
             "acct", "account", "a/c", "转入", "轉入", "转账", "轉賬", "转帐", "轉帳", "汇入", "匯入",
             "汇款", "匯款", "收款", "付款")

_ADDR_SUFFIX = r"(?:自治区|自治區|特别行政区|街道|号院|號院|号楼|號樓|大道|单元|單元|省|市|区|區|县|縣|旗|镇|鎮|乡|鄉|路|街|道|巷|弄|里|村|号|號|栋|棟|幢|座|楼|樓|层|層|室)"
_ADDR_RE = re.compile(r"(?:[一-龥A-Za-z0-9]{1,12}?" + _ADDR_SUFFIX + r"){2,}")
_ADDR_END = re.compile(r"(?:号院|號院|号楼|號樓|单元|單元|号|號|室|楼|樓|栋|棟|幢|层|層|弄)$")

_PASSPORT_RE = re.compile(_NB + r"(?:[EGKPSD]\d{8}|E[A-HJ-NP-Z]\d{7})" + _NA)
_PASSPORT_CTX = ("护照", "護照", "passport")
_PERMIT_RE = re.compile(_NB + r"(?:C[0-9A-HJ-NP-Z]\d{7}|L\d{8}|[HM]\d{8}(?:\d{2})?|\d{8})" + _NA)
_PERMIT_CTX = ("通行证", "通行證", "回乡证", "回鄉證", "台胞证", "台胞證", "港澳", "往来台湾", "往來台灣", "往来大陆",
               "往來大陸")   # 「往来」單獨出現是會計用語（往来款），不算
_PLATE_PROV = "京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼滬雲遼魯蘇贛晉陝閩貴粵寧瓊"
PLATE_RE = re.compile(r"(?<![0-9A-Za-z])[" + _PLATE_PROV + r"][A-HJ-NP-Z][·•\s]?"
                      r"(?:[A-HJ-NP-Z0-9]{5,6}|[A-HJ-NP-Z0-9]{4}[挂掛学學警港澳])(?![0-9A-Za-z])")
# 「wx」「微信」後面要有冒號或「号」才算（「用wxPython」「微信 Meituan」不是賬號）
_WX_RE = re.compile(r"(?<![A-Za-z])(?:(?:微信|weixin|wechat|wx)\s*(?:号|號)?\s*[:：]|微信[号號])\s*"
                    r"([A-Za-z][-_A-Za-z0-9]{5,19})(?![-_A-Za-z0-9])", re.I)
_QQ_RE = re.compile(r"(?:QQ|ＱＱ)(?:号|號|群)?\s*[:：]?\s*([1-9]\d{4,10})(?!\d)", re.I)
IM_ID_RE = re.compile(r"[A-Za-z][-_A-Za-z0-9]{5,19}")

_PRIORITY = ["idcard", "uscc", "email", "passport", "permit", "plate", "im", "account", "mobile", "phone", "date",
             "address"]


def _hits_for(cat: str, text: str) -> list[Hit]:
    out: list[Hit] = []
    if cat == "idcard":
        for m in _ID_RE.finditer(text):
            s = m.group()
            if not idcard_ok(s):
                continue
            if len(s) == 15 and not (region_ok(s) and _ctx_before(text, m.start(), _ID_CTX)):
                continue           # 15 位老身份證沒有校驗位，很容易和單號、編號撞：要合法區劃和上下文
            out.append(Hit(m.start(), m.end(), cat, s, "rule", True))
    elif cat == "uscc":
        for m in _USCC_RE.finditer(text):
            if uscc_ok(m.group()):
                out.append(Hit(m.start(), m.end(), cat, m.group(), "rule", True))
    elif cat == "account":
        for m in _NUM_RE.finditer(text):
            digits = re.sub(r"[ -]", "", m.group())
            has_ctx = _ctx_before(text, m.start(), _ACCT_CTX)
            card = 16 <= len(digits) <= 19 and luhn_ok(digits) and (bin_ok(digits) and not order_like(digits))
            if card or (12 <= len(digits) <= 22 and has_ctx):
                out.append(Hit(m.start(), m.end(), cat, m.group(), "rule", True))
    elif cat in ("passport", "permit"):
        rx, words = (_PASSPORT_RE, _PASSPORT_CTX) if cat == "passport" else (_PERMIT_RE, _PERMIT_CTX)
        out = [Hit(m.start(), m.end(), cat, m.group(), "rule", True) for m in rx.finditer(text)
               if _ctx_before(text, m.start(), words, 10)]
    elif cat == "plate":
        out = [Hit(m.start(), m.end(), cat, m.group(), "rule", True) for m in PLATE_RE.finditer(text)]
    elif cat == "im":
        out = [Hit(m.start(1), m.end(1), cat, m.group(1), "rule", True)
               for rx in (_WX_RE, _QQ_RE) for m in rx.finditer(text)]
    elif cat == "mobile":
        out = [Hit(m.start(), m.end(), cat, m.group(), "rule", True) for m in _MOBILE_RE.finditer(text)]
    elif cat == "phone":
        out = [Hit(m.start(), m.end(), cat, m.group(), "rule", True) for m in _PHONE_RE.finditer(text)]
    elif cat == "email":
        out = [Hit(m.start(), m.end(), cat, m.group(), "rule", True) for m in _EMAIL_RE.finditer(text)]
    elif cat == "date":
        out = [Hit(m.start(), m.end(), cat, m.group(), "rule", True) for m in _DATE_RE.finditer(text)]
    elif cat == "address":
        for m in _ADDR_RE.finditer(text):
            s = m.group()
            # 收縮到以門牌類後綴結尾，而且要帶數字，才算「詳細地址」
            while s and not _ADDR_END.search(s):
                s = s[:-1]
            if len(s) >= 6 and re.search(r"\d", s):
                out.append(Hit(m.start(), m.start() + len(s), cat, s, "rule", False))
    return out


def find(text: str, enabled: set[str]) -> list[Hit]:
    from . import Intervals
    iv = Intervals()
    taken: list[Hit] = []
    for cat in _PRIORITY:
        if cat not in enabled:
            continue
        taken += [h for h in _hits_for(cat, text) if iv.add(h.start, h.end)]
    return sorted(taken, key=lambda h: h.start)
