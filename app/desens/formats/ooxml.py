"""Office Open XML（xlsx / docx）公共工具：只改 XML 裡的文字，其他字節原樣保留。"""
from __future__ import annotations

import html
import io
import re
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

from . import write_atomic

_CFB_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")


def is_encrypted_office(path: Path) -> bool:
    """加密的 Office 文件（以及老的 .doc/.xls）是 CFB 複合文檔，不是 zip。"""
    with open(path, "rb") as f:
        return f.read(8) == _CFB_MAGIC


def read_parts(path: Path) -> tuple[list[zipfile.ZipInfo], dict[str, bytes]]:
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        return infos, {i.filename: z.read(i.filename) for i in infos}


def write_parts(dst: Path, infos: list[zipfile.ZipInfo], parts: dict[str, bytes]) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in infos:
            z.writestr(info, parts[info.filename])
    write_atomic(Path(dst), buf.getvalue())


def rewrite_zip(src: Path, dst: Path, fn: Callable[[str, bytes], bytes]) -> None:
    infos, parts = read_parts(src)
    write_parts(dst, infos, {n: fn(n, b) for n, b in parts.items()})


def _tag(name: str) -> str:
    return re.escape(name) if ":" in name else r"(?:[A-Za-z_][\w.-]*:)?" + re.escape(name)


def xml_text(s: str) -> str:
    return html.unescape(s)


@lru_cache(maxsize=64)
def _group_rx(group_tag: str, text_tag: str, skip_tags: tuple[str, ...]) -> re.Pattern:
    g, t = _tag(group_tag), _tag(text_tag)
    skip = "|".join(_tag(s) for s in skip_tags) if skip_tags else None
    parts = [
        rf"(?P<go><{g}(?=[\s/>])[^>]*?(?P<gself>/)?>)",
        rf"(?P<gc></{g}\s*>)",
        rf"(?P<te><(?P<tn>{t})(?=[\s/>])(?P<ta>[^>]*?)(?:/>|>(?P<tc>.*?)</(?P=tn)\s*>))",
    ]
    if skip:
        parts += [rf"(?P<so><(?:{skip})(?=[\s/>])[^>]*?(?P<sself>/)?>)", rf"(?P<sc></(?:{skip})\s*>)"]
    return re.compile("|".join(parts), re.S)


def rewrite_text_groups(xml: str, group_tag: str, text_tag: str, transform: Callable[..., str],
                        skip_tags: tuple[str, ...] = ("rPh",), pass_pos: bool = False) -> str:
    """每個 group_tag 元素裡的 text_tag 文字拼起來交給 transform；變了就把新文字放進第一個 text_tag，其餘清空。

    transform 對每個分組都調用一次（按文檔順序，空分組也調用），方便調用方按序號對應。
    pass_pos=True 時調用 transform(文字, 分組開始標籤在 xml 裡的位置)。
    """
    rx = _group_rx(group_tag, text_tag, tuple(skip_tags))
    skip = bool(skip_tags)

    groups: list[list[re.Match]] = []
    starts: list[int] = []
    stack: list[int] = []
    skip_depth = 0
    for m in rx.finditer(xml):
        if m.group("go") is not None:
            groups.append([])
            starts.append(m.start())
            if not m.group("gself"):
                stack.append(len(groups) - 1)
        elif m.group("gc") is not None:
            if stack:
                stack.pop()
        elif skip and m.group("so") is not None:
            if not m.group("sself"):
                skip_depth += 1
        elif skip and m.group("sc") is not None:
            skip_depth = max(0, skip_depth - 1)
        elif m.group("te") is not None and stack and skip_depth == 0:
            groups[stack[-1]].append(m)

    edits: list[tuple[int, int, str]] = []
    for gi, items in enumerate(groups):
        old = "".join(xml_text(m.group("tc") or "") for m in items)
        new = transform(old, starts[gi]) if pass_pos else transform(old)
        if new == old or not items:
            continue
        first = items[0]
        attrs = first.group("ta") or ""
        if "xml:space" not in attrs:
            attrs += ' xml:space="preserve"'
        edits.append((first.start("te"), first.end("te"), f"<{first.group('tn')}{attrs}>{escape(new)}</{first.group('tn')}>"))
        for m in items[1:]:
            if m.group("tc"):
                edits.append((m.start("tc"), m.end("tc"), ""))
    for s, e, rep in sorted(edits, reverse=True):
        xml = xml[:s] + rep + xml[e:]
    return xml


