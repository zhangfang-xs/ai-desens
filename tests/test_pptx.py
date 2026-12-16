"""PowerPoint .pptx 脫敏：幻燈片、備註、表格整列、拆開的 run、作者。"""
import re
import zipfile
from pathlib import Path

from desens.formats import pptx
from desens.masker import MaskSession, RestoreSession

NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')


def _p(*runs):
    return "<a:p>" + "".join(f"<a:r><a:rPr lang=\"zh-CN\"/><a:t>{t}</a:t></a:r>" for t in runs) + "</a:p>"


def _tc(t):
    return f"<a:tc><a:txBody><a:bodyPr/>{_p(t)}</a:txBody></a:tc>"


def make_pptx(path: Path) -> Path:
    slide = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld {NS}><p:cSld><p:spTree>'
             f'<p:sp><p:txBody><a:bodyPr/>{_p("联系人：张三，供应商北京宏达餐饮管理有限公司")}{_p("经办：", "欧阳", "娜娜", "负责")}</p:txBody></p:sp>'
             '<p:graphicFrame><a:graphic><a:graphicData><a:tbl>'
             f'<a:tr>{_tc("姓名")}{_tc("金额")}</a:tr><a:tr>{_tc("司马青衫")}{_tc("100")}</a:tr>'
             '</a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
             '</p:spTree></p:cSld></p:sld>')
    notes = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:notes {NS}><p:cSld><p:spTree><p:sp><p:txBody>'
             f'<a:bodyPr/>{_p("记得给 13800138000 回电话")}</p:txBody></p:sp></p:spTree></p:cSld></p:notes>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>张三</dc:creator></cp:coreProperties>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/></Types>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("ppt/presentation.xml", f'<p:presentation {NS}/>')
        z.writestr("ppt/slides/slide1.xml", slide)
        z.writestr("ppt/notesSlides/notesSlide1.xml", notes)
        z.writestr("docProps/core.xml", core)
    return path


def _texts(path):
    with zipfile.ZipFile(path) as z:
        return {n: "".join(re.findall(r"<a:t(?:\s[^>]*)?>(.*?)</a:t>", z.read(n).decode("utf-8")))
                + "".join(re.findall(r"<dc:creator>(.*?)</dc:creator>", z.read(n).decode("utf-8")))
                for n in z.namelist() if n.endswith(".xml")}


def _mask(tmp_path, vault, ctx):
    src = make_pptx(tmp_path / "a.pptx")
    dst = tmp_path / "m.pptx"
    r = pptx.mask_file(src, dst, MaskSession(vault, ctx()))
    assert r.status == "ok", r.note
    return src, dst, r, "".join(_texts(dst).values())


def test_pptx_text_masked(tmp_path, vault, ctx):
    _, _, r, all_text = _mask(tmp_path, vault, ctx)
    assert "张三" not in all_text and "北京宏达" not in all_text and "13800138000" not in all_text
    assert "[人名_" in all_text and r.leaks == []


def test_pptx_table_column(tmp_path, vault, ctx):
    _, _, _, all_text = _mask(tmp_path, vault, ctx)
    assert "司马青衫" not in all_text


def test_pptx_split_runs(tmp_path, vault, ctx):
    _, _, _, all_text = _mask(tmp_path, vault, ctx)
    assert "欧阳娜娜" not in all_text and "娜娜" not in all_text


def test_pptx_author(tmp_path, vault, ctx):
    _, dst, _, _ = _mask(tmp_path, vault, ctx)
    assert "张三" not in _texts(dst)["docProps/core.xml"]


def test_pptx_roundtrip(tmp_path, vault, ctx):
    src, dst, _, _ = _mask(tmp_path, vault, ctx)
    back = tmp_path / "r.pptx"
    assert pptx.restore_file(dst, back, RestoreSession(vault)).status == "ok"
    a, b = _texts(src), _texts(back)
    assert a == b
