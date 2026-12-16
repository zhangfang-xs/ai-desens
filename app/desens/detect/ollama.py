"""可選：本機 Ollama 小模型補抓人名、公司名（只提示，不替換）。只連本機；任何失敗都返回空列表。

文件處理完以後才調用：全文切成約 1500 字的塊（重疊 100 字）逐塊問，有每文件、每批的時間上限。"""
from __future__ import annotations

import json
import time
import urllib.request
from typing import Callable

from ..settings import check_local_url
from ..types import Hit

_PROMPT = ("从下面的文本中找出所有具体的人名和公司/机构名称。只输出 JSON，格式为 "
           '{"items":[{"text":"原文中的写法","type":"person 或 company"}]}，没有就输出 {"items":[]}。\n文本：\n')


def make_client(url: str, model: str, timeout: float = 60) -> Callable[[str], list[Hit]]:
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


def ping(url: str, timeout: float = 2) -> bool:
    """本機小模型服務在不在（GET /api/tags）。"""
    try:
        check_local_url(url)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url.rstrip("/") + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def chunks(text: str, size: int = 1500, overlap: int = 100) -> list[tuple[int, str]]:
    """切成（起點, 文字）；相鄰兩塊重疊 overlap 字，名字落在邊界上也能完整出現在某一塊裡。"""
    if len(text) <= size:
        return [(0, text)] if text else []
    out, start = [], 0
    while True:
        out.append((start, text[start:start + size]))
        if start + size >= len(text):
            return out
        start += size - overlap


class Budget:
    """時間上限：每個文件 per_file 秒、整批 per_batch 秒。"""

    def __init__(self, per_file: float = 300, per_batch: float = 900):
        self.per_file, self.per_batch = per_file, per_batch
        self._batch_start = time.monotonic()
        self._file_start = self._batch_start

    def start_file(self) -> None:
        self._file_start = time.monotonic()

    def file_left(self) -> float:
        now = time.monotonic()
        return min(self.per_file - (now - self._file_start), self.per_batch - (now - self._batch_start))

    def exhausted(self) -> bool:
        return time.monotonic() - self._batch_start >= self.per_batch


def model_suggest(text: str, call: Callable[[str], list[Hit]], budget: Budget,
                  seen: set[str]) -> tuple[list[Hit], float]:
    """逐塊問小模型；返回命中（位置換算回全文）和已檢查的比例。同一批裡內容相同的塊只問一次。"""
    hits: list[Hit] = []
    done = 0
    for start, s in chunks(text):
        if budget.file_left() <= 0:
            break
        if s not in seen:
            seen.add(s)
            for h in call(s):
                if 0 <= h.start < h.end <= len(s):
                    hits.append(Hit(start + h.start, start + h.end, h.category, h.text, "model", False))
        done = start + len(s)
    return hits, (done / len(text) if text else 1.0)
