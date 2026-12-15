"""公司簡稱：從全稱推出核心詞（「北京宏达餐饮管理有限公司」→「宏达」）。

去掉括號裡的分公司地名、法律形式後綴、開頭的省市名、結尾的行業詞，剩下 2–6 個字的就是簡稱。
推出來的簡稱只作「拿不準」的命中（標黃），不進名單。
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..normalize import normalize

_SUFFIX = ("股份有限公司", "有限责任公司", "有限公司", "集团", "分公司", "子公司", "公司", "事务所", "合作社",
           "研究院", "研究所", "工作室", "商行", "门店", "酒店", "餐厅", "总部")
_REGIONS = (
    "中国", "中华", "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江", "江苏", "浙江", "安徽",
    "福建", "江西", "山东", "河南", "湖北", "湖南", "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海",
    "台湾", "内蒙古", "广西", "西藏", "宁夏", "新疆", "香港", "澳门", "深圳", "广州", "杭州", "南京", "苏州", "成都",
    "武汉", "西安", "郑州", "长沙", "青岛", "宁波", "厦门", "济南", "合肥", "福州", "东莞", "佛山", "无锡", "大连",
    "沈阳", "昆明", "哈尔滨", "长春", "石家庄", "太原", "南昌", "南宁", "贵阳", "兰州", "海口", "呼和浩特", "乌鲁木齐",
    "银川", "西宁", "拉萨", "珠海", "中山", "惠州", "温州", "绍兴", "嘉兴", "常州", "徐州", "烟台", "潍坊", "泉州",
    "朝阳", "海淀", "浦东", "南山", "福田", "天河")
_REGION_TAIL = ("特别行政区", "自治区", "新区", "省", "市", "区", "县")
_INDUSTRY = (
    "餐饮管理", "企业管理", "物业管理", "信息技术", "网络科技", "电子商务", "文化传媒", "建筑工程", "房地产开发",
    "国际贸易", "进出口", "供应链", "实业发展", "人力资源", "新材料", "生物科技", "医药科技", "智能科技",
    "餐饮", "管理", "科技", "技术", "信息", "网络", "贸易", "商贸", "实业", "投资", "发展", "咨询", "服务", "传媒",
    "文化", "建筑", "工程", "物流", "电子", "食品", "医药", "生物", "能源", "环保", "材料", "机械", "设备", "制造",
    "汽车", "房地产", "置业", "物业", "装饰", "广告", "教育", "旅游", "农业", "控股", "股份", "财务", "会计",
    "商业", "零售", "百货", "健康", "智能", "软件", "数据", "国际", "工贸", "经贸", "实业")
_GENERIC = {"中国", "中华", "国际", "华夏", "东方", "环球", "世纪", "长城", "天下", "联合", "中外", "亚洲", "全球",
            "未来", "中联", "中心", "总部", "第一", "第二", "大众", "人民", "新华", "建设", "工商", "农业", "交通"}
_PARENS = re.compile(r"[(（][^)）]*[)）]")


@lru_cache(maxsize=4096)
def derive(full: str) -> frozenset[str]:
    s = _PARENS.sub("", normalize(full))
    if not any(s.endswith(x) for x in _SUFFIX):
        return frozenset()
    changed = True
    while changed:                                   # 「集团有限公司」這種連着的後綴
        changed = False
        for x in _SUFFIX:
            if s.endswith(x) and len(s) > len(x):
                s, changed = s[: -len(x)], True
                break
    changed = True
    while changed:                                   # 開頭的省、市、區
        changed = False
        for r in sorted(_REGIONS, key=len, reverse=True):
            if s.startswith(r):
                s, changed = s[len(r):], True
                break
        for t in _REGION_TAIL:
            if s.startswith(t):
                s, changed = s[len(t):], True
                break
    changed = True
    while changed:                                   # 結尾的行業詞
        changed = False
        for w in sorted(_INDUSTRY, key=len, reverse=True):
            if s.endswith(w) and len(s) > len(w):
                s, changed = s[: -len(w)], True
                break
    if not 2 <= len(s) <= 6 or s in _GENERIC or s in _REGIONS or s.isdigit():
        return frozenset()
    return frozenset({s})
