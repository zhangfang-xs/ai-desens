"""生成測試用文件。所有公司、人名、號碼都是虛構的。

`build(dir)` 用純 Python 生成大部分文件；`static/` 裡的 sample.pdf、sample.xls 由 make_static.ps1 用 Office 生成一次後固定使用。
"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

STATIC = Path(__file__).with_name("static")

S = "请帮我计算：北京宏达餐饮管理有限公司的采购员张三（手机号13800138000），10月采购额为120000元"

CSV_ROWS = [
    ["姓名", "手机", "供应商", "金额", "备注"],
    ["张三", "13800138000", "北京宏达餐饮管理有限公司", "12000", "联系人：王小明"],
    ["欧阳娜娜", "13912345678", "上海A&B贸易有限公司", "8000", "按月结算"],
    ["李四", "13700001111", "深圳市腾达科技有限公司", "5000", ""],
]


def _xlsx(path: Path) -> None:
    import openpyxl
    from openpyxl.comments import Comment
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "宏达明细"
    ws.append(["姓名", "手机", "供应商", "金额", "公式"])
    ws.append(["张三", 13800138000, "北京宏达餐饮管理有限公司", 12000, '=SUMIF(A:A,"张三",D:D)'])
    ws.append(["欧阳娜娜", "13912345678", "上海A&B贸易有限公司", 8000, None])
    ws.append(["李四", "13700001111", "深圳市腾达科技有限公司", 5000, None])
    ws["A2"].comment = Comment("联系人：王小明 负责复核", "审核")
    ws.oddHeader.center.text = "北京宏达餐饮管理有限公司 内部资料"
    s2 = wb.create_sheet("汇总")
    s2["A1"] = "张三合计"
    s2["B1"] = "='宏达明细'!D2"
    wb.properties.creator = "张三"
    wb.properties.lastModifiedBy = "李四"
    tmp = path.with_suffix(".tmp.xlsx")
    wb.save(tmp)
    # openpyxl 不寫 app.xml 的 Company，手工補上
    with zipfile.ZipFile(tmp) as zin, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "docProps/app.xml":
                data = data.replace(b"</Properties>",
                                    "<Company>北京宏达餐饮管理有限公司</Company><Manager>王小明</Manager></Properties>"
                                    .encode("utf-8"))
            zout.writestr(item, data)
    tmp.unlink()


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' \
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ' \
     'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"'


def _p(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _tc(text: str) -> str:
    return f'<w:tc><w:tcPr><w:tcW w:w="2400" w:type="dxa"/></w:tcPr>{_p(text)}</w:tc>'


def _docx(path: Path) -> None:
    body = (
        # 「张」「三」拆在兩個 run 裡（Word 經常這樣存）
        '<w:p><w:r><w:t xml:space="preserve">本月采购由</w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>张</w:t></w:r>'
        '<w:r><w:t>三</w:t></w:r><w:r><w:t xml:space="preserve">负责，供应商为北京宏达餐饮管理有限公司。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t xml:space="preserve">另一家是A&amp;B贸易有限公司</w:t></w:r>'
        '<w:r><w:footnoteReference w:id="1"/></w:r></w:p>'
        '<w:p><w:commentRangeStart w:id="0"/><w:r><w:t>请复核金额</w:t></w:r><w:commentRangeEnd w:id="0"/>'
        '<w:r><w:commentReference w:id="0"/></w:r></w:p>'
        '<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr><w:tblGrid><w:gridCol w:w="2400"/><w:gridCol w:w="2400"/></w:tblGrid>'
        f'<w:tr>{_tc("姓名")}{_tc("手机")}</w:tr>'
        f'<w:tr>{_tc("欧阳娜娜")}{_tc("13912345678")}</w:tr>'
        f'<w:tr>{_tc("李四")}{_tc("13700001111")}</w:tr>'
        '</w:tbl>'
        '<w:p><w:r><w:pict><v:shape id="tb1" style="width:200pt;height:40pt" type="#_x0000_t202">'
        '<v:textbox><w:txbxContent><w:p><w:r><w:t>经办人：陈静</w:t></w:r></w:p></w:txbxContent></v:textbox>'
        '</v:shape></w:pict></w:r></w:p>'
        '<w:sectPr><w:headerReference w:type="default" r:id="rIdH"/></w:sectPr>'
    )
    files = {
        "[Content_Types].xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
            '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>'
            '<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>'
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
            '</Types>',
        "_rels/.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
            '</Relationships>',
        "word/_rels/document.xml.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdH" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
            '<Relationship Id="rIdF" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>'
            '<Relationship Id="rIdC" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/>'
            '</Relationships>',
        "word/document.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {_W}><w:body>{body}</w:body></w:document>',
        "word/header1.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr {_W}>{_p("北京宏达餐饮管理有限公司 采购报告")}</w:hdr>',
        "word/footnotes.xml":
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {_W}>'
            '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
            '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
            '<w:footnote w:id="1"><w:p><w:r><w:t>联系人：王小明，电话13800138000</w:t></w:r></w:p></w:footnote>'
            '</w:footnotes>',
        "word/comments.xml":
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:comments {_W}>'
            '<w:comment w:id="0" w:author="李四" w:initials="LS"><w:p><w:r><w:t>张三确认过</w:t></w:r></w:p></w:comment>'
            '</w:comments>',
        "docProps/core.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:creator>张三</dc:creator><cp:lastModifiedBy>李四</cp:lastModifiedBy></cp:coreProperties>',
        "docProps/app.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            '<Company>北京宏达餐饮管理有限公司</Company></Properties>',
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text.encode("utf-8"))


def _empty_pdf(path: Path) -> None:
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>"]
    out = b"%PDF-1.4\n"
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    path.write_bytes(out)


def build(d: Path) -> dict[str, Path]:
    d.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}

    def p(name: str) -> Path:
        out[name] = d / name
        return out[name]

    _xlsx(p("sample.xlsx"))
    _docx(p("sample.docx"))
    p("sample.csv").write_bytes("\r\n".join(",".join(r) for r in CSV_ROWS).encode("gb18030") + b"\r\n")
    p("sample.txt").write_bytes(b"\xef\xbb\xbf" + (S + "\n联系人：王小明，邮箱 wang.xm@example.com\n").encode("utf-8"))
    p("sample.md").write_text("# 会议纪要\n\n- 经办人：陈静\n- " + S + "\n", "utf-8")
    p("empty.txt").write_bytes(b"")
    p("encrypted.xlsx").write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\0" * 504)
    full = (d / "sample.docx").read_bytes()
    p("broken.docx").write_bytes(full[: len(full) // 2])
    _empty_pdf(p("scan.pdf"))
    for name in ("sample.pdf", "sample.xls", "sample_excel.xlsx"):
        if (STATIC / name).exists():
            shutil.copy(STATIC / name, p(name))
    return out


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1])))
