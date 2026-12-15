# 生成 static\sample.pdf（Edge 無界面打印）和 static\sample.xls（Excel 另存為老格式）。只需跑一次。
param([Parameter(Mandatory)][string]$Src)
$ErrorActionPreference = 'Stop'
$static = Join-Path $PSScriptRoot 'static'
New-Item -ItemType Directory -Force $static | Out-Null

# ---- PDF：虛構內容的 HTML 打印成 PDF ----
$html = Join-Path $env:TEMP 'desens_sample_pdf.html'
@'
<!doctype html><html><head><meta charset="utf-8"><style>body{font-family:"Microsoft YaHei";font-size:14px}</style></head>
<body><h1>采购报告</h1>
<p>本月采购由张三负责，供应商为北京宏达餐饮管理有限公司，联系电话13800138000。</p>
<p>联系人：王小明，邮箱 wang.xm@example.com。</p>
<p>10月采购额为120000元。</p></body></html>
'@ | Out-File -Encoding utf8 $html
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
$pdf = Join-Path $static 'sample.pdf'
$p = Start-Process -FilePath $edge -ArgumentList '--headless', '--disable-gpu', '--no-pdf-header-footer', "--user-data-dir=$env:TEMP\desens-edge", "--print-to-pdf=$pdf", ([Uri]$html).AbsoluteUri -PassThru -WindowStyle Hidden
if (-not $p.WaitForExit(60000)) { $p.Kill(); throw 'Edge 打印超時' }
'pdf: ' + (Get-Item $pdf).Length

# ---- XLS：Excel 另存為 97-2003 格式（放後台作業裡，超時就放棄）----
$job = Start-Job -ArgumentList (Join-Path $Src 'sample.xlsx'), (Join-Path $static 'sample.xls') -ScriptBlock {
    param($in, $out)
    $xl = $null
    for ($i = 0; $i -lt 5 -and -not $xl; $i++) { try { $xl = New-Object -ComObject Excel.Application } catch { Start-Sleep 3 } }
    $xl.Visible = $false; $xl.DisplayAlerts = $false
    try {
        $wb = $xl.Workbooks.Open($in)
        $wb.SaveAs(($out -replace '\.xls$', '_excel.xlsx'), 51)   # Excel 自己存的 xlsx（用共享字符串表）
        $wb.SaveAs($out, 56)
        $wb.Close($false); 'xls ok'
    } finally { $xl.Quit() }
}
if (Wait-Job $job -Timeout 120) { Receive-Job $job } else { Stop-Job $job; 'xls 超時' }
