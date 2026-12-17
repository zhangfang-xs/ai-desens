"""安裝 / 卸載：只寫當前用戶的註冊表和快捷方式，不需要管理員權限。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import uuid
import winreg
from pathlib import Path

from . import __version__, hotkeys
from .paths import app_data_dir, synced_folder_name
from . import settings as settings_mod

MASK_VERB, RESTORE_VERB = "AIDesens.Mask", "AIDesens.Restore"
MASK_NAME, RESTORE_NAME, UI_NAME = "脫敏給 AI", "還原（AI 脫敏助手）", "AI 脫敏助手"
_ICON_MASK = r"%SystemRoot%\System32\imageres.dll,-5360"
_ICON_RESTORE = r"%SystemRoot%\System32\imageres.dll,-5313"
_ICON_UI = r"%SystemRoot%\System32\imageres.dll,-1028"
_FOLDERS = {"desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "sendto": "8983036C-27C0-404B-8F08-102D10DCFD74",
            "programs": "A77F5D77-2E2B-44C3-A6A2-ABA601054A51"}
START_FOLDER = "AI 脫敏助手"                      # 開始菜單裡的文件夾（快捷鍵只對開始菜單和桌面上的快捷方式有效）
CLIP_MASK_NAME, CLIP_RESTORE_NAME = "剪貼板脫敏", "剪貼板還原"


# ---------- COM 小工具（不依賴 pywin32 / PowerShell） ----------
class _GUID(ctypes.Structure):
    _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, s: str):
        super().__init__()
        u = uuid.UUID(s)
        self.a, self.b, self.c = u.fields[0], u.fields[1], u.fields[2]
        self.d[:] = u.bytes[8:]


def _vcall(obj, idx, restype, *argtypes):
    vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vt[idx])


def _check(hr: int, what: str) -> None:
    if hr != 0:
        raise OSError(f"{what} 失敗：0x{hr & 0xFFFFFFFF:08X}")


def _shell_link():
    ole = ctypes.windll.ole32
    ole.CoInitialize(None)
    psl = ctypes.c_void_p()
    _check(ole.CoCreateInstance(ctypes.byref(_GUID("00021401-0000-0000-C000-000000000046")), None, 1,
                                ctypes.byref(_GUID("000214F9-0000-0000-C000-000000000046")), ctypes.byref(psl)),
           "創建快捷方式對象")
    ppf = ctypes.c_void_p()
    _check(_vcall(psl, 0, ctypes.HRESULT, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
        psl, ctypes.byref(_GUID("0000010B-0000-0000-C000-000000000046")), ctypes.byref(ppf)), "取得 IPersistFile")
    return psl, ppf


def _release(*objs) -> None:
    for o in objs:
        _vcall(o, 2, wt.ULONG)(o)


def make_shortcut(path: Path, target: str, args: str, icon: str = "", workdir: str = "", desc: str = "",
                  hotkey: int = 0) -> None:
    psl, ppf = _shell_link()
    try:
        if hotkey:
            _check(_vcall(psl, 13, ctypes.HRESULT, wt.WORD)(psl, hotkey), "SetHotkey")
        _check(_vcall(psl, 20, ctypes.HRESULT, wt.LPCWSTR)(psl, target), "SetPath")
        _check(_vcall(psl, 11, ctypes.HRESULT, wt.LPCWSTR)(psl, args), "SetArguments")
        if workdir:
            _vcall(psl, 9, ctypes.HRESULT, wt.LPCWSTR)(psl, workdir)
        if desc:
            _vcall(psl, 7, ctypes.HRESULT, wt.LPCWSTR)(psl, desc)
        if icon:
            file, _, idx = os.path.expandvars(icon).rpartition(",")
            _vcall(psl, 17, ctypes.HRESULT, wt.LPCWSTR, ctypes.c_int)(psl, file, int(idx))
        _check(_vcall(ppf, 6, ctypes.HRESULT, wt.LPCWSTR, wt.BOOL)(ppf, str(path), True), "保存快捷方式")
    finally:
        _release(ppf, psl)


def read_shortcut(path: Path) -> tuple[str, str]:
    psl, ppf = _shell_link()
    try:
        _check(_vcall(ppf, 5, ctypes.HRESULT, wt.LPCWSTR, wt.DWORD)(ppf, str(path), 0), "讀取快捷方式")
        buf = ctypes.create_unicode_buffer(1024)
        _check(_vcall(psl, 3, ctypes.HRESULT, wt.LPWSTR, ctypes.c_int, ctypes.c_void_p, wt.DWORD)(psl, buf, 1024, None, 0),
               "GetPath")
        args = ctypes.create_unicode_buffer(1024)
        _check(_vcall(psl, 10, ctypes.HRESULT, wt.LPWSTR, ctypes.c_int)(psl, args, 1024), "GetArguments")
        return buf.value, args.value
    finally:
        _release(ppf, psl)


def read_hotkey(path: Path) -> int:
    psl, ppf = _shell_link()
    try:
        _check(_vcall(ppf, 5, ctypes.HRESULT, wt.LPCWSTR, wt.DWORD)(ppf, str(path), 0), "讀取快捷方式")
        w = wt.WORD()
        _check(_vcall(psl, 12, ctypes.HRESULT, ctypes.POINTER(wt.WORD))(psl, ctypes.byref(w)), "GetHotkey")
        return w.value
    finally:
        _release(ppf, psl)


def known_folder(name: str) -> Path:
    p = ctypes.c_wchar_p()
    _check(ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(_GUID(_FOLDERS[name])), 0, None, ctypes.byref(p)),
           "取得系統文件夾")
    try:
        return Path(p.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(p)


# ---------- 註冊表 ----------
def _set(path: str, name: str, value: str, kind=winreg.REG_SZ) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_WRITE) as k:
        winreg.SetValueEx(k, name, 0, kind, value)


def _delete_tree(root, path: str) -> None:
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _delete_tree(root, path + "\\" + sub)
        winreg.DeleteKey(root, path)
    except FileNotFoundError:
        pass


def _shortcuts(root: Path) -> list[tuple[str, str, str, bool]]:
    """(文件名, 參數, 圖標, 是否也放進「發送到」)"""
    return [(MASK_NAME, "-m desens mask", _ICON_MASK, True),
            (RESTORE_NAME, "-m desens restore", _ICON_RESTORE, True),
            (UI_NAME, "-m desens ui", _ICON_UI, False)]


def _start_shortcuts(root: Path, programs: Path, mask_key: str, restore_key: str) -> None:
    pyw = str(Path(root) / "python" / "pythonw.exe")
    folder = Path(programs) / START_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    make_shortcut(folder / f"{UI_NAME}.lnk", pyw, "-m desens ui", _ICON_UI, str(root), UI_NAME)
    for name, action, key, icon in ((CLIP_MASK_NAME, "mask", mask_key, _ICON_MASK),
                                    (CLIP_RESTORE_NAME, "restore", restore_key, _ICON_RESTORE)):
        p = folder / f"{name}.lnk"
        p.unlink(missing_ok=True)                 # 改成「不要快捷鍵」時要整個重寫，SetHotkey(0) 不清舊值
        make_shortcut(p, pyw, f"-m desens clip {action}", icon, str(root),
                      f"把剪貼板裡的文字{'脫敏' if action == 'mask' else '還原'}", hotkeys.parse(key))


def apply_hotkeys(mask_key: str, restore_key: str, programs: Path | None = None) -> bool:
    """設置裡改了快捷鍵：重寫開始菜單裡的兩個快捷方式。沒安裝過（開發時直接跑）返回 False。"""
    try:
        root = json.loads((app_data_dir() / "install.json").read_text("utf-8"))["root"]
    except (OSError, ValueError, KeyError):
        return False
    _start_shortcuts(Path(root), programs or known_folder("programs"), mask_key, restore_key)
    return True


def install(root: Path, hive_root: str = r"Software\Classes", desktop: Path | None = None,
            sendto: Path | None = None, programs: Path | None = None) -> list[str]:
    root = Path(root)
    pyw = str(root / "python" / "pythonw.exe")
    desktop = desktop or known_folder("desktop")
    sendto = sendto or known_folder("sendto")
    programs = programs or known_folder("programs")
    steps: list[str] = []
    for base in ("*", "Directory"):
        for verb, name, action, icon in ((MASK_VERB, MASK_NAME, "mask", _ICON_MASK),
                                         (RESTORE_VERB, RESTORE_NAME, "restore", _ICON_RESTORE)):
            key = rf"{hive_root}\{base}\shell\{verb}"
            _set(key, "MUIVerb", name)
            _set(key, "Icon", icon, winreg.REG_EXPAND_SZ)
            _set(key, "MultiSelectModel", "Player")
            _set(key + r"\command", "", f'"{pyw}" -m desens {action} "%1"')
    steps.append("已加右鍵菜單：「脫敏給 AI」「還原（AI 脫敏助手）」（Windows 11 在「顯示更多選項」裡）")
    for name, args, icon, also_sendto in _shortcuts(root):
        make_shortcut(desktop / f"{name}.lnk", pyw, args, icon, str(root), name)
        if also_sendto:
            make_shortcut(sendto / f"{name}.lnk", pyw, args, icon, str(root), name)
    steps.append("已在桌面放「脫敏給 AI」「還原」「AI 脫敏助手」三個圖標，「發送到」裡也放了前兩個")
    (app_data_dir() / "install.json").write_text(json.dumps({"root": str(root), "version": __version__},
                                                            ensure_ascii=False), "utf-8")
    s = settings_mod.load()
    _start_shortcuts(root, programs, s.hotkey_mask, s.hotkey_restore)
    keys = "、".join(f"{n}（{k}）" for n, k in ((CLIP_MASK_NAME, s.hotkey_mask), (CLIP_RESTORE_NAME, s.hotkey_restore)) if k)
    steps.append(f"開始菜單「{START_FOLDER}」文件夾裡放了：{keys or '剪貼板脫敏、剪貼板還原'}")
    ws = Path(s.workspace)
    ws.mkdir(parents=True, exist_ok=True)
    steps.append(f"脫敏工作區：{ws}")
    from .batch import migrate_restored, restore_root
    rr = restore_root(s)
    rr.mkdir(parents=True, exist_ok=True)
    if migrate_restored(s):
        steps.append("舊版放在工作區裡的「已還原」已經搬出來了")
    steps.append(f"還原結果放在：{rr}（工作區外面，智能體在工作區裡讀不到）")
    for where, p in (("工作區", ws), ("還原結果文件夾", rr)):
        synced = synced_folder_name(p)
        if synced:
            steps.append(f"注意：{where}在「{synced}」同步文件夾裡，真數據可能被傳到網盤，請到小窗口「設置」裡換位置。")
    return steps


def uninstall(root: Path, remove_data: bool = False, hive_root: str = r"Software\Classes",
              desktop: Path | None = None, sendto: Path | None = None, programs: Path | None = None) -> list[str]:
    desktop = desktop or known_folder("desktop")
    sendto = sendto or known_folder("sendto")
    programs = programs or known_folder("programs")
    for base in ("*", "Directory"):
        for verb in (MASK_VERB, RESTORE_VERB):
            _delete_tree(winreg.HKEY_CURRENT_USER, rf"{hive_root}\{base}\shell\{verb}")
    for name, _, _, _ in _shortcuts(Path(root)):
        for folder in (desktop, sendto):
            (folder / f"{name}.lnk").unlink(missing_ok=True)
    folder = Path(programs) / START_FOLDER
    for name in (UI_NAME, CLIP_MASK_NAME, CLIP_RESTORE_NAME):
        (folder / f"{name}.lnk").unlink(missing_ok=True)
    try:
        folder.rmdir()                            # 只刪空文件夾：用戶自己放進去的東西不動
    except OSError:
        pass
    steps = ["已刪除右鍵菜單，桌面、「發送到」和開始菜單裡的圖標"]
    data = app_data_dir()
    (data / "install.json").unlink(missing_ok=True)
    if remove_data:
        shutil.rmtree(data, ignore_errors=True)
        steps.append("已刪除代號對照表和所有設置（以前的結果再也還原不了）")
    else:
        steps.append(f"代號對照表和設置保留在 {data}（重新安裝後可繼續用）")
    steps.append("工作區和還原結果文件夾裡的文件沒有動，需要的話請自己刪除")
    return steps
