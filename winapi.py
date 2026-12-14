"""Windows API 封装层（纯 ctypes，不依赖 pywin32）。"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

try:
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:  # 极老系统没有 dwmapi
    dwmapi = None

# ---- 常量 ----
GWL_STYLE = -16
GWL_EXSTYLE = -20
GW_OWNER = 4
GA_ROOT = 2

WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000

WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000

LWA_ALPHA = 0x00000002

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
GW_HWNDPREV = 3

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001

# 鼠标低级钩子
WH_MOUSE_LL = 14
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSEWHEEL = 0x020A
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205

# 键盘低级钩子
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

# ---- 原型声明 ----
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL

user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
# 注意：这几个不声明 argtypes 的话，64 位下窗口句柄会被截成 32 位，
# 返回的 0/1 就是垃圾值（曾导致“缩放视图一律判定为最大化”）。
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.IsZoomed.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int

user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

WM_GETTEXT = 0x000D
SMTO_ABORTIFHUNG = 0x0002

user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int

user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND

user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND

user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL

user32.SetLayeredWindowAttributes.argtypes = [
    wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD
]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL

user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL

user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL

user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
]
user32.PeekMessageW.restype = wintypes.BOOL

user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]

user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL

user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

if hasattr(user32, "GetWindowLongPtrW"):
    _get_long = user32.GetWindowLongPtrW
    _set_long = user32.SetWindowLongPtrW
    _get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_long.restype = ctypes.c_longlong
    _set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_longlong]
    _set_long.restype = ctypes.c_longlong
else:  # 32 位解释器
    _get_long = user32.GetWindowLongW
    _set_long = user32.SetWindowLongW
    _get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_long.restype = ctypes.c_long
    _set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _set_long.restype = ctypes.c_long


@dataclass
class WinInfo:
    hwnd: int
    title: str
    cls: str
    pid: int
    proc: str = ""
    topmost: bool = False
    alpha: int = 255  # 当前透明度 0-255
    remembered: bool = False

    @property
    def key(self) -> tuple[int, str]:
        return (self.hwnd, self.cls)


def enable_dpi_awareness() -> None:
    """让进程按物理像素渲染，供 Tk 自绘界面时算缩放比。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def system_dpi() -> int:
    try:
        return int(ctypes.windll.user32.GetDpiForSystem())
    except Exception:
        return 96


# ---------------- 基础读写 ----------------
def get_style(hwnd: int) -> int:
    return int(_get_long(hwnd, GWL_STYLE)) & 0xFFFFFFFF


def get_exstyle(hwnd: int) -> int:
    return int(_get_long(hwnd, GWL_EXSTYLE)) & 0xFFFFFFFF


def set_exstyle(hwnd: int, value: int) -> None:
    _set_long(hwnd, GWL_EXSTYLE, value & 0xFFFFFFFF)


def get_title(hwnd: int) -> str:
    """取标题。必须用带超时的 SendMessage：别的进程可能正卡在模态循环里
    （比如拖动资源管理器窗口时），GetWindowTextW 会一直等下去，把调用它的
    鼠标钩子线程堵死，之后的鼠标事件就全丢了。"""
    if not user32.IsWindow(hwnd):
        return ""
    buf = ctypes.create_unicode_buffer(512)
    res = ctypes.c_size_t(0)
    ok = user32.SendMessageTimeoutW(hwnd, WM_GETTEXT, 512,
                                    ctypes.byref(buf), SMTO_ABORTIFHUNG,
                                    120, ctypes.byref(res))
    if not ok:
        return ""
    return buf.value


def get_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def get_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def is_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    val = ctypes.c_int(0)
    hres = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), ctypes.c_uint(DWMWA_CLOAKED),
        ctypes.byref(val), ctypes.sizeof(val)
    )
    return hres == 0 and val.value != 0


def is_topmost(hwnd: int) -> bool:
    return bool(get_exstyle(hwnd) & WS_EX_TOPMOST)


user32.GetLayeredWindowAttributes.argtypes = [
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.BYTE), ctypes.POINTER(wintypes.DWORD),
]
user32.GetLayeredWindowAttributes.restype = wintypes.BOOL


