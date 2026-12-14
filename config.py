"""配置读写：绿色版，INI 放在 exe 同目录；目录不可写时退到 %APPDATA%。"""

from __future__ import annotations

import configparser
import os
import sys
from pathlib import Path

APP_NAME = "TopMostPro"
VERSION = "2.54"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

DEFAULTS = {
    "hotkey": "Ctrl+Alt+Space",
    "autostart": "0",
    "alpha": "90",
    "hotkey_enabled": "1",
    # 快捷功能
    "hover_pin": "0",      # 旧版“拖拽后悬停”，已废弃，仅保留兼容
    "hover_sec": "2",
    "shake_pin": "1",      # 拖拽窗口左右抖动 → 置顶 / 取消
    "shake_times": "5",    # 需要几次反向才算抖动
    "debug": "0",          # 1 = 把抖动判定过程写进 TopMostPro.log
    "marker": "1",
    "click_ring": "1",
    "marker_color": "#1f8fff",
    "bar_breath": "1",     # 色条呼吸灯（1 = 缓慢明暗，0 = 常亮）
    "auto_unpin": "0",
    "unpin_minutes": "3",  # 自动取消置顶的倒计时（分钟）
    # 按住修饰键 + 滚轮调透明度
    "wheel_alpha": "1",
    "wheel_mods": "Ctrl+Alt",
    "wheel_step": "5",
    # 按住修饰键 + 右键三击窗口 → 只留它，其余窗口最小化
    "triple_clear": "1",
    "triple_mods": "Ctrl+Alt",
    # 按住修饰键 + 右键拉框 → 截屏贴图（保持置顶、可拖动）
    "shot_pin": "1",
    "shot_mods": "Ctrl+Alt",
    # 自动更新：启动后查 GitHub Releases，有新版就在后台下好，下次启动生效
    "auto_update": "1",
    "update_ready": "",     # 已下载待安装的版本号，空 = 没有待装更新
}


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


def exe_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    return Path(sys.argv[0]).resolve()


def _candidate_paths() -> list[Path]:
    paths = [app_dir() / f"{APP_NAME}.ini"]
    appdata = os.environ.get("APPDATA")
    if appdata:
        paths.append(Path(appdata) / APP_NAME / f"{APP_NAME}.ini")
    return paths


