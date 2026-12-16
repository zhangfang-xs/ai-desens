"""讓本機的 Office 或 WPS 把老格式另存為新格式（.xls→.xlsx、.doc/.rtf/.wps→.docx、.ppt/.dps→.pptx）。

PowerShell 調 COM：只讀打開、不跑宏、不更新鏈接、不彈框；密碼參數故意給一個假的，設了打開密碼的文件直接失敗，不彈窗等人。
存好、關掉文檔就寫狀態文件，Python 不等程序慢慢退出。只記下、只關自己新開的、沒有窗口的進程。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

_PROGIDS = {
    "excel": ("Excel.Application", "Ket.Application", "Et.Application"),
    "word": ("Word.Application", "KWps.Application", "Wps.Application"),
    "powerpoint": ("PowerPoint.Application", "KWpp.Application", "Wpp.Application"),
}
_PROCS = {"excel": "EXCEL, et, wps", "word": "WINWORD, wps", "powerpoint": "POWERPNT, wpp"}
_CHECK = {"excel": "xl/workbook.xml", "word": "word/document.xml", "powerpoint": "ppt/presentation.xml"}

# 各程序打開、另存、關閉的寫法（$app、$src、$dst 由外面準備好）
_OPEN_SAVE = {
    "excel": r"""
    try { $app.AskToUpdateLinks = $false } catch {}
    $doc = $app.Workbooks.Open($src, 0, $true, [Type]::Missing, 'desens-no-password')
    $doc.SaveAs($dst, 51)
""",
    "word": r"""
    $doc = $app.Documents.Open($src, $false, $true, $false, 'desens-no-password')
    try { $doc.SaveAs2($dst, 16) } catch { $doc.SaveAs($dst, 16) }
""",
    "powerpoint": r"""
    # 文件名後面加 ::密碼:: 是 PowerPoint 認的寫法：有打開密碼時用這個假密碼，直接失敗而不是彈窗
    $doc = $app.Presentations.Open($src + '::desens-no-password::', -1, 0, 0)
    $doc.SaveAs($dst, 24)
