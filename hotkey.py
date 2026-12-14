"""全局热键：字符串解析 + 后台消息循环监听。"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

import winapi as W

# ---------------- 键名映射 ----------------
_SPECIAL_VK = {
    "SPACE": 0x20, "TAB": 0x09, "ENTER": 0x0D, "RETURN": 0x0D,
    "ESC": 0x1B, "ESCAPE": 0x1B, "BACKSPACE": 0x08, "INSERT": 0x2D,
    "DELETE": 0x2E, "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21,
    "PAGEDOWN": 0x22, "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25, "RIGHT": 0x27,
    "PRINTSCREEN": 0x2C, "PAUSE": 0x13, "CAPSLOCK": 0x14,
    "NUMLOCK": 0x90, "SCROLLLOCK": 0x91,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}
for i in range(1, 25):
    _SPECIAL_VK[f"F{i}"] = 0x6F + i
for i in range(10):
    _SPECIAL_VK[str(i)] = 0x30 + i

_VK_NAMES = {v: k for k, v in _SPECIAL_VK.items()}


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """'Ctrl+Alt+Space' -> (mods, vk)；无法解析返回 None。"""
    if not text:
        return None
    mods = 0
    vk = None
    for raw in text.replace(" ", "").split("+"):
        part = raw.strip()
        if not part:
            continue
        p = part.upper()
        if p in ("CTRL", "CONTROL"):
            mods |= W.MOD_CONTROL
        elif p == "ALT":
            mods |= W.MOD_ALT
        elif p == "SHIFT":
            mods |= W.MOD_SHIFT
        elif p in ("WIN", "WINDOWS", "META"):
            mods |= W.MOD_WIN
        elif p in _SPECIAL_VK:
            vk = _SPECIAL_VK[p]
        elif len(p) == 1 and "A" <= p <= "Z":
            vk = ord(p)
        else:
            return None
    if vk is None:
        return None
    return mods, vk


def format_key(vk: int) -> str:
    if vk in _VK_NAMES:
        return _VK_NAMES[vk]
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    return f"VK{vk:02X}"


class HotkeyListener:
    """在独立线程注册热键并跑消息循环。"""

    HOTKEY_ID = 0xB001

    def __init__(self, callback, hotkey_id: int = 0xB001) -> None:
        self._callback = callback
        self.HOTKEY_ID = hotkey_id
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self.ok = False

    def start(self, mods: int, vk: int) -> bool:
        self.stop()
        self._stop.clear()
        self._ready.clear()
        self.ok = False
        self._thread = threading.Thread(target=self._run, args=(mods, vk), daemon=True)
        self._thread.start()
        self._ready.wait(timeout=1.5)
        return self.ok

    def _run(self, mods: int, vk: int) -> None:
        # 每个线程独立注册，避免和 Tk 所在线程的消息队列冲突
        self.ok = bool(W.user32.RegisterHotKey(None, self.HOTKEY_ID, mods | W.MOD_NOREPEAT, vk))
        self._ready.set()
        if not self.ok:
            return
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                if W.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, W.PM_REMOVE):
                    if msg.message == W.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                        try:
                            self._callback()
                        except Exception:
                            pass
                    else:
                        W.user32.TranslateMessage(ctypes.byref(msg))
                        W.user32.DispatchMessageW(ctypes.byref(msg))
                else:
                    time.sleep(0.02)
        finally:
            W.user32.UnregisterHotKey(None, self.HOTKEY_ID)

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.6)
        self._thread = None