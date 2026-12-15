"""表頭關鍵詞 → 類別。"""
from __future__ import annotations

import re

from ..normalize import normalize

# 表頭裡有這些字樣時，說明這列是數量、金額、日期之類，不按敏感列處理（如「计量单位」「单位成本」）
_NEGATIVE = ("计量", "数量", "单价", "价格", "金额", "成本", "日期", "时间", "编号", "编码", "类型", "类别",
             "状态", "备注", "数目", "个数", "人数", "次数", "比例", "占比")
# 表頭是短標籤，不是句子：帶句號、問號、逗號、引號的是說明文字（如「公司还能撑多久？」）
_SENTENCE = re.compile(r"[。，,？?！!；;“”\"…、]")
_PAREN = re.compile(r"[(（\[【][^)）\]】]*[)）\]】]")
_TRIM = re.compile(r"^[\s*＊#:：]+|[\s*＊#:：\d]+$")
# 關鍵詞前後允許的修飾（「往来单位名称」「联系人1」）；剩下別的字就不是表頭，而是數據（如「示例公司」「宏达公司」）
_PREFIX = ("往来", "对方", "收款", "付款", "合作", "所属", "开票", "销售", "采购", "主要", "交易", "签约", "申请",
           "购买方", "销售方", "购方", "销方", "委托", "承包", "施工", "建设", "监理", "业主", "甲方", "乙方",
           "经办", "联系", "实际", "本方", "我方", "客户", "供应商", "开户", "法定")
_AFFIX = ("名称", "全称", "简称", "姓名", "名字", "全名", "号码", "号", "信息", "代码", "详情", "代表")
# 一看就是表頭的詞（判斷「標籤｜值」排版時，右邊是這些就說明這一行是表頭行）
_HEADER_WORDS = {"部门", "岗位", "职务", "职位", "地区", "区域", "城市", "省份", "项目", "名称", "内容", "说明",
                 "摘要", "科目", "产品", "品名", "型号", "规格", "渠道", "门店", "分类", "级别", "等级", "性别",
                 "年龄", "学历", "序号", "指标", "方向", "结果", "规则", "用途", "事项", "原因", "部门名称"}
_HEADER_END = tuple("额率量数价费税期日年月值比计")


def _core(h: str) -> str:
    return _TRIM.sub("", _PAREN.sub("", h)).strip()


def _strip_affixes(rest: str, kw_norm: set[str]) -> str:
    changed = True
    while rest and changed:
        changed = False
        for p in sorted(_PREFIX + tuple(kw_norm), key=len, reverse=True):
            if p and rest.startswith(p):
                rest, changed = rest[len(p):], True
                break
        for a in sorted(_AFFIX + tuple(kw_norm), key=len, reverse=True):
            if a and rest.endswith(a):
                rest, changed = rest[: -len(a)], True
                break
    return rest


def category_for_header(header: str, keywords: dict[str, list[str]]) -> str | None:
    h = normalize(header or "")
    # 表頭一般很短、不帶長數字；「客户来电139…」這種是數據，不是表頭
    if not h or len(h) > 12 or sum(c.isdigit() for c in h) >= 3 or _SENTENCE.search(h):
        return None
    core = _core(h)
    best: tuple[int, str, str] | None = None
    kw_norm: set[str] = set()
    for cat, words in keywords.items():
        for w in words:
            n = normalize(w)
            if not n:
                continue
            kw_norm.add(n)
            if n in core and (best is None or len(n) > best[0]):
                best = (len(n), cat, n)
    if best is None:
        return None
    if any(neg in h and neg not in best[2] for neg in _NEGATIVE):
        return None
    i = core.index(best[2])
    if _strip_affixes(core[:i], kw_norm) or _strip_affixes(core[i + len(best[2]):], kw_norm):
        return None
    return best[1]


def looks_like_header(value: str, keywords: dict[str, list[str]]) -> bool:
    """這個格子像不像表頭（用來分辨「公司名称｜宏达」這種標籤和值，跟「客户｜金额」這種表頭行）。"""
    h = normalize(value or "")
    if not h:
        return False
    core = _core(h) or h
    return (category_for_header(value, keywords) is not None or any(neg in h for neg in _NEGATIVE)
            or core in _HEADER_WORDS or core.endswith(_HEADER_END))
