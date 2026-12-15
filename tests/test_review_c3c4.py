"""整體審查 C3、C4、I1、I6：Word 換行/制表符不錯位、漏檢位置、工作表改名後的引用。"""
import re
import zipfile

import openpyxl
import pytest

from desens.formats import docx, xlsx
from desens.masker import MaskSession, RestoreSession, leak_scan

_W = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')


def make_docx(path, body, rels_extra="", extra_parts=None):
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                               '<Default Extension="xml" ContentType="application/xml"/>'
                               '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/_rels/document.xml.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                        + rels_extra + '</Relationships>',
        "word/document.xml": f'<?xml version="1.0" encoding="UTF-8"?><w:document {_W}><w:body>{body}</w:body></w:document>',
    }
    files.update(extra_parts or {})
    with zipfile.ZipFile(path, "w") as z:
        for n, t in files.items():
            z.writestr(n, t if isinstance(t, bytes) else t.encode("utf-8"))
    return path


def doc_xml(p):
    return zipfile.ZipFile(p).read("word/document.xml").decode("utf-8")


def test_docx_break_and_tab_stay_in_place(tmp_path, vault, ctx):
    src = make_docx(tmp_path / "a.docx",
                    '<w:p><w:r><w:t>联系人：张三</w:t></w:r><w:r><w:br/></w:r><w:r><w:t>地点：会议室</w:t></w:r>'
                    '<w:r><w:tab/></w:r><w:r><w:t>备注</w:t></w:r></w:p>')
    dst = tmp_path / "o.docx"
    docx.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    x = doc_xml(dst)
    assert re.search(r"联系人：\[人名_\d+\]</w:t></w:r><w:r><w:br/></w:r><w:r><w:t[^>]*>地点：会议室</w:t></w:r>"
                     r"<w:r><w:tab/></w:r><w:r><w:t[^>]*>备注</w:t>", x), x
    back = tmp_path / "b.docx"
    docx.restore_file(dst, back, RestoreSession(vault))
    assert "联系人：张三</w:t></w:r><w:r><w:br/>" in doc_xml(back)


def test_docx_name_spanning_runs_replaced_in_first_run_only(tmp_path, vault, ctx):
    src = make_docx(tmp_path / "a.docx", '<w:p><w:r><w:t>联系人：张</w:t></w:r><w:r><w:rPr><w:b/></w:rPr>'
                                         '<w:t>三</w:t></w:r><w:r><w:t>，请回电</w:t></w:r></w:p>')
    dst = tmp_path / "o.docx"
    docx.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    x = doc_xml(dst)
    assert re.search(r"联系人：\[人名_\d+\]</w:t>", x) and "，请回电</w:t>" in x and "张" not in x


def test_docx_restore_code_split_across_runs(tmp_path, vault):
    vault.code_for("person", "张三")
    src = make_docx(tmp_path / "ai.docx", '<w:p><w:r><w:t>负责人[人名_</w:t></w:r><w:r><w:t>001]确认</w:t></w:r></w:p>')
    dst = tmp_path / "b.docx"
    r = RestoreSession(vault)
    docx.restore_file(src, dst, r)
    assert "负责人张三" in doc_xml(dst) and "确认" in doc_xml(dst) and r.count == 1


def test_docx_deleted_text_and_field_codes_masked(tmp_path, vault, ctx):
    body = ('<w:p><w:del w:id="1" w:author="李四"><w:r><w:delText>身份证11010519491231002X 手机13912345678</w:delText></w:r></w:del>'
            '<w:r><w:instrText xml:space="preserve"> HYPERLINK "mailto:wang.xm@example.com" </w:instrText></w:r>'
            '<w:r><w:t>正文</w:t></w:r></w:p>')
    src = make_docx(tmp_path / "a.docx", body,
                    rels_extra='<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                               'Target="mailto:wang.xm@example.com" TargetMode="External"/>')
    dst = tmp_path / "o.docx"
    r = docx.mask_file(src, dst, MaskSession(vault, ctx(), "sc"))
    with zipfile.ZipFile(dst) as z:
        allx = "".join(z.read(n).decode("utf-8") for n in z.namelist())
    for s in ("11010519491231002X", "13912345678", "wang.xm@example.com"):
        assert s not in allx, s
    assert r.leaks == []


def test_embedded_objects_reported(tmp_path, vault, ctx):
    src = make_docx(tmp_path / "a.docx", '<w:p><w:r><w:t>见图表</w:t></w:r></w:p>',
                    extra_parts={"word/embeddings/Microsoft_Excel_Worksheet.xlsx": b"PK\x03\x04fake"})
    r = docx.mask_file(src, tmp_path / "o.docx", MaskSession(vault, ctx(), "sc"))
    assert "嵌入" in r.note


def test_leak_scan_catches_unseen_numbers():
    assert leak_scan([("x", "电话13912345678")], [], rules={"mobile"}) == [("x", "13912345678")]
    assert leak_scan([("x", "[手机_001] 金额12000")], [], rules={"mobile", "idcard", "account"}) == []


def test_filename_masked_after_content(tmp_path, vault, ctx):
    from datetime import datetime
    from desens import batch, settings
    src = tmp_path / "王小明工资.csv"
    src.write_text("姓名,金额\n王小明,8000\n", "utf-8")
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    r = batch.mask_paths([src], vault, s, datetime(2026, 12, 4))
    out = r.files[0].output
    assert "王小明" not in out and out.endswith("工资.csv")


def test_restored_filename_sanitized(tmp_path, vault):
    from datetime import datetime
    from desens import batch, settings
    vault.code_for("company", "A/B:C公司")
    f = tmp_path / "[公司_001]报告.txt"
    f.write_text("x", "utf-8")
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    r = batch.restore_paths([f], vault, s, datetime(2026, 12, 4))
    name = r.files[0].output.split("\\")[-1]
    assert not re.search(r'[\\/:*?"<>|]', name) and name.endswith("报告.txt")


def test_renamed_sheet_references_follow(tmp_path, vault, ctx):
    from openpyxl.chart import BarChart, Reference
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "宏达明细"
    for row in (["月份", "金额"], ["10月", 100], ["11月", 200]):
        ws.append(row)
    ch = BarChart()
    ch.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    ws.add_chart(ch, "D2")
    other = wb.create_sheet("说明")
    dv = DataValidation(type="list", formula1="'宏达明细'!$A$2:$A$3")
    other.add_data_validation(dv)
    dv.add("A1")
    other["B1"].hyperlink = "#'宏达明细'!A1"
    src = tmp_path / "c.xlsx"
    wb.save(src)
    vault.add_names("company", ["宏达"])
    dst = tmp_path / "o.xlsx"
    xlsx.mask_file(src, dst, MaskSession(vault, ctx(names=vault.known_names()), "sc"))
    with zipfile.ZipFile(dst) as z:
        allx = "".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml"))
    assert "[公司_" not in re.sub(r"<(t|v)[^>]*>[^<]*</\1>", "", allx)      # 引用裡不能出現帶方括號的代號
    assert "公司_001明细" in allx and "宏达" not in allx
