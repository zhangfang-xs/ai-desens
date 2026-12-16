"""HTML / XML：換文本和 title、alt 屬性；腳本、樣式、鏈接地址不動；轉義保持合法。"""
from desens.formats import htmlfile
from desens.masker import MaskSession


def _mask(tmp_path, vault, ctx, text, ext=".html"):
    src = tmp_path / ("a" + ext)
    src.write_text(text, "utf-8")
    dst = tmp_path / ("m" + ext)
    r = htmlfile.mask_file(src, dst, MaskSession(vault, ctx()))
    assert r.status == "ok", r.note
    return dst.read_text("utf-8"), r


def test_html_text_and_title(tmp_path, vault, ctx):
    out, r = _mask(tmp_path, vault, ctx, '<p title="联系人：张三">联系人：张三</p><img alt="北京宏达餐饮管理有限公司" src="a.png">')
    assert "张三" not in out and "宏达" not in out and out.count("[人名_") == 2 and r.leaks == []
    assert 'src="a.png"' in out


def test_script_style_untouched(tmp_path, vault, ctx):
    src = '<script>var x = "联系人：张三";</script><style>.c{content:"北京宏达餐饮管理有限公司"}</style><p>你好</p>'
    out, _ = _mask(tmp_path, vault, ctx, src)
    assert out == src


def test_href_untouched(tmp_path, vault, ctx):
    out, _ = _mask(tmp_path, vault, ctx, '<a href="https://example.com/?who=13800138000">联系人：张三</a>')
    assert 'href="https://example.com/?who=13800138000"' in out and "张三" not in out


def test_entities_kept_valid(tmp_path, vault, ctx):
    out, _ = _mask(tmp_path, vault, ctx, "<p>联系人：张三 &amp; 李四 &lt;财务&gt;</p>")
    assert "&amp;" in out and "&lt;财务&gt;" in out and "张三" not in out


def test_xml_text_nodes(tmp_path, vault, ctx):
    out, _ = _mask(tmp_path, vault, ctx, '<?xml version="1.0"?><rows><row><name>联系人：张三</name>'
                   '<tel>13800138000</tel></row></rows>', ".xml")
    assert "张三" not in out and "13800138000" not in out and out.startswith('<?xml version="1.0"?>')


def test_comment_masked(tmp_path, vault, ctx):
    out, _ = _mask(tmp_path, vault, ctx, "<!-- 联系人：张三 --><p>x</p>")
    assert "张三" not in out