def layered_alpha(hwnd: int) -> int:
    """分层窗口的整体 alpha（0-255）；取不到时按 255（不透明）。"""
    cr = wintypes.DWORD(0)
    alpha = wintypes.BYTE(255)
    flags = wintypes.DWORD(0)
    ok = user32.GetLayeredWindowAttributes(
        wintypes.HWND(hwnd), ctypes.byref(cr), ctypes.byref(alpha),
        ctypes.byref(flags)
    )
    if ok and (flags.value & LWA_ALPHA):
        return int(alpha.value)
    return 255


def get_alpha(hwnd: int) -> int:
    """当前透明度百分比；非分层窗口即 100。"""
    if not (get_exstyle(hwnd) & WS_EX_LAYERED):
        return 100
    return max(1, layered_alpha(hwnd) * 100 // 255)


# ---------------- 不规则窗口识别 ----------------
user32.GetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE]
user32.GetWindowRgn.restype = ctypes.c_int
gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.CreateRectRgn.restype = wintypes.HANDLE
gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
gdi32.DeleteObject.restype = wintypes.BOOL


def _complex_region(hwnd: int) -> bool:
    """窗口是否带非矩形裁剪区（皮肤窗口常用）。"""
    rgn = gdi32.CreateRectRgn(0, 0, 1, 1)
    if not rgn:
        return False
    try:
        kind = user32.GetWindowRgn(wintypes.HWND(hwnd), rgn)
    finally:
        gdi32.DeleteObject(rgn)
    return kind == 3  # COMPLEXREGION


def is_irregular(hwnd: int) -> bool:
    """不规则形状窗口（桌宠 / 皮肤挂件 / 无标题栏浮层）。

    只依据窗口自身的结构判断，不看 Z 序：
      - 没有标题栏；
      - 带非矩形裁剪区；
      - 分层窗口且不接收激活（桌宠、悬浮挂件的典型特征）。
    """
    if not user32.IsWindow(hwnd) or user32.IsIconic(hwnd):
        return False
    ex = get_exstyle(hwnd)
    if (ex & WS_EX_LAYERED) and (ex & WS_EX_NOACTIVATE):
        return True
    # 企业微信、Electron/CEF 应用都是自绘标题栏 + 圆角裁剪区，但它们就是
    # 正常的大窗口，不该被当成桌宠跳过。只有“小而且怪”的才判为不规则。
    try:
        rc = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rc))
        big = (rc.right - rc.left) >= 480 and (rc.bottom - rc.top) >= 360
    except Exception:
        big = False
    if not (get_style(hwnd) & WS_CAPTION):
        return not big
    return _complex_region(hwnd) and not big


# ---------------- 置顶操作 ----------------
def set_topmost(hwnd: int, on: bool = True, activate: bool = False) -> bool:
    """置顶/取消置顶；返回是否真的生效（少数窗口会拒绝该属性）。"""
    if not user32.IsWindow(hwnd):
        return False
    flags = SWP_NOMOVE | SWP_NOSIZE
    if not activate:
        flags |= SWP_NOACTIVATE
    for _ in range(2):
        user32.SetWindowPos(
            hwnd, HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0, flags
        )
        if is_topmost(hwnd) == on:
            return True
    return False


def toggle_topmost(hwnd: int) -> bool:
    """切换置顶状态，返回切换后的状态。"""
    if not user32.IsWindow(hwnd):
        return False
    new_state = not is_topmost(hwnd)
    set_topmost(hwnd, new_state)
    return new_state


def raise_topmost(hwnd: int) -> bool:
    """把已是置顶的窗口再顶到置顶组最前（不移动、不激活）。"""
    if not user32.IsWindow(hwnd):
        return False
    return bool(user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE))


def set_alpha(hwnd: int, percent: int) -> bool:
    """把窗口设为半透明，percent=100 表示不透明（即取消分层属性）。"""
    if not user32.IsWindow(hwnd):
        return False
    ex = get_exstyle(hwnd)
    if percent >= 100:
        if ex & WS_EX_LAYERED:
            set_exstyle(hwnd, ex & ~WS_EX_LAYERED)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER
                                | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        return True
    if not (ex & WS_EX_LAYERED):
        set_exstyle(hwnd, ex | WS_EX_LAYERED)
    value = max(20, min(100, percent)) * 255 // 100
    return bool(user32.SetLayeredWindowAttributes(hwnd, 0, value, LWA_ALPHA))


