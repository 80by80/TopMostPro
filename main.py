"""窗口置顶助手 TopMost Pro —— 程序入口。

用法：
    TopMostPro.exe                 正常启动（显示主界面）
    TopMostPro.exe --hidden        启动后直接缩到托盘
    TopMostPro.exe --boot          开机自启（计划任务调用）：缩托盘 + 高优先级
    TopMostPro.exe --top           置顶当前前台窗口后退出（不弹界面）
    TopMostPro.exe --untop         取消当前前台窗口的置顶后退出
    TopMostPro.exe --clear         清除所有窗口置顶后退出（原版的 /D 参数）
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import winapi as W
from config import Config
from ui import App

ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000


def _enable_dpi_awareness() -> None:
    """高 DPI 屏下按物理像素渲染，避免界面被系统拉伸。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _boost_priority() -> None:
    """开机自启时抬高进程优先级：钩子线程更靠前，开机那阵子不卡掉键鼠事件。"""
    try:
        k32 = ctypes.windll.kernel32
        # 伪句柄是 64 位的 -1，不声明 argtypes/restype 会被截成 32 位而设置失败
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.SetPriorityClass.restype = ctypes.c_bool
        k32.SetPriorityClass(k32.GetCurrentProcess(),
                             ABOVE_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass


def _args() -> dict[str, bool]:
    argv = [a.lower().lstrip("/-") for a in sys.argv[1:]]
    boot = "boot" in argv
    return {
        "boot": boot,
        "hidden": boot or "hidden" in argv or "min" in argv,
        "top": "top" in argv,
        "untop": "untop" in argv,
        "clear": "clear" in argv or "d" in argv,
    }


def _say(msg: str) -> None:
    """窗口模式（无控制台）下 sys.stdout 为 None，这里做保护。"""
    try:
        if sys.stdout:
            print(msg)
    except Exception:
        pass


def _find_running_window() -> int:
    for hwnd in W.list_windows(include_hidden=True, include_tool=True):
        if W.get_title(hwnd) == "窗口置顶助手":
            return hwnd
    return 0


def main() -> int:
    _enable_dpi_awareness()
    argv_raw = sys.argv[1:]

    # 更新的收尾：更新包以 --swap <旧pid> <正式exe> 启动，等旧进程退出后覆盖文件
    swapped = False
    if "--swap" in argv_raw:
        import updater
        swapped = updater.handle_swap(argv_raw)
        # 覆盖完继续正常启动，用户不会觉得“关了一次又开了一次”

    flags = _args()
    if flags["boot"]:
        _boost_priority()
    config = Config()
    if swapped:
        # 双保险：标记必须清掉，否则每次启动都会提示“有新版本待重启”
        try:
            config.set("update_ready", "")
            config.save()
        except Exception:
            pass

    # 顺手清掉上次更新留下的临时文件（此时我们跑在正式 exe 上）
    try:
        import updater
        exe = Path(sys.executable) if getattr(sys, "frozen", False) else None
        if exe and exe.name.lower() != updater.NEW_NAME.lower():
            updater.cleanup_leftover(exe)
    except Exception:
        pass

    # 命令行模式：不需要界面
    if flags["top"] or flags["untop"] or flags["clear"]:
        if flags["clear"]:
            _say(f"已清除 {W.clear_all_topmost()} 个窗口的置顶")
        else:
            hwnd = W.foreground_window()
            if not hwnd:
                _say("没有找到前台窗口")
                return 1
            state = flags["top"]
            W.set_topmost(hwnd, state)

            _say(("已置顶：" if state else "已取消置顶：") + W.get_title(hwnd))
        return 0

    mutex = W.create_single_instance_mutex()
    if mutex is None:
        # 已有实例在跑：直接给它投一条“把主窗叫出来”，再兜底激活一次
        woken = W.wake_running()
        hwnd = _find_running_window()
        if hwnd and not woken:
            W.activate(hwnd)
        return 0

    config.refresh_autostart()
    App(config, start_hidden=flags["hidden"]).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())