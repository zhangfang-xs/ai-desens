"""第二次試用（一份老格式 .xls 證賬表）暴露的識別問題。"""
from desens.detect import detect


def test_label_followed_by_another_label_is_not_a_name(ctx):
    c = ctx()
    s = "财务主管:             记账:              复核:             出纳:              制单:          经办人:王云霞"
    assert [h.text for h in detect(s, c) if h.category == "person"] == ["王云霞"]
    assert [h for h in detect("审核：  制单：  ", c) if h.category == "person"] == []


def test_preposition_is_not_part_of_company_name(ctx):
    c = ctx()
    for s in ["根据电力公司开具的电费发票联入账。", "依据税务公司出具的报告", "按照物业公司的通知缴费"]:
        assert [h.text for h in detect(s, c) if h.category == "company" and h.text.startswith(("根据", "依据", "按照"))] == [], s


def test_utility_company_is_generic(ctx):
    c = ctx()
    assert [h for h in detect("根据电力公司开具的电费发票联入账。", c) if h.category == "company"] == []
    assert [h.text for h in detect("付款给北京宏达物流有限公司", c) if h.category == "company"] == ["北京宏达物流有限公司"]


def test_numeric_phone_restored_as_number(tmp_path, vault, ctx):
    """原表裡存成數字的手機號，還原後還是數字（不能變成文本，Excel 會顯示綠三角）；原來是文本的照樣是文本。"""
    import openpyxl
    from desens.formats import xlsx
    from desens.masker import MaskSession, RestoreSession
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["姓名", "手机", "备用"])
    ws.append(["张三", 13800138000, "13900001111"])
    ws.append(["李四", 13700001111, "联系13700001111"])
    src = tmp_path / "in.xlsx"; wb.save(src)
    m = MaskSession(vault, ctx(), "sc")
    assert xlsx.mask_file(src, tmp_path / "m.xlsx", m).status == "ok"
    masked = openpyxl.load_workbook(tmp_path / "m.xlsx").active
    assert str(masked["B2"].value).startswith("[手机_")
    r = RestoreSession(vault)
    assert xlsx.restore_file(tmp_path / "m.xlsx", tmp_path / "r.xlsx", r).status == "ok"
    out = openpyxl.load_workbook(tmp_path / "r.xlsx").active
    assert out["B2"].value == 13800138000 and out["B3"].value == 13700001111
    assert out["C2"].value == "13900001111"            # 原來就是文本
    assert out["C3"].value == "联系13700001111"        # 句子裡的號碼不動
    assert out["A2"].value == "张三"


def test_number_flag_survives_save_and_backup(tmp_path):
    from desens.vault import Vault
    v = Vault.open(tmp_path / "v.dat")
    v.code_for("mobile", "13800138000"); v.code_for("mobile", "13900001111")
    v.mark_number("mobile", 1)
    v.save()
    v2 = Vault.open(tmp_path / "v.dat")
    assert v2.is_number("mobile", 1) and not v2.is_number("mobile", 2)
    v2.export_backup(tmp_path / "b.bak", "pw")
    v3 = Vault.open(tmp_path / "v3.dat")
    v3.import_backup(tmp_path / "b.bak", "pw")
    assert v3.is_number("mobile", 1) and not v3.is_number("mobile", 2)


def test_shared_string_cell_turned_back_into_number():
    """Excel 另存過的文件，文字放在共享字符串表裡（t="s"），也要改回數字。"""
    from desens.formats.xlsx import _fix_numbers
    sst = ('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="2" uniqueCount="2">'
           '<si><t>张三</t></si><si><t>13800138000</t></si></sst>')
    sheet = ('<worksheet><sheetData><row r="2"><c r="A2" t="s"><v>0</v></c><c r="B2" s="3" t="s"><v>1</v></c>'
             '<c r="C2" t="inlineStr"><is><t>13800138000</t></is></c></row></sheetData></worksheet>')
    parts = {"xl/sharedStrings.xml": sst.encode(), "xl/worksheets/sheet1.xml": sheet.encode()}
    _fix_numbers(parts, {"13800138000", "张三"})
    x = parts["xl/worksheets/sheet1.xml"].decode()
    assert '<c r="A2" t="s"><v>0</v></c>' in x                      # 不是數字的原文不動
    assert '<c r="B2" s="3"><v>13800138000</v></c>' in x             # 樣式保留
    assert '<c r="C2"><v>13800138000</v></c>' in x


def test_folder_skips_office_lock_and_system_files(tmp_path):
    """拖整個文件夾：Office 打開時生成的 ~$ 臨時文件（裡面有打開人的用戶名）、Thumbs.db、desktop.ini、隱藏的 . 文件不處理。"""
    from desens.batch import _expand
    d = tmp_path / "资料"; (d / "子").mkdir(parents=True)
    for n in ["a.xlsx", "子/b.docx", "~$a.xlsx", "子/~$b.docx", "Thumbs.db", "desktop.ini", "子/.DS_Store", "子/~WRL0001.tmp"]:
        (d / n).write_bytes(b"x")
    got = sorted(str(rel).replace("\\", "/") for _, rel in _expand([d]))
    assert got == ["资料/a.xlsx", "资料/子/b.docx"]
    single = tmp_path / "~$單獨選中.xlsx"; single.write_bytes(b"x")
    assert [s for s, _ in _expand([single])] == [single]          # 用戶明確選中的單個文件照樣交給後面處理
