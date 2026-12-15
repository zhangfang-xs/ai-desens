"""代號的生成和寬容解析（AI 常把代號寫歪）。"""
from __future__ import annotations

import re

from .types import LABELS

_LABEL_TO_CAT: dict[str, str] = {}
for _style in LABELS.values():
    for _cat, _lab in _style.items():
        _LABEL_TO_CAT[_lab] = _cat
for _alias, _cat in {"帐号": "account", "帳號": "account", "账戶": "account"}.items():
    _LABEL_TO_CAT.setdefault(_alias, _cat)

_LABEL_ALT = "|".join(sorted(map(re.escape, _LABEL_TO_CAT), key=len, reverse=True))
# 帶括號時分隔符可有可無（[人名 003]、【人名-003】、[人名003]）；
# 不帶括號時必須有下劃線（人名_003、工作表名 公司_007），否則「公司2026年」「电话13800138000」會被誤認。
# 公司簡稱的代號在編號後面帶「简称」（[公司_001简称]），AI 一看就知道和全稱 [公司_001] 是同一家
_ABBR = "简称|簡稱"
ABBR_SUFFIX = {"sc": "简称", "tc": "簡稱"}
_CODE_RE = re.compile(
    r"[\[【［]\s*(?P<l1>" + _LABEL_ALT + r")\s*(?:[_＿\-－]\s*|\s+)?(?P<n1>[0-9０-９]{3,})(?![0-9０-９])"
    r"(?:\s*[_＿\-－·]?\s*(?P<a1>" + _ABBR + r"))?\s*[\]】］]?"
    r"|(?P<l2>" + _LABEL_ALT + r")[_＿](?P<n2>[0-9０-９]{3,})(?![0-9０-９])(?P<a2>" + _ABBR + r")?"
)
_FW = str.maketrans("０１２３４５６７８９", "0123456789")


def format_code(category: str, number: int, style: str = "sc", bare: bool = False, abbr: bool = False) -> str:
    core = f"{LABELS[style][category]}_{number:03d}" + (ABBR_SUFFIX[style] if abbr else "")
    return core if bare else f"[{core}]"


def find_codes_ex(text: str) -> list[tuple[int, int, str, int, bool]]:
    """(開始, 結束, 類別, 編號, 是不是簡稱代號)"""
    out = []
    for m in _CODE_RE.finditer(text):
        if m.group("l1"):
            label, num, abbr = m.group("l1"), m.group("n1"), m.group("a1")
        else:
            label, num, abbr = m.group("l2"), m.group("n2"), m.group("a2")
        out.append((m.start(), m.end(), _LABEL_TO_CAT[label], int(num.translate(_FW)), bool(abbr)))
    return out


def find_codes(text: str) -> list[tuple[int, int, str, int]]:
    return [x[:4] for x in find_codes_ex(text)]
