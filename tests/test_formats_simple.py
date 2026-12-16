from pathlib import Path

import openpyxl
import pytest

from desens.formats import handler_for, pdf, textfile, xls
from desens.masker import MaskSession, RestoreSession


def test_csv_gbk_roundtrip(tmp_path, vault, fx, ctx):
    m = MaskSession(vault, ctx(), "sc")
    dst = tmp_path / "o.csv"
    assert textfile.mask_file(fx["sample.csv"], dst, m).status == "ok"
    raw = dst.read_bytes()
    raw.decode("gb18030")
    assert "张三".encode("gb18030") not in raw and b"13800138000" not in raw
    assert b"\r\n" in raw
    back = tmp_path / "b.csv"
    assert textfile.restore_file(dst, back, RestoreSession(vault)).status == "ok"
    assert back.read_bytes() == fx["sample.csv"].read_bytes()


def test_csv_header_column_forced(tmp_path, vault, fx, ctx):
    dst = tmp_path / "o.csv"
    textfile.mask_file(fx["sample.csv"], dst, MaskSession(vault, ctx(), "sc"))
    text = dst.read_bytes().decode("gb18030")
    assert "欧阳娜娜" not in text and "[人名_" in text
    assert "金额" in text and "12000" in text and "按月结算" in text


def test_txt_bom_kept(tmp_path, vault, fx, ctx):
    dst = tmp_path / "o.txt"
    textfile.mask_file(fx["sample.txt"], dst, MaskSession(vault, ctx(), "sc"))
    assert dst.read_bytes().startswith(b"\xef\xbb\xbf")
    assert "wang.xm@example.com" not in dst.read_text("utf-8-sig")
    back = tmp_path / "b.txt"
    textfile.restore_file(dst, back, RestoreSession(vault))
    assert back.read_bytes() == fx["sample.txt"].read_bytes()


def test_empty_txt_ok(tmp_path, vault, fx, ctx):
    dst = tmp_path / "e.txt"
    assert textfile.mask_file(fx["empty.txt"], dst, MaskSession(vault, ctx(), "sc")).status == "ok"
    assert dst.read_bytes() == b""


def test_undecodable_text_error_no_output(tmp_path, vault, ctx):
    src = tmp_path / "bin.txt"
    src.write_bytes(bytes(range(256)) * 4)
    dst = tmp_path / "o.txt"
    r = textfile.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    assert r.status == "error" and not dst.exists()


def test_restore_json_as_text(tmp_path, vault):
    vault.code_for("person", "张三")
    src = tmp_path / "ai.json"
    src.write_text('{"who": "[人名_001]"}', "utf-8")
    dst = tmp_path / "r.json"
    textfile.restore_file(src, dst, RestoreSession(vault))
    assert dst.read_text("utf-8") == '{"who": "张三"}'


@pytest.mark.skipif(not (Path(__file__).parent / "fixtures" / "static" / "sample.pdf").exists(), reason="缺 static pdf")
def test_pdf_text_extracted_and_masked(tmp_path, vault, fx, ctx):
    dst = tmp_path / ("s" + pdf.masked_suffix(fx["sample.pdf"]))
    r = pdf.mask_file(fx["sample.pdf"], dst, MaskSession(vault, ctx(), "sc"))
    assert r.status == "ok"
    t = dst.read_text("utf-8")
    assert dst.name.endswith(".脫敏.txt") and "张三" not in t and "宏达" not in t and "13800138000" not in t
    assert "排版" in r.note


def test_pdf_without_text_skipped(tmp_path, vault, fx, ctx):
    dst = tmp_path / "s.脫敏.txt"
    r = pdf.mask_file(fx["scan.pdf"], dst, MaskSession(vault, ctx(), "sc"))
    assert r.status == "skipped" and "掃描件" in r.note and not dst.exists()


@pytest.mark.skipif(not (Path(__file__).parent / "fixtures" / "static" / "sample.xls").exists(), reason="缺 static xls")
def test_xls_converted(tmp_path, vault, fx, ctx):
    dst = tmp_path / "o.xlsx"
    r = xls.mask_file(fx["sample.xls"], dst, MaskSession(vault, ctx(), "sc"))
    assert r.status == "ok" and "格式" in r.note
    wb = openpyxl.load_workbook(dst)
    ws = wb[wb.sheetnames[0]]
    assert ws["A2"].value.startswith("[人名_") and ws["B2"].value.startswith("[手机_")
    assert ws["D2"].value == 12000
    assert xls.masked_suffix(fx["sample.xls"]) == ".xlsx"


def test_handler_for():
    assert handler_for(Path("a.XLSX")).__name__.endswith("xlsx")
    assert handler_for(Path("a.csv")) is textfile and handler_for(Path("a.md")) is textfile
    from desens.formats import lookup
    assert handler_for(Path("a.pdf")) is pdf and handler_for(Path("a.pdf"), for_restore=True) is lookup
    from desens.formats import jsonfile
    assert handler_for(Path("a.json")) is jsonfile and handler_for(Path("a.json"), for_restore=True) is jsonfile
    assert handler_for(Path("a.png")) is None
