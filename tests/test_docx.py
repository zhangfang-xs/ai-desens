import html
import re
import zipfile

from desens.formats import docx
from desens.masker import MaskSession, RestoreSession, leak_scan, xml_visible_text

SECRETS = ["张三", "北京宏达餐饮管理有限公司", "13800138000", "欧阳娜娜", "王小明", "13912345678", "陈静",
           "A&B贸易有限公司"]


def _parts(path):
    with zipfile.ZipFile(path) as z:
        return [(n, xml_visible_text(z.read(n).decode("utf-8"))) for n in z.namelist() if n.endswith(".xml")]


def _paras(path, part="word/document.xml"):
    xml = zipfile.ZipFile(path).read(part).decode("utf-8")
    out = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
        out.append("".join(html.unescape(t) for t in re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", p, re.S)))
    return out


def _mask(tmp_path, vault, fx, ctx):
    dst = tmp_path / "o.docx"
    r = docx.mask_file(fx["sample.docx"], dst, MaskSession(vault, ctx(), "sc"))
    return dst, r


def test_docx_no_leaks(tmp_path, vault, fx, ctx):
    dst, r = _mask(tmp_path, vault, fx, ctx)
    assert r.status == "ok" and r.leaks == []
    assert leak_scan(_parts(dst), SECRETS) == []


def test_docx_split_runs_masked(tmp_path, vault, fx, ctx):
    dst, _ = _mask(tmp_path, vault, fx, ctx)
    xml = zipfile.ZipFile(dst).read("word/document.xml").decode("utf-8")
    assert "本月采购由</w:t>" in xml                       # 前一個 run 原樣不動
    assert re.search(r"<w:b/></w:rPr><w:t[^>]*>\[人名_\d+\]</w:t>", xml)   # 代號放進「张」所在的 run
    assert re.search(r"<w:t[^>]*></w:t>", xml)                # 「三」所在的 run 清空


def test_docx_table_header_forced(tmp_path, vault, fx, ctx):
    dst, _ = _mask(tmp_path, vault, fx, ctx)
    text = "\n".join(_paras(dst))
    assert "欧阳娜娜" not in text and "李四" not in text
    assert "姓名" in text and "手机" in text


def test_docx_properties_and_header(tmp_path, vault, fx, ctx):
    dst, _ = _mask(tmp_path, vault, fx, ctx)
    z = zipfile.ZipFile(dst)
    assert "<dc:creator>[人名_" in z.read("docProps/core.xml").decode()
    assert "<Company>[公司_" in z.read("docProps/app.xml").decode()
    assert "宏达" not in z.read("word/header1.xml").decode()


def test_docx_roundtrip_paragraph_text_identical(tmp_path, vault, fx, ctx):
    dst, _ = _mask(tmp_path, vault, fx, ctx)
    back = tmp_path / "b.docx"
    assert docx.restore_file(dst, back, RestoreSession(vault)).status == "ok"
    for part in ("word/document.xml", "word/header1.xml", "word/footnotes.xml", "word/comments.xml"):
        assert _paras(back, part) == _paras(fx["sample.docx"], part), part
    z0, z1 = zipfile.ZipFile(fx["sample.docx"]), zipfile.ZipFile(back)
    assert z0.read("docProps/core.xml") == z1.read("docProps/core.xml")


def test_docx_broken_zip_error(tmp_path, vault, fx, ctx):
    dst = tmp_path / "o.docx"
    r = docx.mask_file(fx["broken.docx"], dst, MaskSession(vault, ctx(), "sc"))
    assert r.status == "error" and "損壞" in r.note and not dst.exists()


def test_docx_encrypted_error(tmp_path, vault, fx, ctx):
    src = tmp_path / "enc.docx"
    src.write_bytes(fx["encrypted.xlsx"].read_bytes())
    r = docx.mask_file(src, tmp_path / "o.docx", MaskSession(vault, ctx(), "sc"))
    assert r.status == "error" and "加密" in r.note
