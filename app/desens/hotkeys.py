"""快捷方式的快捷鍵：「Ctrl+Alt+D」這樣的文字和 IShellLink::SetHotkey 要的數字互換。"""
from __future__ import annotations

_MODS = {"shift": 0x01, "ctrl": 0x02, "alt": 0x04}
_NAMES = (("Ctrl", 0x02), ("Shift", 0x01), ("Alt", 0x04))


def _key(name: str) -> int:
    n = name.upper()
    if len(n) == 1 and ("A" <= n <= "Z" or "0" <= n <= "9"):
        return ord(n)
    if n.startswith("F") and n[1:].isdigit() and 1 <= int(n[1:]) <= 12:
        return 0x70 + int(n[1:]) - 1
    raise ValueError(f"快捷鍵「{name}」不對：最後一個鍵只能是字母、數字或 F1～F12")


def parse(text: str) -> int:
    """「Ctrl+Alt+D」→ 0x0644；空字符串＝不要快捷鍵（0）。"""
    text = (text or "").strip()
    if not text:
        return 0
    parts = [p.strip() for p in text.split("+")]
    if len(parts) < 2 or not parts[-1]:
        raise ValueError(f"快捷鍵「{text}」不對：要寫成 Ctrl+Alt+D 這樣")
    mods = 0
    for p in parts[:-1]:
        m = _MODS.get(p.lower())
        if m is None:
            raise ValueError(f"快捷鍵「{text}」不對：前面只能是 Ctrl、Alt、Shift")
        mods |= m
    vk = _key(parts[-1])
    fkey = vk >= 0x70
    if bin(mods).count("1") < 2 and not (fkey and mods & 0x06):
        raise ValueError(f"快捷鍵「{text}」不對：至少要按住兩個（比如 Ctrl+Alt），免得和別的程序衝突")
    return (mods << 8) | vk


def format(word: int) -> str:  # noqa: A001 — 和 parse 成對
    if not word:
        return ""
    mods, vk = word >> 8, word & 0xFF
    key = f"F{vk - 0x70 + 1}" if 0x70 <= vk <= 0x7B else chr(vk)
    return "+".join([n for n, m in _NAMES if mods & m] + [key])


def normalize(text: str) -> str:
    return format(parse(text))
