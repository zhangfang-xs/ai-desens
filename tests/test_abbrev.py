"""公司簡稱：從全稱推出簡稱，正文裡出現時換成代號、標黃讓人確認。"""
from desens.detect import detect
from desens.detect.abbrev import derive
from desens.masker import MaskSession, RestoreSession


def test_derive_core_names():
    assert "宏达" in derive("北京宏达餐饮管理有限公司")
    assert "腾达" in derive("深圳市腾达科技有限公司")
    assert "华强" in derive("广东省深圳市华强电子贸易股份有限公司")
    assert "星辰" in derive("星辰文化传媒（上海）有限公司")


def test_derive_rejects_generic_and_regions():
    assert derive("中国国际贸易有限公司") == set()
    assert derive("北京市有限公司") == set()
    assert derive("宏达") == set()                       # 本身不是全稱


def test_abbrev_hit_is_unsure_company(ctx):
    c = ctx(names={"北京宏达餐饮管理有限公司": "company"})
    c.abbrevs = {"宏达": "company"}
    hs = detect("宏达明细表", c)
    assert [(h.text, h.category, h.sure) for h in hs] == [("宏达", "company", False)]
    assert [h.text for h in detect("北京宏达餐饮管理有限公司", c)] == ["北京宏达餐饮管理有限公司"]  # 全稱更長，整個換


def test_session_learns_abbrev_from_full_name(vault, ctx):
    m = MaskSession(vault, ctx(), "sc")
    m.text("供应商为北京宏达餐饮管理有限公司。", "a.docx")
    out = m.text("宏达本月送货三次", "a.docx")
    assert "宏达" not in out and out.startswith("[公司_")
    r = {x.original: x for x in m.replacements()}["宏达"]
    assert r.sure is False and r.code != {x.original: x for x in m.replacements()}["北京宏达餐饮管理有限公司"].code
    assert RestoreSession(vault).text(out, "x") == "宏达本月送货三次"
    assert "宏达" not in vault.known_names()                 # 簡稱不升級成名單


def test_batch_context_derives_from_known_companies(vault):
    from desens import batch, settings
    vault.add_names("company", ["深圳市腾达科技有限公司"])
    c = batch.build_context(vault, settings.load())
    assert c.abbrevs.get("腾达") == "company"


def test_allowlisted_abbrev_not_used(vault, ctx):
    m = MaskSession(vault, ctx(allow={"宏达"}), "sc")
    m.text("北京宏达餐饮管理有限公司", "a")
    assert m.text("宏达", "a") == "宏达"
