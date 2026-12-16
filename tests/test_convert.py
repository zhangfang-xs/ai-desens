"""老格式（.doc .ppt .rtf）和 WPS 文件（.wps .et .dps）：用本機 Office/WPS 另存為新格式再脫敏。"""
import os
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from conftest import NOW
from desens import settings
from desens.formats import convert, handler_for, legacy
from desens.masker import MaskSession

STATIC = Path(__file__).parent / "fixtures" / "static"
PS = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def test_legacy_without_office_reports_need(tmp_path, vault, ctx):
    src = tmp_path / "a.doc"
    src.write_bytes(b"\xd0\xcf\x11\xe0not really a doc")
    r = legacy.mask_file(src, tmp_path / "a.docx", MaskSession(vault, ctx()))
    assert r.status == "error" and "Office 或 WPS" in r.note


@pytest.mark.parametrize("ext,out", [(".doc", ".docx"), (".rtf", ".docx"), (".wps", ".docx"),
                                     (".ppt", ".pptx"), (".dps", ".pptx"), (".et", ".xlsx")])
def test_handler_mapping(ext, out):
    p = Path("a" + ext)
    assert handler_for(p).masked_suffix(p) == out


def _word_pids():
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq WINWORD.EXE", "/FO", "CSV", "/NH"], capture_output=True,
                       text=True)
    return {line.split('","')[1] for line in r.stdout.splitlines() if line.startswith('"WINWORD')}


def _make_doc(docx: Path, doc: Path, password: str = "") -> None:
    """用本機 Word 把 docx 另存成 .doc（測試輔助）。"""
    import shutil
    src = doc.with_name("src_" + docx.name)
    shutil.copy(docx, src)                 # 用副本：上一個測試的 Word 可能還沒放開原文件
    pw = f", '{password}'" if password else ""
    script = (f"$w = New-Object -ComObject Word.Application; $w.Visible = $false; $w.DisplayAlerts = 0; "
              f"try {{ $d = $w.Documents.Open('{src}'); $d.SaveAs2('{doc}', 0, $false{pw}); $d.Close($false) }} "
              f"finally {{ $w.Quit() }}")
    before = _word_pids()
    for i in range(3):
        ok = subprocess.run([str(PS), "-NoProfile", "-Command", script], timeout=180).returncode == 0 and doc.exists()
        for _ in range(30):                  # 每次（成功或失敗）都等自己開的 Word 退出，不退就關掉
            if not (_word_pids() - before):
                break
            time.sleep(1)
        for pid in _word_pids() - before:
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
        if ok:
            return
        time.sleep(5)
    raise RuntimeError("用 Word 生成 .doc 失敗")


def _need_office():
    if os.environ.get("DESENS_NO_OFFICE"):
        os.environ.pop("DESENS_NO_OFFICE")
    if not convert.available("word"):
        pytest.skip("這台電腦沒有 Word/WPS")


@pytest.mark.slow
def test_xls_still_converts(tmp_path, monkeypatch):
    monkeypatch.delenv("DESENS_NO_OFFICE", raising=False)
    if not convert.available("excel"):
        pytest.skip("沒有 Excel/WPS")
    dst = tmp_path / "x.xlsx"
    assert convert.convert(STATIC / "sample.xls", dst, "excel")
    with zipfile.ZipFile(dst) as z:
        assert "xl/workbook.xml" in z.namelist()


@pytest.mark.slow
def test_doc_roundtrip_via_word(tmp_path, vault, fx, monkeypatch):
    monkeypatch.delenv("DESENS_NO_OFFICE", raising=False)
    _need_office()
    doc = tmp_path / "报告.doc"
    _make_doc(fx["sample.docx"], doc)
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    from desens.batch import mask_paths, restore_paths
    r = mask_paths([doc], vault, s, NOW)
    out = Path(r.files[0].output)
    assert r.files[0].result.status == "ok", r.files[0].result.note
    assert out.suffix == ".docx"
    with zipfile.ZipFile(out) as z:
        assert "张三" not in z.read("word/document.xml").decode("utf-8")
    rr = restore_paths([out], vault, s, NOW)
    with zipfile.ZipFile(rr.files[0].output) as z:
        assert "张三" in z.read("word/document.xml").decode("utf-8")


