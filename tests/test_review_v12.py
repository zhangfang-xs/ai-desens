"""1.2.0 整批審閱發現的問題（每條先失敗再修）。"""
import email
import email.policy
import io
import json
import zipfile
from email.message import EmailMessage
from pathlib import Path

import openpyxl
import pytest

from conftest import NOW
from desens import batch, settings
from desens.formats import docx, eml, htmlfile, jsonfile, lookup, pptx
from desens.masker import MaskSession, RestoreSession

RARE = "柏青松"


def _xlsx_bytes(cell: str) -> bytes:
    wb = openpyxl.Workbook()
    wb.active["A1"] = cell
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _docx(path: Path, body: str, embedded: bytes | None = None) -> Path:
    doc = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           f'<w:p><w:r><w:t>{body}</w:t></w:r></w:p></w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", doc)
        if embedded:
            z.writestr("word/embeddings/Microsoft_Excel_Worksheet.xlsx", embedded)
    return path


def _inner(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        inner = zipfile.ZipFile(io.BytesIO(z.read("word/embeddings/Microsoft_Excel_Worksheet.xlsx")))
        return "".join(inner.read(n).decode("utf-8", "ignore") for n in inner.namelist() if n.endswith(".xml"))


def _s(tmp_path):
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    return s


# C1 嵌入文件裡：外層後學到的名字、同批別的文件學到的名字也要換
def test_embedded_masks_names_learned_by_outer(tmp_path, vault, ctx):
    src = _docx(tmp_path / "a.docx", f"联系人：{RARE}", _xlsx_bytes(f"{RARE}确认"))
    r = docx.mask_file(src, tmp_path / "m.docx", MaskSession(vault, ctx()))
    assert RARE not in _inner(tmp_path / "m.docx") and r.status == "ok"


def test_embedded_masks_names_learned_in_other_files(tmp_path, vault):
    a = _docx(tmp_path / "a.docx", "说明见附表", _xlsx_bytes(f"{RARE}确认"))
    b = tmp_path / "b.csv"
    b.write_text(f"姓名,金额\n{RARE},100\n", "utf-8")
    r = batch.mask_paths([a, b], vault, _s(tmp_path), NOW)
    out = next(Path(f.output) for f in r.files if f.output.endswith(".docx"))
    assert RARE not in _inner(out)


# C2 郵件：傳遞記錄頭、轉發郵件
def _eml_raw():
    m = EmailMessage()
    m["Return-Path"] = "<lisi@example.com>"
    m["Received"] = "from mx.example.com by mail.example.com for <lisi@example.com>; Mon, 1 Dec 2026 10:00:00 +0800"
    m["Delivered-To"] = "lisi@example.com"
    m["From"] = "张三 <zhang.san@example.com>"
    m["To"] = "李四 <lisi@example.com>"
    m["Subject"] = "转发：对账"
    m.set_content("请看转发的邮件。")
    inner = EmailMessage()
    inner["From"] = "王小明 <wangxm@example.com>"
    inner["To"] = "张三 <zhang.san@example.com>"
    inner["Subject"] = "北京宏达餐饮管理有限公司对账"
    inner.set_content("联系人：王小明，电话 13800138000")
    m.add_attachment(inner)
    return m.as_bytes()


def _decoded_all(raw: bytes) -> str:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    out = []
    for part in msg.walk():
        out += [str(v) for _, v in part.items()]
        if part.get_content_maintype() == "text":
            out.append(part.get_content())
    return "\n".join(out)


def test_eml_trace_headers_and_forwarded(tmp_path, vault, ctx):
    src = tmp_path / "f.eml"
    src.write_bytes(_eml_raw())
    dst = tmp_path / "m.eml"
    r = eml.mask_file(src, dst, MaskSession(vault, ctx()))
    t = _decoded_all(dst.read_bytes())
    for w in ("lisi@example.com", "wangxm@example.com", "王小明", "宏达", "13800138000", "zhang.san@example.com"):
        assert w not in t, w
    assert r.status == "ok"


# I2 郵件地址：不同的人地址不同、帶代號
def test_eml_addresses_distinct(tmp_path, vault, ctx):
    m = EmailMessage()
    m["From"] = "张三 <zhang.san@example.com>"
    m["To"] = "王小明 <wang.xm@example.com>"
    m.set_content("x")
    src = tmp_path / "a.eml"
    src.write_bytes(m.as_bytes())
    eml.mask_file(src, tmp_path / "m.eml", MaskSession(vault, ctx()))
    out = email.message_from_bytes((tmp_path / "m.eml").read_bytes(), policy=email.policy.default)
    fa, ta = out["From"].addresses[0], out["To"].addresses[0]
    assert fa.addr_spec != ta.addr_spec and "邮箱_" in fa.display_name + ta.display_name


# C3 HTML/XML：屬性、「a < b」、殘留要報
def test_xml_attributes_masked(tmp_path, vault, ctx):
    src = tmp_path / "b.xml"
    src.write_text('<?xml version="1.0"?><people><person name="张三" phone="13800138000" '
                   'company="北京宏达餐饮管理有限公司"/></people>', "utf-8")
    dst = tmp_path / "m.xml"
    htmlfile.mask_file(src, dst, MaskSession(vault, ctx()))
    out = dst.read_text("utf-8")
    assert "13800138000" not in out and "宏达" not in out and "张三" not in out


def test_html_known_names_in_attributes_and_lt_text(tmp_path, vault, ctx):
    src = tmp_path / "a.html"
    src.write_text('<meta name="author" content="张三"><p>联系人：张三</p><p>if a < b then 联系人：王小明 wins</p>', "utf-8")
    dst = tmp_path / "m.html"
    htmlfile.mask_file(src, dst, MaskSession(vault, ctx()))
    out = dst.read_text("utf-8")
    assert "张三" not in out and "王小明" not in out


def test_html_leak_in_script_reported(tmp_path, vault, ctx):
    src = tmp_path / "a.html"
    src.write_text('<script>var x = "张三";</script><p>联系人：张三</p>', "utf-8")
    r = htmlfile.mask_file(src, tmp_path / "m.html", MaskSession(vault, ctx()))
    assert r.leaks


# I1 JSON 還原：鍵名也換回、保留 AI 的排版
def test_json_restore_keys_and_format(tmp_path, vault):
    code = vault.code_for("person", "张三", "sc")
    ai = tmp_path / "ai.json"
    raw = '{\n    "%s": {\n        "score": 3.10\n    }\n}\n' % code
    ai.write_text(raw, "utf-8")
    back = tmp_path / "r.json"
    jsonfile.restore_file(ai, back, RestoreSession(vault))
    assert back.read_text("utf-8") == raw.replace(code, "张三")


# I4 PPT：鏈接目標、批註作者
def test_pptx_rels_and_comment_authors(tmp_path, vault, ctx):
    from test_pptx import make_pptx
    src = make_pptx(tmp_path / "a.pptx")
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("ppt/slides/_rels/slide1.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId9" Type="hyperlink" Target="mailto:only.here@example.com" TargetMode="External"/>'
                   '</Relationships>')
        z.writestr("ppt/commentAuthors.xml", '<p:cmAuthorLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                   '<p:cmAuthor id="1" name="上官云飞" initials="SG"/></p:cmAuthorLst>')
    dst = tmp_path / "m.pptx"
    pptx.mask_file(src, dst, MaskSession(vault, ctx()))
    with zipfile.ZipFile(dst) as z:
        allx = "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist())
    assert "only.here@example.com" not in allx and "上官云飞" not in allx


# I5 文字識別失敗不能說成「沒找到代號」
def test_lookup_ocr_failure_noted(tmp_path, vault, monkeypatch):
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(200, 200)
    pdf = tmp_path / "scan.pdf"
    with open(pdf, "wb") as f:
        w.write(f)
    monkeypatch.setattr(lookup.ocr, "available_language", lambda: "zh-Hans-CN")
    monkeypatch.setattr(lookup.ocr, "ocr_pdf", lambda *a, **k: {})
    out = tmp_path / "scan.pdf.代號對照.txt"
    r = lookup.restore_file(pdf, out, RestoreSession(vault))
    assert "識別失敗" in out.read_text("utf-8-sig") and "識別失敗" in r.note


# I6 轉換失敗和沒裝 Office 分開說
def test_legacy_failure_message_distinct(tmp_path, vault, ctx, monkeypatch):
    from desens.formats import convert, legacy
    monkeypatch.setattr(convert, "available", lambda kind: True)
    monkeypatch.setattr(convert, "convert", lambda *a, **k: False)
    src = tmp_path / "a.doc"
    src.write_bytes(b"x")
    r = legacy.mask_file(src, tmp_path / "a.docx", MaskSession(vault, ctx()))
    assert r.status == "error" and "轉換失敗" in r.note and "這台電腦上沒有" not in r.note