@lru_cache(maxsize=16)
def _runs_rx(group_tag: str, text_tag: str, sentinels: tuple[tuple[str, str], ...]) -> re.Pattern:
    g, t = _tag(group_tag), _tag(text_tag)
    sent = "|".join(_tag(s) for s, _ in sentinels)
    return re.compile(
        rf"(?P<go><{g}(?=[\s/>])[^>]*?(?P<gself>/)?>)|(?P<gc></{g}\s*>)"
        rf"|(?P<te><(?P<tn>{t})(?=[\s/>])(?P<ta>[^>]*?)(?:/>|>(?P<tc>.*?)</(?P=tn)\s*>))"
        + (rf"|(?P<se><(?P<sn>{sent})(?=[\s/>])[^>]*?/>)" if sent else ""), re.S)


def rewrite_runs(xml: str, group_tag: str, text_tag: str,
                 edits_fn: Callable[[str, int], list[tuple[int, int, str]]],
                 sentinels: tuple[tuple[str, str], ...] = (("w:tab", "\t"), ("w:br", "\n"), ("w:cr", "\n"))) -> str:
    """精確改寫：分組（段落）文字拼起來交給 edits_fn，只改被命中的那幾段 run，其餘一字不動。

    換行、制表符等元素在拼接文字裡用 \\n、\\t 佔位，位置保持不變；
    一個命中跨了幾個 run 時，代號放進第一個 run 被命中的位置，後面 run 裡被覆蓋的部分刪掉。
    """
    rx = _runs_rx(group_tag, text_tag, sentinels)
    sent_map = {k.split(":")[-1]: v for k, v in sentinels}
    groups: list[tuple[int, list]] = []
    stack: list[int] = []
    for m in rx.finditer(xml):
        if m.group("go") is not None:
            groups.append((m.start(), []))
            if not m.group("gself"):
                stack.append(len(groups) - 1)
        elif m.group("gc") is not None:
            if stack:
                stack.pop()
        elif not stack:
            continue
        elif m.group("te") is not None:
            groups[stack[-1]][1].append(m)
        elif sentinels and m.group("se") is not None:
            groups[stack[-1]][1].append(sent_map.get(m.group("sn").split(":")[-1], " "))

    xml_edits: list[tuple[int, int, str]] = []
    for gpos, items in groups:
        joined: list[str] = []
        segs: list[list] = []          # [match, 在拼接文字裡的開始, 結束, 當前文字]
        pos = 0
        for it in items:
            if isinstance(it, str):
                joined.append(it)
                pos += len(it)
            else:
                t = xml_text(it.group("tc") or "")
                segs.append([it, pos, pos + len(t), t])
                joined.append(t)
                pos += len(t)
        if not segs:
            continue
        text = "".join(joined)
        edits = edits_fn(text, gpos)
        if not edits:
            continue
        for a, b, rep in sorted(edits, reverse=True):
            touched = [s for s in segs if s[1] < b and s[2] > a] or [s for s in segs if s[1] >= a][:1]
            for i, s in enumerate(touched):
                la, lb = max(a, s[1]) - s[1], min(b, s[2]) - s[1]
                lb = max(la, lb)
                s[3] = s[3][:la] + (rep if i == 0 else "") + s[3][lb:]
        for m, s0, e0, new in segs:
            old = xml_text(m.group("tc") or "")
            if new == old:
                continue
            attrs = m.group("ta") or ""
            if "xml:space" not in attrs:
                attrs += ' xml:space="preserve"'
            xml_edits.append((m.start("te"), m.end("te"), f"<{m.group('tn')}{attrs}>{escape(new)}</{m.group('tn')}>"))
    for s, e, rep in sorted(xml_edits, reverse=True):
        xml = xml[:s] + rep + xml[e:]
    return xml


