"""郵件 .eml：標題、收發件人（名字和地址）、正文（純文本、html）、附件、轉發的郵件都換。
傳遞記錄（Received、Return-Path、Delivered-To、Message-ID 等）裡有真地址，直接去掉；只留顯示和解析需要的頭。
附件是支持的格式就照那種格式脫敏後放回；不支持的去掉並說明。副本仍是合法的 .eml。還原不做（郵件很少讓 AI 改回來）。"""
from __future__ import annotations

import email
import email.policy
import re
import tempfile
from email.headerregistry import Address
from pathlib import Path

from ..codes import find_codes
from ..masker import LEAK_RULES, MaskSession, leak_scan
from . import FileResult, write_atomic

_ADDR_HEADERS = ("From", "To", "Cc", "Bcc", "Reply-To", "Sender")
_TEXT_HEADERS = ("Subject", "Thread-Topic")
_KEEP = {h.lower() for h in _ADDR_HEADERS + _TEXT_HEADERS + ("Date", "MIME-Version", "Content-Type",
                                                             "Content-Transfer-Encoding", "Content-Disposition",
                                                             "Content-ID", "Content-Language")}
_OUT_POLICY = email.policy.default          # 頭信息按標準編碼（RFC 2047），各種郵件軟件都讀得懂
_MASKED_DOMAIN = "masked.invalid"
_MAX_DEPTH = 3


def masked_suffix(src: Path) -> str:
    return ".eml"


def message_text(raw: bytes) -> str:
    """郵件裡人能看到的所有文字（頭、正文、轉發的郵件；文本類附件），查殘留和判斷重做用。"""
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
    except Exception:  # noqa: BLE001
        return ""
    out = []
    for part in msg.walk():
        out += [f"{k}: {v}" for k, v in part.items()]
        if part.get_content_maintype() == "text":
            try:
                out.append(part.get_content())
            except Exception:  # noqa: BLE001
                pass
    return "\n".join(out)


def _mask_address(a: Address, m: MaskSession, name: str) -> Address:
    dn = m.literal(m.text(a.display_name, name, forced="person", forced_source="field"), name) if a.display_name else ""
    user, dom = "masked", _MASKED_DOMAIN
    if a.addr_spec:
        code = m.text(a.addr_spec, name)
        c = find_codes(code)
        if c:            # 地址換成代號：顯示名裡帶上代號，地址本身寫成 ASCII（masked-001@masked.invalid）保持合法、彼此不同
            dn = f"{dn} {code}".strip()
            user = f"masked-{c[0][3]:03d}"
        else:
            user, dom = a.username or "masked", a.domain or _MASKED_DOMAIN
    return Address(display_name=dn, username=user, domain=dom)


def _mask_msg(msg, m: MaskSession, name: str, leaks: list[str], notes: list[str], depth: int, counter: dict) -> None:
    from . import handler_for
    from .htmlfile import mask_markup
    for k in {k for k in msg.keys()}:
        if k.lower() not in _KEEP:
            del msg[k]
            counter["headers"] += 1
    for h in _TEXT_HEADERS:
        if h in msg:
            msg.replace_header(h, m.literal(m.text(str(msg[h]), name), name))
    for h in _ADDR_HEADERS:
        if h in msg:
            try:
                addrs = msg[h].addresses
            except AttributeError:
                del msg[h]
                continue
            new = [_mask_address(a, m, name) for a in addrs]
            del msg[h]
            msg[h] = new

    if msg.get_content_type() == "message/rfc822":
        inner = msg.get_payload(0)
        if depth < _MAX_DEPTH:
            _mask_msg(inner, m, name, leaks, notes, depth + 1, counter)
        else:
            msg.set_payload([])
            notes.append("轉發套轉發太多層，最裡面的那封去掉了")
        return
    if msg.is_multipart():
        keep = []
        for p in msg.get_payload():
            if p.is_attachment() and p.get_content_type() != "message/rfc822" \
                    and handler_for(Path(p.get_filename() or "x.bin")) is None:
                counter["removed"] += 1
                continue
            _mask_msg(p, m, name, leaks, notes, depth, counter)
            keep.append(p)
        msg.set_payload(keep)
        return
    if msg.is_attachment():
        fname = msg.get_filename() or "附件"
        h = handler_for(Path(fname))
        data = msg.get_content()
        if isinstance(data, str):
            data = data.encode(msg.get_content_charset() or "utf-8")
        new_name = m.literal(m.text(Path(fname).stem, name), name)
        with tempfile.TemporaryDirectory(prefix="desens-eml-", ignore_cleanup_errors=True) as td:
            a_src = Path(td) / ("in" + Path(fname).suffix)
            a_dst = Path(td) / ("out" + h.masked_suffix(a_src))
            a_src.write_bytes(data)
            r = h.mask_file(a_src, a_dst, m)
            maintype, subtype = msg.get_content_type().split("/", 1)
            if r.status != "ok":
                notes.append(f"附件 {new_name}{Path(fname).suffix} 沒有處理成功，已去掉內容")
                msg.set_content(b"", maintype="application", subtype="octet-stream", filename="removed.bin")
                return
            new_name += h.masked_suffix(a_src)
            leaks += [f"附件 {new_name}：{x}" for x in r.leaks]
            msg.set_content(a_dst.read_bytes(), maintype=maintype, subtype=subtype, filename=new_name)
        return
    if msg.get_content_maintype() == "text":
        text = msg.get_content()
        if msg.get_content_subtype() == "html":
            new, _ = mask_markup(text, m, name)
        else:
            new = m.literal(m.text(text, name), name)
        msg.set_content(new, subtype=msg.get_content_subtype(), charset="utf-8")


def mask_file(src: Path, dst: Path, m: MaskSession) -> FileResult:
    try:
        msg = email.message_from_bytes(Path(src).read_bytes(), policy=email.policy.default)
    except Exception:  # noqa: BLE001
        return FileResult("error", "郵件文件打不開或已損壞")
    name = Path(src).name
    leaks: list[str] = []
    notes: list[str] = []
    counter = {"removed": 0, "headers": 0}
    _mask_msg(msg, m, name, leaks, notes, 0, counter)
    if counter["removed"]:
        notes.append(f"去掉了 {counter['removed']} 個不支持的附件")
    if counter["headers"]:
        notes.append("去掉了郵件的傳遞記錄等頭信息（裡面有真地址）")
    raw = msg.as_bytes(policy=_OUT_POLICY)
    write_atomic(Path(dst), raw)
    shown = re.sub(r"[\w.+-]+@" + re.escape(_MASKED_DOMAIN), "", message_text(raw))      # 自己寫的假地址不算
    if leak_scan([(name, shown)], m.index(), LEAK_RULES & m.ctx.enabled):   # 整封解碼後再查一遍
        leaks.append("郵件")
    return FileResult("ok", "；".join(notes), leaks)
