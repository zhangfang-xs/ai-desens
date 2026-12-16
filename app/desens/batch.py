"""批次：把一組文件/文件夾脫敏到工作區的一個批次文件夾，或把 AI 的結果還原到「已還原」。"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import uuid
import zipfile
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .detect import DetectContext
from .detect.abbrev import derive as derive_abbrev
from .detect.guess import guess_names
from .detect.names import default_allowlist
from .detect.ollama import Budget, make_client, model_suggest, ping
from .formats import FileResult, handler_for, skip_note, textfile
from .masker import LeakIndex, MaskSession, Replacement, RestoreSession, xml_visible_text
from .normalize import normalize
from .paths import app_data_dir, synced_folder_name
from .settings import Settings
from .vault import Vault
from .winsec import dpapi_protect, dpapi_unprotect

log = logging.getLogger("desens")
RESTORED_DIR = "已還原"                 # 舊版放在工作區裡的還原文件夾（現在搬到工作區外面）
RESTORE_ROOT_NAME = "AI脫敏已還原"


@dataclass
class FileEntry:
    source: str
    output: str | None
    result: FileResult


@dataclass
class BatchReport:
    batch_id: str
    action: str                      # mask | restore
    created: str
    out_dir: str
    files: list[FileEntry] = field(default_factory=list)
    replacements: list[Replacement] = field(default_factory=list)
    unknown_codes: dict[str, list[str]] = field(default_factory=dict)
    code_like_in_source: list[str] = field(default_factory=list)
    synced_warning: str | None = None
    inputs: list[str] = field(default_factory=list)
    suggestions: list[list[str]] = field(default_factory=list)   # 可能漏掉的 [原文, 類別, 文件, 來源 model|guess]
    notes: list[str] = field(default_factory=list)               # 整批的說明（如小模型只查了一部分）


# ---------- 報告存取（含原文，DPAPI 加密） ----------
def _reports_dir() -> Path:
    d = app_data_dir() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _to_dict(r: BatchReport) -> dict:
    d = asdict(r)
    for x in d["replacements"]:
        x["files"] = sorted(x["files"])
    return d


def _from_dict(d: dict) -> BatchReport:
    r = BatchReport(**{k: v for k, v in d.items() if k not in ("files", "replacements")})
    r.files = [FileEntry(f["source"], f["output"], FileResult(**f["result"])) for f in d["files"]]
    r.replacements = [Replacement(**{**x, "files": set(x["files"])}) for x in d["replacements"]]
    return r


def _protect(data: bytes, vault: Vault | None) -> bytes:
    return vault.protect(data) if vault is not None else dpapi_protect(b"\x00" + data)


def _unprotect(blob: bytes, vault: Vault | None) -> bytes:
    if vault is not None:
        return vault.unprotect(blob)
    inner = dpapi_unprotect(blob)
    if inner[:1] == b"\x01":
        raise ValueError("報告用啟動密碼加密了，要先解鎖")
    return inner[1:] if inner[:1] == b"\x00" else inner


def save_report(r: BatchReport, vault: Vault | None = None) -> None:
    """報告裡有原文：沒設啟動密碼時用 DPAPI 加密；設了密碼時還要用密碼派生的密鑰再加一層。"""
    data = json.dumps(_to_dict(r), ensure_ascii=False).encode("utf-8")
    p = _reports_dir() / f"{r.batch_id}.dat"
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(_protect(data, vault))
    os.replace(tmp, p)


def _check_id(batch_id: str) -> None:
    if not batch_id or "/" in batch_id or "\\" in batch_id or ".." in batch_id:
        raise ValueError("批次編號不對")


def load_report(batch_id: str, vault: Vault | None = None) -> BatchReport:
    _check_id(batch_id)
    raw = (_reports_dir() / f"{batch_id}.dat").read_bytes()
    r = _from_dict(json.loads(_unprotect(raw, vault).decode("utf-8")))
    moves = _moves()
    if moves:                        # 舊版的還原結果搬過家：報告裡的位置跟著改
        r.out_dir = _moved(r.out_dir, moves)
        for f in r.files:
            f.output = _moved(f.output, moves)
    return r


_MOVES_FILE = "moved.json"           # 搬過的文件夾：{舊位置: 新位置}，只有文件夾路徑


def _moves() -> dict[str, str]:
    try:
        return json.loads((app_data_dir() / _MOVES_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _remember_move(old: Path, new: Path) -> None:
    d = _moves()
    d[str(old)] = str(new)
    p = app_data_dir() / _MOVES_FILE
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, p)


def _moved(path: str | None, moves: dict[str, str]) -> str | None:
    if not path:
        return path
    for old, new in moves.items():
        try:
            rel = Path(path).relative_to(old)
        except ValueError:
            continue
        return str(Path(new) / rel) if rel.parts else new
    return path


def change_password(vault: Vault, old: str | None, new: str | None) -> None:
    """改/設/關啟動密碼：對照表和所有報告都換成新的加密方式。"""
    from .vault import WrongPassword
    if not vault.check_password(old):
        raise WrongPassword()
    plain = {}
    for p in _reports_dir().glob("*.dat"):
        try:
            plain[p] = vault.unprotect(p.read_bytes())
        except Exception:  # noqa: BLE001 — 打不開的舊報告就不管了
            continue
    vault.set_password(new)
    vault.save()
    for p, data in plain.items():
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(vault.protect(data))
        os.replace(tmp, p)


def list_reports(limit: int = 50, vault: Vault | None = None) -> list[dict]:
    files = sorted(_reports_dir().glob("*.dat"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    out = []
    for p in files:
        try:
            r = load_report(p.stem, vault)
        except Exception:  # noqa: BLE001
            continue
        out.append({"batch_id": r.batch_id, "action": r.action, "created": r.created, "out_dir": r.out_dir,
                    "file_count": len(r.files),
                    "error_count": sum(1 for f in r.files if f.result.status == "error"),
                    "leak_count": sum(1 for f in r.files if f.result.leaks)})
    return out


# ---------- 公共 ----------
def build_context(vault: Vault, s: Settings) -> DetectContext:
    enabled = set(s.enabled) | ({"date"} if s.mask_dates else set())
    allow = default_allowlist() | vault.allowlist()
    oll = make_client(s.ollama_url, s.ollama_model) if s.ollama_enabled and s.ollama_model else None
    names = vault.known_names()
    ctx = DetectContext(enabled, names, allow, s.header_keywords, oll)
    ctx.add_abbrevs({(a, n) for n, c in names.items() if c == "company" for a in derive_abbrev(n)})
    return ctx


def restore_root(s: Settings) -> Path:
    """還原結果放哪：設置裡指定的，否則放在工作區旁邊（不在工作區裡面，智能體在工作區裡幹活時讀不到真數據）。"""
    if s.restore_dir:
        return Path(s.restore_dir)
    ws = Path(s.workspace)
    root = ws.parent / RESTORE_ROOT_NAME
    try:
        root.resolve().relative_to(ws.resolve())
    except ValueError:
        return root
    return Path.home() / RESTORE_ROOT_NAME          # 工作區是盤符根目錄這種情況


def migrate_restored(s: Settings) -> list[str]:
    """舊版把還原結果放在「工作區\\已還原」裡：搬到 restore_root。搬不動的（被佔用）留著下次再搬。"""
    old = Path(s.workspace) / RESTORED_DIR
    if not old.is_dir():
        return []
    root = restore_root(s)
    root.mkdir(parents=True, exist_ok=True)
    moved = []
    for child in sorted(old.iterdir()):
        try:
            dst = _unique(root / child.name)
            shutil.move(str(child), str(dst))
            _remember_move(child, dst)
            moved.append(child.name)
        except OSError:
            log.warning("migrate restored: one item not moved")
    try:
        old.rmdir()
    except OSError:
        pass
    if moved:
        log.info("migrate restored: %d moved", len(moved))
    return moved


_JUNK_NAMES = {"thumbs.db", "desktop.ini", ".ds_store", "ehthumbs.db"}


def _junk(f: Path) -> bool:
    """文件夾裡不用處理的：Office 打開時生成的 ~$ 鎖文件（記著打開人的用戶名）、~WRL 臨時文件、系統文件、隱藏的 . 文件。"""
    n = f.name.lower()
    return n.startswith(("~$", "~wrl", ".")) or n in _JUNK_NAMES


def _expand(paths: list[Path]) -> list[tuple[Path, Path]]:
    """返回 (源文件, 相對輸出路徑)；文件夾保留自己的名字和內部結構（跳過臨時文件和系統文件）。"""
    out: list[tuple[Path, Path]] = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            for f in sorted(x for x in p.rglob("*") if x.is_file() and not _junk(x)):
                out.append((f, Path(p.name) / f.relative_to(p)))
        elif p.exists():
            out.append((p, Path(p.name)))
    return out


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    i = 2
    while True:
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
        i += 1


def _new_dir(parent: Path, prefix: str) -> tuple[str, Path]:
    parent.mkdir(parents=True, exist_ok=True)
    i = 1
    while True:
        bid = f"{prefix}_{i:02d}"
        d = parent / bid
        if not d.exists() and not (_reports_dir() / f"{bid}.dat").exists():
            d.mkdir(parents=True)
            return bid, d
        i += 1


def _error_note(e: BaseException) -> str:
    if isinstance(e, PermissionError):
        return "文件被其他程序佔用（比如正在 Excel 裡打開），請關閉後再試"
    if isinstance(e, FileNotFoundError):
        return "文件不存在或已被移走"
    return f"處理出錯（{type(e).__name__}）"


def _mask_one(src: Path, rel: Path, out_dir: Path, m: MaskSession, planned: dict[str, str] | None) -> FileEntry:
    h = handler_for(src)
    if h is None:
        return FileEntry(str(src), None, FileResult("skipped", skip_note(src) or "不支持這種文件，沒有複製"))
    parts = [m.literal(m.text(x, src.name), src.name) for x in rel.parts[:-1]]
    tmp = out_dir.joinpath(*parts, f".desens-{uuid.uuid4().hex}{h.masked_suffix(src)}")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        res = h.mask_file(src, tmp, m)
    except Exception as e:  # noqa: BLE001
        res = FileResult("error", _error_note(e))
    if res.status != "ok":
        tmp.unlink(missing_ok=True)
        return FileEntry(str(src), None, res)
    # 先處理內容、再起名：內容裡認出的名字（比如表裡的姓名列）也要從文件名裡換掉
    name = safe_name(m.literal(m.text(src.stem, src.name, check_source=False), src.name)) + h.masked_suffix(src)
    dst = out_dir.joinpath(*parts, name)
    if not (planned and planned.get(str(src)) == str(dst)):     # 重做同一個文件時覆蓋上次的副本
        dst = _unique(dst)
    os.replace(tmp, dst)
    if m.index().find(str(Path(*parts, name))):
        res.leaks.append("文件名")
    try:
        m.vault.save()           # 每做完一個文件就存，進程中途退出也不會丟代號
    except OSError:
        pass
    return FileEntry(str(src), str(dst), res)


def _add_guesses(entries: list[FileEntry], m: MaskSession) -> None:
    """副本裡看起來像人名、但沒換掉的詞，列進報告（只提示）。"""
    have = {(s[0], s[2]) for s in m.suggestions}
    known = set(m.originals())
    for e in entries:
        if e.result.status != "ok" or not e.output:
            continue
        name = Path(e.source).name
        for w, _ in guess_names(_content_text(Path(e.output)), m.ctx.allow, known):
            if (w, name) not in have:
                have.add((w, name))
                m.suggestions.append((w, "person", name, "guess"))


_MODEL_SUFFIXES = {".docx", ".pptx", ".txt", ".md", ".pdf", ".eml", ".html", ".htm"}   # 小模型只查正文類文件，不查表格
_DOCX_TEXT = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml$")


def source_text(path: Path) -> str:
    """原文件的正文文字（給本機小模型看）。"""
    try:
        suf = path.suffix.lower()
        if suf == ".docx":
            with zipfile.ZipFile(path) as z:
                return "\n".join(xml_visible_text(z.read(n).decode("utf-8", "ignore")) for n in z.namelist()
                                 if _DOCX_TEXT.match(n))
        if suf == ".pptx":
            with zipfile.ZipFile(path) as z:
                return "\n".join(xml_visible_text(z.read(n).decode("utf-8", "ignore")) for n in z.namelist()
                                 if re.match(r"ppt/(slides|notesSlides)/[^/]+\.xml$", n))
        if suf == ".eml":
            import email
            import email.policy
            msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
            out = [str(msg.get("Subject", ""))]
            for p in msg.walk():
                if p.get_content_maintype() == "text" and not p.is_attachment():
                    t = p.get_content()
                    out.append(re.sub(r"<[^>]+>", " ", t) if p.get_content_subtype() == "html" else t)
            return "\n".join(out)
        if suf in (".html", ".htm"):
            t = textfile.decode(path.read_bytes())[0]
            t = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", t, flags=re.S | re.I)
            return html.unescape(re.sub(r"<[^>]+>", " ", t))
        if suf == ".pdf":
            from pypdf import PdfReader
            return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)
        return textfile.decode(path.read_bytes())[0]
    except Exception:  # noqa: BLE001 — 讀不了就不查
        return ""


def _model_pass(entries: list[FileEntry], m: MaskSession, s: Settings) -> list[str]:
    """文件都處理完以後，正文類文件分塊問本機小模型；結果只進「可能漏掉的」。返回要寫進報告的說明。"""
    if m.ctx.ollama is None:
        return []
    todo = [e for e in entries if e.result.status == "ok" and Path(e.source).suffix.lower() in _MODEL_SUFFIXES]
    if not todo:
        return []
    if not ping(s.ollama_url):
        return ["連不上本機小模型（Ollama 沒開？），這批沒有用它檢查"]
    notes: list[str] = []
    budget, seen = Budget(), set()
    have = {(x[0], x[2]) for x in m.suggestions}
    replaced = {normalize(o) for o in m.originals()}
    for i, e in enumerate(todo):
        name = Path(e.source).name
        if budget.exhausted():
            notes.append(f"本機小模型檢查時間到了，還有 {len(todo) - i} 個文件沒有檢查")
            break
        text = source_text(Path(e.source))
        if not text.strip():
            continue
        budget.start_file()
        hits, frac = model_suggest(text, m.ctx.ollama, budget, seen)
        for h in hits:
            n = normalize(h.text)
            if (h.category in m.ctx.enabled and n not in m.ctx.allow and n not in m.ctx.names and n not in replaced
                    and (h.text, name) not in have):
                have.add((h.text, name))
                m.suggestions.append((h.text, h.category, name, "model"))
        if frac < 1:
            notes.append(f"{name}：本機小模型只檢查了前 {int(frac * 100)}%（時間到了）")
    calls, fails = getattr(m.ctx.ollama, "calls", 0), getattr(m.ctx.ollama, "failures", 0)
    if calls and fails == calls:
        notes.append("本機小模型每次調用都失敗了（設置裡的模型名對嗎？），這批等於沒有用它檢查")
    return notes


# 給「可能漏掉的」看的部件：只要正文、表格、批註，不要字體表、主題、樣式（裡面有「游明朝」這種字體名）
_CONTENT_PARTS = re.compile(r"(word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml"
                            r"|xl/(sharedStrings|comments\d*)\.xml|xl/worksheets/sheet\d+\.xml"
                            r"|ppt/(slides|notesSlides)/[^/]+\.xml|docProps/(core|app)\.xml)$")


def _content_text(path: Path) -> str:
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                return "\n".join(xml_visible_text(z.read(n).decode("utf-8", "ignore")) for n in z.namelist()
                                 if _CONTENT_PARTS.match(n))
    except (OSError, zipfile.BadZipFile, KeyError):
        return ""
    return _output_text(path)


def _zip_text(data: bytes, depth: int = 0) -> str:
    """Office 文件裡的文字，連同嵌入的 Office 文件（遞歸）。"""
    import io
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.endswith((".xml", ".rels", ".vml")):
                out.append(xml_visible_text(z.read(n).decode("utf-8", "ignore")))
            elif depth < 4 and "embeddings/" in n and n.lower().endswith((".xlsx", ".xlsm", ".docx", ".pptx")):
                try:
                    out.append(_zip_text(z.read(n), depth + 1))
                except zipfile.BadZipFile:
                    pass
    return "\n".join(out)


def _output_text(path: Path) -> str:
    """副本裡人能看到的文字，包括嵌入文件和郵件的各部分（判斷要不要重做用）。"""
    try:
        if path.suffix.lower() == ".eml":
            from .formats.eml import message_text
            return message_text(path.read_bytes())
        if zipfile.is_zipfile(path):
            return _zip_text(path.read_bytes())
        raw = path.read_bytes()
        try:
            return textfile.decode(raw)[0]
        except ValueError:
            return raw.decode("utf-8", "ignore")
    except (OSError, zipfile.BadZipFile, KeyError):
        return ""


def _remove_output(path: Path, out_dir: Path) -> None:
    path.unlink(missing_ok=True)
    d = path.parent
    while d != out_dir and out_dir in d.parents:      # 文件夾名也換了時，舊的空文件夾一起刪
        try:
            d.rmdir()
        except OSError:
            break
        d = d.parent


def _run_mask(items: list[tuple[Path, Path]], out_dir: Path, m: MaskSession,
              planned: dict[str, str] | None = None) -> list[FileEntry]:
    entries: list[FileEntry] = []
    since: list[int] = []            # 每個文件開始處理時，會話已經學到幾個詞
    for src, rel in items:
        since.append(len(m.learned))
        entries.append(_mask_one(src, rel, out_dir, m, planned))
    # 後面的文件學到的名字（如 b.csv 姓名列裡的張偉），前面已經生成的副本裡可能還留著：重做那些文件
    for _round in range(3):
        redo = set()
        for i, e in enumerate(entries):
            new = m.learned[since[i]:]
            if e.output and new and LeakIndex(new).find(_output_text(Path(e.output)) + "\n"
                                                + str(Path(e.output).relative_to(out_dir))):
                redo.add(Path(e.source).name)
        if not redo:
            break
        for name in redo:
            m.forget_file(name)
        for i, (src, rel) in enumerate(items):
            if src.name not in redo or not entries[i].output:
                continue
            old = entries[i].output
            since[i] = len(m.learned)
            entries[i] = _mask_one(src, rel, out_dir, m, {str(src): old})
            if entries[i].output != old:
                _remove_output(Path(old), out_dir)
        log.info("mask redo round=%d files=%d", _round + 1, len(redo))
    return entries


_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_name(s: str) -> str:
    """Windows 文件名裡不能有的字符換成下劃線（還原出來的原文可能帶 / : 等）。"""
    s = _BAD_NAME.sub("_", s).rstrip(" .")
    return s or "_"


# ---------- 脫敏 ----------
def mask_paths(paths: list[Path], vault: Vault, s: Settings, now: datetime) -> BatchReport:
    ws = Path(s.workspace)
    bid, out_dir = _new_dir(ws, now.strftime("%Y-%m-%d"))
    vault.migrate_numbers_v11()
    m = MaskSession(vault, build_context(vault, s), s.label_style)
    entries = _run_mask(_expand(paths), out_dir, m)
    _add_guesses(entries, m)
    notes = _model_pass(entries, m, s)
    vault.save()
    r = BatchReport(bid, "mask", now.isoformat(timespec="seconds"), str(out_dir), entries, m.replacements(),
                    {}, m.code_like_in_source, synced_folder_name(ws), [str(p) for p in paths],
                    [list(x) for x in m.suggestions], notes)
    save_report(r, vault)
    log.info("mask batch=%s files=%d ok=%d replacements=%d", bid, len(entries),
             sum(e.result.status == "ok" for e in entries), len(r.replacements))
    return r


def regenerate(batch_id: str, uncheck: list[str], add: list[tuple[str, str]], vault: Vault, s: Settings) -> BatchReport:
    old = load_report(batch_id, vault)
    for o in uncheck:
        vault.add_allow(o)
    for text, cat in add:
        vault.add_names(cat, [text])
    vault.migrate_numbers_v11()
    m = MaskSession(vault, build_context(vault, s), s.label_style)
    out_dir = Path(old.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    planned = {e.source: e.output for e in old.files if e.output}
    entries = _run_mask(_expand([Path(p) for p in old.inputs]), out_dir, m, planned)
    _add_guesses(entries, m)
    notes = _model_pass(entries, m, s)
    new_outputs = {e.output for e in entries if e.output}
    kept: set[str] = set()
    for e in old.files:              # 改名後舊副本作廢，刪掉（只刪我們自己生成的）
        if not e.output or e.output in new_outputs or not Path(e.output).exists():
            continue
        if Path(e.source).exists():
            Path(e.output).unlink()
        else:                        # 原文件被移走、改名或刪了：保留上次的副本，報告裡說明
            entries.append(FileEntry(e.source, e.output, FileResult(
                "skipped", "原文件找不到了（可能被移走、改名或刪除），保留了上次的副本，沒有按這次的勾選重新生成")))
            kept.add(Path(e.source).name)
    vault.save()
    r = BatchReport(batch_id, "mask", old.created, str(out_dir), entries,
                    _with_kept_rows(m.replacements(), old.replacements, kept), {},
                    m.code_like_in_source, synced_folder_name(Path(s.workspace)), old.inputs,
                    [list(x) for x in m.suggestions], notes)
    save_report(r, vault)
    log.info("regenerate batch=%s files=%d", batch_id, len(entries))
    return r


def _with_kept_rows(reps: list[Replacement], old: list[Replacement], kept: set[str]) -> list[Replacement]:
    """保留下來的舊副本裡換過的詞，照樣列在報告裡（副本裡確實還是這些代號）。"""
    if not kept:
        return reps
    by_code = {r.code: r for r in reps}
    for o in old:
        for name in kept & set(o.files):
            n = o.by_file.get(name) or (o.count if set(o.files) == {name} else 1)
            r = by_code.get(o.code)
            if r is None:
                r = by_code[o.code] = Replacement(o.original, o.code, o.category, o.sure)
            r.count += n
            r.files.add(name)
            r.by_file[name] = r.by_file.get(name, 0) + n
    return sorted(by_code.values(), key=lambda r: (r.category, r.code))


# ---------- 還原 ----------
def restore_paths(paths: list[Path], vault: Vault, s: Settings, now: datetime) -> BatchReport:
    ws = Path(s.workspace)
    migrate_restored(s)
    base = restore_root(s)
    r = RestoreSession(vault)
    items = _expand(paths)

    def batch_of(src: Path) -> tuple[str | None, Path | None]:
        """文件在工作區的哪個批次裡：(批次名, 批次裡的相對路徑)；不在批次裡就是 (None, None)。"""
        try:
            rel = src.resolve().relative_to(ws.resolve())
        except ValueError:
            return None, None
        if len(rel.parts) > 1 and rel.parts[0] != RESTORED_DIR:
            return rel.parts[0], Path(*rel.parts[1:])
        return None, None

    where = [batch_of(src) for src, _ in items]
    batches = {b for b, _ in where}
    loose = base / f"{now:%Y-%m-%d}_還原"                 # 不在任何批次裡的文件放這裡
    if len(batches) == 1 and None not in batches:      # 只還原一個批次：報告跟著批次走
        target = next(iter(batches))
        out_dir = base / target
        rid = f"{target}_R"
        i = 1
        while (_reports_dir() / f"{rid}{i}.dat").exists():
            i += 1
        rid = f"{rid}{i}"
    else:                                              # 散文件、或一次還原好幾個批次：各回各的文件夾
        out_dir = loose if batches == {None} else base
        i = 1
        while (_reports_dir() / f"{now:%Y-%m-%d}_還原{i:02d}.dat").exists():
            i += 1
        rid = f"{now:%Y-%m-%d}_還原{i:02d}"
    out_dir.mkdir(parents=True, exist_ok=True)
    entries: list[FileEntry] = []
    for (src, rel), (b, rel_in_batch) in zip(items, where):
        h = handler_for(src, for_restore=True)
        if h is None:
            entries.append(FileEntry(str(src), None, FileResult("skipped", "不支持這種文件")))
            continue
        folder, rel_in = (base / b, rel_in_batch) if b else (loose, rel)
        folder.mkdir(parents=True, exist_ok=True)
        names = [safe_name(r.text(x, src.name)) for x in Path(rel_in).parts]
        if hasattr(h, "restored_name"):          # 代號對照清單之類：輸出名由處理器定
            names[-1] = h.restored_name(names[-1])
        dst = _unique(folder.joinpath(*names))
        try:
            res = h.restore_file(src, dst, r)
        except Exception as e:  # noqa: BLE001
            res = FileResult("error", _error_note(e))
        entries.append(FileEntry(str(src), str(dst) if res.status == "ok" else None, res))
    rep = BatchReport(rid, "restore", now.isoformat(timespec="seconds"), str(out_dir), entries, [],
                      {k: sorted(v) for k, v in r.unknown.items()}, [], synced_folder_name(base), [str(p) for p in paths])
    save_report(rep, vault)
    log.info("restore batch=%s files=%d codes=%d unknown=%d", rid, len(entries), r.count, len(r.unknown))
    return rep