def rewrite_attr(xml: str, attr: str, transform: Callable[[str], str]) -> str:
    """把每個 attr="值" 的值交給 transform。"""
    rx = re.compile(r"(\s" + re.escape(attr) + r'=")([^"]*)(")')

    def rep(m: re.Match) -> str:
        old = xml_text(m.group(2))
        new = transform(old)
        return m.group(0) if new == old else m.group(1) + escape(new, {'"': "&quot;"}) + m.group(3)
    return rx.sub(rep, xml)


def restore_office(src: Path, dst: Path, r, run_parts: "re.Pattern | None" = None,
                   run_tags: tuple[str, str] = ("w:p", "w:t"),
                   post: "Callable[[dict[str, bytes]], list[str]] | None" = None, _depth: int = 0) -> "FileResult":
    """xlsx / docx / pptx 通用還原：所有 XML 部件裡的代號換回原文。

    run_parts 匹配的部件先按段落精確還原（代號被拆在幾個 run 裡也能認出），再做一遍整串還原。
    post 可以對還原後的部件做收尾（如工作表名合法化），返回說明。
    """
    from . import FileResult
    if is_encrypted_office(src):
        return FileResult("error", "文件設了密碼（加密的 Office 文件），不支持")
    try:
        infos, parts = read_parts(src)
    except (zipfile.BadZipFile, OSError):
        return FileResult("error", "文件損壞，打不開")
    name = Path(src).name
    for n, b in list(parts.items()):
        if n.endswith((".xml", ".rels", ".vml")):
            try:
                x = b.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if run_parts is not None and run_parts.match(n):
                x = rewrite_runs(x, run_tags[0], run_tags[1], lambda s, _pos: r.edits(s, name))
            parts[n] = r.text(x, name, xml=True).encode("utf-8")
    notes = post(parts) if post else []
    notes += restore_embedded(parts, r, name, _depth)
    write_parts(dst, infos, parts)
    return FileResult("ok", "；".join(notes))


def embedded_note(parts: dict[str, bytes], thumbs: int = 0, previews: int = 0, done: int = 0,
                  skipped: "list[str] | tuple[str, ...]" = ()) -> str:
    notes = []
    other = [n for n in parts if "/embeddings/" in n and not _EMB_OFFICE.search(n) and not n.lower().endswith(".bin")]
    if done:
        notes.append(f"{done} 個嵌入的 Office 文件也一起換了")
    if other:
        notes.append("文件裡還有別的嵌入對象（如 PDF、宏），裡面的內容沒有處理；交給 AI 前請確認，或先刪掉這些對象")
    notes += list(skipped)
    if thumbs:
        notes.append("已刪掉文件自帶的縮略圖（上面是原文）")
    if previews:
        if done:
            notes.append(f"{previews} 張預覽圖或矢量圖片已換成空白（上面畫的是原文，副本裡這些位置會是空框；"
                         "雙擊嵌入對象會顯示已經換過的內容）")
        else:
            notes.append(f"{previews} 張預覽圖或矢量圖片已換成空白（上面畫的是原文，副本裡這些位置會是空框）；"
                         "注意嵌入對象本身的內容還是原文，交給 AI 前請刪掉這些對象")
    return "；".join(notes)


# ---------- 嵌入的 Office 文件：遞歸脫敏、還原 ----------
_EMB_OFFICE = re.compile(r"(?:^|/)embeddings/[^/]+\.(xlsx|xlsm|docx|pptx)$", re.I)
_EMB_MODULE = {"xlsx": "xlsx", "xlsm": "xlsx", "docx": "docx", "pptx": "pptx"}
MAX_DEPTH = 3


def _embedded_items(parts: dict[str, bytes]):
    for n in sorted(parts):
        mm = _EMB_OFFICE.search(n)
        if mm:
            yield n, mm.group(1).lower()


