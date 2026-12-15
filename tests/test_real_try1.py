"""試用（一份財報分析工作簿 .xlsx）暴露的問題：
說明文字、計量單位被當成公司整列替換；工作表名被兜底替換成帶方括號的代號，Excel 打開要求修復。"""
import json
import re
import zipfile
from pathlib import Path

import openpyxl

from desens.detect import detect
from desens.detect.headers import category_for_header
from desens.formats import xlsx
from desens.masker import MaskSession

KW = json.loads((Path(__file__).parent.parent / "app/desens/data/header_keywords.json").read_text("utf-8"))
_BAD = re.compile(r"[\[\]:*?/\\]")


def _book(path, sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(path)
    return path


def _mask(tmp_path, vault, ctx, sheets):
    src = _book(tmp_path / "in.xlsx", sheets)
    m = MaskSession(vault, ctx(), "sc")
    dst = tmp_path / "out.xlsx"
    r = xlsx.mask_file(src, dst, m)
    assert r.status == "ok"
    return dst, m


def _assert_excel_valid(dst):
    with zipfile.ZipFile(dst) as z:
        wbx = z.read("xl/workbook.xml").decode("utf-8")
        names = re.findall(r'<sheet\b[^>]*?\bname="([^"]*)"', wbx)
        for n in names:
            assert not _BAD.search(n) and len(n) <= 31, n
        assert len(set(names)) == len(names)
        for dn in re.findall(r'<definedName\b[^>]*\bname="([^"]*)"', wbx):
            assert "[" not in dn, dn
        for part in z.namelist():
            if part.endswith(".xml"):
                x = z.read(part).decode("utf-8")
                for f in re.findall(r"<(?:c:)?f(?:\s[^>]*)?>(.*?)</(?:c:)?f>", x, re.S) + \
                        re.findall(r"<definedName\b[^>]*>(.*?)</definedName>", wbx, re.S):
                    assert "[" not in f, (part, f)
    openpyxl.load_workbook(dst)


def test_sentence_or_value_is_not_header():
    for s in ["公司还能撑多久？", "公司“家当”规模的变化。", "示例公司（工作簿1）", "宏达公司"]:
        assert category_for_header(s, KW) is None, s
    assert category_for_header("公司名称", KW) == "company"
    assert category_for_header("负责人（填）", KW) == "person"
    assert category_for_header("往来单位名称", KW) == "company"
    assert category_for_header("联系人1", KW) == "person"
    assert category_for_header("客户名称：", KW) == "company"


def test_forced_cell_must_look_like_the_category(ctx):
    c = ctx()
    assert detect("倍", c, forced="company") == []
    assert [h.text for h in detect("万元", c, forced="company")] == []
    long = "打开「数据录入」，第一行填年份，每列填一年的报表数。"
    assert all(h.source != "header" for h in detect(long, c, forced="company"))
    assert [h.text for h in detect("宏达", c, forced="company")] == ["宏达"]


def test_unit_column_not_forced(tmp_path, vault, ctx):
    dst, m = _mask(tmp_path, vault, ctx, {"参考值设置": [
        ["代码", "指标", "类别", "方向", "良好线", "警示线", "单位", "参考范围（自动）"],
        ["cr", "流动比率", "偿债", "高", 2, 1, "倍", "≥2"],
        ["gm", "毛利率", "盈利", "高", 0.3, 0.1, "%", "≥30%"],
        ["dso", "应收周转天数", "营运", "低", 60, 120, "天", "≤60"],
        ["rev", "营业收入", "规模", "高", 1, 0, "万元", "-"]]})
    assert m.replacements() == []
    ws = openpyxl.load_workbook(dst)["参考值设置"]
    assert [ws[f"G{i}"].value for i in range(2, 6)] == ["倍", "%", "天", "万元"]


def test_label_value_layout_masks_only_the_value(tmp_path, vault, ctx):
    dst, m = _mask(tmp_path, vault, ctx, {
        "使用说明": [[None, "财务报表分析工具包"], [],
                 [None, "公司名称", "示例公司（工作簿1）"],
                 [None, "金额单位", "万元"],
                 [None, "怎么用"],
                 [None, "第 1 步　填数据", "打开「数据录入」，第一行填年份。"],
                 [None, "数据录入", "唯一需要填的地方"],
                 [None, "风险扫描", "21 条常用排雷规则"]],
        "数据录入": [["项目", 2024], ["营业收入", 100]],
        "风险扫描": [["规则", "结果"]]})
    wb = openpyxl.load_workbook(dst)
    assert wb.sheetnames == ["使用说明", "数据录入", "风险扫描"]
    ws = wb["使用说明"]
    assert ws["C3"].value.startswith("[公司_")
    assert ws["B3"].value == "公司名称" and ws["C4"].value == "万元"
    assert [ws[f"B{i}"].value for i in (6, 7, 8)] == ["第 1 步　填数据", "数据录入", "风险扫描"]
    assert {r.original for r in m.replacements()} == {"示例公司（工作簿1）"}


def test_real_header_row_still_forces_column(tmp_path, vault, ctx):
    dst, _ = _mask(tmp_path, vault, ctx, {"名单": [["姓名", "部门"], ["欧阳娜娜", "财务"], ["王小明", "销售"]]})
    ws = openpyxl.load_workbook(dst)["名单"]
    assert ws["A2"].value.startswith("[人名_") and ws["A3"].value.startswith("[人名_")
    assert ws["B1"].value == "部门" and ws["B2"].value == "财务"


def test_sheet_name_learned_later_in_same_file_stays_legal(tmp_path, vault, ctx):
    src = _book(tmp_path / "in.xlsx", {"欧阳娜娜": [["x", 1]], "名单": [["姓名"], ["欧阳娜娜"]],
                                       "汇总": [["=欧阳娜娜!B1"]]})
    wb = openpyxl.load_workbook(src)
    from openpyxl.workbook.defined_name import DefinedName
    wb.defined_names["负责人"] = DefinedName("负责人", attr_text="欧阳娜娜!$A$1")
    wb.save(src)
    m = MaskSession(vault, ctx(), "sc")
    dst = tmp_path / "out.xlsx"
    r = xlsx.mask_file(src, dst, m)
    assert r.status == "ok" and r.leaks == []
    _assert_excel_valid(dst)
    out = openpyxl.load_workbook(dst)
    assert "欧阳娜娜" not in out.sheetnames and out.sheetnames[0].startswith("人名_")
    assert out["汇总"]["A1"].value in (f"={out.sheetnames[0]}!B1", f"='{out.sheetnames[0]}'!B1")
    rep = {x.original: x.count for x in m.replacements()}
    assert rep["欧阳娜娜"] <= 4                      # 重跑一遍不能把次數算兩遍


def test_forced_person_must_start_with_surname(ctx):
    c = ctx()
    assert all(h.source != "header" for h in detect("入选顺序", c, forced="person"))
    for name in ["欧阳娜娜", "王小明", "Tom Lee"]:
        assert [h.text for h in detect(name, c, forced="person")] == [name]


def test_label_followed_by_function_word_is_not_a_name(ctx):
    c = ctx()
    for s in ["每个动作填负责人和时间", "请重新确认负责人和日期。"]:
        assert [h for h in detect(s, c) if h.category == "person"] == [], s
    assert [h.text for h in detect("负责人王小明", c) if h.category == "person"] == ["王小明"]


def test_accounting_terms_are_not_companies(ctx):
    c = ctx()
    for s in ["取得子公司及其他营业单位支付的现金净额", "处置子公司及其他营业单位收到的现金净额",
              "归属于母公司所有者的净利润", "钱被老板或关联公司占用", "看被收购公司的利润",
              "客户欠公司的钱的变化。", "不管公司借了多少钱", "科技、医药公司高是正常的",
              "中间公司要自己垫钱多少天", "把任何公司的三张报表填进来", "到年底）公司还有多少钱",
              "可以判断公司是否健康"]:
        assert [h.text for h in detect(s, c) if h.category == "company"] == [], s
    assert [h.text for h in detect("付款给宏达公司", c) if h.category == "company"] == ["宏达公司"]
    assert [h.text for h in detect("供应商为北京宏达餐饮管理有限公司。", c)] == ["北京宏达餐饮管理有限公司"]


def test_weak_suffix_after_paren_or_dot(ctx):
    c = ctx()
    assert [h.text for h in detect("一段时间（通常一年）公司要付的钱", c) if h.category == "company"] == []
    assert [h.text for h in detect("财报体检 · 示例公司", c) if h.category == "company"] == ["示例公司"]


def test_decimal_digits_are_not_account_numbers():
    from desens.detect import rules
    for s in ["0.46099290780141844", "2.8888888888888888", "12345678901234.5"]:
        assert rules.find(s, {"account", "idcard", "mobile"}) == [], s
    assert [h.text for h in rules.find("卡号6222021234567890128，", {"account"})] == ["6222021234567890128"]
