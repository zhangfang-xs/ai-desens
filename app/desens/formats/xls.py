"""老格式 .xls → .xlsx 脫敏副本。

優先：電腦上有 Excel 或 WPS 時，讓它把原件（只讀打開）另存為 .xlsx，再走 xlsx 脫敏——格式、公式、鏈接全保留。
兜底：用 xlrd 讀值和格式（合併單元格、列寬、行高、字體、底色、邊框、對齊、數字格式），公式只剩計算結果。
"""
from __future__ import annotations

import io
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from ..codes import find_codes
from ..detect.headers import category_for_header
from ..masker import MaskSession, leak_scan
from . import FileResult, write_atomic


def masked_suffix(src: Path) -> str:
    return ".xlsx"


def col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# ---------------------------------------------------------------- 用 Excel / WPS 另存

_PROGIDS = ("Excel.Application", "Ket.Application", "Et.Application")

# 只讀打開、不跑宏、不更新鏈接、不彈框；密碼參數故意給一個假的，設了打開密碼的文件直接失敗而不是彈窗等人。
# 存好、關掉工作簿就寫狀態文件，Python 不等 Excel 慢慢退出（實測要等 20 多秒）。
# 記下新開的、沒有窗口的 Excel 進程號，超時時只關它（Get-Process 快；WMI 查命令行實測要十幾秒）。
_PS = r"""
$ErrorActionPreference = 'Stop'
$src = $env:DESENS_XLS_SRC; $dst = $env:DESENS_XLS_DST; $pidf = $env:DESENS_XLS_PID; $stf = $env:DESENS_XLS_STATUS
function Get-Xl { @(Get-Process -Name EXCEL, et, wps -ErrorAction SilentlyContinue) }
$before = @(Get-Xl | ForEach-Object Id)
$xl = $null
foreach ($p in 'Excel.Application', 'Ket.Application', 'Et.Application') {
    for ($i = 0; $i -lt 3 -and -not $xl; $i++) { try { $xl = New-Object -ComObject $p } catch { Start-Sleep 2 } }
    if ($xl) { break }
}
if (-not $xl) { Set-Content -LiteralPath $stf -Value 'fail'; exit 3 }
Set-Content -LiteralPath $pidf -Value ((Get-Xl | Where-Object { $before -notcontains $_.Id -and $_.MainWindowHandle -eq 0 } |
    ForEach-Object Id) -join ',')
$wb = $null
try {
    try { $xl.DisplayAlerts = $false } catch {}
    try { $xl.AutomationSecurity = 3 } catch {}
    try { $xl.AskToUpdateLinks = $false } catch {}
    $wb = $xl.Workbooks.Open($src, 0, $true, [Type]::Missing, 'desens-no-password')
    $wb.SaveAs($dst, 51)
    $wb.Close($false); $wb = $null
    Set-Content -LiteralPath $stf -Value 'ok'
} catch { Set-Content -LiteralPath $stf -Value 'fail' }
finally {
    if ($wb) { try { $wb.Close($false) } catch {}; [void][Runtime.InteropServices.Marshal]::ReleaseComObject($wb); $wb = $null }
    try { $xl.Quit() } catch {}
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($xl); $xl = $null
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    # 自己開的 Excel 30 秒內沒退出就關掉（實測有時會一直掛在後台）
    $mine = @((Get-Content -LiteralPath $pidf -ErrorAction SilentlyContinue) -split ',' | Where-Object { $_ -match '^\d+$' })
    foreach ($id in $mine) {
        try { Wait-Process -Id ([int]$id) -Timeout 30 -ErrorAction Stop } catch { Stop-Process -Id ([int]$id) -Force -ErrorAction SilentlyContinue }
    }
}
"""


def office_available() -> bool:
    if os.environ.get("DESENS_NO_OFFICE") or os.name != "nt":
        return False
    import winreg
    for prog in _PROGIDS:
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog + r"\CLSID"))
            return True
        except OSError:
            pass
    return False


