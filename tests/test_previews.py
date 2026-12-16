"""副本裡不能留原文的預覽圖：縮略圖刪掉，嵌入對象的預覽圖換成空白，普通照片不動。"""
import zipfile
from pathlib import Path

from desens.formats import docx, xlsx
from desens.masker import MaskSession

BLANK = Path(__file__).resolve().parent.parent / "app" / "desens" / "data" / "blank"

THUMB_REL = ('<Relationship Id="rIdT" Type="http://schemas.openxmlformats.org/package/2006/relationships/'
             'metadata/thumbnail" Target="docProps/thumbnail.jpeg"/>')
THUMB_CT = '<Override PartName="/docProps/thumbnail.jpeg" ContentType="image/jpeg"/>'


def _rebuild(src: Path, dst: Path, edit) -> Path:
    with zipfile.ZipFile(src) as z:
        parts = {i.filename: z.read(i.filename) for i in z.infolist()}
    edit(parts)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in parts.items():
            z.writestr(n, b)
    return dst


def _add_thumb(parts):
    parts["docProps/thumbnail.jpeg"] = b"\xff\xd8ORIGINAL-THUMB\xff\xd9"
    parts["_rels/.rels"] = parts["_rels/.rels"].replace(b"</Relationships>", THUMB_REL.encode() + b"</Relationships>")
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(b"</Types>", THUMB_CT.encode() + b"</Types>")


def _add_ole_and_photo(parts):
    ole = ('<w:p><w:r><w:object><v:shape id="s1"><v:imagedata r:id="rId90"/></v:shape>'
           '<o:OLEObject Type="Embed" ProgID="Excel.Sheet.12" r:id="rId91"/></w:object></w:r></w:p>'
           '<w:p><w:r><w:drawing><a:graphic><a:graphicData><pic:pic><pic:blipFill><a:blip r:embed="rId92"/>'
           '</pic:blipFill></pic:pic></a:graphicData></a:graphic></w:drawing></w:r></w:p>')
    doc = parts["word/document.xml"].decode("utf-8")
    i = doc.index("<w:body>") + len("<w:body>")
    parts["word/document.xml"] = (doc[:i] + ole + doc[i:]).encode("utf-8")
    rels_name = "word/_rels/document.xml.rels"
    rels = parts.get(rels_name, b'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                                b'package/2006/relationships"></Relationships>')
    extra = ('<Relationship Id="rId90" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
             'Target="media/image1.emf"/>'
             '<Relationship Id="rId91" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/package" '
             'Target="embeddings/Microsoft_Excel_Worksheet.xlsx"/>'
             '<Relationship Id="rId92" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
             'Target="media/image2.png"/>')
    parts[rels_name] = rels.replace(b"</Relationships>", extra.encode() + b"</Relationships>")
    parts["word/media/image1.emf"] = b"ORIGINAL-EMF-PREVIEW"
    parts["word/media/image2.png"] = b"\x89PNGPHOTO-KEEP"


def _mask(h, src, tmp_path, vault, ctx):
    dst = tmp_path / ("out" + src.suffix)
    res = h.mask_file(src, dst, MaskSession(vault, ctx()))
    assert res.status == "ok", res.note
    with zipfile.ZipFile(dst) as z:
        return res, {n: z.read(n) for n in z.namelist()}, dst.read_bytes()


def test_docx_thumbnail_removed(fx, tmp_path, vault, ctx):
    src = _rebuild(fx["sample.docx"], tmp_path / "t.docx", _add_thumb)
    _, parts, raw = _mask(docx, src, tmp_path, vault, ctx)
    assert "docProps/thumbnail.jpeg" not in parts
    assert b"thumbnail" not in parts["_rels/.rels"] and b"thumbnail" not in parts["[Content_Types].xml"]
    assert b"ORIGINAL-THUMB" not in raw


def test_docx_ole_preview_blanked(fx, tmp_path, vault, ctx):
    src = _rebuild(fx["sample.docx"], tmp_path / "o.docx", _add_ole_and_photo)
    _, parts, _ = _mask(docx, src, tmp_path, vault, ctx)
    assert parts["word/media/image1.emf"] == (BLANK / "blank.emf").read_bytes()


def test_plain_photo_untouched(fx, tmp_path, vault, ctx):
    src = _rebuild(fx["sample.docx"], tmp_path / "p.docx", _add_ole_and_photo)
    _, parts, _ = _mask(docx, src, tmp_path, vault, ctx)
    assert parts["word/media/image2.png"] == b"\x89PNGPHOTO-KEEP"


def test_xlsx_thumbnail_removed(fx, tmp_path, vault, ctx):
    src = _rebuild(fx["sample.xlsx"], tmp_path / "t.xlsx", _add_thumb)
    _, parts, raw = _mask(xlsx, src, tmp_path, vault, ctx)
    assert "docProps/thumbnail.jpeg" not in parts
    assert b"thumbnail" not in parts["_rels/.rels"] and b"ORIGINAL-THUMB" not in raw


def test_note_mentions_previews(fx, tmp_path, vault, ctx):
    src = _rebuild(fx["sample.docx"], tmp_path / "n.docx", lambda p: (_add_thumb(p), _add_ole_and_photo(p)))
    res, _, _ = _mask(docx, src, tmp_path, vault, ctx)
    assert "縮略圖" in res.note and "預覽圖" in res.note