""",
}

_PS = r"""
$ErrorActionPreference = 'Stop'
$src = $env:DESENS_CONV_SRC; $dst = $env:DESENS_CONV_DST; $pidf = $env:DESENS_CONV_PID; $stf = $env:DESENS_CONV_STATUS
function Get-Mine { @(Get-Process -Name __PROCS__ -ErrorAction SilentlyContinue) }
# 在寫結果之前記下這次冒出來的無窗口進程（Python 讀到結果才會開始下一個轉換，所以不會把下一個的算進來）
function Save-Mine {
    $ids = @((Get-Content -LiteralPath $pidf -ErrorAction SilentlyContinue) -split ',' | Where-Object { $_ -match '^\d+$' })
    $ids += @(Get-Mine | Where-Object { $before -notcontains $_.Id -and $_.MainWindowHandle -eq 0 } | ForEach-Object { "$($_.Id)" })
    $script:mineIds = @(@($ids) | Select-Object -Unique)
    Set-Content -LiteralPath $pidf -Value ($script:mineIds -join ',')
}
$script:mineIds = @()
$before = @(Get-Mine | ForEach-Object Id)
# PowerPoint 和 WPS 是單實例：用戶自己已經開著時，New-Object 會連到用戶那個程序，用完不能 Quit
$shared = (@($before).Count -gt 0) -and ('__KIND__' -eq 'powerpoint' -or (@(Get-Process -Name wps, et, wpp -ErrorAction SilentlyContinue).Count -gt 0))
$app = $null
foreach ($p in __PROGIDS__) {
    for ($i = 0; $i -lt 3 -and -not $app; $i++) { try { $app = New-Object -ComObject $p } catch { Start-Sleep 2 } }
    if ($app) { break }
}
if (-not $app) { Set-Content -LiteralPath $stf -Value 'fail'; exit 3 }
Save-Mine
$doc = $null
try {
    try { $app.DisplayAlerts = 0 } catch {}
    try { $app.DisplayAlerts = $false } catch {}
    try { $app.AutomationSecurity = 3 } catch {}
__OPEN_SAVE__
    $doc.Close(); $doc = $null
    Save-Mine
    Set-Content -LiteralPath $stf -Value 'ok'
} catch { Save-Mine; Set-Content -LiteralPath $stf -Value 'fail' }
finally {
    if ($doc) { try { $doc.Close() } catch {}; try { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($doc) } catch {}; $doc = $null }
    if (-not $shared) { try { $app.Quit() } catch {} }
    try { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app) } catch {}; $app = $null
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    # 自己開的程序（含打開文檔時才冒出來的，見 Save-Mine）30 秒內沒退出就關掉（實測有時會一直掛在後台）
    # 名單以內存裡的為準：Python 拿到結果就返回、會刪掉臨時文件夾，文件可能已經沒了
    $mine = @($script:mineIds) + @((Get-Content -LiteralPath $pidf -ErrorAction SilentlyContinue) -split ',' | Where-Object { $_ -match '^\d+$' })
    $mine = @($mine | Where-Object { $_ } | Select-Object -Unique)
    foreach ($id in $mine) {
        try { Wait-Process -Id ([int]$id) -Timeout 30 -ErrorAction Stop } catch { Stop-Process -Id ([int]$id) -Force -ErrorAction SilentlyContinue }
    }
}
"""


def available(kind: str) -> bool:
    if os.environ.get("DESENS_NO_OFFICE") or os.name != "nt":
        return False
    import winreg
    for prog in _PROGIDS[kind]:
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog + r"\CLSID"))
            return True
        except OSError:
            pass
    return False


def _script(kind: str) -> str:
    progids = ", ".join(f"'{p}'" for p in _PROGIDS[kind])
    return (_PS.replace("__PROCS__", _PROCS[kind]).replace("__PROGIDS__", progids).replace("__KIND__", kind)
            .replace("__OPEN_SAVE__", _OPEN_SAVE[kind]))


def _kill(pids: str) -> None:
    for p in pids.split(","):
        if p.strip().isdigit():
            subprocess.run(["taskkill", "/F", "/PID", p.strip()], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def convert(src: Path, dst: Path, kind: str, timeout: int = 120) -> bool:
    """成功返回 True；沒裝、超時、出錯（包括設了打開密碼）都返回 False。"""
    if not available(kind):
        return False
    with tempfile.TemporaryDirectory(prefix="desens-conv-", ignore_cleanup_errors=True) as td:
        script, pidf, stf = Path(td) / "conv.ps1", Path(td) / "pid.txt", Path(td) / "status.txt"
        script.write_text(_script(kind), encoding="utf-8-sig")
        env = dict(os.environ, DESENS_CONV_SRC=str(Path(src).resolve()), DESENS_CONV_DST=str(Path(dst).resolve()),
                   DESENS_CONV_PID=str(pidf), DESENS_CONV_STATUS=str(stf))
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            proc = subprocess.Popen([str(ps), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                                     str(script)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return False
        status, end = "", time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                status = stf.read_text("utf-8-sig", "ignore").strip()
            except OSError:
                status = ""
            if status or proc.poll() is not None:
                break
            time.sleep(0.3)
        if not status and proc.poll() is not None:        # 腳本剛好在兩次查看之間寫完
            try:
                status = stf.read_text("utf-8-sig", "ignore").strip()
            except OSError:
                pass
        if not status and proc.poll() is None:            # 超時：關掉腳本和它開的程序
            proc.kill()
            try:
                _kill(pidf.read_text("utf-8", "ignore"))
            except OSError:
                pass
    if status != "ok":
        return False
    try:
        with zipfile.ZipFile(dst) as z:
            return _CHECK[kind] in z.namelist()
    except (zipfile.BadZipFile, OSError):
        return False
