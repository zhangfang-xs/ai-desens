"""Windows 自帶的文字識別（Windows.Media.Ocr）和 PDF 頁面渲染（Windows.Data.Pdf），經 PowerShell 5.1 調 WinRT。
不需要任何要編譯的庫。一次處理一個文件，結果寫成 UTF-8 JSON；超時只殺自己起的 PowerShell。"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

_PS_EXE = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"

_PRELUDE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$ext = [System.WindowsRuntimeSystemExtensions].GetMethods()
$asTaskG = ($ext | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$asTaskA = ($ext | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function Await($op, [Type]$t) { $task = $asTaskG.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
function AwaitA($op) { $task = $asTaskA.Invoke($null, @($op)); $task.Wait(-1) | Out-Null }
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
"""

_LANGS = _PRELUDE + r"""
[IO.File]::WriteAllText($env:DESENS_OCR_OUT, ((([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }) -join ',')), (New-Object Text.UTF8Encoding $false))
"""

_RUN = _PRELUDE + r"""
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($env:DESENS_OCR_LANG))
function Read-Bitmap($stream) {
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
}
function Ocr-Bitmap($sb) {
    $res = Await ($eng.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
    (@($res.Lines | ForEach-Object { $_.Text })) -join "`n"
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:DESENS_OCR_SRC)) ([Windows.Storage.StorageFile])
$out = @{}
if ($env:DESENS_OCR_MODE -eq 'pdf') {
    $doc = Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
    foreach ($i in ($env:DESENS_OCR_PAGES -split ',' | Where-Object { $_ -match '^\d+$' })) {
        $page = $doc.GetPage([uint32]$i)
        $ms = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
        $opt = New-Object Windows.Data.Pdf.PdfPageRenderOptions
        $opt.DestinationWidth = [uint32]([Math]::Min(2400, [Math]::Max(1200, $page.Size.Width * 2)))
        AwaitA ($page.RenderToStreamAsync($ms, $opt))
        $out["$i"] = Ocr-Bitmap (Read-Bitmap $ms)
    }
} else {
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $out['image'] = Ocr-Bitmap (Read-Bitmap $stream)
}
[IO.File]::WriteAllText($env:DESENS_OCR_OUT, ($out | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding $false))
"""


def _run(script: str, env_extra: dict[str, str], timeout: float) -> str | None:
    with tempfile.TemporaryDirectory(prefix="desens-ocr-", ignore_cleanup_errors=True) as td:
        sp, out = Path(td) / "ocr.ps1", Path(td) / "out.txt"
        sp.write_text(script, encoding="utf-8-sig")
        env = dict(os.environ, DESENS_OCR_OUT=str(out), **env_extra)
        try:
            p = subprocess.Popen([str(_PS_EXE), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                                  str(sp)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return None
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            return None
        try:
            return out.read_text("utf-8")
        except OSError:
            return None


@lru_cache(maxsize=1)
def _languages() -> tuple[str, ...]:
    if os.name != "nt":
        return ()
    got = _run(_LANGS, {}, 60)
    return tuple(x for x in (got or "").split(",") if x)


def available_language() -> str | None:
    """能用的中文識別語言；沒有（或設了 DESENS_NO_OCR）返回 None。"""
    if os.environ.get("DESENS_NO_OCR"):
        return None
    langs = _languages()
    for want in ("zh-Hans-CN", "zh-Hant-TW", "zh-Hant-HK"):
        if want in langs:
            return want
    return None


def ocr_image(path: Path, lang: str, timeout: int = 60) -> str | None:
    got = _run(_RUN, {"DESENS_OCR_SRC": str(Path(path).resolve()), "DESENS_OCR_MODE": "image",
                      "DESENS_OCR_LANG": lang}, timeout + 20)
    try:
        return json.loads(got)["image"] if got else None
    except (ValueError, KeyError, TypeError):
        return None


def ocr_pdf(path: Path, pages: list[int], lang: str, timeout_per_page: int = 60) -> dict[int, str]:
    if not pages:
        return {}
    got = _run(_RUN, {"DESENS_OCR_SRC": str(Path(path).resolve()), "DESENS_OCR_MODE": "pdf", "DESENS_OCR_LANG": lang,
                      "DESENS_OCR_PAGES": ",".join(map(str, pages))}, timeout_per_page * len(pages) + 20)
    try:
        return {int(k): v for k, v in json.loads(got).items()} if got else {}
    except (ValueError, AttributeError, TypeError):
        return {}
