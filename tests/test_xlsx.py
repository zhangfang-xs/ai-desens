import html
import io
import time
import zipfile

import openpyxl
import pytest

from desens.formats import ooxml, xlsx
from desens.masker import MaskSession, RestoreSession, leak_scan

SECRETS = ["张三", "北京宏达餐饮管理有限公司", "13800138000", "宏达明细", "欧阳娜娜", "王小明", "13912345678"]


def _parts(path):
    with zipfile.ZipFile(path) as z:
        return [(n, html.unescape(z.read(n).decode("utf-8", "ignore")))
                for n in z.namelist() if n.endswith((".xml", ".rels"))]


@pytest.fixture(params=["sample.xlsx", "sample_excel.xlsx"])
def src_name(request, fx):
    if request.param not in fx:
        pytest.skip("缺 Excel 存的 static 文件")
    return request.param


@pytest.fixture
def masked(tmp_path, vault, fx, ctx, src_name):
    vault.add_names("company", ["宏达"])
    m = MaskSession(vault, ctx(names=vault.known_names()), "sc")
    dst = tmp_path / "o.xlsx"
    r = xlsx.mask_file(fx[src_name], dst, m)
    return dst, r, m


def test_excel_saved_file_uses_shared_strings(fx):
    if "sample_excel.xlsx" not in fx:
        pytest.skip("缺 Excel 存的 static 文件")
    assert "xl/sharedStrings.xml" in zipfile.ZipFile(fx["sample_excel.xlsx"]).namelist()


def test_xlsx_masks_everywhere(masked):
    dst, r, _ = masked
    assert r.status == "ok" and r.leaks == []
    assert leak_scan(_parts(dst), SECRETS) == []
    wb = openpyxl.load_workbook(dst)
    assert wb.sheetnames[0].startswith("公司_") and "[" not in wb.sheetnames[0]
    ws = wb[wb.sheetnames[0]]
    assert '"[人名_' in ws["E2"].value
    assert wb["汇总"]["B1"].value in (f"='{wb.sheetnames[0]}'!D2", f"={wb.sheetnames[0]}!D2")
    assert wb.properties.creator.startswith("[人名_")
    assert ws["D2"].value == 12000 and ws["A1"].value == "姓名"


def test_xlsx_numeric_phone_cell_becomes_text(masked):
    dst, _, _ = masked
    ws = openpyxl.load_workbook(dst).worksheets[0]
    assert isinstance(ws["B2"].value, str) and ws["B2"].value.startswith("[手机_")


def test_xlsx_roundtrip_text_identical(masked, tmp_path, vault, fx, src_name):
    dst, _, _ = masked
    back = tmp_path / "back.xlsx"
    assert xlsx.restore_file(dst, back, RestoreSession(vault)).status == "ok"
    a, b = openpyxl.load_workbook(fx[src_name]), openpyxl.load_workbook(back)
    assert a.sheetnames == b.sheetnames
    for wa, wb_ in zip(a.worksheets, b.worksheets):
        for ra, rb in zip(wa.iter_rows(), wb_.iter_rows()):
            for ca, cb in zip(ra, rb):
                va = str(ca.value) if isinstance(ca.value, int) and isinstance(cb.value, str) else ca.value
                assert va == cb.value, ca.coordinate
                assert (ca.comment.text if ca.comment else None) == (cb.comment.text if cb.comment else None)
    assert b.properties.creator == "张三"
    assert "北京宏达餐饮管理有限公司" in b.worksheets[0].oddHeader.center.text


def test_xlsx_untouched_parts_byte_identical(masked, fx, src_name):
    dst, _, _ = masked
    with zipfile.ZipFile(fx[src_name]) as za, zipfile.ZipFile(dst) as zb:
        assert za.namelist() == zb.namelist()
        for n in ("xl/styles.xml", "xl/theme/theme1.xml"):
            assert za.read(n) == zb.read(n)


def _book(tmp_path, values):
    wb = openpyxl.Workbook()
    for row in values:
        wb.active.append(row)
    p = tmp_path / "t.xlsx"
    wb.save(p)
    return p