def clear_all_topmost() -> int:
    """清除所有窗口的置顶属性，返回处理数量。"""
    count = 0
    for hwnd in list_windows(include_hidden=True):
        if is_topmost(hwnd):
            if set_topmost(hwnd, False):
                count += 1
    return count


# ---------------- 枚举 ----------------
def list_windows(include_hidden: bool = False, include_tool: bool = False) -> list[int]:
    result: list[int] = []

    def _cb(hwnd, _lparam):
        if not include_hidden:
            if not user32.IsWindowVisible(hwnd):
                return True
            if is_cloaked(hwnd):
                return True
        style = get_style(hwnd)
        ex = get_exstyle(hwnd)
        if not include_tool and (ex & WS_EX_TOOLWINDOW) and not (ex & WS_EX_APPWINDOW):
            return True
        if not include_hidden and not (style & WS_CAPTION or style & WS_SYSMENU
                                       or ex & WS_EX_APPWINDOW):
            return True
        result.append(int(hwnd))
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return result


def proc_name(pid: int) -> str:
    """取进程可执行文件名（纯 ctypes，不依赖 psutil，省掉一个第三方库）。"""
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return "?"
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return "?"
        return buf.value.rsplit("\\", 1)[-1] or "?"
    finally:
        kernel32.CloseHandle(h)


def snapshot(exclude_pids: set[int] | None = None) -> list[WinInfo]:
    """抓取当前所有可管理的顶层窗口。"""
    exclude_pids = exclude_pids or set()
    cache: dict[int, str] = {}
    out: list[WinInfo] = []
    for hwnd in list_windows():
        pid = get_pid(hwnd)
        if pid in exclude_pids:
            continue
        if pid not in cache:
            cache[pid] = proc_name(pid)
        proc = cache[pid]
        title = get_title(hwnd)
        if not title:
            # 有些程序的主窗口标题是空的（Foxmail 的 TFoxMainFrm 就是），
            # 以前直接跳过，结果它被置顶后既进不了砖块列表、也画不出色条。
            # 用进程名兜底显示，其余过滤条件 list_windows 已经做过了。
            title = proc.rsplit(".", 1)[0] if proc and proc != "?" else get_class(hwnd)
        if not title:
            continue
        out.append(
            WinInfo(
                hwnd=hwnd,
                title=title,
                cls=get_class(hwnd),
                pid=pid,
                proc=proc,
                topmost=is_topmost(hwnd),
                alpha=get_alpha(hwnd),
            )
        )
    return out


def foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0)


user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL

user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND

user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL


def window_from_point(x: int, y: int) -> int:
    pt = wintypes.POINT(x, y)
    return int(user32.WindowFromPoint(pt) or 0)


user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def is_key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def get_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return (int(r.left), int(r.top), int(r.right), int(r.bottom))


def get_frame_rect(hwnd: int) -> tuple[int, int, int, int]:
    """优先返回 DWM 的可视边框（不含投影留白），失败则退回 GetWindowRect。"""
    if dwmapi is not None:
        r = wintypes.RECT()
        DWMWA_EXTENDED_FRAME_BOUNDS = 9
        hres = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), ctypes.c_uint(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(r), ctypes.sizeof(r)
        )
        if hres == 0 and r.right > r.left and r.bottom > r.top:
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    return get_rect(hwnd)


def root_window(hwnd: int) -> int:
    """把子窗口句柄换算成顶层窗口句柄。"""
    got = user32.GetAncestor(hwnd, GA_ROOT)
    return int(got or hwnd)


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def work_area(hwnd: int) -> tuple[int, int, int, int]:
    """窗口所在显示器的可用区域（不含任务栏）。取不到就退回主屏。"""
    try:
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE,
                                          ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        mon = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)  # NEAREST
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if mon and user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcWork
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        pass
    return (0, 0, int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))


