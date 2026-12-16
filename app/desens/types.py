from __future__ import annotations

from dataclasses import dataclass

CATEGORIES: tuple[str, ...] = (
    "person", "company", "mobile", "phone", "idcard", "account", "uscc", "email", "address",
    "passport", "permit", "plate", "im",
)
ALL_CATEGORIES: tuple[str, ...] = CATEGORIES + ("date",)

LABELS: dict[str, dict[str, str]] = {
    "sc": {"person": "人名", "company": "公司", "mobile": "手机", "phone": "电话", "idcard": "身份证",
           "account": "账号", "uscc": "信用代码", "email": "邮箱", "address": "地址", "date": "日期",
           "passport": "护照", "permit": "通行证", "plate": "车牌", "im": "社交"},
    "tc": {"person": "人名", "company": "公司", "mobile": "手機", "phone": "電話", "idcard": "身份證",
           "account": "賬號", "uscc": "信用代碼", "email": "郵箱", "address": "地址", "date": "日期",
           "passport": "護照", "permit": "通行證", "plate": "車牌", "im": "社交"},
}

CATEGORY_NAMES_ZH: dict[str, str] = {
    "person": "人名", "company": "公司/機構", "mobile": "手機", "phone": "座機", "idcard": "身份證",
    "account": "銀行卡/賬號", "uscc": "統一社會信用代碼", "email": "郵箱", "address": "詳細地址", "date": "日期",
    "passport": "護照", "permit": "港澳台通行證", "plate": "車牌", "im": "微信/QQ",
}


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    category: str
    text: str
    source: str  # rule | list | header | field | context | model
    sure: bool
