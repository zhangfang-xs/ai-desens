"""1.1.0 整批審閱發現的問題（每條先失敗再修）。"""
import time

import pytest

from desens.detect import detect, rules
from desens.detect.blocks import category_at, find_blocks
from desens.formats import textfile
from desens.masker import MaskSession
from desens.settings import _default_keywords
from desens.types import CATEGORIES

KW = _default_keywords()
ALL = set(CATEGORIES)


def _rows(table):
    return [(i, {str(c): v for c, v in enumerate(row) if v != ""}) for i, row in enumerate(table, 1)]


def _cats(text):
    return [(h.category, h.text) for h in rules.find(text, ALL)]


# 1. 單獨一行的分組標籤（「客户」「供应商」）不能讓下面的聯繫人列失去整列換
def test_label_row_keeps_other_columns():
    table = [["单位名称", "联系人", "电话"], ["宏达公司", "张三", "13800138000"],
             ["客户", "", ""], ["锦程公司", "司马青衫", "13912345678"],
             ["供应商", "小计", ""], ["远航公司", "欧阳朔风", "13700001111"]]
    b = find_blocks(_rows(table), KW)
    assert category_at(b, 4, "1") == "person" and category_at(b, 6, "1") == "person"


def test_label_row_csv_masks_names(vault, ctx, tmp_path):
    src = tmp_path / "a.csv"
    src.write_text("单位名称,联系人,电话\n宏达公司,张三,13800138000\n客户,,\n锦程公司,司马青衫,13912345678\n", "utf-8")
    dst = tmp_path / "o.csv"
    textfile.mask_file(src, dst, MaskSession(vault, ctx()))
    assert "司马青衫" not in dst.read_text("utf-8")


def test_new_header_with_other_names_still_switches():
    table = [["金额", "姓名"], ["100", "张三"], ["员工姓名", "部门"], ["司马青衫", "财务部"]]
    b = find_blocks(_rows(table), KW)
    assert category_at(b, 4, "0") == "person" and category_at(b, 4, "1") is None


# 2. 表頭重複很多次時查列不能變慢（二分查找）
@pytest.mark.slow
def test_many_blocks_lookup_fast():
    table = []
    for _ in range(1000):
        table += [["姓名", "手机"]] + [["张三", "13800138000"]] * 49
    b = find_blocks(_rows(table), KW)
    assert len(b) == 1000
    t = time.perf_counter()
    for r in range(1, 300_001):
        category_at(b, r % 50000 + 1, "0")
    assert time.perf_counter() - t < 3


def test_category_at_many_blocks_correct():
    table = []
    for _ in range(30):
        table += [["姓名", "手机"], ["张三", "13800138000"]]
    b = find_blocks(_rows(table), KW)
    assert len(b) == 30 and all(category_at(b, 2 * k + 2, "0") == "person" for k in range(30))
    assert all(category_at(b, 2 * k + 1, "0") is None for k in range(30))


# 3. 「微信」收款渠道列裡的金額不能當社交賬號
def test_wechat_amount_column_not_im(ctx):
    assert detect("12580", ctx(), forced="im") == []
    assert [h.category for h in detect("zhang_san88", ctx(), forced="im")] == ["im"]


def test_wechat_channel_csv_amounts_kept(vault, ctx, tmp_path):
    src = tmp_path / "c.csv"
    src.write_text("日期,现金,微信,支付宝\n12-01,3200,12580,23000\n12-02,12580,18800,9900\n", "utf-8")
    dst = tmp_path / "o.csv"
    textfile.mask_file(src, dst, MaskSession(vault, ctx()))
    out = dst.read_text("utf-8")
    assert "12580" in out and "[社交" not in out


# 4. 「往来」單獨出現不算通行證上下文
def test_wanglai_alone_not_permit():
    for s in ("往来款 20231215", "往来余额12345678元", "往来单位编号 88001234"):
        assert not any(c == "permit" for c, _ in _cats(s)), s
    assert ("permit", "C12345678") in _cats("往来港澳通行证 C12345678")


# 5. 工行、農行、中行等國內卡號開頭沒有上下文也換
@pytest.mark.parametrize("prefix", ["9558", "95599", "601382", "603367"])
def test_domestic_bins(prefix):
    body = prefix + "0" * (18 - len(prefix))
    total = 0
    for i, c in enumerate(reversed(body)):
        d = int(c) * (2 if i % 2 == 0 else 1)
        total += d - 9 if d > 9 else d
    card = body + str((10 - total % 10) % 10)
    assert rules.luhn_ok(card) and ("account", card) in _cats("另一笔 " + card)


def test_transfer_context_words():
    assert ("account", "123456789012") in _cats("转入 123456789012")


# 6. 預覽圖提示不能說「雙擊會按脫敏後的數據重畫」
def test_preview_note_honest():
    from desens.formats.ooxml import embedded_note
    note = embedded_note({"word/embeddings/x.xlsx": b""}, 1, 2)
    assert "脫敏後的數據重畫" not in note and "還是原文" in note


# 7. wx 後面要有分隔符才算微信號
def test_wx_needs_separator():
    assert not any(c == "im" for c, _ in _cats("用wxPython写的小工具"))
    assert not any(c == "im" for c, _ in _cats("渠道：微信 Meituan"))
    assert ("im", "zhang_san88") in _cats("微信：zhang_san88")
    assert ("im", "abc123def") in _cats("微信号 abc123def")


# 8. 小模型每次調用都失敗（比如模型名填錯）要在報告裡說
def test_model_all_failed_note(tmp_path, vault, monkeypatch):
    from conftest import NOW
    from desens import batch, settings

    def broken(t):
        broken.calls += 1
        broken.failures += 1
        return []
    broken.calls = broken.failures = 0
    monkeypatch.setattr(batch, "ping", lambda *a, **k: True)
    monkeypatch.setattr(batch, "make_client", lambda url, model, **k: broken)
    s = settings.load()
    s.workspace, s.ollama_enabled, s.ollama_model = str(tmp_path / "ws"), True, "nope"
    f = tmp_path / "a.txt"
    f.write_text("今天开会的时候大家讨论了下季度的预算安排", "utf-8")
    r = batch.mask_paths([f], vault, s, NOW)
    assert any("小模型" in n and "失敗" in n for n in r.notes)


# 9. 猜名字只看正文，不看字體表、主題（「游明朝」是日文字體名）
def test_guess_ignores_theme_and_fonts(tmp_path, vault, fx):
    import zipfile
    from pathlib import Path as P
    from conftest import NOW
    from desens import settings
    from desens.batch import mask_paths
    src = tmp_path / "t.docx"
    with zipfile.ZipFile(fx["sample.docx"]) as z, zipfile.ZipFile(src, "w") as o:
        for i in z.infolist():
            o.writestr(i, z.read(i.filename))
        o.writestr("word/theme/theme1.xml", '<a:theme><a:font script="Jpan" typeface="游明朝"/>'
                   '<a:t>，游明朝，</a:t></a:theme>')
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    r = mask_paths([src], vault, s, NOW)
    assert "游明朝" not in [x[0] for x in r.suggestions]
