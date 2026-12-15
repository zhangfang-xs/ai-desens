"""可選：本機 Ollama 小模型補抓人名、公司名。只連本機；任何失敗都返回空列表。"""
from __future__ import annotations

import json
import urllib.request
from typing import Callable

from ..settings import check_local_url
from ..types import Hit

_PROMPT = ("从下面的文本中找出所有具体的人名和公司/机构名称。只输出 JSON，格式为 "
           '{"items":[{"text":"原文中的写法","type":"person 或 company"}]}，没有就输出 {"items":[]}。\n文本：\n')


def make_client(url: str, model: str, timeout: float = 20) -> Callable[[str], list[Hit]]:
    check_local_url(url)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(text: str) -> list[Hit]:
        try:
            body = json.dumps({"model": model, "prompt": _PROMPT + text, "stream": False,
                               "format": "json"}).encode("utf-8")
            req = urllib.request.Request(url.rstrip("/") + "/api/generate", body,
                                         {"Content-Type": "application/json"})
            with opener.open(req, timeout=timeout) as r:
                resp = json.loads(r.read().decode("utf-8"))
            data = json.loads(resp.get("response", "{}"))
            items = data.get("items", []) if isinstance(data, dict) else data
            out: list[Hit] = []
            for it in items if isinstance(items, list) else []:
                t = str(it.get("text", "")).strip() if isinstance(it, dict) else ""
                cat = it.get("type") if isinstance(it, dict) else None
                if len(t) < 2 or cat not in ("person", "company"):
                    continue
                i = text.find(t)
                while i >= 0:
                    out.append(Hit(i, i + len(t), cat, t, "model", False))
                    i = text.find(t, i + len(t))
            return out
        except Exception:  # noqa: BLE001 — 模型可選，失敗一律當沒結果
            return []
    return call