def _still_has_originals(data: bytes, m) -> bool:
    import io
    from ..masker import LEAK_RULES, leak_scan, xml_visible_text
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            probes = [(n, xml_visible_text(z.read(n).decode("utf-8", "ignore"))) for n in z.namelist()
                      if n.endswith((".xml", ".rels", ".vml"))]
    except zipfile.BadZipFile:
        return False
    return bool(leak_scan(probes, m.index(), LEAK_RULES & m.ctx.enabled))


def mask_embedded(parts: dict[str, bytes], m, name: str, depth: int = 0) -> tuple[int, list[str], list[str]]:
    """嵌入的 xlsx/docx/pptx 用同一個會話脫敏（代號和正文一致），放回原位置。返回（處理了幾個, 殘留, 說明）。"""
    import importlib
    import tempfile
    done, leaks, notes = 0, [], []
    if any("/embeddings/" in n and n.lower().endswith(".bin") for n in parts):
        notes.append("有老格式嵌入對象（.bin），裡面的內容沒有處理；交給 AI 前請刪掉")
    for n, ext in _embedded_items(parts):
        short = Path(n).name
        if depth >= MAX_DEPTH:
            notes.append(f"嵌入套嵌入超過 {MAX_DEPTH} 層，更深一層的 {short} 沒有處理，交給 AI 前請刪掉")
            continue
        h = importlib.import_module(f"{__package__}.{_EMB_MODULE[ext]}")
        with tempfile.TemporaryDirectory(prefix="desens-emb-", ignore_cleanup_errors=True) as td:
            src, dst = Path(td) / f"in.{ext}", Path(td) / f"out.{ext}"
            src.write_bytes(parts[n])
            r = h.mask_file(src, dst, m, display_name=f"{name}→{short}", _depth=depth + 1)
            if r.status == "ok":
                parts[n] = dst.read_bytes()
                done += 1
                leaks += [f"嵌入的 {short}：{x}" for x in r.leaks]
                if not r.leaks and _still_has_originals(parts[n], m):     # 外層自己也查一遍嵌入文件
                    leaks.append(f"嵌入的 {short}")
                notes += [x for x in r.note.split("；") if "嵌入" in x and "一起換了" not in x]
            else:
                notes.append(f"嵌入的 {short} 沒有處理成功（{r.note}），交給 AI 前請刪掉")
    return done, leaks, notes


def restore_embedded(parts: dict[str, bytes], r, name: str, depth: int = 0) -> list[str]:
    import importlib
    import tempfile
    notes = []
    for n, ext in _embedded_items(parts):
        if depth >= MAX_DEPTH:
            continue
        h = importlib.import_module(f"{__package__}.{_EMB_MODULE[ext]}")
        with tempfile.TemporaryDirectory(prefix="desens-emb-", ignore_cleanup_errors=True) as td:
            src, dst = Path(td) / f"in.{ext}", Path(td) / f"out.{ext}"
            src.write_bytes(parts[n])
            res = h.restore_file(src, dst, r, _depth=depth + 1)
            if res.status == "ok":
                parts[n] = dst.read_bytes()
            else:
                notes.append(f"嵌入的 {Path(n).name} 沒有還原成功")
    return notes


# ---------- 預覽圖：縮略圖和嵌入對象的預覽（上面畫的是原文） ----------
_BLANK_DIR = Path(__file__).resolve().parent.parent / "data" / "blank"
_BLANK_EXT = {".emf": "blank.emf", ".wmf": "blank.wmf", ".png": "blank.png", ".jpg": "blank.jpeg",
              ".jpeg": "blank.jpeg"}
_REL_RE = re.compile(r"<Relationship\b[^>]*/>", re.S)
_ATTR_RE = re.compile(r'([\w:]+)="([^"]*)"')
# 嵌入對象元素：Word 的 w:object、PPT 的 p:oleObj（預覽在同一個 graphicFrame 裡）、Excel 的 oleObject/objectPr
_OLE_BLOCKS = re.compile(r"<w:object\b.*?</w:object>|<p:graphicFrame\b(?:(?!</p:graphicFrame>).)*?<p:oleObj\b.*?"
                         r"</p:graphicFrame>|<oleObject\b.*?(?:/>|</oleObject>)", re.S)
_RID_REFS = re.compile(r'\br:(?:id|embed|pict)="([^"]+)"')