@pytest.mark.slow
def test_password_doc_fails_fast(tmp_path, vault, fx, ctx, monkeypatch):
    monkeypatch.delenv("DESENS_NO_OFFICE", raising=False)
    _need_office()
    doc = tmp_path / "pw.doc"
    _make_doc(fx["sample.docx"], doc, password="secret-123")
    before = _word_pids()
    t = time.monotonic()
    r = legacy.mask_file(doc, tmp_path / "pw.docx", MaskSession(vault, ctx()))
    assert r.status == "error" and time.monotonic() - t < 150
    for _ in range(45):           # 轉換拿到結果就返回；後台腳本最多等 30 秒讓 Word 退出，不退就關掉
        if not (_word_pids() - before):
            break
        time.sleep(1)
    assert not (_word_pids() - before), "轉換後留下了 Word 進程"


@pytest.mark.parametrize("kind", ["excel", "word", "powerpoint"])
def test_conversion_scripts_parse(tmp_path, kind):
    """轉換腳本要能被 Windows PowerShell 5.1 解析（括號寫錯時所有轉換都會悄悄失敗）。"""
    script = tmp_path / f"{kind}.ps1"
    script.write_text(convert._script(kind), encoding="utf-8-sig")
    cmd = ("$e = $null; [System.Management.Automation.Language.Parser]::ParseFile("
           f"'{script}', [ref]$null, [ref]$e) | Out-Null; @($e).Count")
    out = subprocess.run([str(PS), "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "0", out.stdout + out.stderr


def _wps_running() -> bool:
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq wps.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    return '"wps.exe"' in r.stdout.lower()


def _wait_word_gone(before: set, seconds: int) -> set:
    for _ in range(seconds):
        left = _word_pids() - before
        if not left:
            return set()
        time.sleep(1)
    return _word_pids() - before


@pytest.mark.slow
def test_word_quits_promptly_with_wps_background(tmp_path, fx, monkeypatch):
    """WPS 的後台進程（雲服務等）一直開著，不能因此當成「用戶開著程序」而不讓 Word 退出。"""
    monkeypatch.delenv("DESENS_NO_OFFICE", raising=False)
    _need_office()
    if not _wps_running():
        pytest.skip("這台電腦沒開 WPS，測不到")
    doc = tmp_path / "q.doc"
    _make_doc(fx["sample.docx"], doc)
    before = _word_pids()
    assert convert.convert(doc, tmp_path / "q.docx", "word")
    left = _wait_word_gone(before, 12)          # 正常 Quit 幾秒內就退；靠 30 秒後強關說明沒 Quit
    for pid in left:
        subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
    assert not left, "Word 沒有在轉換後自己退出"


@pytest.mark.slow
def test_timeout_leaves_no_word(tmp_path, fx, monkeypatch):
    """電腦很忙、Word 啟動超時：轉換放棄時，啟動到一半的 Word 也要關掉。"""
    monkeypatch.delenv("DESENS_NO_OFFICE", raising=False)
    _need_office()
    doc = tmp_path / "t.doc"
    _make_doc(fx["sample.docx"], doc)
    before = _word_pids()
    assert not convert.convert(doc, tmp_path / "t.docx", "word", timeout=1)
    left = _wait_word_gone(before, 45)
    for pid in left:
        subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
    assert not left, "超時後留下了 Word 進程"


@pytest.mark.parametrize("prog,running,shared", [
    ("Word.Application", ["wps"], False),           # WPS 後台進程一直在：Word 自己開的實例照樣要退出
    ("Excel.Application", ["EXCEL", "wps"], False),  # Excel、Word 自動化總是新開一個實例
    ("PowerPoint.Application", ["POWERPNT"], True),  # PowerPoint 單實例：用戶開著就連到用戶那個
    ("PowerPoint.Application", ["wps"], False),
    ("KWps.Application", ["wps"], True),             # WPS 單實例
    ("KWps.Application", ["WINWORD"], False),
])
def test_shared_instance_rule(tmp_path, prog, running, shared):
    """轉換腳本裡判斷「連到了用戶自己開著的程序、用完不能 Quit」的規則。"""
    script = tmp_path / "conv.ps1"
    script.write_text(convert._script("word"), encoding="utf-8-sig")
    names = ",".join(f"'{n}'" for n in running)
    cmd = ("$ast = [System.Management.Automation.Language.Parser]::ParseFile("
           f"'{script}', [ref]$null, [ref]$null); "
           "$f = $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.FunctionDefinitionAst] -and "
           "$args[0].Name -eq 'Test-Shared' }, $true) | Select-Object -First 1; "
           "if (-not $f) { 'missing'; exit }; . ([scriptblock]::Create($f.Extent.Text)); "
           f"Test-Shared '{prog}' @({names})")
    out = subprocess.run([str(PS), "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == str(shared), out.stdout + out.stderr