class Config:
    def __init__(self) -> None:
        self.cp = configparser.ConfigParser(interpolation=None)
        # 窗口类名带大小写（如 "Tauri Window"），保留原样不转小写
        self.cp.optionxform = str
        self.path: Path | None = None
        self.load()

    # ---------- 读写 ----------
    def load(self) -> None:
        for p in _candidate_paths():
            try:
                if p.exists():
                    self.cp.read(p, encoding="utf-8")
                    self.path = p
                    break
            except Exception:
                continue
        if self.path is None:
            self.path = _candidate_paths()[0]
        if not self.cp.has_section("Main"):
            self.cp.add_section("Main")
        if not self.cp.has_section("WinSetOnTopList"):
            self.cp.add_section("WinSetOnTopList")
        if not self.cp.has_section("NoMark"):
            self.cp.add_section("NoMark")
        if self.cp.has_section("WhiteList"):
            self.cp.remove_section("WhiteList")      # 白名单功能已移除
        # “自动恢复置顶”已取消：老配置里的键和记忆列表一并清掉
        if self.cp.has_option("Main", "restore_list"):
            self.cp.remove_option("Main", "restore_list")
        if self.cp.has_section("WinSetOnTopList"):
            for _k in list(self.cp.options("WinSetOnTopList")):
                self.cp.remove_option("WinSetOnTopList", _k)
        # 旧的“小时”设定已作废：计时单位改成分钟，直接落到新默认值
        if self.cp.has_option("Main", "unpin_hours"):
            self.cp.remove_option("Main", "unpin_hours")
        # 缩放视图功能已并入截屏贴图：老配置里的键直接清掉
        for _k in ("scale_edge", "scale_mods", "scale_view", "scale_view_mods"):
            if self.cp.has_option("Main", _k):
                self.cp.remove_option("Main", _k)
        for k, v in DEFAULTS.items():
            if not self.cp.has_option("Main", k):
                self.cp.set("Main", k, v)

    def save(self) -> None:
        for p in _candidate_paths():
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write("; 由窗口置顶助手生成（兼容原版 TopMost.ini 格式）\n")
                    self.cp.write(f)
                self.path = p
                return
            except Exception:
                continue

    # ---------- 通用项 ----------
    def get(self, key: str) -> str:
        return self.cp.get("Main", key, fallback=DEFAULTS.get(key, ""))

    def get_bool(self, key: str) -> bool:
        return self.get(key).strip() in ("1", "true", "True", "yes")

    def get_int(self, key: str) -> int:
        try:
            return int(self.get(key))
        except ValueError:
            return int(DEFAULTS.get(key, "0"))

    def get_float(self, key: str) -> float:
        try:
            return float(self.get(key))
        except ValueError:
            return float(DEFAULTS.get(key, "0"))

    def set(self, key: str, value) -> None:
        self.cp.set("Main", key, str(value))

    # ---------- 不画色条 / 不参与悬停的窗口（按类名） ----------
    def no_mark(self) -> set[str]:
        return set(self.cp.options("NoMark"))

    def set_no_mark(self, cls: str, on: bool) -> None:
        if not cls:
            return
        if on:
            self.cp.set("NoMark", cls, "1")
        elif self.cp.has_option("NoMark", cls):
            self.cp.remove_option("NoMark", cls)

    # ---------- 开机自启：优先用“登录时触发”的计划任务，失败退回注册表 Run ----------
    TASK_NAME = "TopMostProAutostart"

    def _task_registered(self) -> bool:
        try:
            import subprocess
            out = subprocess.run(
                ["schtasks", "/query", "/tn", self.TASK_NAME],
                capture_output=True, creationflags=0x08000000, timeout=6)
            return out.returncode == 0
        except Exception:
            return False

    def _run_registered(self) -> bool:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                value, _ = winreg.QueryValueEx(key, APP_NAME)
                return bool(value)
        except Exception:
            return False

    def autostart_enabled(self) -> bool:
        return self._task_registered() or self._run_registered()

    def _set_task(self, enabled: bool) -> bool:
        """计划任务：登录即触发、延迟 0，比 Run 项更早，也不受启动项排队拖慢。"""
        try:
            import subprocess
            if enabled:
                cmd = f'"{exe_path()}" --boot'
                out = subprocess.run(
                    ["schtasks", "/create", "/f", "/tn", self.TASK_NAME,
                     "/tr", cmd, "/sc", "onlogon", "/delay", "0000:00"],
                    capture_output=True, creationflags=0x08000000, timeout=10)
                return out.returncode == 0
            if not self._task_registered():
                return True
            out = subprocess.run(["schtasks", "/delete", "/f", "/tn", self.TASK_NAME],
                                 capture_output=True,
                                 creationflags=0x08000000, timeout=10)
            return out.returncode == 0
        except Exception:
            return False

    def _set_run_key(self, enabled: bool) -> bool:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ,
                                      f'"{exe_path()}" --boot')
                else:
                    try:
                        winreg.DeleteValue(key, APP_NAME)
                    except FileNotFoundError:
                        pass
            return True
        except Exception:
            return False

    def set_autostart(self, enabled: bool) -> bool:
        if enabled:
            # 先撤掉旧版写在 Run 里的那一项，避免开机起两个
            self._set_run_key(False)
            ok = self._set_task(True)
            if not ok:                      # 没有权限建任务时退回 Run
                ok = self._set_run_key(True)
        else:
            ok = self._set_task(False)
            ok = self._set_run_key(False) and ok
        if ok:
            self.set("autostart", "1" if enabled else "0")
        return ok

    def refresh_autostart(self) -> None:
        """换了位置/被别的东西动过，启动时顺手修一下（幂等，失败不吭声）。"""
        if self.get("autostart") == "1":
            self.set_autostart(True)