def screen_rect(hwnd: int) -> tuple[int, int, int, int]:
    """窗口所在显示器的完整区域（含任务栏占的那块）。取不到就退回主屏。"""
    try:
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE,
                                          ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        mon = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)  # NEAREST
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if mon and user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcMonitor
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        pass
    return (0, 0, int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))


def is_fullscreen(hwnd: int, tol: int = 4) -> bool:
    """是不是全屏窗口（全屏游戏、无边框全屏播放器这类）。

    两个条件同时满足才算：① 没有标题栏（WS_CAPTION 关掉）② 可视边框正好铺满
    整个显示器。普通最大化窗口带标题栏，不会被误判。
    """
    try:
        if get_style(hwnd) & WS_CAPTION:
            return False
        l, t, r, b = get_frame_rect(hwnd)
        ml, mt, mr, mb = screen_rect(hwnd)
        return (abs(l - ml) <= tol and abs(t - mt) <= tol
                and abs(r - mr) <= tol and abs(b - mb) <= tol)
    except Exception:
        return False


def activate(hwnd: int) -> None:
    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


# ---------------- 进程间“把主窗叫出来” ----------------
SHOW_MSG_NAME = "TopMostPro.ShowMain.v1"
HWND_BROADCAST = 0xFFFF


def show_msg_id() -> int:
    """注册（并复用）系统级窗口消息，第二个实例用它广播唤出主窗。"""
    try:
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        return int(user32.RegisterWindowMessageW(SHOW_MSG_NAME))
    except Exception:
        return 0


def broadcast_show() -> None:
    mid = show_msg_id()
    if not mid:
        return
    try:
        user32.PostMessageW(HWND_BROADCAST, mid, 0, 0)
    except Exception:
        pass


TRAY_CLASS = "TopMostProTrayWnd"


def wake_running() -> bool:
    """叫醒已经在跑的实例：优先直接投递给托盘窗口，再回落广播。"""
    mid = show_msg_id()
    if not mid:
        return False
    ok = False
    try:
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        hwnd = int(user32.FindWindowW(TRAY_CLASS, None) or 0)
        if hwnd:
            ok = bool(user32.PostMessageW(hwnd, mid, 0, 0))
    except Exception:
        pass
    if not ok:
        broadcast_show()
    return ok


# ---------------- 鼠标钩子（滚轮调透明度 / 拖拽识别） ----------------
class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t

_HOOK_NAMES = {
    WM_MOUSEMOVE: "move",
    WM_LBUTTONDOWN: "down",
    WM_LBUTTONUP: "up",
    WM_MOUSEWHEEL: "wheel",
    WM_RBUTTONDOWN: "rdown",
    WM_RBUTTONUP: "rup",
}


def boost_thread() -> None:
    """把当前（钩子）线程提到最高优先级：键鼠事件要在 1 秒内回，别被别的进程挤掉。"""
    try:
        k32 = ctypes.windll.kernel32
        # 伪句柄是 64 位的 -2，先声明类型，否则会被截成 32 位
        k32.GetCurrentThread.restype = ctypes.c_void_p
        k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        k32.SetThreadPriority.restype = ctypes.c_bool
        k32.SetThreadPriority(k32.GetCurrentThread(), 2)   # THREAD_PRIORITY_HIGHEST
    except Exception:
        pass


def run_mouse_hook(handler, stop: threading.Event) -> None:
    """在当前线程跑低级鼠标钩子，直到 stop 被置位。

    handler(kind, x, y, delta) -> bool：返回 True 表示吞掉这次事件
    （只有滚轮调透明度时才吞，避免顺带把窗口内容滚动）。
    """

    def _proc(ncode, wparam, lparam):
        if ncode == 0:
            try:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                kind = _HOOK_NAMES.get(int(wparam))
                if kind is not None:
                    delta = 0
                    if kind == "wheel":
                        delta = ctypes.c_short((int(info.mouseData) >> 16) & 0xFFFF).value
                    if handler(kind, int(info.pt.x), int(info.pt.y), delta):
                        return 1
            except Exception:
                pass
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    proc = HOOKPROC(_proc)  # 必须持有引用，否则回调会被回收
    boost_thread()
    hook = user32.SetWindowsHookExW(WH_MOUSE_LL, proc, None, 0)
    if not hook:
        return
    try:
        msg = wintypes.MSG()
        while not stop.is_set():
            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                time.sleep(0.008)
    finally:
        user32.UnhookWindowsHookEx(hook)


