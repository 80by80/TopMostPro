"""托盘图标：纯 ctypes 实现（Shell_NotifyIcon），不依赖 Pillow / pystray。

这样打包出来的 EXE 不用带 Pillow（十几 MB），体积能小一截。
图标直接用构建时随包附带的 app.ico。
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import wintypes

from config import VERSION

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

WM_APP = 0x8000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_SETICON = 0x0080

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_INFO = 0x1
IMAGE_ICON = 1
LR_LOADFROMFILE, LR_DEFAULTSIZE = 0x10, 0x40
IDI_APPLICATION = 32512

MF_STRING, MF_CHECKED, MF_SEPARATOR = 0x0, 0x8, 0x800
TPM_RETURNCMD, TPM_RIGHTBUTTON, TPM_NONOTIFY = 0x100, 0x2, 0x80
HWND_MESSAGE = wintypes.HWND(-3)
ICON_SMALL, ICON_BIG = 0, 1

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256),
                ("uTimeout", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD)]


user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT,
                               wintypes.UINT, wintypes.LPCWSTR]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                  wintypes.LPVOID]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR,
                              wintypes.UINT, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                wintypes.WPARAM, wintypes.LPARAM]
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                wintypes.WPARAM, wintypes.LPARAM]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD,
                                      ctypes.POINTER(NOTIFYICONDATAW)]


def show_msg_id() -> int:
    """与 winapi.show_msg_id() 同名的系统消息，第二个实例广播它唤出主窗。"""
    try:
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        return int(user32.RegisterWindowMessageW("TopMostPro.ShowMain.v1"))
    except Exception:
        return 0


def icon_path(gray: bool = False) -> str:
    """图标位置：打包后从临时解包目录取，源码运行取脚本目录。

    gray=True 取灰色版（没有置顶任务时用）。
    """
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    name = "app_gray.ico" if gray else "app.ico"
    p = os.path.join(base, name)
    if not os.path.exists(p) and gray:
        p = os.path.join(base, "app.ico")
    return p if os.path.exists(p) else ""


def load_icon(path: str = "", big: bool = False) -> int:
    if path:
        # 托盘要的是「小图标」尺寸（SM_CXSMICON，225% DPI 下就是 36px）。
        # 之前用 LR_DEFAULTSIZE 拿到的是「大图标」尺寸，交给托盘后会被缩放出
        # 一圈内边距，看起来就比旁边微信、QQ 的图标小一号。
        if not big:
            cx = int(user32.GetSystemMetrics(49)) or 16      # SM_CXSMICON
            cy = int(user32.GetSystemMetrics(50)) or 16      # SM_CYSMICON
            h = user32.LoadImageW(None, path, IMAGE_ICON, cx, cy,
                                  LR_LOADFROMFILE)
            if h:
                return int(h)
        h = user32.LoadImageW(None, path, IMAGE_ICON, 0, 0,
                              LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if h:
            return int(h)
    return int(user32.LoadIconW(None, wintypes.LPCWSTR(IDI_APPLICATION)))


class _Notifier:
    """只为了兼容 ui.py 里的 tray.icon.notify(...) 调用。"""

    def __init__(self, tray: "Tray") -> None:
        self._tray = tray

    def notify(self, text: str, title: str = "") -> None:
        self._tray.balloon(title, text)


class Tray:
    """任务栏托盘图标 + 右键菜单。"""

    def __init__(self, app) -> None:
        self.app = app
        self.icon = None            # ui.py 用 `is None` 判断托盘是否可用
        self._thread: threading.Thread | None = None
        self._hwnd = 0
        self._ready = threading.Event()
        self._proc = None           # 必须持有 WNDPROC 引用，否则回调被回收
        self._hicon = 0
        self._show_msg = 0
        self._active = True         # True = 彩色（有置顶任务），False = 灰色
        self._mid = 0
        self._menu_ids = {"show": 1, "top": 2, "clear": 3, "auto": 4,
                          "alpha": 6, "quit": 5}

    # ---------- 对外接口 ----------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def refresh(self) -> None:
        """菜单是每次弹出时现建的，这里不用做事。"""

    def set_active(self, active: bool) -> None:
        """有置顶任务显示彩色图标，没有则显示灰色图标。"""
        active = bool(active)
        if active == self._active:
            return
        self._active = active
        self._apply_icon()

    def _apply_icon(self) -> None:
        if not self._hwnd:
            return
        h = load_icon(icon_path(gray=not self._active))
        if not h:
            return
        self._hicon = h
        nid = self._nid()
        nid.uFlags = NIF_ICON
        try:
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def stop(self) -> None:
        if self._hwnd:
            try:
                user32.PostMessageW(wintypes.HWND(self._hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass
        self.icon = None

    # ---------- 内部 ----------
    def balloon(self, title: str, text: str) -> None:
        if not self._hwnd:
            return
        nid = self._nid()
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = (title or "窗口置顶助手")[:62]
        nid.szInfo = (text or "")[:254]
        nid.dwInfoFlags = NIIF_INFO
        nid.uTimeout = 4000
        try:
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def _nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = wintypes.HWND(self._hwnd)
        nid.uID = 1
        nid.hIcon = wintypes.HICON(self._hicon)
        nid.uCallbackMessage = WM_APP + 1
        return nid

    def _run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = "TopMostProTrayWnd"

        def wndproc(hwnd, msg, wp, lp):
            try:
                if self._show_msg and msg == self._show_msg:
                    # 第二个实例在广播“把主窗叫出来”
                    self.app.ui_call(self.app.show_window)
                    return 0
                if msg == WM_APP + 1:
                    ev = int(lp) & 0xFFFF
                    if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                        self.app.ui_call(self.app.show_window)
                    elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                        self._popup(hwnd)
                    return 0
                if msg == WM_CLOSE:
                    nid = self._nid()
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(wndproc)
        self._show_msg = show_msg_id()
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = cls
        try:
            user32.RegisterClassW(ctypes.byref(wc))
        except Exception:
            pass

        # 用「不进任务栏的顶层窗口」而不是 HWND_MESSAGE：
        # 消息窗收不到 HWND_BROADCAST，第二个实例就没法把主窗叫出来
        hwnd = user32.CreateWindowExW(0x00000080, cls, "TopMostProTray",
                                      0x80000000, -3000, -3000, 0, 0,
                                      None, None, hinst, None)
        if not hwnd:
            return
        self._hwnd = int(hwnd)
        self._hicon = load_icon(icon_path(gray=not self._active))

        nid = self._nid()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.szTip = f"窗口置顶助手 v{VERSION}"
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            return
        self.icon = _Notifier(self)
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _popup(self, hwnd) -> None:
        menu = user32.CreatePopupMenu()
        ids = self._menu_ids
        user32.AppendMenuW(menu, MF_STRING, ids["show"], "显示主窗口")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ids["top"], "置顶当前窗口")
        user32.AppendMenuW(menu, MF_STRING, ids["clear"], "取消全部置顶")
        user32.AppendMenuW(menu, MF_STRING, ids["alpha"], "还原所有窗口透明度")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        flag = MF_STRING | (MF_CHECKED if self.app.config.autostart_enabled() else 0)
        user32.AppendMenuW(menu, flag, ids["auto"], "开机自启")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ids["quit"], "退出")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON
                                    | TPM_NONOTIFY, pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)

        if cmd == ids["show"]:
            self.app.ui_call(self.app.show_window)
        elif cmd == ids["top"]:
            self.app.ui_call(self.app.toggle_foreground)
        elif cmd == ids["clear"]:
            self.app.ui_call(self.app.clear_all)
        elif cmd == ids["alpha"]:
            self.app.ui_call(self.app.restore_alphas)
        elif cmd == ids["auto"]:
            self.app.ui_call(self.app.toggle_autostart_from_tray)
        elif cmd == ids["quit"]:
            self.app.ui_call(self.app.quit)