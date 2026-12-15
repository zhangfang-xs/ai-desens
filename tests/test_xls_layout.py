"""試用（證賬表 .xls）：轉成 .xlsx 後合併單元格、列寬、樣式、公式、跳轉鏈接全丟，表「完全變樣」。
有 Excel/WPS 時讓它另存為 .xlsx 再走 xlsx 脫敏（什麼都保留）；沒有時兜底也要保留合併單元格、列寬和基本樣式。"""
from pathlib import Path

import openpyxl
import pytest

from desens.formats import xls
from desens.masker import MaskSession

STYLED = Path(__file__).parent / "fixtures" / "static" / "styled.xls"


def _mask(tmp_path, vault, ctx):
    dst = tmp_path / "o.xlsx"
    m = MaskSession(vault, ctx(), "sc")
    r = xls.mask_file(STYLED, dst, m)
    assert r.status == "ok" and r.leaks == []
    return dst, r, m


def test_xls_fallback_keeps_merged_cells_widths_and_styles(tmp_path, vault, ctx, monkeypatch):
    monkeypatch.setenv("DESENS_NO_OFFICE", "1")
    dst, r, m = _mask(tmp_path, vault, ctx)
    wb = openpyxl.load_workbook(dst)
    assert wb.sheetnames == ["首页", "1.凭证列表"]
    ws = wb["1.凭证列表"]
    merged = {str(x) for x in ws.merged_cells.ranges}
    assert {"A1:F1", "A6:C6"} <= merged
    assert ws.column_dimensions["B"].width > 25
    assert ws["A1"].font.bold and ws["C3"].font.bold
    assert ws["A1"].alignment.horizontal == "center"
    assert (ws["A3"].fill.fgColor.rgb or "").upper().endswith("FFFF00")
    assert ws["A3"].border.top.style == "thin"
    assert ws["C4"].value.startswith("[人名_") and "宏达" not in str(ws["B4"].value)
    assert ws["D6"].value == 12000                       # 沒有 Excel 時公式只剩結果
    assert "公式" in r.note


@pytest.mark.slow
def test_xls_keeps_everything_via_office(tmp_path, vault, ctx, monkeypatch):
    monkeypatch.delenv("DESENS_NO_OFFICE", raising=False)
    if not xls.office_available():
        pytest.skip("這台電腦沒有 Excel/WPS")
    dst, r, m = _mask(tmp_path, vault, ctx)
    wb = openpyxl.load_workbook(dst)
    ws = wb["1.凭证列表"]
    assert {"A1:F1", "A6:C6"} <= {str(x) for x in ws.merged_cells.ranges}
    assert ws.column_dimensions["B"].width > 25
    assert ws["A1"].font.bold and ws["A3"].border.top.style == "thin"
    assert str(ws["D6"].value).upper().replace(" ", "") == "=SUM(D4:D5)"   # 公式保留
    assert str(ws["F4"].value).upper() == "=D4-E4"
    assert ws["C4"].value.startswith("[人名_") and "宏达" not in str(ws["B4"].value)
    assert wb["首页"]["C5"].hyperlink is not None
    assert "沒有保留" not in r.note and "公式都保留" in r.note


def _excel_pids():
    import subprocess
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-Process EXCEL,et,wps -ErrorAction SilentlyContinue | ForEach-Object Id"],
                         capture_output=True, text=True).stdout
    return {int(x) for x in out.split() if x.isdigit()}


@pytest.mark.slow
def test_office_convert_leaves_no_excel_running(tmp_path, monkeypatch):
    """轉完後 Excel 要真的退出，不能一直掛在後台（實測曾經掛了 11 分鐘）。"""
    import time
    monkeypatch.delenv("DESENS_NO_OFFICE", raising=False)
    if not xls.office_available():
        pytest.skip("這台電腦沒有 Excel/WPS")
    before = _excel_pids()
    for i in range(2):
        assert xls.office_convert(STYLED, tmp_path / f"c{i}.xlsx")
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        left = _excel_pids() - before
        if not left:
            break
        time.sleep(3)
    assert not left, f"還有 Excel 沒退出：{left}"
