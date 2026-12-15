"""名單層、上下文人名、公司後綴。都在規範化文本上匹配，再映射回原文位置。"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from ..normalize import normalize, normalize_with_map
from ..types import Hit

_DATA = Path(__file__).resolve().parent.parent / "data"


@lru_cache(maxsize=1)
def surnames() -> tuple[str, ...]:
    words = _DATA.joinpath("surnames.txt").read_text("utf-8").split()
    return tuple(sorted(set(words), key=len, reverse=True))


@lru_cache(maxsize=1)
def _default_allow() -> frozenset[str]:
    out = set()
    for line in _DATA.joinpath("allowlist_default.txt").read_text("utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.add(normalize(line))
    return frozenset(out)


def default_allowlist() -> set[str]:
    return set(_default_allow())


# ---------- 前綴樹（最長匹配） ----------
class Trie:
    def __init__(self, items: dict[str, str]):
        self.root: dict = {}
        for word, val in items.items():
            if not word:
                continue
            node = self.root
            for ch in word:
                node = node.setdefault(ch, {})
            node["\0"] = val

    def scan(self, s: str) -> list[tuple[int, int, str]]:
        out = []
        i, n = 0, len(s)
        while i < n:
            node, j, best = self.root, i, None
            while j < n and s[j] in node:
                node = node[s[j]]
                j += 1
                if "\0" in node:
                    best = (j, node["\0"])
            if best:
                out.append((i, best[0], best[1]))
                i = best[0]
            else:
                i += 1
        return out


def _hit(text: str, nmap: list[int], a: int, b: int, cat: str, source: str, sure: bool) -> Hit:
    s, e = nmap[a], nmap[b - 1] + 1
    return Hit(s, e, cat, text[s:e], source, sure)


def list_hits(text: str, norm: str, nmap: list[int], trie: Trie, enabled: set[str]) -> list[Hit]:
    out = []
    for a, b, cat in trie.scan(norm):
        if cat not in enabled:
            continue
        # 名單裡的人名後面緊跟一個漢字（「张三」→「张三丰」），可能是另一個更長的名字：照換，但標黃讓人確認
        sure = not (cat == "person" and b < len(norm) and _is_cjk_char(norm[b]) and norm[b] not in _NAME_STOP)
        out.append(_hit(text, nmap, a, b, cat, "list", sure))
    return out


def _is_cjk_char(c: str) -> bool:
    return "一" <= c <= "鿿"


def find_list(text: str, names: dict[str, str], allow: set[str]) -> list[Hit]:
    norm, nmap = normalize_with_map(text)
    return [h for h in list_hits(text, norm, nmap, Trie(names), set(names.values()))
            if normalize(h.text) not in allow]


# ---------- 公司 / 機構 ----------
_STRONG = ("有限责任公司", "股份有限公司", "有限公司", "集团", "分公司", "子公司", "事务所", "合作社", "研究院", "研究所")
_WEAK = ("公司", "工作室", "商行", "门店", "酒店", "餐厅")
_SUFFIX_RE = re.compile("|".join(sorted(_STRONG + _WEAK, key=len, reverse=True)))
_COMPANY_STOP = ("帮我", "计算", "关于", "以及", "我们", "你们", "他们", "这家", "那家", "这个", "那个", "付给", "支付",
                 "收到", "来自", "其他", "其它", "多家", "各家", "全资", "下属", "旗下", "所属", "并入", "属于", "作为",
                 "包括", "其中", "上市", "我司", "贵司", "本", "该", "贵", "各",
                 "的", "和", "与", "及", "跟", "向", "给", "在", "是", "为", "对", "由", "从", "请",
                 # 報表科目和說明文字裡常見的動詞、虛詞（「取得子公司」「客户欠公司」「不管公司」）
                 "取得", "处置", "收购", "出售", "设立", "注销", "合并", "占用", "不管", "判断", "任何", "中间",
                 "可以", "老板", "被", "把", "欠", "或", "让", "看", "那么", "如果", "一家", "某",
                 "根据", "依据", "按照", "通过", "经过")
# 這些只是泛稱（「保險公司」「上市公司」「控股集團」），不是具體的公司名
_GENERIC_PREFIX = {"保险", "上市", "控股", "合资", "外资", "国有", "民营", "关联", "母", "子", "分", "总", "其他",
                   "多家", "科技", "贸易", "物流", "投资", "咨询", "会计", "律师", "建筑", "房地产", "互联网",
                   "医药", "餐饮", "教育", "食品", "汽车", "能源", "广告", "传媒", "文化", "电子", "软件", "网络",
                   "金融", "证券", "基金", "银行", "信托", "租赁", "物业", "中介", "快递", "空壳", "目标", "标的",
                   "被投资", "竞争对手", "同行", "大", "小", "新", "老", "好", "这类",
                   "电力", "供电", "自来水", "燃气", "电信", "税务", "保洁", "运输"}
_COMPANY_CHAR = re.compile(r"[一-鿿A-Za-z0-9()（）·&]")


def company_hits(text: str, norm: str, nmap: list[int]) -> list[Hit]:
    out = []
    for m in _SUFFIX_RE.finditer(norm):
        k = m.start() - 1
        while k >= 0 and m.start() - k <= 30 and _COMPANY_CHAR.match(norm[k]):
            if any(norm[max(0, k - len(w) + 1):k + 1] == w for w in _COMPANY_STOP):
                break
            k -= 1
        a = k + 1
        pre = norm[a:m.start()]
        if m.start() - a < 2 or pre in _GENERIC_PREFIX:
            continue
        if pre.count(")") + pre.count("）") > pre.count("(") + pre.count("（"):   # 「到年底）公司」
            continue
        sure = m.group() in _STRONG
        if not sure:          # 只有「公司」這種弱後綴：括號後面直接接、或「·」隔開的，多半是說明文字
            if pre.endswith((")", "）")):
                continue
            if "·" in pre:
                a += pre.rindex("·") + 1
                if m.start() - a < 2 or norm[a:m.start()] in _GENERIC_PREFIX:
                    continue
        out.append(_hit(text, nmap, a, m.end(), "company", "rule", sure))
    return out


# ---------- 人名（上下文） ----------
_LABELS = ("法定代表人", "客户经理", "姓名", "联系人", "联络人", "经办人", "负责人", "采购员", "业务员", "收款人",
           "付款人", "法人", "会计", "出纳", "领款人", "审核人", "制单人", "申请人", "报销人", "收件人", "寄件人",
           "签收人", "收货人", "开票人", "复核人")
_NAME_STOP = set("的了是在和与及负责等说给把被为向对从由将已于也都就还要会来去经签")


# 正文裡「猜」人名時不用的姓：這些字太常作普通詞用（由、和、于、时……）
_FREE_EXCLUDE = set("于万文和时明成向常安齐易平国来都信元但那相初门云容敬海花强区全应商原位计支丰公由"
                    "关甘包宁尚单季车连全乐南原燕楚满伊位海花权帅豆盖国平计宣相初门云来普浦戈伏薄雍"
                    "母修宿印隆战危玉银公利於居干但斯元束衣信展阴智幸奉植衡富闭由")


@lru_cache(maxsize=1)
def _person_res() -> tuple[re.Pattern, re.Pattern, re.Pattern]:
    sn = "|".join(surnames())
    free_sn = "|".join(s for s in surnames() if len(s) == 2 or s not in _FREE_EXCLUDE)
    lab = "|".join(sorted(_LABELS, key=len, reverse=True))
    colon = re.compile(r"(?:" + lab + r")\s*[:：]\s*([一-鿿·]{2,4})")
    given = r"(?:(?![" + "".join(sorted(_NAME_STOP)) + r"])[一-鿿])"      # 名字裡不會出現「的、是、負責……」
    plain_sn = "|".join(s for s in surnames() if s not in _NAME_STOP)       # 「负责人和时间」的「和」不當姓
    plain = re.compile(r"(?:" + lab + r")((?:" + plain_sn + r")" + given + r"{1,2})")
    free = re.compile(r"(?:(?<=[是由给向和与跟找请让叫把被将问,，。、:：;；\s(（])|^)((?:" + free_sn + r")" + given + r"{1,2}?)"
                      r"(?=经手|负责|签字|签收|审批|报销|领取|先生|女士|经理|总监|老师|同志)")
    return colon, plain, free


def _trim_name(s: str) -> str:
    while len(s) > 2 and s[-1] in _NAME_STOP:
        s = s[:-1]
    if len(s) == 4 and not any(s.startswith(x) for x in surnames() if len(x) == 2):
        s = s[:3]
        while len(s) > 2 and s[-1] in _NAME_STOP:
            s = s[:-1]
    return s


def _cut_at_space(text: str, nmap: list[int], a: int, b: int) -> int:
    """規範化時刪掉了中文之間的空格；原文裡名字中間有空格，就在空格處截斷（「李娜 电话」→「李娜」）。"""
    for k in range(a + 1, b):
        if any(c.isspace() for c in text[nmap[k - 1] + 1:nmap[k]]):
            return k
    return b


def context_hits(text: str, norm: str, nmap: list[int]) -> list[Hit]:
    colon, plain, free = _person_res()
    out: list[Hit] = []
    for rx, sure in ((colon, True), (plain, True)):
        for m in rx.finditer(norm):
            a = m.start(1)
            b = _cut_at_space(text, nmap, a, m.end(1))
            name = _trim_name(norm[a:b])
            if norm[a + len(name):a + len(name) + 1] in (":", "："):   # 「出纳:  制单:」：後面帶冒號的是下一個標籤
                continue
            if len(name) >= 2:
                out.append(_hit(text, nmap, a, a + len(name), "person", "context", sure))
    for m in free.finditer(norm):
        b = _cut_at_space(text, nmap, m.start(1), m.end(1))
        if b - m.start(1) >= 2:
            out.append(_hit(text, nmap, m.start(1), b, "person", "context", False))
    return out


def find_context(text: str) -> list[Hit]:
    norm, nmap = normalize_with_map(text)
    return context_hits(text, norm, nmap)


def find_companies(text: str) -> list[Hit]:
    norm, nmap = normalize_with_map(text)
    return company_hits(text, norm, nmap)
