"""AI 生成的 PDF、圖片沒法直接改回去：還原時生成「代號對照清單」。"""
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from conftest import NOW
from desens import batch, settings
from desens.formats import handler_for, lookup
from desens.masker import RestoreSession


def _codes(vault):
    return {"zs": vault.code_for("person", "张三", "sc"), "wx": vault.code_for("person", "王小明", "sc"),
            "hd": vault.code_for("company", "北京宏达餐饮管理有限公司", "sc"),
            "hd_ab": vault.abbr_code_for("company", "北京宏达餐饮管理有限公司", "宏达", "sc")}


def test_build_lookup_brackets(vault):
    c = _codes(vault)
    text = f"[公 司_{c['hd'][4:7]}] 的负责人是 {c['zs']}，{c['hd_ab']}"
    found, loose, unknown = lookup.build_lookup(text, vault, "sc")
    assert found == [(c["hd"], "北京宏达餐饮管理有限公司"), (c["zs"], "张三"), (c["hd_ab"], "宏达")]
    assert loose == [] and unknown == []


def test_build_lookup_loose(vault):
    c = _codes(vault)
    n1, n2 = c["zs"][4:7], c["wx"][4:7]
    found, loose, unknown = lookup.build_lookup(f"人名{n1} 与 人名 {n2}", vault, "sc")
    assert found == [] and ("人名" + n1, "张三") in loose and any(o == "王小明" for _, o in loose)


def test_build_lookup_unknown(vault):
    _codes(vault)
    found, loose, unknown = lookup.build_lookup("[人名_099]", vault, "sc")
    assert found == [] and unknown == ["[人名_099]"]


def test_build_lookup_no_false_numbers(vault):
    _codes(vault)
    assert lookup.build_lookup("2026年营收 1,280 万，增长 003%，公司2026年", vault, "sc") == ([], [], [])


def test_handlers_and_name():
    for ext in (".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff"):
        assert handler_for(Path("a" + ext), for_restore=True) is lookup
    assert lookup.restored_name("图.png") == "图.png.代號對照.txt"


def test_image_without_ocr(tmp_path, vault, monkeypatch):
    monkeypatch.setenv("DESENS_NO_OCR", "1")
    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    r = lookup.restore_file(img, tmp_path / "a.png.代號對照.txt", RestoreSession(vault))
    assert r.status == "skipped" and "文字識別" in r.note


def test_restore_batch_output_name(tmp_path, vault, monkeypatch):
    monkeypatch.setattr(lookup, "_image_text", lambda p: ("[人名_001]", None))
    vault.code_for("person", "张三", "sc")
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    img = tmp_path / "图表.png"
    img.write_bytes(b"\x89PNG")
    r = batch.restore_paths([img], vault, s, NOW)
    out = Path(r.files[0].output)
    assert out.name == "图表.png.代號對照.txt" and "张三" in out.read_text("utf-8-sig")
    assert "沒法直接改回去" in out.read_text("utf-8-sig") and r.files[0].result.status == "ok"


def _edge():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if Path(p).exists():
            return p
    pytest.skip("沒有 Edge")


@pytest.mark.slow
def test_pdf_text_layer_lookup(tmp_path, vault):
    c = _codes(vault)
    html = tmp_path / "ai.html"
    html.write_text(f"<meta charset='utf-8'><h1>分析报告</h1><p>{c['hd']} 的采购由 {c['zs']} 负责。</p>", "utf-8")
    pdf = tmp_path / "ai.pdf"
    with tempfile.TemporaryDirectory() as prof:
        subprocess.run([_edge(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--user-data-dir={prof}",
                        f"--print-to-pdf={pdf}", html.as_uri()], timeout=120)
        for _ in range(60):
            if pdf.exists() and pdf.stat().st_size > 1000:
                break
            __import__("time").sleep(1)
    out = tmp_path / "ai.pdf.代號對照.txt"
    r = lookup.restore_file(pdf, out, RestoreSession(vault))
    t = out.read_text("utf-8-sig")
    assert r.status == "ok" and "张三" in t and "北京宏达餐饮管理有限公司" in t


@pytest.mark.slow
def test_image_lookup_real_ocr(tmp_path, vault):
    from desens.formats import ocr
    if os.environ.get("DESENS_NO_OCR") or not ocr.available_language():
        pytest.skip("這台電腦沒有中文文字識別")
    c = _codes(vault)
    png = tmp_path / "chart.png"
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = ("Add-Type -AssemblyName System.Drawing; $b = New-Object System.Drawing.Bitmap 900, 160; "
              "$g = [System.Drawing.Graphics]::FromImage($b); $g.Clear([System.Drawing.Color]::White); "
              "$f = New-Object System.Drawing.Font('Microsoft YaHei', 24); "
              f"$g.DrawString('{c['hd']}本季度收入最高，负责人 {c['zs']}', $f, [System.Drawing.Brushes]::Black, 10, 40); "
              f"$b.Save('{png}'); $g.Dispose(); $b.Dispose()")
    subprocess.run([str(ps), "-NoProfile", "-Command", script], check=True, timeout=60)
    out = tmp_path / "chart.png.代號對照.txt"
    r = lookup.restore_file(png, out, RestoreSession(vault))
    t = out.read_text("utf-8-sig")
    assert r.status == "ok" and "张三" in t and "北京宏达餐饮管理有限公司" in t


def test_build_lookup_kangxi_radicals(vault):
    c = _codes(vault)
    found, _, _ = lookup.build_lookup(c["zs"].replace("人", "\u2f08"), vault, "sc")     # PDF 常把「人」抽成部首「⼈」
    assert found == [(c["zs"], "张三")]


@pytest.mark.slow
def test_scanned_pdf_ocr(tmp_path, vault):
    from desens.formats import ocr
    if os.environ.get("DESENS_NO_OCR") or not ocr.available_language():
        pytest.skip("這台電腦沒有中文文字識別")
    c = _codes(vault)
    png = tmp_path / "scan.png"
    ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = ("Add-Type -AssemblyName System.Drawing; $b = New-Object System.Drawing.Bitmap 1200, 300; "
              "$g = [System.Drawing.Graphics]::FromImage($b); $g.Clear([System.Drawing.Color]::White); "
              "$f = New-Object System.Drawing.Font('Microsoft YaHei', 30); "
              f"$g.DrawString('负责人 {c['zs']}，供应商 {c['hd']}', $f, [System.Drawing.Brushes]::Black, 20, 100); "
              f"$b.Save('{png}'); $g.Dispose(); $b.Dispose()")
    subprocess.run([str(ps), "-NoProfile", "-Command", script], check=True, timeout=60)
    html = tmp_path / "scan.html"
    html.write_text(f"<img src='{png.as_uri()}' style='width:100%'>", "utf-8")
    pdf = tmp_path / "scan.pdf"
    with tempfile.TemporaryDirectory() as prof:
        subprocess.run([_edge(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--user-data-dir={prof}",
                        "--allow-file-access-from-files", f"--print-to-pdf={pdf}", html.as_uri()], timeout=120)
        for _ in range(60):
            if pdf.exists() and pdf.stat().st_size > 1000:
                break
            __import__("time").sleep(1)
    from pypdf import PdfReader
    assert not (PdfReader(str(pdf)).pages[0].extract_text() or "").strip()      # 確實沒有文字層
    out = tmp_path / "scan.pdf.代號對照.txt"
    r = lookup.restore_file(pdf, out, RestoreSession(vault))
    t = out.read_text("utf-8-sig")
    assert r.status == "ok" and "张三" in t
