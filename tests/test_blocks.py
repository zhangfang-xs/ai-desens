"""一張表裡好幾塊數據：每塊各自認表頭，整列換。"""
import csv
import io
import time
from pathlib import Path

import openpyxl
import pytest

from conftest import NOW
from desens import settings
from desens.batch import mask_paths
from desens.detect.blocks import category_at, find_blocks
from desens.settings import _default_keywords

KW = _default_keywords()
RARE = "司马青衫"          # 不在名單、沒有上下文，只有按列才換得掉


def _rows(table):
    return [(i, {str(c): v for c, v in enumerate(row) if v != ""}) for i, row in enumerate(table, 1)]


def test_two_blocks():
    table = [["姓名", "金额"], ["张三", "100"], ["李四", "200"], ["", ""],
             ["", ""], ["客户名称", "手机"], ["宏达公司", "13800138000"], ["锦程公司", "13912345678"]]
    b = find_blocks(_rows(table), KW)
    assert len(b) == 2
    assert category_at(b, 2, "0") == "person" and category_at(b, 7, "0") == "company"
    assert category_at(b, 7, "1") == "mobile" and category_at(b, 6, "0") is None


def test_data_row_with_header_word_not_header():
    table = [["类型", "姓名", "金额"], ["客户", "张三", "12000"], ["客户", "李四", "8000"]]
    b = find_blocks(_rows(table), KW)
    assert len(b) == 1 and category_at(b, 3, "1") == "person"


def test_single_block_unchanged():
    table = [["说明：2026年采购", "", ""], ["序号", "姓名", "2026年1月"], ["1", "张三", "100"]]
    b = find_blocks(_rows(table), KW)
    assert len(b) == 1 and b[0].header_row == 2 and category_at(b, 3, "1") == "person"


def _sheet_rows():
    rows = [["金额", "姓名"], [100, "张三"]]                 # 第一塊：名字在 B 列，A 列是金額
    rows += [["", ""]] * 36
    rows += [["员工姓名", "部门"], [RARE, "财务部"]]          # 第 40 行起的第二塊：名字在 A 列
    return rows


def _s(tmp_path):
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    return s


def test_xlsx_second_block_masked(tmp_path, vault):
    wb = openpyxl.Workbook()
    for r in _sheet_rows():
        wb.active.append([v if v != "" else None for v in r])
    f = tmp_path / "b.xlsx"
    wb.save(f)
    r = mask_paths([f], vault, _s(tmp_path), NOW)
    vals = [c.value for row in openpyxl.load_workbook(r.files[0].output).active.iter_rows() for c in row]
    assert RARE not in vals


def test_csv_second_block_masked(tmp_path, vault):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(_sheet_rows())
    f = tmp_path / "b.csv"
    f.write_text(buf.getvalue(), "utf-8")
    r = mask_paths([f], vault, _s(tmp_path), NOW)
    assert RARE not in Path(r.files[0].output).read_text("utf-8")


def test_xls_second_block_masked(tmp_path, vault, fx):
    from desens.formats import xls
    from desens.masker import MaskSession
    from desens.batch import build_context
    import xlrd
    rows = _sheet_rows()

    class Cell:
        def __init__(self, v):
            self.value = v
            self.ctype = xlrd.XL_CELL_TEXT if isinstance(v, str) and v else (
                xlrd.XL_CELL_NUMBER if v != "" else xlrd.XL_CELL_EMPTY)
            self.xf_index = None

    class Sheet:
        name = "Sheet1"
        nrows, ncols = len(rows), 2
        merged_cells, colinfo_map, rowinfo_map = [], {}, {}

        def cell(self, r, c):
            return Cell(rows[r][c])

    class Book:
        formatting_info = False

        def sheets(self):
            return [Sheet()]

    s = _s(tmp_path)
    m = MaskSession(vault, build_context(vault, s))
    dst = tmp_path / "out.xlsx"
    res = xls._fallback(Book(), tmp_path / "b.xls", dst, m)
    assert res.status == "ok", res.note
    vals = [c.value for row in openpyxl.load_workbook(dst).active.iter_rows() for c in row]
    assert RARE not in vals


@pytest.mark.slow
def test_find_blocks_fast():
    rows = [(1, {"0": "姓名", "1": "手机", "2": "金额"})]
    rows += [(i, {"0": f"员工{i}", "1": f"1380000{i:04d}", "2": str(i)}) for i in range(2, 50002)]
    t = time.perf_counter()
    b = find_blocks(rows, KW)
    assert time.perf_counter() - t < 2 and len(b) == 1