# ---------------- 键盘钩子（热键录入用） ----------------
class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


def run_keyboard_hook(handler, stop: threading.Event) -> None:
    """handler(vk, down) -> bool：返回 True 吞掉这次按键（录入热键时用）。"""

    def _proc(ncode, wparam, lparam):
        if ncode == 0 and int(wparam) in (WM_KEYDOWN, WM_SYSKEYDOWN,
                                          WM_KEYUP, WM_SYSKEYUP):
            try:
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                down = int(wparam) in (WM_KEYDOWN, WM_SYSKEYDOWN)
                if handler(int(info.vkCode), down):
                    return 1
            except Exception:
                pass
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    proc = HOOKPROC(_proc)
    boost_thread()
    hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, proc, None, 0)
    if not hook:
        return
    try:
        msg = wintypes.MSG()
        while not stop.is_set():
            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                time.sleep(0.008)
    finally:
        user32.UnhookWindowsHookEx(hook)


# ---------------- 单实例 ----------------
def create_single_instance_mutex(name: str = "Local\\TopMostPro_SingleInstance") -> int | None:
    """返回互斥体句柄；None 表示已有实例在跑；-1 表示无法创建（直接放行）。"""
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return -1
    ERROR_ALREADY_EXISTS = 183
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)

# ---------------- DWM 缩略图（真正把别人窗口的内容按比例缩放画出来） ----------------
class _THUMBNAILPROPS(ctypes.Structure):
    _fields_ = [("dwFlags", ctypes.c_uint),
                ("rcDestination", wintypes.RECT),
                ("rcSource", wintypes.RECT),
                ("opacity", ctypes.c_ubyte),
                ("fVisible", wintypes.BOOL),
                ("fSourceClientAreaOnly", wintypes.BOOL)]


DWM_TNP_RECTDESTINATION = 0x00000001
DWM_TNP_OPACITY = 0x00000004
DWM_TNP_VISIBLE = 0x00000008
DWMWA_CLOAK = 14


def thumb_register(dest: int, src: int) -> int:
    """登记缩略图，返回句柄（0 表示失败）。"""
    if dwmapi is None:
        return 0
    h = ctypes.c_void_p()
    hr = dwmapi.DwmRegisterThumbnail(wintypes.HWND(dest), wintypes.HWND(src),
                                     ctypes.byref(h))
    return int(h.value or 0) if hr == 0 else 0


def thumb_update(h: int, left: int, top: int, right: int, bottom: int,
                 opacity: int = 255, visible: bool = True,
                 client_only: bool = False) -> bool:
    """把缩略图画到目标窗客户区的指定矩形里（自动拉伸到该矩形）。"""
    if dwmapi is None or not h:
        return False
    p = _THUMBNAILPROPS()
    p.dwFlags = DWM_TNP_RECTDESTINATION | DWM_TNP_VISIBLE | DWM_TNP_OPACITY
    if client_only:
        p.dwFlags |= 0x00000010          # DWM_TNP_SOURCECLIENTAREAONLY
        p.fSourceClientAreaOnly = True
    p.rcDestination = wintypes.RECT(int(left), int(top), int(right), int(bottom))
    p.opacity = max(0, min(255, int(opacity)))
    p.fVisible = bool(visible)
    return dwmapi.DwmUpdateThumbnailProperties(ctypes.c_void_p(h),
                                               ctypes.byref(p)) == 0


def thumb_unregister(h: int) -> None:
    if dwmapi is None or not h:
        return
    try:
        dwmapi.DwmUnregisterThumbnail(ctypes.c_void_p(h))
    except Exception:
        pass


def cloak(hwnd: int, on: bool = True) -> bool:
    """把窗口「隐形」（DWM 斗篷）：还在、还能操作，但画面上消失。"""
    if dwmapi is None or not hwnd:
        return False
    v = wintypes.BOOL(1 if on else 0)
    return dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAK,
                                        ctypes.byref(v), ctypes.sizeof(v)) == 0


