# 用本機 Excel、Word 真打開文件：打不開、要修復都算失敗。每個應用放後台作業裡，超時就算失敗。
param([Parameter(Mandatory)][string]$Dir)
$ErrorActionPreference = 'Stop'
$results = @()

$xlFiles = @(Get-ChildItem $Dir -Filter *.xlsx | ForEach-Object FullName)
$job = Start-Job -ArgumentList (, $xlFiles) -ScriptBlock {
    param($files)
    $xl = $null
    for ($i = 0; $i -lt 5 -and -not $xl; $i++) { try { $xl = New-Object -ComObject Excel.Application } catch { Start-Sleep 3 } }
    $xl.Visible = $false; $xl.DisplayAlerts = $false
    try {
        foreach ($f in $files) {
            try {
                # DisplayAlerts=false 時要修復的文件會直接拋錯
                $wb = $xl.Workbooks.Open($f, 0, $true)
                $ws = $wb.Worksheets.Item(1)
                $xl.CalculateFull()
                "OK  " + (Split-Path $f -Leaf) + " | 表名=" + $ws.Name + " | E2=" + $ws.Range('E2').Text + " | 公式=" + $ws.Range('E2').Formula
                $wb.Close($false)
            } catch { "BAD " + (Split-Path $f -Leaf) + " | " + $_.Exception.Message }
        }
    } finally { $xl.Quit() }
}
if (Wait-Job $job -Timeout 180) { $results += Receive-Job $job } else { Stop-Job $job; $results += 'BAD Excel 超時' }

$wdFiles = @(Get-ChildItem $Dir -Filter *.docx | ForEach-Object FullName)
$job = Start-Job -ArgumentList (, $wdFiles) -ScriptBlock {
    param($files)
    $wd = $null
    for ($i = 0; $i -lt 5 -and -not $wd; $i++) { try { $wd = New-Object -ComObject Word.Application } catch { Start-Sleep 3 } }
    $wd.Visible = $false; $wd.DisplayAlerts = 0
    try {
        foreach ($f in $files) {
            try {
                # OpenAndRepair=$false；NoEncodingDialog=$true
                $doc = $wd.Documents.Open($f, $false, $true, $false, '', '', $true, '', '', 0, 0, $false, $false, 0, $true)
                "OK  " + (Split-Path $f -Leaf) + " | 段落數=" + $doc.Paragraphs.Count + " | 首段=" + $doc.Paragraphs.Item(1).Range.Text.Trim()
                $doc.Close(0)
            } catch { "BAD " + (Split-Path $f -Leaf) + " | " + $_.Exception.Message }
        }
    } finally { $wd.Quit() }
}
if (Wait-Job $job -Timeout 180) { $results += Receive-Job $job } else { Stop-Job $job; $results += 'BAD Word 超時（多半是彈了修復對話框）' }

$ppFiles = @(Get-ChildItem $Dir -Filter *.pptx | ForEach-Object FullName)
if ($ppFiles.Count) {
    $job = Start-Job -ArgumentList (, $ppFiles) -ScriptBlock {
        param($files)
        $pp = $null
        for ($i = 0; $i -lt 5 -and -not $pp; $i++) { try { $pp = New-Object -ComObject PowerPoint.Application } catch { Start-Sleep 3 } }
        try {
            foreach ($f in $files) {
                try {
                    # 只讀、無窗口打開；要修復的文件會直接拋錯
                    $pr = $pp.Presentations.Open($f, -1, 0, 0)
                    $t = ''
                    foreach ($sh in $pr.Slides.Item(1).Shapes) { if ($sh.HasTextFrame) { $t = $sh.TextFrame.TextRange.Text.Trim(); break } }
                    "OK  " + (Split-Path $f -Leaf) + " | 頁數=" + $pr.Slides.Count + " | 第一個文本框=" + $t
                    $pr.Close()
                } catch { "BAD " + (Split-Path $f -Leaf) + " | " + $_.Exception.Message }
            }
        } finally { $pp.Quit() }
    }
    if (Wait-Job $job -Timeout 180) { $results += Receive-Job $job } else { Stop-Job $job; $results += 'BAD PowerPoint 超時（多半是彈了修復對話框）' }
}
$results
