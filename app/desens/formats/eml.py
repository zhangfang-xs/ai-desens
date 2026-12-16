"""郵件 .eml：標題、收發件人（名字和地址）、正文（純文本、html）、附件都換。
附件是支持的格式就照那種格式脫敏後放回；不支持的去掉並說明。副本仍是合法的 .eml。還原不做（郵件很少讓 AI 改回來）。"""
from __future__ import annotations

import email
import email.policy
import tempfile
from email.headerregistry import Address
from pathlib import Path

from ..masker import LEAK_RULES, MaskSession, leak_scan
from . import FileResult, write_atomic

_ADDR_HEADERS = ("From", "To", "Cc", "Bcc", "Reply-To", "Sender")
_TEXT_HEADERS = ("Subject", "Thread-Topic")
_OUT_POLICY = email.policy.default.clone(utf8=True)
_MASKED_DOMAIN = "masked.invalid"


def masked_suffix(src: Path) -> str:
    return ".eml"


def _mask_address(a: Address, m: MaskSession, name: str, seen: list[str]) -> Address:
    dn = a.display_name
    if dn:
        dn = m.literal(m.text(dn, name, forced="person", forced_source="field"), name)
    addr = a.addr_spec
    if addr:
        code = m.text(addr, name)
        if code != addr:                                   # 地址換成代號：寫成「邮箱_001@masked.invalid」保持格式合法
            addr = f"{code.strip('[]')}@{_MASKED_DOMAIN}"
    seen += [dn, addr]
    try:
        return Address(display_name=dn, addr_spec=addr)
    except Exception:  # noqa: BLE001
        return Address(display_name=dn, username="masked", domain=_MASKED_DOMAIN)


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    from . import handler_for
    from .htmlfile import mask_markup
    try:
        msg = email.message_from_bytes(Path(src).read_bytes(), policy=email.policy.default)
    except Exception:  # noqa: BLE001
        return FileResult("error", "郵件文件打不開或已損壞")
    name = Path(src).name
    seen: list[str] = []
    leaks: list[str] = []
    notes: list[str] = []

    for h in _TEXT_HEADERS:
        if h in msg:
            v = str(msg[h])
            new = m.literal(m.text(v, name), name)
            seen.append(new)
            msg.replace_header(h, new)
    for h in _ADDR_HEADERS:
        if h in msg:
            try:
                addrs = msg[h].addresses
            except AttributeError:
                continue
            new = [_mask_address(a, m, name, seen) for a in addrs]
            del msg[h]
            msg[h] = new

    removed = 0
    for part in list(msg.walk()):
        if part.is_multipart():
            keep = []
            for p in part.get_payload():
                if p.is_attachment() and handler_for(Path(p.get_filename() or "x.bin")) is None:
                    removed += 1
                else:
                    keep.append(p)
            part.set_payload(keep)
            continue
        if part.is_attachment():
            fname = part.get_filename() or "附件"
            h = handler_for(Path(fname))
            if h is None:                                   # 已經從上一層去掉了
                continue
            data = part.get_content()
            if isinstance(data, str):
                data = data.encode(part.get_content_charset() or "utf-8")
            with tempfile.TemporaryDirectory(prefix="desens-eml-", ignore_cleanup_errors=True) as td:
                a_src = Path(td) / ("in" + Path(fname).suffix)
                a_dst = Path(td) / ("out" + h.masked_suffix(a_src))
                a_src.write_bytes(data)
                r = h.mask_file(a_src, a_dst, m)
                if r.status != "ok":
                    notes.append(f"附件 {m.literal(m.text(fname, name), name)} 沒有處理成功，已去掉")
                    part.set_content(b"", maintype="application", subtype="octet-stream", filename="removed.bin")
                    continue
                new_name = m.literal(m.text(Path(fname).stem, name), name) + h.masked_suffix(a_src)
                leaks += [f"附件 {new_name}：{x}" for x in r.leaks]
                maintype, subtype = part.get_content_type().split("/", 1)
                part.set_content(a_dst.read_bytes(), maintype=maintype, subtype=subtype, filename=new_name)
            continue
        if part.get_content_maintype() == "text":
            text = part.get_content()
            if part.get_content_subtype() == "html":
                new, vis = mask_markup(text, m, name)
                seen += vis
            else:
                new = m.literal(m.text(text, name), name)
                seen.append(new)
            part.set_content(new, subtype=part.get_content_subtype(), charset="utf-8")

    if removed:
        notes.append(f"去掉了 {removed} 個不支持的附件")
    write_atomic(Path(dst), msg.as_bytes(policy=_OUT_POLICY))
    if leak_scan([(name, "\n".join(seen))], m.index(), LEAK_RULES & m.ctx.enabled):
        leaks.append("正文")
    return FileResult("ok", "；".join(notes), leaks)
