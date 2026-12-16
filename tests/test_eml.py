"""郵件 .eml：標題、收發件人、正文（純文本和 html）、附件都換；不支持的附件去掉；.msg 和圖片給出明確說明。"""
import email
import email.policy
from email.message import EmailMessage
from pathlib import Path

from conftest import NOW
from desens import batch, settings
from desens.formats import eml
from desens.masker import MaskSession
from desens.types import Hit


def make_eml(path: Path, html_part=False, attach=()) -> Path:
    msg = EmailMessage()
    msg["From"] = "张三 <zhang.san@example.com>"
    msg["To"] = "欧阳娜娜 <ouyang@example.com>"
    msg["Subject"] = "北京宏达餐饮管理有限公司对账"
    msg.set_content("您好，联系人：王小明，电话 13800138000。")
    if html_part:
        msg.add_alternative("<p>联系人：王小明</p>", subtype="html")
    for name, data, mt in attach:
        maintype, subtype = mt.split("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    path.write_bytes(msg.as_bytes())
    return path


def _mask(tmp_path, vault, ctx, **kw):
    src = make_eml(tmp_path / "a.eml", **kw)
    dst = tmp_path / "m.eml"
    r = eml.mask_file(src, dst, MaskSession(vault, ctx()))
    assert r.status == "ok", r.note
    out = email.message_from_bytes(dst.read_bytes(), policy=email.policy.default)
    return r, out, dst.read_bytes()


def _all_text(msg) -> str:
    parts = [str(msg["From"]), str(msg["To"]), str(msg["Subject"])]
    for p in msg.walk():
        if p.get_content_maintype() == "text":
            parts.append(p.get_content())
    return "\n".join(parts)


def test_eml_headers_and_body(tmp_path, vault, ctx):
    r, out, raw = _mask(tmp_path, vault, ctx)
    t = _all_text(out)
    for w in ("张三", "zhang.san@example.com", "宏达", "王小明", "13800138000", "欧阳娜娜"):
        assert w not in t, w
    assert r.leaks == []


def test_eml_html_part(tmp_path, vault, ctx):
    _, out, _ = _mask(tmp_path, vault, ctx, html_part=True)
    htmls = [p.get_content() for p in out.walk() if p.get_content_type() == "text/html"]
    assert htmls and "王小明" not in htmls[0] and "<p>" in htmls[0]


def test_eml_attachment_csv(tmp_path, vault, ctx):
    r, out, _ = _mask(tmp_path, vault, ctx, attach=[("名单.csv", "姓名,手机\n司马青衫,13912345678\n".encode("utf-8"), "text/csv"),
                                                    ("tool.exe", b"MZ\x90\x00", "application/octet-stream")])
    names = [p.get_filename() for p in out.iter_attachments()]
    assert names == ["名单.csv"]
    csv_part = next(out.iter_attachments()).get_content()
    if isinstance(csv_part, bytes):
        csv_part = csv_part.decode("utf-8")
    assert "司马青衫" not in csv_part and "去掉了 1 個不支持的附件" in r.note


def test_msg_and_image_notes(tmp_path, vault):
    s = settings.load()
    s.workspace = str(tmp_path / "ws")
    (tmp_path / "a.msg").write_bytes(b"\xd0\xcf\x11\xe0")
    (tmp_path / "b.png").write_bytes(b"\x89PNG")
    r = batch.mask_paths([tmp_path / "a.msg", tmp_path / "b.png"], vault, s, NOW)
    notes = {Path(f.source).name: (f.result.status, f.result.note) for f in r.files}
    assert notes["a.msg"][0] == "skipped" and "另存為 .eml" in notes["a.msg"][1]
    assert notes["b.png"][0] == "skipped" and "圖片裡的字沒處理" in notes["b.png"][1]


def test_model_scope_pptx_eml(tmp_path, vault, monkeypatch):
    from test_pptx import make_pptx
    calls = []
    monkeypatch.setattr(batch, "ping", lambda *a, **k: True)
    monkeypatch.setattr(batch, "make_client", lambda url, model, **k: lambda t: calls.append(t) or [])
    s = settings.load()
    s.workspace, s.ollama_enabled, s.ollama_model = str(tmp_path / "ws"), True, "fake"
    p = make_pptx(tmp_path / "s.pptx")
    e = make_eml(tmp_path / "e.eml")
    h = tmp_path / "w.html"
    h.write_text("<p>网页正文里的一段说明文字</p>", "utf-8")
    batch.mask_paths([p, e, h], vault, s, NOW)
    joined = "\n".join(calls)
    assert "北京宏达" in joined or "联系人" in joined          # pptx 正文
    assert "王小明" in joined and "网页正文" in joined