def _kill(pids: str) -> None:
    for p in pids.split(","):
        if p.strip().isdigit():
            subprocess.run(["taskkill", "/F", "/PID", p.strip()], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def office_convert(src: Path, dst: Path, timeout: int = 120) -> bool:
    """讓本機 Excel/WPS 把 .xls 另存為 .xlsx。成功返回 True；沒裝、超時、出錯都返回 False（調用方走兜底）。"""
    if not office_available():
        return False
    import time
    with tempfile.TemporaryDirectory(prefix="desens-xls-", ignore_cleanup_errors=True) as td:
        script, pidf, stf = Path(td) / "conv.ps1", Path(td) / "pid.txt", Path(td) / "status.txt"
        script.write_text(_PS, encoding="utf-8-sig")
        env = dict(os.environ, DESENS_XLS_SRC=str(Path(src).resolve()), DESENS_XLS_DST=str(Path(dst).resolve()),
                   DESENS_XLS_PID=str(pidf), DESENS_XLS_STATUS=str(stf))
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
        if not status and proc.poll() is None:            # 超時：關掉腳本和它開的 Excel
            proc.kill()
            try:
                _kill(pidf.read_text("utf-8", "ignore"))
            except OSError:
                pass
    if status != "ok":
        return False
    try:
        with zipfile.ZipFile(dst) as z:
            return "xl/workbook.xml" in z.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


# ---------------------------------------------------------------- 兜底：xlrd 讀值和格式，自己寫 xlsx

_BORDER = {1: "thin", 2: "medium", 3: "dashed", 4: "dotted", 5: "thick", 6: "double", 7: "hair", 8: "mediumDashed",
           9: "dashDot", 10: "mediumDashDot", 11: "dashDotDot", 12: "mediumDashDotDot", 13: "slantDashDot"}
_HALIGN = {1: "left", 2: "center", 3: "right", 4: "fill", 5: "justify", 6: "centerContinuous", 7: "distributed"}
_VALIGN = {0: "top", 1: "center", 3: "justify", 4: "distributed"}


class _Styles:
    """把 xlrd 的 XF 轉成 xlsx 的 styles.xml，相同的只寫一次。"""

    def __init__(self, book):
        self.book = book
        self.fonts = ['<font><sz val="11"/><name val="宋体"/></font>']
        self.fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>']
        self.borders = ["<border><left/><right/><top/><bottom/><diagonal/></border>"]
        self.numfmts: dict[str, int] = {}
        self.xfs = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>']
        self._idx: dict[int, int] = {}

    def _rgb(self, ci):
        c = self.book.colour_map.get(ci)
        return None if c is None else "FF%02X%02X%02X" % c

    @staticmethod
    def _add(lst, x):
        if x not in lst:
            lst.append(x)
        return lst.index(x)

    def index(self, xf_index: int) -> int:
        if xf_index in self._idx:
            return self._idx[xf_index]
        b = self.book
        try:
            xf = b.xf_list[xf_index]
        except (IndexError, TypeError):
            return 0
        f = b.font_list[xf.font_index] if xf.font_index < len(b.font_list) else None
        font = 0
        if f is not None:
            parts = ["<b/>" if f.bold else "", "<i/>" if f.italic else "", "<strike/>" if f.struck_out else "",
                     '<u/>' if f.underline_type else "", f'<sz val="{f.height / 20:g}"/>']
            rgb = self._rgb(f.colour_index)
            if rgb:
                parts.append(f'<color rgb="{rgb}"/>')
            parts.append(f'<name val="{escape(f.name or "宋体", {chr(34): "&quot;"})}"/>')
            font = self._add(self.fonts, "<font>" + "".join(parts) + "</font>")
        fill = 0
        bg = xf.background
        if bg.fill_pattern == 1 and (rgb := self._rgb(bg.pattern_colour_index)):
            fill = self._add(self.fills, f'<fill><patternFill patternType="solid"><fgColor rgb="{rgb}"/>'
                                         '<bgColor indexed="64"/></patternFill></fill>')
        bd = xf.border
        sides = []
        for tag, st, ci in (("left", bd.left_line_style, bd.left_colour_index),
                            ("right", bd.right_line_style, bd.right_colour_index),
                            ("top", bd.top_line_style, bd.top_colour_index),
                            ("bottom", bd.bottom_line_style, bd.bottom_colour_index)):
            if st in _BORDER:
                rgb = self._rgb(ci)
                col = f'<color rgb="{rgb}"/>' if rgb else '<color auto="1"/>'
                sides.append(f'<{tag} style="{_BORDER[st]}">{col}</{tag}>')
            else:
                sides.append(f"<{tag}/>")
        border = self._add(self.borders, "<border>" + "".join(sides) + "<diagonal/></border>")
        fmt = b.format_map.get(xf.format_key)
        fs = fmt.format_str if fmt else "General"
        num = 0
        if fs and fs != "General":
            num = self.numfmts.setdefault(fs, 164 + len(self.numfmts))
        al = xf.alignment
        attrs = []
        if al.hor_align in _HALIGN:
            attrs.append(f'horizontal="{_HALIGN[al.hor_align]}"')
        if al.vert_align in _VALIGN:
            attrs.append(f'vertical="{_VALIGN[al.vert_align]}"')
        if al.text_wrapped:
            attrs.append('wrapText="1"')
        align = f'<alignment {" ".join(attrs)}/>' if attrs else ""
        x = (f'<xf numFmtId="{num}" fontId="{font}" fillId="{fill}" borderId="{border}" xfId="0"'
             f'{' applyNumberFormat="1"' if num else ''} applyFont="1" applyFill="1" applyBorder="1"'
             f'{' applyAlignment="1"' if align else ''}>{align}</xf>')
        self._idx[xf_index] = self._add(self.xfs, x)
        return self._idx[xf_index]

    def xml(self) -> str:
        nf = "".join(f'<numFmt numFmtId="{i}" formatCode="{escape(s, {chr(34): "&quot;"})}"/>'
                     for s, i in self.numfmts.items())
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                + (f'<numFmts count="{len(self.numfmts)}">{nf}</numFmts>' if self.numfmts else "")
                + f'<fonts count="{len(self.fonts)}">{"".join(self.fonts)}</fonts>'
                + f'<fills count="{len(self.fills)}">{"".join(self.fills)}</fills>'
                + f'<borders count="{len(self.borders)}">{"".join(self.borders)}</borders>'
                + '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                + f'<cellXfs count="{len(self.xfs)}">{"".join(self.xfs)}</cellXfs>'
                + '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                + "</styleSheet>")


def write_min_xlsx(sheets: list[tuple], styles: _Styles | None = None) -> bytes:
    """xlsx：字符串用 inlineStr。sheets 每項是 (名字, 行) 或 (名字, 行, 版式)；
    行裡的格子是值或 (值, 樣式號)；版式含 merged / cols / heights。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="xml" ContentType="application/xml"/>'
              '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>']
        rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
        wb = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
              'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>']
        for n, sheet in enumerate(sheets, 1):
            title, rows = sheet[0], sheet[1]
            lay = sheet[2] if len(sheet) > 2 else {}
            ct.append(f'<Override PartName="/xl/worksheets/sheet{n}.xml" '
                      'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
            rels.append(f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                        f'relationships/worksheet" Target="worksheets/sheet{n}.xml"/>')
            wb.append(f'<sheet name="{escape(title[:31], {chr(34): "&quot;"})}" sheetId="{n}" r:id="rId{n}"/>')
            xs = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
            if lay.get("cols"):
                xs.append("<cols>" + "".join(
                    f'<col min="{c + 1}" max="{c + 1}" width="{w:.2f}" customWidth="1"{' hidden="1"' if h else ''}/>'
                    for c, (w, h) in sorted(lay["cols"].items())) + "</cols>")
            xs.append("<sheetData>")
            heights = lay.get("heights", {})
            for ri, row in enumerate(rows, 1):
                ht = heights.get(ri - 1)
                xs.append(f'<row r="{ri}"' + (f' ht="{ht:g}" customHeight="1"' if ht else "") + ">")
                for ci, cell in enumerate(row):
                    v, s = cell if isinstance(cell, tuple) else (cell, 0)
                    ref = f"{col_letter(ci)}{ri}"
                    sa = f' s="{s}"' if s else ""
                    if v is None or v == "":
                        if s:
                            xs.append(f'<c r="{ref}"{sa}/>')
                        continue
                    if isinstance(v, bool):
                        xs.append(f'<c r="{ref}"{sa} t="b"><v>{int(v)}</v></c>')
                    elif isinstance(v, (int, float)):
                        xs.append(f'<c r="{ref}"{sa}><v>{v!r}</v></c>')
                    else:
                        xs.append(f'<c r="{ref}"{sa} t="inlineStr"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>')
                xs.append("</row>")
            xs.append("</sheetData>")
            merged = lay.get("merged") or []
            if merged:
                xs.append(f'<mergeCells count="{len(merged)}">' + "".join(
                    f'<mergeCell ref="{col_letter(c0)}{r0 + 1}:{col_letter(c1 - 1)}{r1}"/>'
                    for r0, r1, c0, c1 in merged) + "</mergeCells>")
            xs.append("</worksheet>")
            z.writestr(f"xl/worksheets/sheet{n}.xml", "".join(xs))
        if styles is not None:
            ct.append('<Override PartName="/xl/styles.xml" '
                      'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>')
            rels.append(f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/'
                        'officeDocument/2006/relationships/styles" Target="styles.xml"/>')
            z.writestr("xl/styles.xml", styles.xml())
        ct.append("</Types>")
        rels.append("</Relationships>")
        wb.append("</sheets></workbook>")
        z.writestr("[Content_Types].xml", "".join(ct))
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                   'officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", "".join(wb))
        z.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
    return buf.getvalue()


def _fallback(book, src: Path, dst: Path, m: MaskSession) -> FileResult:
    import xlrd
    name = Path(src).name
    styles = _Styles(book) if getattr(book, "formatting_info", False) else None
    sheets: list[tuple] = []
    texts: list[str] = []
    for sh in book.sheets():
        rows: list[list[object]] = []
        raw = [[sh.cell(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)]
        forced: dict[int, str] = {}
        header_row = -1
        for hi, row in enumerate(raw[:10]):
            cols = {i: c for i, cell in enumerate(row)
                    if cell.ctype == xlrd.XL_CELL_TEXT and (c := category_for_header(cell.value, m.ctx.header_keywords))}
            if cols:
                forced, header_row = cols, hi
                break
        for ri, row in enumerate(raw):
            out: list[object] = []
            for ci, cell in enumerate(row):
                st = styles.index(cell.xf_index) if styles is not None and cell.xf_index is not None else 0
                v = cell.value
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    out.append((None, st))
                    continue
                if cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    out.append((bool(v), st))
                    continue
                if cell.ctype == xlrd.XL_CELL_ERROR:
                    out.append((None, st))
                    continue
                if cell.ctype in (xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE):
                    s = str(int(v)) if float(v).is_integer() else str(v)
                else:
                    s = str(v)
                cat = forced.get(ci) if ri > header_row >= 0 else None
                ms = m.text(s, name, forced=cat) if cat else m.text(s, name)
                if ms != s:
                    if cell.ctype == xlrd.XL_CELL_NUMBER:          # 數字格子：記下來，還原時改回數字
                        whole = find_codes(ms)
                        if len(whole) == 1 and whole[0][0] == 0 and whole[0][1] == len(ms):
                            m.vault.mark_number(whole[0][2], whole[0][3])
                    out.append((ms, st))
                elif cell.ctype in (xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE):
                    out.append((int(v) if float(v).is_integer() else v, st))
                else:
                    out.append((s, st))
                texts.append(ms)
            rows.append(out)
        lay: dict = {}
        if styles is not None:
            lay["merged"] = list(sh.merged_cells)
            lay["cols"] = {c: (ci.width / 256, bool(ci.hidden)) for c, ci in sh.colinfo_map.items()
                           if c < max(sh.ncols, 1) + 50}
            lay["heights"] = {r: ri.height / 20 for r, ri in sh.rowinfo_map.items()
                              if getattr(ri, "has_default_height", 0) == 0 and r < sh.nrows}
        sheets.append((m.bare(sh.name, name), rows, lay))
    write_atomic(Path(dst), write_min_xlsx(sheets, styles))
    leaks = leak_scan([(name, "\n".join(texts + [t[0] for t in sheets]))], m.originals())
    return FileResult("ok", "老格式已轉成 .xlsx；這台電腦沒有 Excel/WPS，公式沒有保留（只留計算結果），"
                            "建議先用 Excel 另存為 .xlsx 再脫敏", ["單元格"] if leaks else [])


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    try:
        import xlrd
        try:
            book = xlrd.open_workbook(str(src), formatting_info=True)
        except NotImplementedError:
            book = xlrd.open_workbook(str(src))
    except Exception:  # noqa: BLE001
        return FileResult("error", "老格式 Excel 打不開（可能已損壞或設了密碼）")
    with tempfile.TemporaryDirectory(prefix="desens-xls-") as td:
        conv = Path(td) / (Path(src).stem + ".xlsx")
        if office_convert(Path(src), conv):
            from . import xlsx
            r = xlsx.mask_file(conv, dst, m, display_name=Path(src).name)
            if r.status == "ok":
                r.note = "老格式已用本機 Excel/WPS 轉成 .xlsx，格式和公式都保留" + (f"；{r.note}" if r.note else "")
            return r
    return _fallback(book, src, dst, m)
