"""整體審查 I2、I7、I8、I9、I10。"""
import json
import zipfile

from desens.formats import handler_for, textfile
from desens.masker import MaskSession, RestoreSession


def test_csv_value_with_quotes_masked(tmp_path, vault, ctx):
    src = tmp_path / "a.csv"
    src.write_text('客户名称,金额\n"宏达""老店""餐饮有限公司",100\n', "utf-8")
    dst = tmp_path / "o.csv"
    r = textfile.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    t = dst.read_text("utf-8")
    assert "老店" not in t and "[公司_" in t and r.leaks == []


def test_restore_csv_with_comma_in_original(tmp_path, vault):
    vault.code_for("company", "甲,乙\"丙\"有限公司")
    src = tmp_path / "ai.csv"
    src.write_text("客户,金额\n[公司_001],100\n", "utf-8")
    dst = tmp_path / "r.csv"
    textfile.restore_file(src, dst, RestoreSession(vault))
    import csv
    rows = list(csv.reader(dst.open(encoding="utf-8", newline="")))
    assert rows[1] == ["甲,乙\"丙\"有限公司", "100"]


def test_restore_json_escapes(tmp_path, vault):
    vault.code_for("company", "A\"B\\C有限公司")
    src = tmp_path / "ai.json"
    src.write_text('{"客户": "[公司_001]"}', "utf-8")
    dst = tmp_path / "r.json"
    textfile.restore_file(src, dst, RestoreSession(vault))
    assert json.loads(dst.read_text("utf-8")) == {"客户": "A\"B\\C有限公司"}


def test_pptx_can_be_restored(tmp_path, vault):
    vault.code_for("person", "张三")
    src = tmp_path / "deck.pptx"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("ppt/slides/slide1.xml", '<p:sld xmlns:p="p" xmlns:a="a"><a:p><a:r><a:t>负责人[人名_</a:t></a:r>'
                                            '<a:r><a:t>001]</a:t></a:r></a:p></p:sld>')
    h = handler_for(src, for_restore=True)
    assert h is not None
    dst = tmp_path / "r.pptx"
    h.restore_file(src, dst, RestoreSession(vault))
    assert "负责人张三" in zipfile.ZipFile(dst).read("ppt/slides/slide1.xml").decode("utf-8")


def test_model_hits_are_suggestions_not_replacements(vault, ctx):
    from desens.types import Hit

    def fake(t):
        i = t.find("某某某")
        return [Hit(i, i + 3, "person", "某某某", "model", True)] if i >= 0 else []
    m = MaskSession(vault, ctx(ollama=fake), "sc")
    text = "今天开会的时候某某某提出了下季度的预算安排和人员调整计划"
    assert m.text(text, "a.txt") == text            # 不直接換（建議由 batch 分塊調用後加，見 test_ollama_v11）
    assert vault.entries() == []


def test_model_not_called_for_spreadsheet_cells(vault, ctx):
    calls = []
    m = MaskSession(vault, ctx(ollama=lambda t: calls.append(t) or []), "sc")
    m.text("今天开会的时候某某某提出了下季度的预算安排", "a.xlsx")          # 默認不調模型
    assert calls == []


def test_failed_batch_notifies(tmp_path, monkeypatch, fx):
    from desens import batch, server, settings
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    settings.save(s)
    shown = []
    monkeypatch.setattr(server, "_notify", lambda text: shown.append(text))
    monkeypatch.setattr(batch, "mask_paths", lambda *a, **k: 1 / 0)
    app = server.App(open_results=True)
    j = app.submit("mask", [str(fx["sample.txt"])])
    import time
    for _ in range(50):
        if app.jobs[j]["state"] == "failed":
            break
        time.sleep(0.2)
    app.stop()
    assert app.jobs[j]["state"] == "failed" and shown and "沒有完成" in shown[0]
