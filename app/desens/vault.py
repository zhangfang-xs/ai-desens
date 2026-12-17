"""代號對照表、名單、白名單。磁盤上全部加密（DPAPI，可再加啟動密碼）。"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Iterable

from .codes import find_codes_ex, format_code
from .normalize import normalize
from .paths import app_data_dir
from .winsec import aes_gcm_decrypt, aes_gcm_encrypt, dpapi_protect, dpapi_unprotect, pbkdf2_sha256

_MAGIC = b"DSV1"
_BAK_MAGIC = b"DSB1"
_KEEP_BACKUPS = 5
MIRROR_PREFIX = "AI脫敏助手-對照表-"


def _replace(src: Path, dst: Path) -> None:
    """os.replace，遇到殺毒軟件臨時佔用時重試幾次。"""
    import time
    for i in range(10):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == 9:
                raise
            time.sleep(0.2)


class VaultLocked(Exception):
    """對照表設了啟動密碼，需要先輸入密碼。"""


class WrongPassword(Exception):
    """密碼不對。"""


class BackupConflict(Exception):
    """備份和本機對照表有衝突：同一個代號在兩邊對應不同的原文。"""

    def __init__(self, conflicts: list[tuple[str, str, str, str]]):
        super().__init__(f"{len(conflicts)} 處衝突")
        self.conflicts = conflicts


class Vault:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._password: str | None = None
        self._entries: dict[tuple[str, str], dict] = {}      # (cat, norm) -> {"display", "num"}
        self._by_num: dict[tuple[str, int], dict] = {}
        self._next: dict[str, int] = {}
        self._names: dict[str, dict[str, str]] = {}          # cat -> {norm: display}
        self._allow: dict[str, str] = {}                     # norm -> display
        self._abbr: dict[tuple[str, int], dict] = {}         # (cat, 全稱編號) -> {"display", "norm"}：公司簡稱
        self._abbr_norm: dict[tuple[str, str], int] = {}     # (cat, 簡稱 norm) -> 全稱編號
        self._report_salt = os.urandom(16)
        self._report_key: bytes | None = None
        self._purge_backups = False
        self.recovered_from: str | None = None               # 主文件壞了、從備份打開時記下備份名
        self._migrations: set[str] = set()                   # 做過的一次性遷移
        self.mirror_dir: Path | None = None                  # 設置裡的「另存一份自動備份到」
        self.mirror_error: str | None = None
        self._mirror_seen: set[str] = set()                  # 另存過副本的所有文件夾（改密碼時都要清）
        self._mirror_purge: set[str] = set()                 # 改了密碼、還沒清掉舊副本的文件夾（U 盤拔著時留到下次）

    # ---------- 打開 / 保存 ----------
    @classmethod
    def open(cls, path: Path | None = None, password: str | None = None) -> "Vault":
        v = cls(Path(path) if path else app_data_dir() / "vault.dat")
        if not v.path.exists():
            return v
        candidates = [v.path] + [v.path.with_name(f"{v.path.name}.bak{i}") for i in range(1, _KEEP_BACKUPS + 1)]
        first_error: Exception | None = None
        for p in candidates:
            if not p.exists():
                continue
            try:
                v._read(p, password)
            except (VaultLocked, WrongPassword):
                raise
            except (ValueError, OSError, KeyError) as e:     # 文件壞了：試下一個備份
                first_error = first_error or e
                continue
            if p != v.path:
                v.recovered_from = p.name
            return v
        raise ValueError("對照表文件損壞，備份也打不開") from first_error

    def _read(self, p: Path, password: str | None) -> None:
        raw = p.read_bytes()
        if raw[:4] != _MAGIC or len(raw) < 5:
            raise ValueError("對照表文件格式不對")
        inner = dpapi_unprotect(raw[5:])
        if raw[4] == 1:
            if password is None:
                raise VaultLocked()
            try:
                inner = aes_gcm_decrypt(pbkdf2_sha256(password, inner[:16]), inner[16:])
            except ValueError:
                raise WrongPassword() from None
            self._password = password
        self._load_json(json.loads(inner.decode("utf-8")))

    def _load_json(self, d: dict) -> None:
        self._entries.clear(); self._by_num.clear()
        for e in d.get("entries", []):
            self._put(e["cat"], e["norm"], e["display"], e["num"], e.get("sure", True), e.get("number", False))
        self._next = {k: int(v) for k, v in d.get("next", {}).items()}
        self._names = {c: {normalize(x): x for x in xs} for c, xs in d.get("names", {}).items()}
        self._allow = {normalize(x): x for x in d.get("allow", [])}
        self._abbr.clear(); self._abbr_norm.clear()
        for a in d.get("abbr", []):
            self._put_abbr(a["cat"], a["num"], a["display"])
        self._report_salt = bytes.fromhex(d.get("report_salt", "")) or self._report_salt
        self._migrations = set(d.get("migrations", []))
        self._mirror_seen = set(d.get("mirror_seen", []))
        self._mirror_purge = set(d.get("mirror_purge", []))

    def _to_json(self) -> dict:
        return {
            "version": 1,
            "entries": [{"cat": c, "norm": n, "display": e["display"], "num": e["num"], "sure": e["sure"],
                         **({"number": True} if e.get("number") else {})}
                        for (c, n), e in sorted(self._entries.items(), key=lambda kv: (kv[0][0], kv[1]["num"]))],
            "next": self._next,
            "names": {c: sorted(m.values()) for c, m in self._names.items() if m},
            "allow": sorted(self._allow.values()),
            "abbr": [{"cat": c, "num": n, "display": a["display"]} for (c, n), a in sorted(self._abbr.items())],
            "report_salt": self._report_salt.hex(),
            "migrations": sorted(self._migrations),
            "mirror_seen": sorted(self._mirror_seen),
            "mirror_purge": sorted(self._mirror_purge),
        }

    def save(self) -> None:
        with self._lock:
            if self.mirror_dir:
                self._mirror_seen.add(str(self.mirror_dir))
            payload = json.dumps(self._to_json(), ensure_ascii=False).encode("utf-8")
            if self._password is None:
                body = b"\x00" + dpapi_protect(payload)
            else:
                salt = os.urandom(16)
                body = b"\x01" + dpapi_protect(salt + aes_gcm_encrypt(pbkdf2_sha256(self._password, salt), payload))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            with open(tmp, "wb") as f:
                f.write(_MAGIC + body)
                f.flush()
                os.fsync(f.fileno())
            if self._purge_backups:            # 改了密碼：舊備份是用舊方式加密的，不能留
                for p in self.path.parent.glob(self.path.name + ".bak*"):
                    p.unlink(missing_ok=True)
                self._purge_backups = False
            elif self.path.exists():
                for i in range(_KEEP_BACKUPS - 1, 0, -1):
                    src = self.path.with_name(f"{self.path.name}.bak{i}")
                    if src.exists():
                        _replace(src, self.path.with_name(f"{self.path.name}.bak{i + 1}"))
                shutil.copy2(self.path, self.path.with_name(f"{self.path.name}.bak1"))
            _replace(tmp, self.path)
            self._mirror()

    @staticmethod
    def _wipe_copies(d: Path) -> None:
        for pat in ("*.dat", "*.dat.tmp"):
            for p in d.glob(MIRROR_PREFIX + pat):
                p.unlink(missing_ok=True)

    def _purge_old_copies(self) -> None:
        """改了密碼：所有另存位置裡的舊副本（舊方式加密，可能只有 DPAPI）都要刪。拔著的 U 盤留到插回來再刪。"""
        for s in sorted(self._mirror_purge):
            d = Path(s)
            try:
                if d.is_dir():
                    self._wipe_copies(d)
                    self._mirror_purge.discard(s)
                elif d.parent.is_dir():              # 盤在、文件夾被刪了：沒東西可清
                    self._mirror_purge.discard(s)
            except OSError:
                pass

    def _mirror(self) -> None:
        """把加密的對照表另存一份到別的位置（保留最近 5 份）。失敗不影響保存，只記下原因。"""
        self._purge_old_copies()
        d = self.mirror_dir
        if not d:
            self.mirror_error = None
            return
        d = Path(d)
        if str(d) in self._mirror_purge:             # 舊副本還沒刪掉之前不往這裡寫（盤不在，本來也寫不了）
            self.mirror_error = f"上次沒能另存到 {d}：找不到這個位置（U 盤沒插？）"
            return
        try:
            d.mkdir(exist_ok=True)                   # 只建最後一層：盤符或上一層不在（U 盤拔了）就算失敗
            for p in d.glob(MIRROR_PREFIX + "*.dat.tmp"):
                p.unlink(missing_ok=True)            # 上次寫到一半留下的
            import datetime as _dt
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            dst, i = d / f"{MIRROR_PREFIX}{stamp}.dat", 2
            while dst.exists():
                dst, i = d / f"{MIRROR_PREFIX}{stamp}-{i}.dat", i + 1
            tmp = dst.with_name(dst.name + ".tmp")
            shutil.copyfile(self.path, tmp)
            _replace(tmp, dst)
            old = sorted(d.glob(MIRROR_PREFIX + "*.dat"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
            for p in old[_KEEP_BACKUPS:]:
                p.unlink(missing_ok=True)
            self.mirror_error = None
        except OSError as e:
            self.mirror_error = f"上次沒能另存到 {d}：{e.strerror or type(e).__name__}"

    def entry_count(self) -> int:
        return len(self._entries)

    # ---------- 密碼 ----------
    @property
    def has_password(self) -> bool:
        return self._password is not None

    def set_password(self, new: str | None) -> None:
        with self._lock:
            self._password = new or None
            self._report_key = None
            self._purge_backups = True
            self._mirror_purge |= self._mirror_seen | ({str(self.mirror_dir)} if self.mirror_dir else set())

    def check_password(self, pw: str | None) -> bool:
        return self._password is None or pw == self._password

    # ---------- 報告加密（設了密碼時報告也要密碼才能讀） ----------
    def _rkey(self) -> bytes:
        if self._report_key is None:
            self._report_key = pbkdf2_sha256(self._password or "", self._report_salt)
        return self._report_key

    def protect(self, data: bytes) -> bytes:
        if self._password is None:
            return dpapi_protect(b"\x00" + data)
        return dpapi_protect(b"\x01" + aes_gcm_encrypt(self._rkey(), data))

    def unprotect(self, blob: bytes) -> bytes:
        inner = dpapi_unprotect(blob)
        if inner[:1] == b"\x00":
            return inner[1:]
        if inner[:1] == b"\x01":
            return aes_gcm_decrypt(self._rkey(), inner[1:])
        return inner                            # 舊格式（只有 DPAPI）

    # ---------- 代號 ----------
    def _put(self, cat: str, norm: str, display: str, num: int, sure: bool = True, number: bool = False) -> dict:
        e = {"display": display, "num": num, "sure": bool(sure)}
        if number:
            e["number"] = True              # 在 Excel 裡是從「數字」格子換下來的，還原時改回數字
        self._entries[(cat, norm)] = e
        self._by_num[(cat, num)] = e
        return e

    def _num_for(self, category: str, original: str, sure: bool = True) -> int:
        norm = normalize(original)
        e = self._entries.get((category, norm))
        if e is None:
            num = self._next.get(category, 1)
            while (category, num) in self._by_num:
                num += 1
            self._next[category] = num + 1
            e = self._put(category, norm, original.strip(), num, sure)
        elif sure and not e["sure"]:
            e["sure"] = True
        return e["num"]

    def code_for(self, category: str, original: str, style: str = "sc", bare: bool = False, sure: bool = True) -> str:
        """sure=False 的條目照樣分配代號，但不會變成以後到處替換的「名單」。"""
        with self._lock:
            return format_code(category, self._num_for(category, original, sure), style, bare)

    # ---------- 公司簡稱：代號跟著全稱的編號走，如 [公司_001简称] ----------
    def _put_abbr(self, category: str, num: int, display: str) -> bool:
        norm = normalize(display)
        have = self._abbr.get((category, num))
        if have is not None:
            return have["norm"] == norm
        if self._abbr_norm.get((category, norm), num) != num:
            return False
        self._abbr[(category, num)] = {"display": display.strip(), "norm": norm}
        self._abbr_norm[(category, norm)] = num
        return True

    def abbr_code_for(self, category: str, parent: str, abbr: str, style: str = "sc",
                      bare: bool = False) -> str | None:
        """簡稱 abbr 屬於全稱 parent：返回 [公司_全稱編號简称]。對不上（這個簡稱已經屬於別的公司等）返回 None。"""
        with self._lock:
            pn = normalize(parent)
            e = self._entries.get((category, pn))
            num = e["num"] if e else self._num_for(category, self._names.get(category, {}).get(pn, parent), sure=False)
            if not self._put_abbr(category, num, abbr):
                return None
            return format_code(category, num, style, bare, abbr=True)

    def abbr_original_for(self, category: str, number: int) -> str | None:
        a = self._abbr.get((category, number))
        return a["display"] if a else None

    def mark_number(self, category: str, number: int) -> None:
        with self._lock:
            e = self._by_num.get((category, number))
            if e is not None:
                e["number"] = True

    def is_number(self, category: str, number: int) -> bool:
        e = self._by_num.get((category, number))
        return bool(e and e.get("number"))

    def original_for(self, category: str, number: int) -> str | None:
        e = self._by_num.get((category, number))
        return e["display"] if e else None

    def lookup(self, query: str, style: str = "sc") -> list[tuple[str, str, str]]:
        q = query.strip()
        codes = find_codes_ex(q)
        if codes and codes[0][0] == 0 and codes[0][1] == len(q):
            _, _, cat, num, abbr = codes[0]
            if abbr:
                a = self._abbr.get((cat, num))
                return [(cat, a["display"], format_code(cat, num, style, abbr=True))] if a else []
            e = self._by_num.get((cat, num))
            return [(cat, e["display"], format_code(cat, num, style))] if e else []
        norm = normalize(q)
        out = [(c, e["display"], format_code(c, e["num"], style))
               for (c, n), e in sorted(self._entries.items()) if n == norm]
        out += [(c, self._abbr[(c, num)]["display"], format_code(c, num, style, abbr=True))
                for (c, n), num in sorted(self._abbr_norm.items()) if n == norm]
        return out

    def entries(self) -> list[tuple[str, str, int]]:
        return [(c, e["display"], e["num"]) for (c, _), e in self._entries.items()]

    # ---------- 名單 / 白名單 ----------
    def migrate_numbers_v11(self) -> int:
        """1.1.0 收緊了號碼規則：舊版當成卡號的單號、區劃不對的 15 位數字不再到處換（降成拿不準）。
        條目和代號保留，舊結果照樣能還原。只做一次，返回降級的條數。"""
        from .detect.rules import bin_ok, luhn_ok, order_like, region_ok
        if "numbers_v11" in self._migrations:
            return 0
        n = 0
        with self._lock:
            for (c, norm), e in self._entries.items():
                if not e["sure"]:
                    continue
                d = re.sub(r"\D", "", norm)
                if (c == "account" and 16 <= len(d) <= 19 and luhn_ok(d) and order_like(d) and not bin_ok(d)) or \
                   (c == "idcard" and len(d) == 15 and not region_ok(d)):
                    e["sure"] = False
                    n += 1
            self._migrations.add("numbers_v11")
        return n

    def known_names(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for (c, n), e in self._entries.items():
            if c != "date" and len(n) >= 2 and e["sure"] and n not in self._allow:
                out[n] = c
        for c, m in self._names.items():
            for n in m:
                if n not in self._allow:
                    out[n] = c
        return out

    def names(self) -> dict[str, list[str]]:
        return {c: sorted(m.values()) for c, m in self._names.items()}

    def add_names(self, category: str, names: Iterable[str]) -> int:
        with self._lock:
            m = self._names.setdefault(category, {})
            added = 0
            for x in names:
                x = (x or "").strip()
                n = normalize(x)
                if len(n) < 2:
                    continue
                self._allow.pop(n, None)      # 明確加入名單的詞不再算白名單
                if n not in m:
                    m[n] = x
                    added += 1
            return added

    def remove_name(self, category: str, name: str) -> None:
        """從名單裡刪掉；自動學會的也降成「拿不準」——以後不再到處換，但舊代號照樣能還原。"""
        with self._lock:
            n = normalize(name)
            self._names.get(category, {}).pop(n, None)
            e = self._entries.get((category, n))
            if e is not None:
                e["sure"] = False

    def learned_names(self) -> dict[str, list[str]]:
        """自動學會的（表頭整列、標籤等認出來的）、以後到處都換的詞；不含用戶自己加的名單和白名單。"""
        out: dict[str, list[str]] = {}
        for (c, n), e in self._entries.items():
            if (c != "date" and len(n) >= 2 and e["sure"] and n not in self._allow
                    and n not in self._names.get(c, {})):
                out.setdefault(c, []).append(e["display"])
        return {c: sorted(xs) for c, xs in out.items()}

    def allowlist(self) -> set[str]:
        return set(self._allow)

    def allow_display(self) -> list[str]:
        return sorted(self._allow.values())

    def add_allow(self, word: str) -> None:
        with self._lock:
            w = word.strip()
            if w:
                n = normalize(w)
                self._allow[n] = w
                for m in self._names.values():
                    m.pop(n, None)

    def remove_allow(self, word: str) -> None:
        with self._lock:
            self._allow.pop(normalize(word), None)

    # ---------- 備份 ----------
    def export_backup(self, dest: Path, password: str) -> None:
        if not password:
            raise ValueError("備份必須設密碼")
        salt = os.urandom(16)
        payload = json.dumps(self._to_json(), ensure_ascii=False).encode("utf-8")
        Path(dest).write_bytes(_BAK_MAGIC + salt + aes_gcm_encrypt(pbkdf2_sha256(password, salt), payload))

    @staticmethod
    def _read_copy(src: Path, password: str) -> dict:
        other = Vault(src)
        try:
            other._read(src, password or None)
        except VaultLocked:
            raise WrongPassword() from None
        except (ValueError, KeyError):
            raise ValueError("這份副本打不開：它只能在做它的那台電腦、那個 Windows 賬號下打開，或者文件壞了。"
                             "換電腦請用「導出備份」做的 .bak 文件") from None
        return other._to_json()

    def import_backup(self, src: Path, password: str, mode: str = "merge") -> list[tuple[str, str, str, str]]:
        """合併備份。mode="merge"：有衝突（同一編號是不同的人/公司）就什麼都不改，拋 BackupConflict；
        mode="replace"：以備份為準，本機衝突的條目換新編號，返回 [(類別, 原文, 舊代號, 新代號)]。"""
        raw = Path(src).read_bytes()
        if raw[:4] == _MAGIC:                       # 「另存一份」的本機加密副本
            d = self._read_copy(Path(src), password)
        elif raw[:4] != _BAK_MAGIC:
            raise ValueError("不是 AI 脫敏助手的備份文件")
        else:
            try:
                d = json.loads(aes_gcm_decrypt(pbkdf2_sha256(password, raw[4:20]), raw[20:]).decode("utf-8"))
            except ValueError:
                raise WrongPassword() from None
        bak = sorted(d.get("entries", []), key=lambda x: (x["cat"], x["num"]))
        with self._lock:
            conflicts = []
            for e in bak:
                c, n, num = e["cat"], e["norm"], e["num"]
                local = self._entries.get((c, n))
                other = self._by_num.get((c, num))
                if (local is not None and local["num"] != num) or (other is not None and other is not local):
                    conflicts.append((c, e["display"], format_code(c, num),
                                      format_code(c, local["num"]) if local else (other or {}).get("display", "")))
            if conflicts and mode != "replace":
                raise BackupConflict(conflicts)
            changed: list[tuple[str, str, str, str]] = []
            old_abbr = [(c, num, a["display"]) for (c, num), a in self._abbr.items()]
            old_num_norm = {(c, e["num"]): n for (c, n), e in self._entries.items()}
            if mode == "replace" and conflicts:
                old = [(c, n, e) for (c, n), e in self._entries.items()]
                self._entries.clear()
                self._by_num.clear()
                for e in bak:
                    self._put(e["cat"], e["norm"], e["display"], e["num"], e.get("sure", True), e.get("number", False))
                self._next = {}
                for (c, _n) in self._entries:
                    self._next[c] = max(self._next.get(c, 1), max(num for (cc, num) in self._by_num if cc == c) + 1)
                for c, n, e in old:                     # 本機有、備份沒有的：編號沒被佔就保留，佔了就換新的
                    if (c, n) in self._entries:
                        continue
                    if (c, e["num"]) in self._by_num:
                        new = self._num_for(c, e["display"], e["sure"])
                        changed.append((c, e["display"], format_code(c, e["num"]), format_code(c, new)))
                    else:
                        self._put(c, n, e["display"], e["num"], e["sure"], e.get("number", False))
                        self._next[c] = max(self._next.get(c, 1), e["num"] + 1)
                self._abbr.clear(); self._abbr_norm.clear()
                for a in d.get("abbr", []):
                    self._put_abbr(a["cat"], a["num"], a["display"])
                for c, num, disp in old_abbr:           # 本機的簡稱跟著全稱的新編號走
                    pe = self._entries.get((c, old_num_norm.get((c, num), "")))
                    if pe is not None:
                        self._put_abbr(c, pe["num"], disp)
            else:
                for e in bak:
                    c, n, num = e["cat"], e["norm"], e["num"]
                    if (c, n) not in self._entries:
                        self._put(c, n, e["display"], num, e.get("sure", True), e.get("number", False))
                        self._next[c] = max(self._next.get(c, 1), num + 1)
                for a in d.get("abbr", []):
                    self._put_abbr(a["cat"], a["num"], a["display"])
            for c, xs in d.get("names", {}).items():
                self.add_names(c, xs)
            for w in d.get("allow", []):
                self.add_allow(w)
        return changed
