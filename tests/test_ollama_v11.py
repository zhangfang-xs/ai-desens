"""本機小模型 1.1.0：文件處理完以後分塊檢查（不截斷），只檢查正文類文件，有時間上限，連不上就整批跳過。"""
import time
from pathlib import Path

import openpyxl

from conftest import NOW
from desens import batch, settings
from desens.detect.ollama import Budget, chunks, model_suggest
from desens.types import Hit

RARE = "司马青衫"
VARIED = "".join(chr(0x4e00 + i % 3000) for i in range(9000))   # 每塊內容都不同


def _find(word, cat="person"):
    def call(t):
        i = t.find(word)
        return [Hit(i, i + len(word), cat, word, "model", False)] if i >= 0 else []
    return call


def test_chunks_cover_text():
    text = "".join(chr(0x4e00 + i % 500) for i in range(5000))
    cs = chunks(text)
    assert all(len(s) <= 1500 for _, s in cs)
    for (a, s), (b, _) in zip(cs, cs[1:]):
        assert a + len(s) - b == 100                       # 相鄰兩塊重疊 100 字
    assert cs[0][0] == 0 and cs[-1][0] + len(cs[-1][1]) == len(text)


def test_long_text_fully_checked():
    text = "甲" * 4800 + RARE + "乙" * 100
    hits, frac = model_suggest(text, _find(RARE), Budget(), set())
    assert [text[h.start:h.end] for h in hits] == [RARE] and frac == 1.0


def test_budget_stops():
    def slow(t):
        time.sleep(0.2)
        return []
    b = Budget(per_file=0.5, per_batch=10)
    b.start_file()
    _, frac = model_suggest(VARIED, slow, b, set())
    assert frac < 1


def _settings(tmp_path):
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    s.ollama_enabled, s.ollama_model = True, "fake"
    return s


def test_ping_fail_skips_batch(tmp_path, vault, monkeypatch):
    calls = []
    monkeypatch.setattr(batch, "make_client", lambda url, model, **k: lambda t: calls.append(t) or [])
    s = _settings(tmp_path)
    s.ollama_url = "http://127.0.0.1:9"
    f = tmp_path / "a.txt"
    f.write_text("今天开会的时候" + RARE + "提出了下季度的预算安排和人员调整计划", "utf-8")
    r = batch.mask_paths([f], vault, s, NOW)
    assert calls == [] and any("連不上本機小模型" in n for n in r.notes)


def _fake_model(monkeypatch, calls, call=None):
    monkeypatch.setattr(batch, "ping", lambda *a, **k: True)
    inner = call or _find(RARE)
    monkeypatch.setattr(batch, "make_client", lambda url, model, **k: lambda t: calls.append(t) or inner(t))


def test_spreadsheets_not_sent(tmp_path, vault, monkeypatch):
    calls = []
    _fake_model(monkeypatch, calls)
    wb = openpyxl.Workbook()
    wb.active.append(["说明", "表格里的文字XLSX专用"])
    x = tmp_path / "a.xlsx"
    wb.save(x)
    t = tmp_path / "b.txt"
    t.write_text("今天开会的时候" + RARE + "提出了下季度的预算安排", "utf-8")
    r = batch.mask_paths([x, t], vault, _settings(tmp_path), NOW)
    assert calls and all("XLSX专用" not in c for c in calls)
    assert [RARE, "person", "b.txt", "model"] in [list(x) for x in r.suggestions]


def test_duplicate_chunks_once(tmp_path, vault, monkeypatch):
    calls = []
    _fake_model(monkeypatch, calls)
    text = "今天开会的时候" + RARE + "提出了下季度的预算安排"
    for n in ("a.txt", "b.txt"):
        (tmp_path / n).write_text(text, "utf-8")
    batch.mask_paths([tmp_path / "a.txt", tmp_path / "b.txt"], vault, _settings(tmp_path), NOW)
    assert len(calls) == 1


def test_truncated_note(tmp_path, vault, monkeypatch):
    calls = []

    def slow(t):
        time.sleep(0.2)
        return []
    _fake_model(monkeypatch, calls, slow)
    monkeypatch.setattr(batch, "Budget", lambda: Budget(per_file=0.3, per_batch=10))
    f = tmp_path / "long.txt"
    f.write_text(VARIED, "utf-8")
    r = batch.mask_paths([f], vault, _settings(tmp_path), NOW)
    assert any("只檢查了前" in n for n in r.notes)


def test_old_report_without_notes_loads(tmp_path, vault):
    rep = batch.BatchReport("2026-12-01_01", "mask", "2026-12-01T00:00:00", str(tmp_path))
    d = batch._to_dict(rep)
    d.pop("notes", None)
    assert batch._from_dict(d).notes == []


def test_body_text_of_docx(fx):
    assert "采购" in batch.source_text(Path(fx["sample.docx"]))