def post_mouse(hwnd: int, msg: int, x: int, y: int, wparam: int = 0) -> None:
    """给目标窗口贴一条鼠标消息（客户区坐标），用于在缩放视图里点/拖/滚。"""
    lp = (int(y) & 0xFFFF) << 16 | (int(x) & 0xFFFF)
    user32.PostMessageW(wintypes.HWND(hwnd), msg, wparam, lp)


# ---------------- 逐像素透明的分层窗口（画圆角色条用） ----------------

BI_RGB = 0
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
ULW_ALPHA = 0x00000002


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", ctypes.c_uint32 * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


def make_layered(hwnd: int) -> None:
    """打开 WS_EX_LAYERED，之后可以用 layered_paint 逐像素贴图。"""
    if not hwnd:
        return
    ex = get_exstyle(hwnd)
    if not (ex & WS_EX_LAYERED):
        set_exstyle(hwnd, ex | WS_EX_LAYERED)


def layered_paint(hwnd: int, bgra: bytes, w: int, h: int, x: int, y: int,
                  opacity: int = 255) -> bool:
    """把一张预乘 alpha 的 BGRA 位图贴到分层窗口上（同时决定窗口的位置和大小）。

    opacity 是整体不透明度（0-255），和每个像素自己的 alpha 相乘，用来做呼吸灯。
    """
    if not hwnd or w <= 0 or h <= 0 or len(bgra) < w * h * 4:
        return False
    hdc_screen = user32.GetDC(None)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h            # 负数 = 自上而下
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = BI_RGB
    bits = ctypes.c_void_p()
    hbmp = gdi32.CreateDIBSection(hdc_mem, ctypes.byref(bmi), 0,
                                  ctypes.byref(bits), None, 0)
    if not hbmp:
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)
        return False
    try:
        ctypes.memmove(bits, bgra, w * h * 4)
        old = gdi32.SelectObject(hdc_mem, hbmp)
        pt_dst = wintypes.POINT(int(x), int(y))
        size = wintypes.SIZE(int(w), int(h))
        pt_src = wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, int(opacity))),
                              AC_SRC_ALPHA)
        ok = user32.UpdateLayeredWindow(wintypes.HWND(hwnd), hdc_screen,
                                        ctypes.byref(pt_dst),
                                        ctypes.byref(size), hdc_mem,
                                        ctypes.byref(pt_src), 0,
                                        ctypes.byref(blend), ULW_ALPHA)
        gdi32.SelectObject(hdc_mem, old)
        return bool(ok)
    finally:
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)


# ==================== 屏幕抓取（截屏置顶用） ====================
class _BMIH(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def virtual_screen() -> tuple[int, int, int, int]:
    """整个虚拟桌面的 (x, y, w, h)，多显示器时包含左侧/上方的负坐标。"""
    u = user32
    x = u.GetSystemMetrics(76)      # SM_XVIRTUALSCREEN
    y = u.GetSystemMetrics(77)
    w = u.GetSystemMetrics(78)
    h = u.GetSystemMetrics(79)
    if w <= 0 or h <= 0:
        w, h, x, y = u.GetSystemMetrics(0), u.GetSystemMetrics(1), 0, 0
    return x, y, w, h


def grab_screen(x: int, y: int, w: int, h: int):
    """把屏幕上一块区域抓成 BGRA 像素：返回 (宽, 高, bytes)，失败返回 None。"""
    if w <= 0 or h <= 0:
        return None
    u = ctypes.windll.user32
    g = ctypes.windll.gdi32
    u.GetDC.restype = ctypes.c_void_p
    u.GetDC.argtypes = [ctypes.c_void_p]
    u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.CreateCompatibleDC.restype = ctypes.c_void_p
    g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    g.CreateCompatibleBitmap.restype = ctypes.c_void_p
    g.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    g.SelectObject.restype = ctypes.c_void_p
    g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                         ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                         ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
    g.DeleteObject.argtypes = [ctypes.c_void_p]
    g.DeleteDC.argtypes = [ctypes.c_void_p]

    hdc = u.GetDC(None)
    if not hdc:
        return None
    mdc = g.CreateCompatibleDC(hdc)
    hbmp = g.CreateCompatibleBitmap(hdc, w, h)
    old = g.SelectObject(mdc, hbmp)
    try:
        if not g.BitBlt(mdc, 0, 0, w, h, hdc, x, y, 0x00CC0020):   # SRCCOPY
            return None
        bi = _BMIH()
        bi.biSize = ctypes.sizeof(_BMIH)
        bi.biWidth = w
        bi.biHeight = -h          # 负高度 = 自上而下
        bi.biPlanes = 1
        bi.biBitCount = 32
        bi.biCompression = 0      # BI_RGB
        buf = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_uint]
        got = g.GetDIBits(mdc, hbmp, 0, h, buf, ctypes.byref(bi), 0)
        if not got:
            return None
        return w, h, buf.raw
    finally:
        g.SelectObject(mdc, old)
        g.DeleteObject(hbmp)
        g.DeleteDC(mdc)
        u.ReleaseDC(None, hdc)


