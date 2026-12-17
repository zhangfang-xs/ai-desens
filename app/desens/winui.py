"""Windows 小界面：剪貼板讀寫、右下角小提示、打開/保存文件對話框。全部 ctypes，不需要編譯的東西。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import threading
import time

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_g32 = ctypes.WinDLL("gdi32", use_last_error=True)

CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

_u32.OpenClipboard.argtypes = [wt.HWND]
_u32.GetClipboardData.restype = wt.HANDLE
_u32.GetClipboardData.argtypes = [wt.UINT]
_u32.SetClipboardData.restype = wt.HANDLE
_u32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
_u32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
_k32.GlobalLock.restype = ctypes.c_void_p
_k32.GlobalLock.argtypes = [wt.HGLOBAL]
_k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
_k32.GlobalAlloc.restype = wt.HGLOBAL
_k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
_k32.GlobalFree.argtypes = [wt.HGLOBAL]
_u32.CreateWindowExW.restype = wt.HWND
_u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
_u32.SendMessageW.restype = ctypes.c_ssize_t
_u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_u32.SetTimer.restype = ctypes.c_size_t
_u32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
_u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
_u32.DestroyWindow.argtypes = [wt.HWND]
_u32.SetForegroundWindow.argtypes = [wt.HWND]
_u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
_u32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
_u32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
_u32.UpdateWindow.argtypes = [wt.HWND]
_u32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
_u32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
_g32.CreateFontW.restype = wt.HFONT
_g32.DeleteObject.argtypes = [wt.HGDIOBJ]


class ClipboardBusy(Exception):
    """剪貼板被別的程序打開著。"""


def _open_clipboard() -> None:
    for _ in range(10):
        if _u32.OpenClipboard(None):
            return
        time.sleep(0.1)
    raise ClipboardBusy()


def get_text() -> str | None:
    """剪貼板裡的文字；不是文字（圖片、文件）返回 None。"""
    _open_clipboard()
    try:
        if not _u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        h = _u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = _k32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            _k32.GlobalUnlock(h)
    finally:
        _u32.CloseClipboard()


def set_text(text: str) -> None:
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    h = _k32.GlobalAlloc(_GMEM_MOVEABLE, size)
    if not h:
        raise OSError("內存不夠")
    p = _k32.GlobalLock(h)
    ctypes.memmove(p, data, size)
    _k32.GlobalUnlock(h)
    try:
        _open_clipboard()
    except ClipboardBusy:
        _k32.GlobalFree(h)
        raise
    try:
        _u32.EmptyClipboard()
        if not _u32.SetClipboardData(CF_UNICODETEXT, h):
            _k32.GlobalFree(h)
            raise OSError("寫剪貼板失敗")
    finally:
        _u32.CloseClipboard()


# ---------- 右下角小提示 ----------
_WS_POPUP, _WS_BORDER = 0x80000000, 0x00800000
_SS_CENTER, _SS_CENTERIMAGE = 0x0001, 0x0200
_WS_EX_TOPMOST, _WS_EX_TOOLWINDOW, _WS_EX_NOACTIVATE = 0x00000008, 0x00000080, 0x08000000
_SW_SHOWNOACTIVATE, _WM_SETFONT, _WM_TIMER = 4, 0x0030, 0x0113


def _scale() -> float:
    try:
        _u32.SetProcessDPIAware()
        return _u32.GetDpiForSystem() / 96
    except (AttributeError, OSError):
        return 1.0


def toast(text: str, ms: int = 2000) -> int:
    """右下角彈一個置頂、不搶焦點的小提示，ms 毫秒後自己消失（期間阻塞）。返回窗口句柄；自動化測試時不彈。"""
    if os.environ.get("DESENS_NO_OPEN"):
        return 0
    k = _scale()
    w = int((max(len(text), 8) * 17 + 48) * k)
    h = int(56 * k)
    area = wt.RECT()
    _u32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)          # SPI_GETWORKAREA：不壓住任務欄
    x, y = area.right - w - int(16 * k), area.bottom - h - int(16 * k)
    hwnd = _u32.CreateWindowExW(_WS_EX_TOPMOST | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE, "STATIC", text,
                                _WS_POPUP | _WS_BORDER | _SS_CENTER | _SS_CENTERIMAGE, x, y, w, h,
                                None, None, None, None)
    if not hwnd:
        return 0
    font = _g32.CreateFontW(-int(17 * k), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
    if font:
        _u32.SendMessageW(hwnd, _WM_SETFONT, font, 1)
    _u32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
    _u32.UpdateWindow(hwnd)
    _u32.SetTimer(hwnd, 1, ms, None)
    msg = wt.MSG()
    try:
        while _u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == _WM_TIMER and msg.hWnd == hwnd:
                break
            _u32.TranslateMessage(ctypes.byref(msg))
            _u32.DispatchMessageW(ctypes.byref(msg))
    finally:
        _u32.KillTimer(hwnd, 1)
        _u32.DestroyWindow(hwnd)
        if font:
            _g32.DeleteObject(font)
    return hwnd


# ---------- 打開 / 保存文件對話框 ----------
class _OFN(ctypes.Structure):
    _fields_ = [("lStructSize", wt.DWORD), ("hwndOwner", wt.HWND), ("hInstance", wt.HINSTANCE),
                ("lpstrFilter", wt.LPCWSTR), ("lpstrCustomFilter", wt.LPWSTR), ("nMaxCustFilter", wt.DWORD),
                ("nFilterIndex", wt.DWORD), ("lpstrFile", wt.LPWSTR), ("nMaxFile", wt.DWORD),
                ("lpstrFileTitle", wt.LPWSTR), ("nMaxFileTitle", wt.DWORD), ("lpstrInitialDir", wt.LPCWSTR),
                ("lpstrTitle", wt.LPCWSTR), ("Flags", wt.DWORD), ("nFileOffset", wt.WORD),
                ("nFileExtension", wt.WORD), ("lpstrDefExt", wt.LPCWSTR), ("lCustData", wt.LPARAM),
                ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wt.LPCWSTR), ("pvReserved", ctypes.c_void_p),
                ("dwReserved", wt.DWORD), ("FlagsEx", wt.DWORD)]


_OFN_OVERWRITEPROMPT, _OFN_NOCHANGEDIR, _OFN_PATHMUSTEXIST = 0x2, 0x8, 0x800
_OFN_FILEMUSTEXIST, _OFN_EXPLORER, _OFN_DONTADDTORECENT = 0x1000, 0x80000, 0x2000000
_WS_EX_TOPMOST_ONLY = 0x00000008


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


_u32.MonitorFromPoint.restype = wt.HMONITOR
_u32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
_u32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(_MONITORINFO)]


def _cursor_work_area() -> tuple[int, int, int, int]:
    """鼠標所在屏幕的工作區（不含任務欄）：用戶剛在瀏覽器裡點了「選擇…」，鼠標就在那塊屏幕上。"""
    pt = wt.POINT()
    _u32.GetCursorPos(ctypes.byref(pt))
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if not _u32.GetMonitorInfoW(_u32.MonitorFromPoint(pt, 2), ctypes.byref(mi)):    # MONITOR_DEFAULTTONEAREST
        return 0, 0, _u32.GetSystemMetrics(0), _u32.GetSystemMetrics(1)
    w = mi.rcWork
    return w.left, w.top, w.right - w.left, w.bottom - w.top


_u32.FindWindowW.restype = wt.HWND
_u32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
_u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
_u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]


def _center_when_shown(title: str, area: tuple[int, int, int, int], wait: float = 10) -> None:
    """對話框會記住上次的位置（可能在另一塊屏幕或角落）：出來以後挪到鼠標所在屏幕的正中間。
    它剛出來的一兩秒裡自己還會再定一次位置，所以在這段時間裡一直看著，被挪回去就再挪。"""
    end, settle = time.time() + wait, None
    x, y, aw, ah = area
    while time.time() < end:
        h = _u32.FindWindowW("#32770", title)
        if not h:
            if settle:                                # 已經關掉了
                return
            time.sleep(0.05)
            continue
        settle = settle or time.time() + 2.5
        r = wt.RECT()
        _u32.GetWindowRect(h, ctypes.byref(r))
        w, hh = r.right - r.left, r.bottom - r.top
        tx, ty = x + max(0, (aw - w) // 2), y + max(0, (ah - hh) // 2)
        if (r.left, r.top) != (tx, ty):
            _u32.SetWindowPos(h, None, tx, ty, 0, 0, 0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE
        if time.time() > settle:
            return
        time.sleep(0.1)


def pick_file(save: bool, title: str, filters: list[tuple[str, str]], default_name: str = "") -> str:
    """彈 Windows 的打開/保存文件對話框，返回選好的完整路徑；取消返回 ""。
    用一個置頂的隱藏小窗口當主窗口，讓對話框出現在瀏覽器上面。"""
    cd = ctypes.WinDLL("comdlg32")
    ole = ctypes.WinDLL("ole32")
    hr = ole.CoInitializeEx(None, 0x2)              # 對話框要 STA；服務的請求線程是新開的，沒初始化過 COM
    area = _cursor_work_area()
    owner = _u32.CreateWindowExW(_WS_EX_TOPMOST_ONLY | _WS_EX_TOOLWINDOW, "STATIC", "AI 脫敏助手", _WS_POPUP,
                                 area[0], area[1], 0, 0, None, None, None, None)
    threading.Thread(target=_center_when_shown, args=(title, area), daemon=True).start()
    buf = ctypes.create_unicode_buffer(default_name, 4096)
    flt = "".join(f"{name}\0{pat}\0" for name, pat in filters + [("所有文件", "*.*")]) + "\0"
    ext = next((p.split(";")[0].lstrip("*.") for _, p in filters if p.startswith("*.") and "*" not in p[2:]), None)
    ofn = _OFN()
    ofn.lStructSize = ctypes.sizeof(_OFN)
    ofn.hwndOwner = owner
    ofn.lpstrFilter = flt
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wt.LPWSTR)
    ofn.nMaxFile = len(buf)
    ofn.lpstrTitle = title
    ofn.lpstrDefExt = ext
    ofn.Flags = _OFN_EXPLORER | _OFN_NOCHANGEDIR | _OFN_PATHMUSTEXIST | _OFN_DONTADDTORECENT | (
        _OFN_OVERWRITEPROMPT if save else _OFN_FILEMUSTEXIST)
    try:
        if owner:
            _u32.SetForegroundWindow(owner)
        fn = cd.GetSaveFileNameW if save else cd.GetOpenFileNameW
        ok = fn(ctypes.byref(ofn))
        return buf.value if ok else ""
    finally:
        if owner:
            _u32.DestroyWindow(owner)
        if hr in (0, 1):                             # S_OK / S_FALSE 才要配對 CoUninitialize
            ole.CoUninitialize()
