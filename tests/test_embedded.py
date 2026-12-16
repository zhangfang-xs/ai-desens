"""Word / Excel / PPT 裡嵌的 Office 文件一起脫敏、一起還原；圖表緩存也換。"""
import io
import re
import zipfile
from pathlib import Path

from desens.formats import docx, xlsx
from desens.masker import MaskSession, RestoreSession

EMB = "word/embeddings/Microsoft_Excel_Worksheet.xlsx"


def _with_parts(src: Path, dst: Path, extra: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(dst, "w") as o:
        for i in z.infolist():
            o.writestr(i, z.read(i.filename))
        for n, b in extra.items():
            o.writestr(n, b)
    return dst


def _inner_text(outer: Path, part: str) -> str:
    with zipfile.ZipFile(outer) as z:
        inner = zipfile.ZipFile(io.BytesIO(z.read(part)))
        return "".join(inner.read(n).decode("utf-8", "ignore") for n in inner.namelist() if n.endswith(".xml"))


def _mask_docx(src, tmp_path, vault, ctx):
    dst = tmp_path / "m.docx"
    m = MaskSession(vault, ctx())
    return docx.mask_file(src, dst, m), dst


def test_docx_embedded_xlsx_masked(tmp_path, vault, ctx, fx):
    src = _with_parts(fx["sample.docx"], tmp_path / "e.docx", {EMB: fx["sample.xlsx"].read_bytes()})
    r, dst = _mask_docx(src, tmp_path, vault, ctx)
    assert r.status == "ok" and "张三" not in _inner_text(dst, EMB)
    assert "嵌入的 Office 文件也一起換了" in r.note


def test_embedded_codes_consistent(tmp_path, vault, ctx, fx):
    src = _with_parts(fx["sample.docx"], tmp_path / "e.docx", {EMB: fx["sample.xlsx"].read_bytes()})
    _, dst = _mask_docx(src, tmp_path, vault, ctx)
    with zipfile.ZipFile(dst) as z:
        body = z.read("word/document.xml").decode("utf-8")
    code = re.search(r"\[人名_\d{3}\]", body).group()
    zs = vault.lookup("张三")
    assert any(c == code for _, _, c in zs)
    assert code in _inner_text(dst, EMB) or code.strip("[]") in _inner_text(dst, EMB)


def test_embedded_restored(tmp_path, vault, ctx, fx):
    src = _with_parts(fx["sample.docx"], tmp_path / "e.docx", {EMB: fx["sample.xlsx"].read_bytes()})
    _, dst = _mask_docx(src, tmp_path, vault, ctx)
    back = tmp_path / "r.docx"
    assert docx.restore_file(dst, back, RestoreSession(vault)).status == "ok"
    assert "张三" in _inner_text(back, EMB)


def test_chart_cache_masked(tmp_path, vault, ctx, fx):
    chart = ('<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:chart><c:ser>'
             '<c:tx><c:strRef><c:strCache><c:pt idx="0"><c:v>北京宏达餐饮管理有限公司</c:v></c:pt></c:strCache>'
             '</c:strRef></c:tx><c:cat><c:strRef><c:strCache><c:pt idx="0"><c:v>张三</c:v></c:pt></c:strCache>'
             '</c:strRef></c:cat></c:ser></c:chart></c:chartSpace>')
    src = _with_parts(fx["sample.docx"], tmp_path / "c.docx", {"word/charts/chart1.xml": chart.encode("utf-8")})
    _, dst = _mask_docx(src, tmp_path, vault, ctx)
    with zipfile.ZipFile(dst) as z:
        c = z.read("word/charts/chart1.xml").decode("utf-8")
    assert "张三" not in c and "宏达" not in c


def _nest(fx, tmp_path, levels: int) -> bytes:
    """docx 裡嵌 xlsx，xlsx 裡又嵌 docx……共 levels 層。"""
    cur = fx["sample.docx"].read_bytes()
    kinds = ["docx", "xlsx"]
    for i in range(levels):
        host_kind = kinds[(i + 1) % 2]
        host = fx[f"sample.{host_kind}"]
        emb_name = "embeddings/inner.docx" if i % 2 == 0 else "embeddings/inner.xlsx"
        prefix = "xl/" if host_kind == "xlsx" else "word/"
        p = tmp_path / f"n{i}.{host_kind}"
        _with_parts(host, p, {prefix + emb_name: cur})
        cur = p.read_bytes()
    out = tmp_path / "nest.docx"
    out.write_bytes(cur)
    return out


def test_nested_depth_limit(tmp_path, vault, ctx, fx):
    src = _nest(fx, tmp_path, 4)
    m = MaskSession(vault, ctx())
    host = docx if src.suffix == ".docx" else xlsx
    r = host.mask_file(src, tmp_path / ("m" + src.suffix), m)
    assert r.status == "ok" and "層" in r.note


def test_bin_object_noted(tmp_path, vault, ctx, fx):
    src = _with_parts(fx["sample.docx"], tmp_path / "b.docx", {"word/embeddings/oleObject1.bin": b"\xd0\xcf\x11\xe0xx"})
    r, _ = _mask_docx(src, tmp_path, vault, ctx)
    assert "老格式嵌入對象" in r.note


def test_embedded_leak_reported(tmp_path, vault, ctx, fx, monkeypatch):
    import shutil

    def copy_as_is(src, dst, m, display_name=None, _depth=0):
        from desens.formats import FileResult
        shutil.copy(src, dst)
        return FileResult("ok")
    monkeypatch.setattr(xlsx, "mask_file", copy_as_is)
    src = _with_parts(fx["sample.docx"], tmp_path / "l.docx", {EMB: fx["sample.xlsx"].read_bytes()})
    r, _ = _mask_docx(src, tmp_path, vault, ctx)
    assert any("嵌入" in x for x in r.leaks)