def _rels_of(part: str) -> str:
    d, _, f = part.rpartition("/")
    return f"{d}/_rels/{f}.rels" if d else f"_rels/{f}.rels"


def _resolve(part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    base = part.rpartition("/")[0].split("/") if "/" in part else []
    for seg in target.split("/"):
        if seg == "..":
            if base:
                base.pop()
        elif seg and seg != ".":
            base.append(seg)
    return "/".join(base)


def _rel_targets(parts: dict[str, bytes], part: str) -> dict[str, str]:
    raw = parts.get(_rels_of(part))
    if not raw:
        return {}
    out = {}
    for m in _REL_RE.finditer(raw.decode("utf-8", "ignore")):
        a = dict(_ATTR_RE.findall(m.group()))
        if a.get("TargetMode") != "External" and "Id" in a and "Target" in a:
            out[a["Id"]] = _resolve(part, a["Target"])
    return out


def preview_targets(parts: dict[str, bytes]) -> set[str]:
    """要換成空白的預覽圖：所有 media 裡的 EMF/WMF（Office 只拿它們畫對象預覽），加上嵌入對象元素引用的圖片。"""
    out = {n for n in parts if "/media/" in n and n.lower().endswith((".emf", ".wmf"))}
    for n, b in parts.items():
        if not n.endswith(".xml") or "_rels/" in n:
            continue
        xml = b.decode("utf-8", "ignore")
        if "OLEObject" not in xml and "oleObj" not in xml and "oleObject" not in xml:
            continue
        rels = _rel_targets(parts, n)
        for blk in _OLE_BLOCKS.finditer(xml):
            for rid in _RID_REFS.findall(blk.group()):
                t = rels.get(rid)
                if t in parts and Path(t).suffix.lower() in _BLANK_EXT:
                    out.add(t)
    return out


def strip_previews(infos: list[zipfile.ZipInfo], parts: dict[str, bytes]) -> tuple[list[zipfile.ZipInfo], int, int]:
    """刪掉縮略圖（連同對它的引用），嵌入對象的預覽圖換成同格式的空白圖。就地改 parts。"""
    thumbs = [n for n in parts if n.lower().startswith("docprops/thumbnail")]
    for n in thumbs:
        del parts[n]
        for meta in ("_rels/.rels", "[Content_Types].xml"):
            if meta in parts:
                xml = parts[meta].decode("utf-8")
                xml = re.sub(r'<(?:Relationship|Override)\b[^>]*(?:Target|PartName)="/?' + re.escape(n) + r'"[^>]*/>',
                             "", xml)
                parts[meta] = xml.encode("utf-8")
    infos = [i for i in infos if i.filename in parts]
    previews = 0
    for n in sorted(preview_targets(parts)):
        blank = (_BLANK_DIR / _BLANK_EXT[Path(n).suffix.lower()]).read_bytes()
        if parts[n] != blank:
            parts[n] = blank
            previews += 1
    return infos, len(thumbs), previews


_TEXT_NODE = re.compile(r">([^<]+)<")


def mask_text_nodes(xml: str, transform: Callable[[str], str]) -> str:
    """通用兜底：XML 裡每個文本節點都過一遍識別（給沒有專門處理的部件用）。"""
    def rep(m: re.Match) -> str:
        old = xml_text(m.group(1))
        if not old.strip():
            return m.group(0)
        new = transform(old)
        return m.group(0) if new == old else ">" + escape(new) + "<"
    return _TEXT_NODE.sub(rep, xml)


def rewrite_elements(xml: str, tag: str, transform: Callable[[str], str]) -> str:
    """把每個 <tag>文字</tag> 的文字交給 transform（不拼接相鄰元素）。"""
    t = _tag(tag)
    rx = re.compile(rf"(<{t}(?=[\s>])[^>]*>)(.*?)(</{t}\s*>)", re.S)

    def rep(m: re.Match) -> str:
        old = xml_text(m.group(2))
        new = transform(old)
        return m.group(0) if new == old else m.group(1) + escape(new) + m.group(3)
    return rx.sub(rep, xml)