def test_xlsx_ampersand_company(tmp_path, vault, ctx):
    src = _book(tmp_path, [["客户"], ["A&B<贸易>有限公司"]])
    dst, back = tmp_path / "o.xlsx", tmp_path / "b.xlsx"
    xlsx.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    assert openpyxl.load_workbook(dst).active["A2"].value.startswith("[公司_")
    xlsx.restore_file(dst, back, RestoreSession(vault))
    assert openpyxl.load_workbook(back).active["A2"].value == "A&B<贸易>有限公司"


def test_xlsx_rich_text_split_name(tmp_path, vault, ctx):
    src = _book(tmp_path, [["备注"], ["占位"]])
    data = io.BytesIO()
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(data, "w") as zout:
        for i in zin.infolist():
            b = zin.read(i.filename)
            if i.filename == "xl/worksheets/sheet1.xml":
                b = b.replace("<is><t>占位</t></is>".encode(),
                              "<is><r><t>采购员张</t></r><r><rPr><b/></rPr><t>三</t></r></is>".encode())
                assert "采购员张".encode() in b
            zout.writestr(i, b)
    src.write_bytes(data.getvalue())
    dst = tmp_path / "o.xlsx"
    xlsx.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    assert leak_scan(_parts(dst), ["张三"]) == []
    assert str(openpyxl.load_workbook(dst, rich_text=True).active["A2"].value).startswith("采购员[人名_")


def test_encrypted_xlsx_rejected(tmp_path, vault, fx, ctx):
    r = xlsx.mask_file(fx["encrypted.xlsx"], tmp_path / "o.xlsx", MaskSession(vault, ctx(), "sc"))
    assert r.status == "error" and "加密" in r.note and not (tmp_path / "o.xlsx").exists()


def test_broken_xlsx_rejected(tmp_path, vault, fx, ctx):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(fx["sample.xlsx"].read_bytes()[:500])
    r = xlsx.mask_file(bad, tmp_path / "o.xlsx", MaskSession(vault, ctx(), "sc"))
    assert r.status == "error" and "損壞" in r.note and not (tmp_path / "o.xlsx").exists()


def test_rewrite_text_groups_nested_and_phonetic():
    xml = ('<si><r><t>张</t></r><r><t>三</t></r><rPh sb="0" eb="1"><t>zhang</t></rPh></si>'
           '<si><t xml:space="preserve">A&amp;B</t></si>')
    seen = []

    def tf(s):
        seen.append(s)
        return s.replace("张三", "X").replace("A&B", "Y&")
    out = ooxml.rewrite_text_groups(xml, "si", "t", tf)
    assert seen == ["张三", "A&B"]
    assert out == ('<si><r><t xml:space="preserve">X</t></r><r><t></t></r><rPh sb="0" eb="1"><t>zhang</t></rPh></si>'
                   '<si><t xml:space="preserve">Y&amp;</t></si>')


@pytest.mark.slow
def test_xlsx_50k_rows_under_60s(tmp_path, vault, ctx):
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("数据")
    ws.append(["姓名", "手机", "客户", "金额", "日期", "备注"])
    for i in range(50_000):
        ws.append([f"测试员{i:05d}", f"139{i:08d}", f"测试{i % 500}贸易有限公司", i * 3, "2026-10-01", "正常"])
    src = tmp_path / "big.xlsx"
    wb.save(src)
    t = time.time()
    r = xlsx.mask_file(src, tmp_path / "o.xlsx", MaskSession(vault, ctx(), "sc"))
    assert r.status == "ok" and time.time() - t < 60


def test_header_footer_codes_not_swallowed(tmp_path, vault, ctx):
    from desens.formats.xlsx import _XlsxMasker
    xm = _XlsxMasker(MaskSession(vault, ctx(), "sc"), "a.xlsx")
    from desens.formats.xlsx import mask_header_footer
    out = mask_header_footer("&C北京宏达餐饮管理有限公司 内部&R&P", xm)
    assert out.startswith("&C[公司_") and out.endswith("内部&R&P")