def scale_bgra(w: int, h: int, bgra: bytes, tw: int, th: int):
    """把 BGRA 像素缩放到目标尺寸（GDI StretchBlt + HALFTONE）：返回 bytes。"""
    tw, th = max(1, int(tw)), max(1, int(th))
    if tw == w and th == h:
        return bgra
    u = ctypes.windll.user32
    g = ctypes.windll.gdi32
    for fn, res, args in (
        (g.CreateCompatibleDC, ctypes.c_void_p, [ctypes.c_void_p]),
        (g.CreateDIBSection, ctypes.c_void_p,
         [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
          ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint]),
        (g.SelectObject, ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p]),
        (g.StretchBlt, ctypes.c_int,
         [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
          ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
          ctypes.c_uint32]),
        (g.SetStretchBltMode, ctypes.c_int, [ctypes.c_void_p, ctypes.c_int]),
        (g.DeleteObject, ctypes.c_int, [ctypes.c_void_p]),
        (g.DeleteDC, ctypes.c_int, [ctypes.c_void_p]),
    ):
        fn.restype = res
        fn.argtypes = args
    g.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                            ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.c_uint]

    def _mk(cnt_w, cnt_h, src=None):
        bi = _BMIH()
        bi.biSize = ctypes.sizeof(_BMIH)
        bi.biWidth = cnt_w
        bi.biHeight = -cnt_h            # 负高度 = 自上而下
        bi.biPlanes = 1
        bi.biBitCount = 32
        bits = ctypes.c_void_p()
        hb = g.CreateDIBSection(None, ctypes.byref(bi), 0,
                                ctypes.byref(bits), None, 0)
        if hb and src:
            ctypes.memmove(bits, src, cnt_w * cnt_h * 4)
        return hb, bits

    hb_s, _ = _mk(w, h, bgra)
    hb_d, bits_d = _mk(tw, th)
    if not hb_s or not hb_d:
        for b in (hb_s, hb_d):
            if b:
                g.DeleteObject(b)
        return None
    mdc_s, mdc_d = g.CreateCompatibleDC(None), g.CreateCompatibleDC(None)
    old_s, old_d = g.SelectObject(mdc_s, hb_s), g.SelectObject(mdc_d, hb_d)
    try:
        g.SetStretchBltMode(mdc_d, 4)          # HALFTONE，缩小不至于满屏锯齿
        g.StretchBlt(mdc_d, 0, 0, tw, th, mdc_s, 0, 0, w, h, 0x00CC0020)
        bi = _BMIH()
        bi.biSize = ctypes.sizeof(_BMIH)
        bi.biWidth = tw
        bi.biHeight = -th
        bi.biPlanes = 1
        bi.biBitCount = 32
        buf = ctypes.create_string_buffer(tw * th * 4)
        if not g.GetDIBits(mdc_d, hb_d, 0, th, buf, ctypes.byref(bi), 0):
            return None
        return buf.raw
    finally:
        g.SelectObject(mdc_s, old_s)
        g.SelectObject(mdc_d, old_d)
        g.DeleteObject(hb_s)
        g.DeleteObject(hb_d)
        g.DeleteDC(mdc_s)
        g.DeleteDC(mdc_d)
