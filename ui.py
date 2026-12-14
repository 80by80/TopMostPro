"""主界面 + 应用逻辑（DPI 自适应）。"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import colorsys
import math
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk

import hotkey as HK
import winapi as W
from config import Config, app_dir, VERSION
from trayicon import Tray

# ---------------- 配色（Apple 语义色，浅色外观） ----------------
# 每个颜色只表达一件事：表面 / 主文字 / 次文字 / 分隔线 / 强调 / 危险
BG = "#f2f2f7"        # systemGroupedBackground：整个窗口的底
CARD = "#ffffff"      # secondarySystemGroupedBackground：分组卡片的底
INK = "#1c1c1e"       # label：正文（白底 16.0:1）
INK_SOFT = "#3a3a3c"  # 次级正文（白底 11.6:1）
MUTED = "#6c6c70"     # secondaryLabel（白底 5.0:1，够 4.5 的门槛）
BORDER = "#e5e5ea"    # separator：细分隔线
ACCENT = "#007aff"    # systemBlue：唯一的品牌色，只给主要动作与选中
ACCENT_HOVER = "#0063d1"
ACCENT_TEXT = "#0063d1"   # 文字用蓝（白底 5.2:1，比 #007aff 的 4.0 更稳）
DANGER = "#ff3b30"    # systemRed：删除
HEAD_BG = "#1c1c1e"   # 顶部工具条：graphite，深色外观里的 label 反向
TRAY = "#ffffff"      # 砖块区底色

# 沿用旧版字体：微软雅黑 UI 在 225% 缩放下中文笔画最稳，行高也好对齐
FONT_FAMILY = "Microsoft YaHei UI"
ROW_HINT = 5          # 列表默认只显示 5 行，底部拖拽条可加高

_LOG_PATH = str(Path(app_dir()) / "TopMostPro.log")


def _dpi_scale() -> float:
    W.enable_dpi_awareness()
    try:
        return max(1.0, W.system_dpi() / 96.0)
    except Exception:
        return 1.0


SCALE = _dpi_scale()


def px(v: float) -> int:
    return max(1, int(round(v * SCALE)))


# 控件统一圆角：热键输入框、修饰键框、次数微调框、按钮、窗口砖块、标题栏按钮
# 全取这一个值，弧度以「次数」微调框为准（外层窗口与白色分组卡片是容器，仍用大一级的弧度）
RADIUS = px(5)


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _work_area() -> tuple[int, int, int, int]:
    """桌面工作区（不含任务栏），最大化铺满时用。"""
    rc = _RECT()
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0,
                                                   ctypes.byref(rc), 0)
        if rc.right > rc.left and rc.bottom > rc.top:
            return rc.left, rc.top, rc.right, rc.bottom
    except Exception:
        pass
    return 0, 0, 1920, 1080


def _hex_rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _to_hex(r: float, g: float, b: float) -> str:
    clamp = lambda v: max(0, min(255, int(round(v))))
    return "#%02x%02x%02x" % (clamp(r), clamp(g), clamp(b))


def _png_b64(w: int, h: int, buf: bytes) -> bytes:
    """把 BGRA 像素编成 PNG 的 base64（Tk 只认 PNG/GIF/PPM，且没有 Pillow）。"""
    import base64
    import struct
    import zlib

    stride = w * 4
    rows = bytearray()
    for yy in range(h):
        base = yy * stride
        row = buf[base:base + stride]
        rgb = bytearray(w * 3)
        rgb[0::3] = row[2::4]          # R
        rgb[1::3] = row[1::4]          # G
        rgb[2::3] = row[0::4]          # B
        rows.append(0)                 # 每行的 filter 字节：None
        rows += rgb

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)   # 8 位真彩
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", zlib.compress(bytes(rows), 6))
           + chunk(b"IEND", b""))
    return base64.b64encode(png)


def _mix(c1: str, c2: str, t: float) -> str:
    a, b = _hex_rgb(c1), _hex_rgb(c2)
    return _to_hex(*[a[i] + (b[i] - a[i]) * t for i in range(3)])


# ---------- 抗锯齿形状 ----------
# Tk 的画布图元没有抗锯齿：圆角矩形、圆钮、圆点在 225% 缩放下会露出明显台阶。
# 这里的做法是逐像素算距离场再按覆盖率与底色混合，生成一张 PPM 位图交给画布显示，
# 成本只有一次（按参数缓存），之后悬停、切换都直接复用。
_AA_CACHE: dict = {}
_AA_MAX = 240         # 缓存张数上限：够用又不至于无限涨


def _aa_put(key, im):
    if len(_AA_CACHE) >= _AA_MAX:
        _AA_CACHE.pop(next(iter(_AA_CACHE)), None)   # 先进先出，丢最老的
    _AA_CACHE[key] = im


def _rgb(color: str) -> tuple:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _cover(d: float) -> float:
    """像素被内侧区域覆盖的比例：d<0 在形状内部。"""
    if d <= -0.5:
        return 1.0
    if d >= 0.5:
        return 0.0
    return 0.5 - d


def _aa_image(master, w: int, h: int, rows: bytearray) -> tk.PhotoImage:
    data = b"P6\n%d %d\n255\n" % (w, h) + bytes(rows)
    return tk.PhotoImage(master=master, data=data)


def aa_round(master, w: int, h: int, r: float, fill: str, bg: str,
             edge: str = "", ew: float = 1.0) -> tk.PhotoImage:
    """抗锯齿圆角矩形（可选 1px 描边）。"""
    key = ("r", w, h, round(r, 1), fill, bg, edge, round(ew, 1))
    im = _AA_CACHE.get(key)
    if im is not None:
        return im
    f, b = _rgb(fill), _rgb(bg)
    e = _rgb(edge) if edge else None
    fb, bb = bytes(f), bytes(b)
    rows = bytearray()
    # 形状铺满整张位图：直边正好落在像素格上，描边就是实心 1px，不发虚
    cx0 = cy0 = 0.0
    cx1, cy1 = float(w), float(h)
    rr = min(r, (cx1 - cx0) / 2, (cy1 - cy0) / 2)
    for y in range(h):
        py = y + 0.5
        dy = max(cy0 + rr - py, 0.0, py - (cy1 - rr))
        if dy - rr > 0.5:       # 整行都在形状外（越过圆角带才算）
            rows += bb * w
            continue
        for x in range(w):
            px_ = x + 0.5
            dx = max(cx0 + rr - px_, 0.0, px_ - (cx1 - rr))
            d = (dx * dx + dy * dy) ** 0.5 - rr
            out = _cover(d)
            if out <= 0.0:                      # 完全在外：直接底色
                rows += bb
            elif out >= 1.0:                    # 完全在内：填充色或描边
                if e is None or _cover(d + ew) >= 1.0:
                    rows += fb
                else:
                    inn = _cover(d + ew)
                    rows += bytes((0 if v < 0 else (255 if v > 255 else int(v + 0.5)))
                                  for v in (f[k] * inn + e[k] * (1.0 - inn)
                                            for k in range(3)))
            else:                               # 边缘像素：按覆盖率混合
                inn = _cover(d + ew) if e else out
                v = [b[k] * (1.0 - out) + f[k] * inn for k in range(3)]
                if e:
                    v = [v[k] + e[k] * (out - inn) for k in range(3)]
                rows += bytes((0 if t < 0 else (255 if t > 255 else int(t + 0.5)))
                              for t in v)
    im = _aa_image(master, w, h, rows)
    _aa_put(key, im)
    return im


def aa_toggle(master, w: int, h: int, on: bool, bg_hex: str = BG) -> tk.PhotoImage:
    """整块开关（轨道 + 圆钮）合成一张抗锯齿位图（背景色参与合成，缓存按背景分桶）。"""
    key = ("t", w, h, on, bg_hex)
    im = _AA_CACHE.get(key)
    if im is not None:
        return im
    bg = _rgb(bg_hex)
    track = _rgb(TOGGLE_ON if on else TOGGLE_OFF)
    edge = None if on else _rgb(TOGGLE_OFF_EDGE)
    knob = _rgb(TOGGLE_ON_KNOB)
    bb, tb, kb = bytes(bg), bytes(track), bytes(knob)
    inset = px(1.5)
    cx0 = cy0 = inset
    cx1, cy1 = w - inset, h - inset
    rr = (cy1 - cy0) / 2
    k = rr - px(1.5)
    kx = (cx1 - k - px(1.5)) if on else (cx0 + k + px(1.5))
    ky = (cy0 + cy1) / 2
    rows = bytearray()
    for y in range(h):
        py = y + 0.5
        dy = max(cy0 + rr - py, 0.0, py - (cy1 - rr))
        for x in range(w):
            px_ = x + 0.5
            dx = max(cx0 + rr - px_, 0.0, px_ - (cx1 - rr))
            d = (dx * dx + dy * dy) ** 0.5 - rr
            out = _cover(d)
            if out <= 0.0:
                col = list(bg)
            elif out >= 1.0:
                col = list(track)
                if edge and _cover(d + 1.0) < 1.0:
                    inn = _cover(d + 1.0)
                    col = [track[i] * inn + edge[i] * (1.0 - inn)
                           for i in range(3)]
            else:
                inn = _cover(d + 1.0) if edge else out
                col = [bg[i] * (1.0 - out) + track[i] * inn for i in range(3)]
                if edge:
                    col = [col[i] + edge[i] * (out - inn) for i in range(3)]
            dk = ((px_ - kx) ** 2 + (py - ky) ** 2) ** 0.5 - k
            ok = _cover(dk)
            if ok <= 0.0:
                rows += bytes(max(0, min(255, int(t + 0.5))) for t in col)
            elif ok >= 1.0:
                rows += kb
            else:
                v = [col[i] * (1.0 - ok) + knob[i] * ok for i in range(3)]
                rows += bytes(max(0, min(255, int(t + 0.5))) for t in v)
    im = _aa_image(master, w, h, rows)
    _aa_put(key, im)
    return im


# 顶部色条可选颜色（与界面上的圆点一一对应）：全部用高饱和亮色，
# 不再放浅灰蓝 / 近黑 / 米白这类跟窗口标题栏、系统皮肤太接近的颜色
COLOR_PALETTE = ["#ff4d4f", "#ff9f1a", "#ffd60a", "#2ecf6f",
                 "#1f8fff", "#8a5cf6", "#ff4fa3"]

TOGGLE_ON = "#34c759"      # systemGreen：开
TOGGLE_ON_KNOB = "#ffffff"
TOGGLE_OFF = "#e9e9eb"     # systemGray5：关
TOGGLE_OFF_KNOB = "#ffffff"
TOGGLE_OFF_EDGE = "#d1d1d6"


class Toggle(tk.Canvas):
    """Apple 开关：一条胶囊轨道 + 白色圆钮，状态靠钮的位置和轨道填充色共同表达。"""

    def __init__(self, parent, var: tk.BooleanVar, cmd, bg: str = BG) -> None:
        self._bw, self._bh = px(38), px(21)
        self._bg = bg
        super().__init__(parent, width=self._bw, height=self._bh, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._var, self._cmd = var, cmd
        self._draw()
        self.bind("<Button-1>", self._click)
        var.trace_add("write", lambda *_: self._draw())

    def _draw(self) -> None:
        self.delete("all")
        on = bool(self._var.get())
        w, h = self._bw, self._bh
        # 轨道和圆钮一次性合成一张抗锯齿位图，边缘不再有台阶
        self.create_image(0, 0, image=aa_toggle(self, w, h, on, self._bg), anchor="nw")

    def _click(self, _e=None) -> None:
        self._var.set(not self._var.get())
        self._cmd()


class HueSlider(tk.Canvas):
    """一条彩虹色带：点或拖任意位置即可取色，白色圆环标出当前色。

    色带本身是一张抗锯齿位图（胶囊两端带圆角），拖动时只在缓存底图上重画圆环，
    所以拖动很轻；取值用 HSV 的 H 通道，任何颜色都能选到。
    """

    def __init__(self, parent, value: str, cmd, width: int = 0) -> None:
        self._cmd = cmd
        self._ch = px(14)
        self._cw = width or px(150)
        self._pad = self._ch / 2
        self._knob_r = self._ch / 2 - px(2)
        super().__init__(parent, width=self._cw, height=self._ch + px(4), bg=BG,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._value = (value or "#1f8fff").lower()
        self._base = self._base_rows()
        self._draw()
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._press)
        # 悬停即取色：指针一进色带白圈就跟过来，不用先按一下。
        # 不绑 <Enter>：只认真正的移动，光标恰好停在色带上（比如程序刚起来）不会无故改色
        self.bind("<Motion>", self._press)

    # ---- 颜色换算 ----
    def _hue(self) -> float:
        try:
            r, g, b = _rgb(self._value)
        except Exception:
            return 210.0
        h, _s, _v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        return h * 360.0

    def _hue_at(self, x: float) -> float:
        t = (x - self._pad) / max(1.0, self._cw - 2 * self._pad)
        return max(0.0, min(1.0, t)) * 359.9

    # ---- 位图 ----
    def _base_rows(self) -> bytes:
        """彩虹胶囊（不含圆环），按当前尺寸算一次后缓存。"""
        key = ("hue", self._cw, int(self._ch))
        got = _AA_CACHE.get(key)
        if got is not None:
            return got
        w, h = self._cw, int(self._ch)
        r = h / 2
        rows = bytearray()
        for y in range(h):
            py = y + 0.5
            dy = max(0.0 + r - py, 0.0, py - (h - r))
            for x in range(w):
                px_ = x + 0.5
                dx = max(r - px_, 0.0, px_ - (w - r))
                d = (dx * dx + dy * dy) ** 0.5 - r
                cov = _cover(d)
                if cov <= 0.0:
                    rows += bytes(_rgb(BG))
                    continue
                t = (x - r) / max(1.0, w - 2 * r)
                t = max(0.0, min(1.0, t))
                hue = t * 359.9
                cr, cg, cb = colorsys.hsv_to_rgb(hue / 360.0, 1.0, 1.0)
                col = (int(cr * 255 + 0.5), int(cg * 255 + 0.5), int(cb * 255 + 0.5))
                if cov >= 1.0:
                    rows += bytes(col)
                else:
                    b = _rgb(BG)
                    rows += bytes(int(b[i] * (1 - cov) + col[i] * cov + 0.5)
                                  for i in range(3))
        res = bytes(rows)
        _aa_put(key, res)
        return res

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._cw, int(self._ch)
        buf = bytearray(self._base)
        hue = self._hue()
        kx = self._pad + (hue / 359.9) * (w - 2 * self._pad)
        ky = h / 2
        kr = self._knob_r
        rw = px(1.6)
        x0, x1 = max(0, int(kx - kr - 2)), min(w, int(kx + kr + 3))
        y0, y1 = 0, h
        for y in range(y0, y1):
            for x in range(x0, x1):
                dist = ((x + 0.5 - kx) ** 2 + (y + 0.5 - ky) ** 2) ** 0.5
                ring = _cover(dist - kr) - _cover(dist - (kr - rw))
                if ring <= 0.0:
                    continue
                ring = min(1.0, ring)
                i = (y * w + x) * 3
                for k in range(3):
                    v = buf[i + k] * (1 - ring) + 255 * ring
                    buf[i + k] = 0 if v < 0 else (255 if v > 255 else int(v + 0.5))
        self._im = _aa_image(self, w, h, buf)
        self.create_image(0, px(2), image=self._im, anchor="nw")

    def _press(self, event) -> None:
        hue = self._hue_at(event.x)
        color = self._hue_hex(hue)
        if color == self._value:      # 还没跨过一个色号，重画和回调都省了
            return
        self._value = color
        self._draw()
        self._cmd(color)

    @staticmethod
    def _hue_hex(hue: float) -> str:
        r, g, b = colorsys.hsv_to_rgb(max(0.0, min(359.9, hue)) / 360.0, 1.0, 1.0)
        return "#%02x%02x%02x" % (int(r * 255 + 0.5), int(g * 255 + 0.5),
                                  int(b * 255 + 0.5))

    def set_value(self, value: str) -> None:
        v = (value or "").lower()
        if not v or v == self._value:
            return
        self._value = v
        self._draw()


def aa_tri(master, w: int, h: int, color: str, bg: str,
           up: bool = True, ss: int = 4) -> tk.PhotoImage:
    """抗锯齿小三角（超采样求覆盖）：数字微调框的箭头用它。"""
    key = ("tri", w, h, color, bg, up)
    im = _AA_CACHE.get(key)
    if im is not None:
        return im
    f, b = _rgb(color), _rgb(bg)
    rows = bytearray()
    n = ss * ss

    def inside(x: float, y: float) -> bool:
        # 等腰三角形：底边贴一侧，顶点在另一侧中线
        t = y / h if up else 1.0 - y / h      # 0 = 顶点所在边
        if t < 0.0 or t > 1.0:
            return False
        half = (w / 2) * t
        return abs(x - w / 2) <= half

    for y in range(h):
        for x in range(w):
            hit = 0
            for sy in range(ss):
                for sx in range(ss):
                    if inside(x + (sx + 0.5) / ss, y + (sy + 0.5) / ss):
                        hit += 1
            a = hit / n
            rows += bytes(int(b[i] * (1 - a) + f[i] * a + 0.5) for i in range(3))
    im = _aa_image(master, w, h, rows)
    _aa_put(key, im)
    return im


class RoundEntry(tk.Frame):
    """圆角输入框：抗锯齿圆角底 + 内嵌一个无边框 Entry。

    样式名沿用 ttk 那一套（Hotkey.TEntry / ModsEdit.TEntry …），调用方
    照旧 `configure(style="...")` 换配色；宽度按文字自动收紧，不留空白。
    """

    STYLE = {
        "Hotkey.TEntry":     ("#2c2c2e", "#3a3a3c", "#ffffff"),
        "HotkeyEdit.TEntry": ("#2c2c2e", ACCENT, "#ffffff"),
        "HotkeyBad.TEntry":  ("#3a1f22", "#6b2b2b", "#ff9f9a"),
        "Mods.TEntry":       (CARD, BORDER, INK),
        "ModsEdit.TEntry":   (CARD, ACCENT, INK),
    }

    def __init__(self, parent, var: tk.StringVar, bg: str,
                 style: str = "Mods.TEntry", font=None, padx: int | None = None,
                 min_width: int = 0, pad_y: int | None = None) -> None:
        super().__init__(parent, bg=bg)
        self._var = var
        self._bg = bg
        self._fill, self._edge, self._fg = self.STYLE.get(
            style, self.STYLE["Mods.TEntry"])
        self._font_spec = font or (FONT_FAMILY, -px(12))
        try:
            self._fnt = tkfont.Font(font=self._font_spec)
        except Exception:
            self._fnt = tkfont.nametofont("TkDefaultFont")
        self._padx = px(8) if padx is None else padx
        self._pady = px(2) if pad_y is None else pad_y
        self._min_width = min_width
        self._r = RADIUS
        self._h = int(self._fnt.metrics("linespace") + 2 * self._pady)
        self._pw = 0
        self._cv = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0,
                             height=self._h)
        self._cv.pack(fill="both", expand=True)
        self._entry = tk.Entry(
            self._cv, textvariable=var, width=1, justify="center",
            font=self._font_spec, bg=self._fill, fg=self._fg,
            bd=0, relief="flat", highlightthickness=0,
            insertbackground=self._fg, selectbackground=ACCENT,
            selectforeground="#ffffff")
        # 点圆角底上任意位置都等于点进输入框
        self._cv.bind("<Button-1>", lambda e: self._entry.focus_set())
        try:
            var.trace_add("write", lambda *a: self._fit())
        except Exception:
            pass
        self._fit()

    # ---- 绘制 ----
    def _fit(self) -> None:
        try:
            text = str(self._var.get() or "")
        except Exception:
            text = ""
        w = self._fnt.measure(text) + 2 * self._padx
        if self._min_width:
            w = max(w, self._min_width)
        w = max(w, px(40))
        if int(w) != self._pw:
            self._pw = int(w)
            self._draw()

    def _draw(self) -> None:
        cv, w, h = self._cv, self._pw, self._h
        cv.configure(width=w, height=h)
        cv.delete("all")
        cv.create_image(0, 0, anchor="nw",
                        image=aa_round(cv, w, h, self._r, self._fill,
                                       self._bg, self._edge, 1.0))
        cv.create_window(w / 2, h / 2, window=self._entry, anchor="center",
                         width=max(px(12), w - px(6)), height=h - px(4))

    # ---- 对外 API（和 ttk.Entry 一致的那部分） ----
    def set_style(self, name: str) -> None:
        fill, edge, fg = self.STYLE.get(name, self.STYLE["Mods.TEntry"])
        if (fill, edge, fg) == (self._fill, self._edge, self._fg):
            return
        self._fill, self._edge, self._fg = fill, edge, fg
        self._entry.configure(bg=fill, fg=fg, insertbackground=fg)
        self._draw()

    def configure(self, cnf=None, **kw):        # noqa: D401
        style = kw.pop("style", None)
        if style:
            self.set_style(style)
        if kw or (cnf is not None and not isinstance(cnf, str)):
            super().configure(cnf, **kw)

    config = configure

    def bind(self, seq, fn=None, add=None):
        if fn is None:
            return self._entry.bind(seq)
        return self._entry.bind(seq, fn, add)

    def focus_set(self):
        return self._entry.focus_set()

    def selection_range(self, a, b):
        return self._entry.selection_range(a, b)

    def icursor(self, i):
        return self._entry.icursor(i)

    def selection_clear(self):
        return self._entry.selection_clear()

    def winfo_reqwidth(self):
        return self._pw + px(2)


class NumSpin(tk.Frame):
    """数字微调框：白色圆角底 + 中央输入框 + 右侧上下自绘三角。

    三角是抗锯齿位图，悬停变强调色；按住会连发，和系统微调框手感一致。
    """

    def __init__(self, parent, var: tk.StringVar, lo: int, hi: int, cmd,
                 font=None) -> None:
        super().__init__(parent, bg=BG)
        self._var, self._lo, self._hi, self._cmd = var, lo, hi, cmd
        self._parse_cache = None
        # 输入非法时退回上一个有效值
        try:
            self._last = max(lo, min(hi, int(float(str(var.get()).strip()))))
        except (TypeError, ValueError):
            self._last = lo
        self._ch = px(22)
        self._entry_w = px(34)
        self._tri_w = px(16)
        self._cw = self._entry_w + self._tri_w + px(6)
        self._cv = tk.Canvas(self, width=self._cw, height=self._ch, bg=BG,
                             highlightthickness=0, bd=0)
        self._cv.pack()
        self._entry = tk.Entry(
            self._cv, textvariable=var, width=1, justify="center",
            font=font or (FONT_FAMILY, -px(12)), bg="#ffffff", fg=INK,
            bd=0, relief="flat", highlightthickness=0, insertbackground=INK)
        self._entry.bind("<Return>", lambda e: self._commit())
        self._entry.bind("<FocusOut>", lambda e: self._commit())
        self._hot = 0        # 0 无 / 1 上 / -1 下
        self._repeat = None
        self._cv.bind("<Motion>", self._motion)
        self._cv.bind("<Leave>", lambda e: self._set_hot(0))
        self._cv.bind("<Button-1>", self._press)
        self._cv.bind("<ButtonRelease-1>", self._release)
        self._draw()

    # ---- 绘制 ----
    def _draw(self) -> None:
        cv, w, h = self._cv, self._cw, self._ch
        cv.delete("all")
        cv.create_image(0, 0, anchor="nw",
                        image=aa_round(self._cv, w, h, RADIUS, "#ffffff",
                                       BG, BORDER, 1.0))
        # 输入框是画布里的子窗口，每次重画都要重新摆上去
        cv.create_window(px(3), h / 2, window=self._entry, anchor="w",
                         width=self._entry_w, height=self._ch - px(4))
        # 分隔线 + 上下两半的三角
        x0 = w - self._tri_w
        cv.create_line(x0, px(4), x0, h - px(4), fill=BORDER)
        tw, th = px(8), px(5)
        cx = x0 + self._tri_w / 2
        for up, cy in ((True, h * 0.30), (False, h * 0.72)):
            hot = (up and self._hot == 1) or ((not up) and self._hot == -1)
            color = ACCENT if hot else "#8e8e93"
            cv.create_image(cx, cy, image=aa_tri(self._cv, tw, th, color,
                                                 "#ffffff", up))

    def _set_hot(self, v: int) -> None:
        if v != self._hot:
            self._hot = v
            self._draw()

    def _hit(self, x: int) -> int:
        if x < self._cw - self._tri_w:
            return 0
        y = self._cv.winfo_pointery() - self._cv.winfo_rooty()
        return 1 if y < self._ch / 2 else -1

    def _motion(self, e) -> None:
        self._set_hot(self._hit(e.x))

    def _press(self, e) -> None:
        step = self._hit(e.x)
        if not step:
            return
        self._step(step)
        self._schedule(step)

    def _schedule(self, step: int) -> None:
        self._repeat = self.after(380, lambda: self._autorepeat(step))

    def _autorepeat(self, step: int) -> None:
        self._step(step)
        self._repeat = self.after(70, lambda: self._autorepeat(step))

    def _release(self, _e) -> None:
        if self._repeat:
            self.after_cancel(self._repeat)
            self._repeat = None

    # ---- 取值 ----
    def _parse(self):
        try:
            return int(float(str(self._var.get()).strip()))
        except (TypeError, ValueError):
            return None

    def _get(self) -> int:
        v = self._parse()
        return self._last if v is None else v

    def _step(self, delta: int) -> None:
        v = max(self._lo, min(self._hi, self._get() + delta))
        self._last = v
        self._var.set(str(v))
        self._cmd()

    def _commit(self) -> None:
        v = self._parse()
        v = self._last if v is None else max(self._lo, min(self._hi, v))
        self._last = v
        self._var.set(str(v))
        self._cmd()

    def pack(self, **kw):          # 与原来的 Spinbox.pack 用法保持一致
        super().pack(**kw)
        return self


class RoundButton(tk.Canvas):
    """扁平圆角按钮（Apple bordered 风格）：一层纯色 + 1px 描边，没有渐变和投影。

    kind = "primary"（强调色填充、白字）/ "ghost"（白底、细描边、深字）。
    状态只靠填充色深浅区分，按压时不位移——控件不该在点击时“跳”。
    """

    STYLE = {
        "primary": {
            "fill": ACCENT, "fill_h": "#1a86ff", "fill_p": ACCENT_HOVER,
            "border": ACCENT, "text": "#ffffff",
        },
        "ghost": {
            "fill": "#ffffff", "fill_h": "#f2f2f7", "fill_p": "#e5e5ea",
            "border": "#d1d1d6", "text": INK,
        },
        "plain": {
            "fill": "#ffffff", "fill_h": "#f2f2f7", "fill_p": "#e5e5ea",
            "border": "#ffffff", "text": ACCENT_TEXT,
        },
    }

    def __init__(self, parent, text: str, cmd, kind: str = "primary",
                 font=None, width: int = 0, height: int = 0, bg: str = BG) -> None:
        self._text, self._cmd, self._kind = text, cmd, kind
        self._st = self.STYLE[kind]
        self._bgc = bg
        self._font = font or (FONT_FAMILY, -px(12))
        self._r = RADIUS
        self._h = height or px(28)
        super().__init__(parent, height=self._h,
                         width=width or px(40), bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._mode = "normal"
        self._enabled = True
        self._draw()
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._set_mode("hover"))
        self.bind("<Leave>", lambda e: self._set_mode("normal"))
        self.bind("<Button-1>", lambda e: self._set_mode("press"))
        self.bind("<ButtonRelease-1>", self._release)

    def set_enabled(self, on: bool) -> None:
        if on != self._enabled:
            self._enabled = on
            self._mode = "normal"
            self.configure(cursor="hand2" if on else "arrow")
            self._draw()

    def _set_mode(self, mode: str) -> None:
        if not self._enabled:
            return
        if mode != self._mode:
            self._mode = mode
            self._draw()

    def _release(self, event) -> None:
        if not self._enabled:
            return
        inside = 0 <= event.x <= self.winfo_width() and \
            0 <= event.y <= self.winfo_height()
        self._mode = "hover" if inside else "normal"
        self._draw()
        if inside:
            self._cmd()

    def _draw(self) -> None:
        self.delete("all")
        st = self._st
        w = max(self.winfo_width(), px(20))
        h = max(self.winfo_height(), self._h)
        if not self._enabled:
            fill, txt = st["fill"], "#aeaeb2"
        else:
            fill = {"press": st["fill_p"], "hover": st["fill_h"]}.get(
                self._mode, st["fill"])
            txt = st["text"]
        im = aa_round(self, w, h, self._r, fill, self._bgc,
                      st["border"], 1.0)
        self.create_image(0, 0, image=im, anchor="nw")
        self.create_text(w / 2, h / 2, text=self._text, fill=txt,
                         font=self._font)


class CaptionButton(tk.Canvas):
    """黑标题栏右上角的窗口按钮：最小化 / 最大化·还原 / 关闭。"""

    def __init__(self, parent, kind: str, cmd, is_max=None) -> None:
        self._kind, self._cmd, self._is_max = kind, cmd, is_max or (lambda: False)
        self._bw, self._bh = px(34), px(24)
        super().__init__(parent, width=self._bw, height=self._bh, bg=HEAD_BG,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._bhover = False
        self._draw()
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._release)

    def _set_hover(self, on: bool) -> None:
        if on != self._bhover:
            self._bhover = on
            self._draw()

    def _release(self, event) -> None:
        if 0 <= event.x <= self._bw and 0 <= event.y <= self._bh:
            self._cmd()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._bw, self._bh
        cx, cy = w / 2, h / 2
        s = px(4.5)
        if self._bhover:
            fill = "#ff453a" if self._kind == "close" else "#3a3a3c"
            self.create_image(0, 0, anchor="nw",
                              image=aa_round(self, w, h, RADIUS, fill, HEAD_BG))
        color = "#ffffff" if (self._bhover and self._kind == "close") else "#e5e5ea"
        lw = max(1, px(1))
        if self._kind == "min":
            self.create_line(cx - s, cy + px(2), cx + s, cy + px(2),
                             fill=color, width=lw)
        elif self._kind == "max":
            if self._is_max():
                self.create_line(cx - s, cy - s + px(2), cx + s - px(2),
                                 cy - s + px(2), fill=color, width=lw)
                self.create_line(cx + s - px(2), cy - s + px(2), cx + s - px(2),
                                 cy + s, fill=color, width=lw)
                self.create_line(cx - s + px(2), cy - s + px(2), cx - s + px(2),
                                 cy + s - px(1), fill=color, width=lw)
                self.create_line(cx - s + px(2), cy + s - px(1), cx + s,
                                 cy + s - px(1), fill=color, width=lw)
            else:
                self.create_line(cx - s, cy - s, cx + s, cy - s, fill=color, width=lw)
                self.create_line(cx + s, cy - s, cx + s, cy + s, fill=color, width=lw)
                self.create_line(cx + s, cy + s, cx - s, cy + s, fill=color, width=lw)
                self.create_line(cx - s, cy + s, cx - s, cy - s, fill=color, width=lw)
        else:
            self.create_line(cx - s, cy - s, cx + s, cy + s, fill=color, width=lw)
            self.create_line(cx + s, cy - s, cx - s, cy + s, fill=color, width=lw)


def draw_trash(cv, cx, cy, s, color, w: int = 1) -> None:
    """纯线条画一个垃圾筒（不依赖图片资源）。s 为整体宽度。"""
    lid = cy - 0.24 * s
    cv.create_line(cx - 0.44 * s, lid, cx + 0.44 * s, lid,
                   fill=color, width=w, capstyle="round")
    cv.create_line(cx - 0.15 * s, lid, cx - 0.15 * s, lid - 0.15 * s,
                   fill=color, width=w, capstyle="round")
    cv.create_line(cx + 0.15 * s, lid, cx + 0.15 * s, lid - 0.15 * s,
                   fill=color, width=w, capstyle="round")
    cv.create_line(cx - 0.15 * s, lid - 0.15 * s, cx + 0.15 * s, lid - 0.15 * s,
                   fill=color, width=w, capstyle="round")
    cv.create_line(cx - 0.34 * s, lid + 0.05 * s, cx - 0.26 * s, cy + 0.44 * s,
                   fill=color, width=w, capstyle="round")
    cv.create_line(cx + 0.34 * s, lid + 0.05 * s, cx + 0.26 * s, cy + 0.44 * s,
                   fill=color, width=w, capstyle="round")
    cv.create_line(cx - 0.26 * s, cy + 0.44 * s, cx + 0.26 * s, cy + 0.44 * s,
                   fill=color, width=w, capstyle="round")
    thin = max(1, w - 1)
    cv.create_line(cx - 0.10 * s, lid + 0.16 * s, cx - 0.09 * s, cy + 0.28 * s,
                   fill=color, width=thin, capstyle="round")
    cv.create_line(cx + 0.10 * s, lid + 0.16 * s, cx + 0.09 * s, cy + 0.28 * s,
                   fill=color, width=thin, capstyle="round")


class ChipPanel(tk.Frame):
    """已置顶窗口的砖块区。

    每块砖 = 极简圆角卡片：左侧一条强调色、中间标题（过长省略）、右侧垃圾筒。
    点砖块正文把那个窗口提到前台，点垃圾筒取消它的置顶。
    """

    def __init__(self, parent, on_activate, on_unpin, on_menu, on_hover=None,
                 height: int = 0) -> None:
        super().__init__(parent, bg=TRAY, height=height or px(178))
        self.pack_propagate(False)
        self._on_activate, self._on_unpin = on_activate, on_unpin
        self._on_menu, self._on_hover = on_menu, on_hover
        self._items: list[tuple[int, str]] = []
        self._geo: list[tuple[int, str, int, int, int]] = []
        self._hover, self._hover_trash = 0, False
        self._press: tuple[int, bool] | None = None
        self._sel = 0
        self._accent = ACCENT
        self.ch = px(25)
        self.gap = px(7)
        self.padx, self.pady = px(10), px(9)
        self.trash = px(20)
        self.r = RADIUS
        self._font = tkfont.Font(family=FONT_FAMILY, size=-px(11))
        self.cv = tk.Canvas(self, bg=TRAY, highlightthickness=0, bd=0,
                            yscrollincrement=px(24))
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self._relayout())
        self.cv.bind("<Motion>", self._motion)
        self.cv.bind("<Leave>", self._leave)
        self.cv.bind("<Button-1>", self._down)
        self.cv.bind("<ButtonRelease-1>", self._up)
        self.cv.bind("<Button-3>", self._right)
        self.cv.bind("<MouseWheel>", self._wheel)

    # ---- 数据 ----
    def set_items(self, items) -> None:
        items = [(int(h), str(t or "（无标题窗口）")) for h, t in items]
        if items == self._items:
            return
        order = {h: i for i, (h, _t) in enumerate(self._items)}
        items.sort(key=lambda it: order.get(it[0], 10 ** 6))
        self._items = items
        if self._sel not in {h for h, _ in items}:
            self._sel = 0
        if self._hover not in {h for h, _ in items}:
            self._hover = 0
        self._relayout()

    def set_accent(self, color: str) -> None:
        self._accent = color or ACCENT
        self._draw()

    def focus_set(self) -> None:
        self.cv.focus_set()

    # ---- 布局 ----
    def _avail(self) -> int:
        w = self.cv.winfo_width()
        if w <= 1:
            w = px(320)
        return max(px(80), w - 2 * self.padx)

    def _fit_text(self, title: str, maxw: int) -> str:
        if self._font.measure(title) <= maxw:
            return title
        s = title
        while s and self._font.measure(s + "…") > maxw:
            s = s[:-1]
        return (s + "…") if s else "…"

    def _relayout(self) -> None:
        avail = self._avail()
        # 一块砖独占一行：窄窗口里这样才能把窗口名留出半窗宽度
        cw = avail
        x, y = self.padx, self.pady
        geo = []
        for hwnd, title in self._items:
            if x > self.padx and x + cw > self.padx + avail:
                x = self.padx
                y += self.ch + self.gap
            geo.append((hwnd, title, x, y, cw))
            x += cw + self.gap
        self._geo = geo
        content = y + self.ch + self.pady if geo else max(self.cv.winfo_height(), 1)
        self.cv.configure(scrollregion=(0, 0, avail + 2 * self.padx, content))
        self._draw()

    # ---- 绘制 ----
    def _draw(self) -> None:
        cv = self.cv
        cv.delete("all")
        if not self._geo:
            self._draw_empty()
            return
        for hwnd, title, x, y, w in self._geo:
            sel, hov = hwnd == self._sel, hwnd == self._hover
            # 行：白底 + 细描边；悬停只换一层极浅的填充，选中加一圈强调色描边
            fill = "#f2f2f7" if hov else "#ffffff"
            edge = ACCENT if sel else ("#d1d1d6" if hov else BORDER)
            r, h = self.r, self.ch
            cv.create_image(x, y, anchor="nw",
                            image=aa_round(self, int(w), int(h), r, fill,
                                           "#ffffff", edge, 1.0))
            # 左侧色条：这块砖是“被钉住的”，颜色就是用户选的标记色
            bar_w, bar_h = px(2), h - px(16)
            cv.create_image(x + px(8), y + px(8), anchor="nw",
                            image=aa_round(self, int(bar_w), int(bar_h),
                                           px(1), self._accent, fill))
            # 标题最多显示到半个窗口宽，超出再省略
            try:
                win_w = self.winfo_toplevel().winfo_width()
            except Exception:
                win_w = 0
            cap = max(px(120), win_w // 2 if win_w > 1 else px(155))
            fit = self._fit_text(title, min(w - self.trash - px(20), cap))
            cv.create_text(x + px(17), y + h / 2,
                           text=fit, anchor="w",
                           fill=INK,
                           font=self._font)
            # 右侧垃圾筒
            tcx = x + w - self.trash / 2 - px(4)
            tcy = y + h / 2
            if hov and self._hover_trash:
                rr = self.trash / 2 - px(1)
                cv.create_oval(tcx - rr, tcy - rr, tcx + rr, tcy + rr,
                               fill="#ffe5e3", outline="")
                draw_trash(cv, tcx, tcy, px(13), DANGER, px(1))
            else:
                draw_trash(cv, tcx, tcy, px(13), "#8e8e93", px(1))

    def _draw_empty(self) -> None:
        cv = self.cv
        w = max(cv.winfo_width(), px(200))
        h = max(cv.winfo_height(), px(80))
        cv.create_text(w / 2, h / 2 - px(9), text="暂无置顶窗口",
                       fill=INK, font=(FONT_FAMILY, -px(13)))
        cv.create_text(w / 2, h / 2 + px(11),
                       text="抖动窗口，或按全局热键即可把当前窗口置顶",
                       fill=MUTED, font=(FONT_FAMILY, -px(12)))

    # ---- 交互 ----
    def _hit(self, x: int, y: int):
        for hwnd, _t, cx0, cy0, cw in self._geo:
            if cx0 <= x <= cx0 + cw and cy0 <= y <= cy0 + self.ch:
                return hwnd, (x >= cx0 + cw - self.trash)
        return 0, False

    def _motion(self, e) -> None:
        hit, trash = self._hit(e.x, e.y)
        if hit == self._hover and (not hit or trash == self._hover_trash):
            return
        self._hover, self._hover_trash = hit, trash
        self.cv.configure(cursor="hand2" if hit else "arrow")
        self._draw()
        if self._on_hover:
            self._on_hover(hit)

    def _leave(self, _e=None) -> None:
        if self._hover or self._hover_trash:
            self._hover, self._hover_trash = 0, False
            self.cv.configure(cursor="arrow")
            self._draw()
            if self._on_hover:
                self._on_hover(0)

    def _down(self, e) -> None:
        self._press = self._hit(e.x, e.y)

    def _up(self, e) -> None:
        hit, trash = self._hit(e.x, e.y)
        press, self._press = self._press, None
        if not press or not press[0] or press[0] != hit:
            self._draw()
            return
        if trash:
            self._on_unpin(hit)
        else:
            self._sel = hit
            self._draw()
            self._on_activate(hit)

    def _right(self, e) -> None:
        hit, _trash = self._hit(e.x, e.y)
        if not hit:
            return
        self._sel = hit
        self._draw()
        self._on_menu(e, hit)

    def _wheel(self, e):
        if not self._items:
            return "break"
        self.cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
        return "break"


# 这些窗口天生“不可拖动”，按住左键在上面晃鼠标不应触发抖动置顶
_NO_SHAKE = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
             "topmostpro", "tooltips_class32"}

_MOD_ALIASES = {
    "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift",
    "win": "Win", "windows": "Win", "meta": "Win", "super": "Win",
}
_MOD_VK = {"Ctrl": 0x11, "Alt": 0x12, "Shift": 0x10, "Win": 0x5B}
_MOD_ORDER = ("Ctrl", "Alt", "Shift", "Win")
# 修饰键 vk → 名字（含左右键的扩展码）
_VK_MOD = {
    0x10: "Shift", 0xA0: "Shift", 0xA1: "Shift",
    0x11: "Ctrl", 0xA2: "Ctrl", 0xA3: "Ctrl",
    0x12: "Alt", 0xA4: "Alt", 0xA5: "Alt",
    0x5B: "Win", 0x5C: "Win",
}

# Tk 键名 → 热键里用的名字（其余字母/数字直接大写）
_KEYSYM_TOKEN = {
    "space": "SPACE", "Tab": "TAB", "Return": "ENTER", "KP_Enter": "ENTER",
    "BackSpace": "BACKSPACE", "Insert": "INSERT", "Delete": "DELETE",
    "Home": "HOME", "End": "END", "Prior": "PAGEUP", "Next": "PAGEDOWN",
    "Up": "UP", "Down": "DOWN", "Left": "LEFT", "Right": "RIGHT",
    "Print": "PRINTSCREEN", "Pause": "PAUSE", "Scroll_Lock": "SCROLLLOCK",
    "grave": "`", "minus": "-", "equal": "=", "bracketleft": "[",
    "bracketright": "]", "backslash": "\\", "semicolon": ";",
    "apostrophe": "'", "comma": ",", "period": ".", "slash": "/",
}
for _i in range(1, 25):
    _KEYSYM_TOKEN[f"F{_i}"] = f"F{_i}"


def _immovable(hwnd: int) -> bool:
    """窗口是否根本拖不动（最大化，或铺满整个屏幕）。这种窗口没法靠
    “窗口确实挪了”来判断拖动，只能按鼠标轨迹算抖动。"""
    try:
        if W.user32.IsZoomed(hwnd):
            return True
        r = W.get_rect(hwnd)
        sw = W.user32.GetSystemMetrics(0)
        sh = W.user32.GetSystemMetrics(1)
        return (r[2] - r[0]) >= sw * 0.95 and (r[3] - r[1]) >= sh * 0.95
    except Exception:
        return False


def _norm_mods(text: str) -> str:
    """把「ctrl+alt」「Alt+Ctrl」这类写法规范化成 Ctrl+Alt，非法输入返回空串。"""
    got = set()
    for chunk in str(text or "").replace(" ", "").split("+"):
        name = _MOD_ALIASES.get(chunk.lower())
        if name:
            got.add(name)
    return "+".join(m for m in _MOD_ORDER if m in got)


class App:
    def __init__(self, config: Config, start_hidden: bool = False) -> None:
        self.config = config
        self.self_pid = os.getpid()
        self._msg_q: queue.Queue = queue.Queue()
        self._closing = False
        self._recording = False
        # 快捷功能状态
        self._pinned_at: dict[int, float] = {}   # hwnd -> 置顶时刻
        self._bars: dict[int, tk.Toplevel] = {}  # hwnd -> 顶部色条
        self._bar_owner: dict = {}  # 旧版挂靠记录（保留兼容，不再写入）
        self._bar_geo: dict = {}    # 色条 -> 上次设置的位置尺寸，相同就不重复 set
        self._bar_meta: dict = {}   # 色条 -> 分层窗口状态（hwnd / 位置 / 位图缓存）
        self._bar_click_after = None  # 单击色条后的延时任务（等双击）
        self._topmost_hwnds: set[int] = set()
        # 未置顶窗口被激活时的黄框提示
        self._ring: list[tk.Toplevel] = []
        self._ring_hwnd = 0
        self._ring_until = 0.0
        self._last_fg = 0
        # 拖拽识别（抖动置顶）+ 滚轮调透明
        self._press: tuple[int, int] | None = None
        self._mv = 0  # 本次拖拽收到的 move 事件数（调试日志用）
        self._moved = False
        self._last_xy: tuple[int, int] = (0, 0)
        self._shake: dict = {"hwnd": 0, "dir": 0, "seg": 0.0, "revs": [],
                             "done": False}
        self._alpha_now: dict[int, int] = {}     # hwnd -> 当前透明度百分比
        self._triple: dict = {"hwnd": 0, "t": 0.0, "n": 0}   # 右键三击计数
        # 右键手势状态（拉框截屏 / 三击清屏共用，按下到松开算一次）
        self._rstate: dict = {"shot": False, "tri": False,
                              "x0": 0, "y0": 0, "x1": 0, "y1": 0,
                              "armed": False}
        self._shot_win = None            # 拉框时的全屏遮罩
        self._shot_cv = None
        self._shot_org = (0, 0)
        self._shots: list = []           # 贴图窗口（持有 PhotoImage 引用）
        self._hold_tries: dict[int, int] = {}    # hwnd -> 已补救置顶次数
        self._hold_warned: set[int] = set()
        self._hook_stop = threading.Event()
        self._key_stop = threading.Event()
        self._hotkey_edit = False
        self._last_key: tuple[str, float] = ("", 0.0)
        self._mods_held: set[str] = set()
        self._mods_kind: str | None = None      # 正在录修饰键的那一行
        self._mods_pick: set[str] = set()

        self.root = tk.Tk()
        self.root.title("窗口置顶助手")
        self.root.configure(bg=BG)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(px(302), int(sw * 0.92))
        h = min(px(620), int(sh * 0.9))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(min(px(330), w), min(px(400), h))
        # 去掉系统那层浅灰标题栏：整个窗口自己画（深色标题 + 右上角窗口按钮）
        self.root.overrideredirect(True)
        self._maxed = False
        self._normal_geo: tuple[int, int, int, int] | None = None
        self._drag_off: tuple[int, int] | None = None
        self._set_icon()

        self._build_styles()
        self._build_ui()
        self._bind_drag_everywhere()
        self._fit_height()
        self.root.update_idletasks()
        self._apply_chrome()

        self.hotkey = HK.HotkeyListener(self._on_hotkey_fired)
        self._register_hotkey(silent=True)

        self.tray = Tray(self)
        self.tray.start()
        # 托盘起来后按当前状态补一次图标（启动时若没有置顶窗口就是灰色）
        self._icon_colored = None
        self._icon_state(getattr(self, "_icon_want", False))

        threading.Thread(target=W.run_mouse_hook,
                         args=(self._on_mouse, self._hook_stop), daemon=True).start()
        threading.Thread(target=W.run_keyboard_hook,
                         args=(self._on_key, self._key_stop), daemon=True).start()

        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.config.save()  # 首次运行就把 INI 落到 exe 旁边，方便手工改
        self.root.after(60, self._drain_queue)
        self.root.after(200, self.refresh_list)
        self.root.after(150, self._marker_tick)
        self._breath_t0 = time.time()
        self.root.after(80, self._breath_tick)
        self.root.after(3000, self._periodic)
        self.root.after(4000, self.update_on_start)

        if start_hidden:
            self.root.withdraw()
            self.root.after(600, self._first_hide_hint)

    # ================= 外观 =================
    def _set_icon(self, colored: bool = True) -> None:
        """窗口左上角图标：直接从随包的 ico 读，不用 Pillow。没人置顶时换灰色版。"""
        try:
            from trayicon import icon_path, load_icon, ICON_BIG, ICON_SMALL, WM_SETICON
            path = icon_path(gray=not colored)
            if not path:
                return
            # Tk 的 winfo_id 是子窗口，标题栏图标要挂在顶层窗口上
            hwnd = W.root_window(self.root.winfo_id())
            for kind in (ICON_BIG, ICON_SMALL):
                hicon = load_icon(path)
                if hicon:
                    W.user32.SendMessageW(hwnd, WM_SETICON, kind, hicon)
        except Exception:
            pass

    def _icon_state(self, colored: bool) -> None:
        """窗口图标 + 托盘图标一起切换：有置顶任务彩色，没有置灰。"""
        if getattr(self, "_icon_colored", None) == colored:
            return
        self._icon_colored = colored
        self._icon_want = colored
        self._set_icon(colored)
        tray = getattr(self, "tray", None)
        if tray is not None:
            try:
                tray.set_active(colored)
            except Exception:
                pass

    def _build_styles(self) -> None:
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass

        self.f_body = (FONT_FAMILY, -px(13))
        self.f_small = (FONT_FAMILY, -px(12))
        self.f_head = (FONT_FAMILY, -px(15), "bold")
        self.f_sub = (FONT_FAMILY, -px(11))
        self.f_heading = (FONT_FAMILY, -px(13), "bold")

        st.configure("Primary.TButton", background=ACCENT, foreground="white",
                     borderwidth=0, focuscolor=ACCENT, padding=(px(14), px(7)),
                     font=self.f_body)
        st.map("Primary.TButton", background=[("active", ACCENT_HOVER),
                                              ("disabled", "#b8c3d6")])

        st.configure("Ghost.TButton", background="#ffffff", foreground=INK_SOFT,
                     bordercolor=BORDER, lightcolor="#ffffff", darkcolor="#ffffff",
                     borderwidth=px(1), relief="solid",
                     focuscolor="#ffffff", padding=(px(12), px(6)),
                     font=self.f_body)
        st.map("Ghost.TButton", background=[("active", "#eef1f6")],
               bordercolor=[("active", "#cfd6e3")])

        st.configure("Tiny.TButton", background="#ffffff", foreground=INK_SOFT,
                     bordercolor=BORDER, lightcolor="#ffffff", darkcolor="#ffffff",
                     borderwidth=px(1), relief="solid",
                     focuscolor="#ffffff", padding=(px(7), px(6)),
                     font=self.f_small)
        st.map("Tiny.TButton", background=[("active", "#eef1f6")],
               bordercolor=[("active", "#cfd6e3")])

        # 窄版操作按钮：一行塞三个，字号/内边距都收一号
        st.configure("Act.TButton", background=ACCENT, foreground="white",
                     borderwidth=0, focuscolor=ACCENT, padding=(px(6), px(5)),
                     font=self.f_small)
        st.map("Act.TButton", background=[("active", ACCENT_HOVER),
                                          ("disabled", "#b8c3d6")])
        st.configure("ActGhost.TButton", background="#ffffff", foreground=INK_SOFT,
                     bordercolor=BORDER, lightcolor="#ffffff", darkcolor="#ffffff",
                     borderwidth=px(1), relief="solid", focuscolor="#ffffff",
                     padding=(px(6), px(5)), font=self.f_small)
        st.map("ActGhost.TButton", background=[("active", "#eef1f6")],
               bordercolor=[("active", "#cfd6e3")])

        st.configure("TCheckbutton", background=BG, foreground=INK_SOFT,
                     focuscolor=BG, font=self.f_small)
        st.map("TCheckbutton", background=[("active", BG)])
        st.configure("Bar.Horizontal.TScale", background=BG, troughcolor="#dfe3ec",
                     borderwidth=0, sliderthickness=px(14))
        st.configure("TEntry", fieldbackground=CARD, bordercolor=BORDER,
                     lightcolor=BORDER, darkcolor=BORDER, padding=px(6),
                     font=self.f_body)
        # 透明度那行的修饰键输入框：压扁一点，别把这一行撑高
        st.configure("Mods.TEntry", fieldbackground=CARD, bordercolor=BORDER,
                     lightcolor=BORDER, darkcolor=BORDER,
                     padding=(px(6), px(1)), font=self.f_small)
        # 录入中：描蓝边，和顶部全局热键框保持一样的“正在录”观感
        st.configure("ModsEdit.TEntry", fieldbackground=CARD, bordercolor=ACCENT,
                     lightcolor=ACCENT, darkcolor=ACCENT,
                     padding=(px(6), px(1)), font=self.f_small)

        # 顶部黑块里的热键框：深色底、浅色字，占用时偏红，录入时描蓝边
        st.configure("Hotkey.TEntry", fieldbackground="#2c2c2e",
                     foreground="#ffffff", bordercolor="#3a3a3c",
                     lightcolor="#3a3a3c", darkcolor="#3a3a3c", insertcolor="#ffffff",
                     padding=(px(4), px(4)), font=self.f_small)
        st.configure("HotkeyEdit.TEntry", fieldbackground="#2c2c2e",
                     foreground="#ffffff", bordercolor=ACCENT,
                     lightcolor=ACCENT, darkcolor=ACCENT, insertcolor="#ffffff",
                     padding=(px(4), px(4)), font=self.f_small)
        st.configure("HotkeyBad.TEntry", fieldbackground="#3a1f22",
                     foreground="#ff9f9a", bordercolor="#6b2b2b",
                     lightcolor="#6b2b2b", darkcolor="#6b2b2b", insertcolor="#ff9f9a",
                     padding=(px(4), px(4)), font=self.f_small)

    def _build_ui(self) -> None:
        # ---- 顶部黑块：标题 + 副标题 + 全局热键 + 右上角窗口按钮（没有系统标题栏了）----
        head = tk.Frame(self.root, bg=HEAD_BG, height=px(92))
        head.pack(fill="x")
        head.pack_propagate(False)
        self._head = head

        # 左上角：开机自启（贴在标题栏最左上，和右上角窗口按钮同一行）
        self.var_autostart = tk.BooleanVar(value=self.config.autostart_enabled())
        auto = tk.Frame(head, bg=HEAD_BG)
        auto.place(x=px(10), y=px(12), anchor="nw")
        sw_auto = Toggle(auto, self.var_autostart, self.apply_autostart,
                         bg=HEAD_BG)
        sw_auto.pack(side="left")
        self._auto_sw = sw_auto
        lbl_auto = tk.Label(auto, text="开机自启", bg=HEAD_BG, fg="#8e8e93",
                            font=self.f_sub, cursor="hand2")
        lbl_auto.pack(side="left", padx=(px(7), 0))

        def _toggle_auto(_e=None):
            self.var_autostart.set(not self.var_autostart.get())
            self.apply_autostart()

        for wdg in (auto, lbl_auto):
            self._tap_bind(wdg, _toggle_auto)

        # 左边先建：窗口按钮 / 热键块用 place 叠在上面，所以必须后建（Tk 后建的在上层）
        left = tk.Frame(head, bg=HEAD_BG)
        left.pack(side="left", fill="both", expand=True, padx=(px(10), px(8)))
        # 标题与副标题从底部往上排，让整块的底边和右边热键块底边对齐
        sub = tk.Label(left, text=f"TopMost Pro v{VERSION}", bg=HEAD_BG,
                       fg="#a1a1a6", font=self.f_sub)
        sub.pack(side="bottom", anchor="w", pady=(0, px(9)))
        title = tk.Label(left, text="窗口置顶助手", bg=HEAD_BG, fg="white",
                         font=self.f_head)
        title.pack(side="bottom", anchor="w", pady=(0, px(2)))

        # 右上角：最小化 / 最大化·还原 / 关闭
        cap = tk.Frame(head, bg=HEAD_BG)
        cap.place(relx=1.0, y=px(6), x=-px(7), anchor="ne")
        for kind, cmd in (("min", self.win_min), ("max", self.win_max),
                          ("close", self.hide_to_tray)):
            CaptionButton(cap, kind, cmd, lambda: self._maxed).pack(
                side="left", padx=px(1))

        # 右侧：全局热键（底边与左边标题块对齐，视觉上一条水平底线）
        hright = tk.Frame(head, bg=HEAD_BG)
        hright.place(relx=1.0, rely=1.0, y=-px(9), x=-px(8), anchor="se")
        tk.Label(hright, text="全局热键", bg=HEAD_BG, fg="#a1a1a6",
                 font=self.f_sub).pack(anchor="e")
        self.var_hotkey = tk.StringVar(value=self.config.get("hotkey"))
        self.ent_hotkey = RoundEntry(hright, self.var_hotkey, HEAD_BG,
                                     style="Hotkey.TEntry", font=self.f_sub,
                                     min_width=px(60), pad_y=px(5))
        self.ent_hotkey.pack(anchor="e", pady=(px(2), 0))
        # 点进输入框后直接敲组合键，敲完立即生效（不需要“录制”按钮）
        self.ent_hotkey.bind("<KeyPress>",
                             lambda e: self._hotkey_keypress(e, "main"))
        self.ent_hotkey.bind("<FocusIn>", lambda e: self._hotkey_focus("main"))
        self.ent_hotkey.bind("<FocusOut>", lambda e: self._hotkey_blur("main"))
        self.ent_hotkey.bind("<Button-1>", lambda e: self.ent_hotkey.focus_set())

        auto.lift()          # 后建的 left/cap/hright 会盖住左上角，把自启开关提上来

        # 黑块整条都能拖着走窗口（双击 = 最大化 / 还原）
        for wdg in (head, left, title, sub):
            wdg.bind("<Button-1>", self._drag_begin)
            wdg.bind("<B1-Motion>", self._drag_move)
            wdg.bind("<Double-Button-1>", lambda e: self.win_max())

        # ---- 已置顶窗口：只显示置顶中的窗口，一块一块的砖（标题 + 垃圾桶）----
        card = tk.Frame(self.root, bg=CARD, highlightbackground=BORDER,
                        highlightthickness=1)
        card.pack(fill="x", padx=px(10), pady=(px(12), 0))
        self._card = card
        card.bind("<Configure>",
                  lambda e: self._round_card(e.width, e.height))

        hdr = tk.Frame(card, bg=CARD)
        hdr.pack(fill="x", padx=px(10), pady=(px(7), px(2)))
        tk.Label(hdr, text="已置顶窗口", bg=CARD, fg=INK,
                 font=self.f_heading).pack(side="left")
        self.lbl_count = tk.Label(hdr, text="", bg=CARD, fg=MUTED,
                                  font=self.f_sub)
        self.lbl_count.pack(side="left", padx=(px(8), 0))
        # 次级动作：无边框蓝字（Apple 的 borderless 按钮），不跟正文抢视觉重量
        self.btn_clear = RoundButton(hdr, "全部取消", self.action_clear_all,
                                     "plain", font=self.f_sub,
                                     width=px(68), height=px(22), bg=CARD)
        self.btn_clear.pack(side="right")

        # 高度只留 3 行砖块：上下内边距 + 3×砖高 + 2×行距（再多就滚动）
        self.chips = ChipPanel(card, self._activate_one, self._unpin_one,
                               self._chip_menu, self._chip_hover,
                               height=px(107))
        self.chips.pack(fill="x", padx=px(6), pady=(0, px(8)))
        self.chips.set_accent(self.config.get("marker_color"))

        # ---- 透明度只用滚轮调（已去掉滑块与“应用”按钮） ----
        self.var_alpha = tk.IntVar(value=self.config.get_int("alpha"))
        quick2 = tk.Frame(self.root, bg=BG)
        quick2.pack(fill="x", padx=px(10), pady=(px(10), px(0)))
        self.var_wheel = tk.BooleanVar(value=self.config.get_bool("wheel_alpha"))
        self._check(quick2, "", self.var_wheel, self.apply_quick,
                    tip="滚轮调整鼠标所指窗口的透明度").pack(side="left")
        self.var_wheel_mods = tk.StringVar(value=self.config.get("wheel_mods"))
        self.ent_wmods = RoundEntry(quick2, self.var_wheel_mods, BG,
                                    style="Mods.TEntry", font=self.f_small)
        self.ent_wmods.pack(side="left", padx=px(4), pady=px(1))
        self._mods_bind(self.ent_wmods, "wheel")
        tk.Label(quick2, text="+ 滚轮调整窗口透明度", bg=BG,
                 fg=INK, font=self.f_small).pack(side="left")

        # ---- 右键三击清屏：只留当前窗口，其余全部最小化 ----
        self.var_triple = tk.BooleanVar(value=self.config.get_bool("triple_clear"))
        quick4 = tk.Frame(self.root, bg=BG)
        quick4.pack(fill="x", padx=px(10), pady=(px(3), px(0)))
        self._check(quick4, "", self.var_triple, self.apply_quick,
                    tip="右键三击的窗口留下，其余窗口最小化").pack(side="left")
        self.var_triple_mods = tk.StringVar(
            value=self.config.get("triple_mods"))
        self.ent_tmods = RoundEntry(quick4, self.var_triple_mods, BG,
                                    style="Mods.TEntry", font=self.f_small)
        self.ent_tmods.pack(side="left", padx=px(4), pady=px(1))
        self._mods_bind(self.ent_tmods, "triple")
        tk.Label(quick4, text="+ 右键三击当前窗口清屏", bg=BG, fg=INK,
                 font=self.f_small).pack(side="left")

        # ---- 右键拉框截屏：截下来的那块贴在最前面，可拖动 ----
        self.var_shot = tk.BooleanVar(value=self.config.get_bool("shot_pin"))
        quick5 = tk.Frame(self.root, bg=BG)
        quick5.pack(fill="x", padx=px(10), pady=(px(3), px(0)))
        self._check(quick5, "", self.var_shot, self.apply_quick,
                    tip="按住修饰键拖右键框一块屏幕，松手后贴图置顶").pack(side="left")
        self.var_shot_mods = tk.StringVar(value=self.config.get("shot_mods"))
        self.ent_shmods = RoundEntry(quick5, self.var_shot_mods, BG,
                                    style="Mods.TEntry", font=self.f_small)
        self.ent_shmods.pack(side="left", padx=px(4), pady=px(1))
        self._mods_bind(self.ent_shmods, "shot")
        tk.Label(quick5, text="+ 右键拉伸截屏置顶", bg=BG, fg=INK,
                 font=self.f_small).pack(side="left")

        # ---- 开关列表：一行一项，等距排列（不再分组、不再有小标题）----
        q1 = tk.Frame(self.root, bg=BG)
        q1.pack(fill="x", padx=px(10), pady=(px(3), 0))
        self.var_shake = tk.BooleanVar(value=self.config.get_bool("shake_pin"))
        self._check(q1, "拖拽窗口抖动", self.var_shake, self.apply_quick,
                    tip=lambda: f"来回抖 {self.config.get('shake_times')} 次置顶 / 取消置顶").pack(side="left")
        self.var_shake_times = tk.StringVar(value=self.config.get("shake_times"))
        self._spin(q1, self.var_shake_times, 2, 6).pack(side="left", padx=px(3))
        tk.Label(q1, text="次置顶/取消", bg=BG, fg=INK,
                 font=self.f_small).pack(side="left")

        q2 = tk.Frame(self.root, bg=BG)
        q2.pack(fill="x", padx=px(10), pady=(px(3), 0))
        self.var_marker = tk.BooleanVar(value=self.config.get_bool("marker"))
        self._check(q2, "顶部呼吸灯", self.var_marker, self.apply_quick,
                    tip="置顶窗口顶部显示呼吸灯，点击取消置顶").pack(side="left")
        # 色条颜色：一条彩虹色带，点或拖任意位置自由取色
        self.pick_marker = HueSlider(q2, self.config.get("marker_color"),
                                     self.pick_marker_color, width=px(150))
        self.pick_marker.pack(side="left", padx=(px(8), 0))

        # 未置顶窗口点开时描黄边（有置顶窗口压着时找得到它）
        q2b = tk.Frame(self.root, bg=BG)
        q2b.pack(fill="x", padx=px(10), pady=(px(3), 0))
        self.var_ring = tk.BooleanVar(value=self.config.get_bool("click_ring"))
        self._check(q2b, "点击未置顶窗口描边", self.var_ring, self.apply_quick,
                    tip="被遮挡的窗口点开时闪黄框 2 秒").pack(side="left")

        q3 = tk.Frame(self.root, bg=BG)
        q3.pack(fill="x", padx=px(10), pady=(px(3), 0))
        self.var_autounpin = tk.BooleanVar(value=self.config.get_bool("auto_unpin"))
        self._check(q3, "", self.var_autounpin, self.apply_quick,
                    tip=lambda: f"钉满 {self.config.get('unpin_minutes')} 分钟后自动取消置顶").pack(side="left")
        self.var_unpin_min = tk.StringVar(value=self.config.get("unpin_minutes"))
        self._spin(q3, self.var_unpin_min, 1, 1440).pack(side="left", padx=px(3))
        tk.Label(q3, text="分钟后取消置顶", bg=BG, fg=INK,
                 font=self.f_small).pack(side="left")

        # ---- 自动更新：启动后查 GitHub，有新版后台下好，重启生效 ----
        q4 = tk.Frame(self.root, bg=BG)
        q4.pack(fill="x", padx=px(10), pady=(px(3), 0))
        self.var_update = tk.BooleanVar(value=self.config.get_bool("auto_update"))
        self._check(q4, "自动检查更新", self.var_update, self.apply_quick,
                    tip="启动后查 GitHub 上的新版本，下载完成后重启生效").pack(side="left")
        self.lbl_update = tk.Label(q4, text="", bg=BG, fg=MUTED,
                                   font=self.f_small, cursor="hand2")
        self.lbl_update.pack(side="left", padx=(px(8), 0))
        self.lbl_update.bind("<Button-1>", lambda e: self.update_click())
        self._update_state = "idle"
        self._update_retried = False

        # ---- 状态栏：和顶部同色的深色条，白字 ----
        sbar = tk.Frame(self.root, bg=HEAD_BG)
        sbar.pack(fill="x", side="bottom")
        tk.Frame(self.root, bg="#3a3a3c", height=1).pack(fill="x", side="bottom")
        self.status = tk.Label(sbar, text="抖动窗口即可置顶 · 点砖块激活窗口，点右侧垃圾桶取消",
                               bg=HEAD_BG,
                               fg="#e5e5ea", anchor="w", padx=px(10),
                               pady=px(6), font=self.f_sub)
        self.status.pack(side="left", fill="x", expand=True)

    def _fit_height(self) -> None:
        """窗口高度按内容自适应。"""
        self.root.update_idletasks()
        w = self.root.winfo_width()
        if w <= 1:
            w = px(372)
        sh = self.root.winfo_screenheight()
        h = min(self.root.winfo_reqheight() + px(8), int(sh * 0.94))
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.after(10, self._round_region)

    # ================= 自绘窗口边框（没有系统标题栏） =================
    def _apply_chrome(self) -> None:
        """无边框窗口想留在任务栏里，得自己补 WS_EX_APPWINDOW 并去 TOOLWINDOW。"""
        try:
            hwnd = W.root_window(int(self.root.winfo_id()))
            ex = W.get_exstyle(hwnd)
            W.set_exstyle(hwnd, (ex | 0x00040000) & ~0x00000080)
            # 无边框窗口没有系统阴影，给窗口类补一个 CS_DROPSHADOW 撑点立体感
            try:
                cls = ctypes.windll.user32.GetClassLongPtrW(hwnd, -26)
                ctypes.windll.user32.SetClassLongPtrW(hwnd, -26,
                                                      cls | 0x00020000)
            except Exception:
                pass
            W.user32.ShowWindow(hwnd, 0)
            W.user32.ShowWindow(hwnd, 5)
        except Exception:
            pass
        self._round_region()
        self._round_card()

    def _round_card(self, w: int = 0, h: int = 0) -> None:
        """“已置顶窗口”卡片的外框也切圆角，和窗口本身呼应。"""
        card = getattr(self, "_card", None)
        if card is None:
            return
        try:
            if w <= 2 or h <= 2:
                w, h = card.winfo_width(), card.winfo_height()
            if w <= 2 or h <= 2:
                # 还没排版完，稍后再切
                self.root.after(120, self._round_card)
                return
            r = px(10)
            rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1,
                                                         r * 2, r * 2)
            if rgn:
                ctypes.windll.user32.SetWindowRgn(card.winfo_id(), rgn, True)
        except Exception:
            pass

    def _round_region(self) -> None:
        """窗口四角切圆（最大化时不切），贴近 Win11 的圆角观感。"""
        try:
            hwnd = W.root_window(int(self.root.winfo_id()))
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if w <= 1 or h <= 1:
                return
            r = 0 if self._maxed else px(12)
            rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1,
                                                         r * 2, r * 2)
            ctypes.windll.user32.SetWindowRgn(hwnd, rgn, True)
        except Exception:
            pass
        self._round_card()

    # 这些控件“点”是在用它，拖动容易误操作，就不带走窗口
    _NO_DRAG_CLASS = {"Entry", "Text", "Button", "Listbox", "Scrollbar",
                      "TScale", "TSpinbox", "TCombobox", "Menu",
                      "TEntry", "TText", "TButton", "TCombobox",
                      "TSpinbox", "TScale", "TScrollbar", "TListbox"}

    def _bind_drag_everywhere(self) -> None:
        """整块面板任意位置都能按住拖动（输入框、自绘控件除外）。

        绑在顶层窗口的 bindtag 上，子控件的鼠标事件会冒泡到这里，
        所以不用逐个控件去绑。
        """
        for seq, fn in (("<Button-1>", self._drag_begin),
                        ("<B1-Motion>", self._drag_move),
                        ("<ButtonRelease-1>", self._drag_end)):
            try:
                self.root.bind(seq, fn, add="+")
            except Exception:
                pass

    def _drag_allowed(self, w, e=None) -> bool:
        try:
            if w is None:
                return True
            if w.winfo_class() in self._NO_DRAG_CLASS:
                return False
            if isinstance(w, RoundEntry):
                return False
            # 自绘控件（开关、色相条、砖块、窗口按钮、数字框…）全是 Canvas
            if isinstance(w, tk.Canvas):
                # 砖块列表例外：压在砖块上算点它，压在空白处照样能拖窗口
                if e is not None and w is self.chips.cv:
                    return not self.chips._hit(e.x, e.y)[0]
                return False
        except Exception:
            return False
        return True

    def _drag_begin(self, event) -> None:
        if self._maxed or not self._drag_allowed(getattr(event, "widget", None), event):
            w = getattr(event, "widget", None)
            self._dbg(f"drag 忽略 cls={getattr(w, 'winfo_class', lambda: '?')()} "
                      f"w={str(w)[:28]}")
            self._drag_off = None
            return
        self._drag_off = (event.x_root - self.root.winfo_x(),
                          event.y_root - self.root.winfo_y())

    def _drag_move(self, event) -> None:
        if self._maxed or not self._drag_off:
            return
        x = event.x_root - self._drag_off[0]
        y = event.y_root - self._drag_off[1]
        self.root.geometry(f"+{x}+{y}")

    def _drag_end(self, event) -> None:
        self._drag_off = None

    def win_min(self) -> None:
        """最小化：无边框窗口真最小化容易“消失又找不回来”，统一收进托盘。"""
        self.hide_to_tray(toast="已收进托盘 · 双击托盘图标或再运行一次程序即可唤回")

    def win_max(self) -> None:
        """最大化 / 还原：最大化时铺满工作区（避开任务栏）。"""
        if self._maxed:
            self._maxed = False
            if self._normal_geo:
                w, h, x, y = self._normal_geo
                self.root.geometry(f"{w}x{h}+{x}+{y}")
        else:
            self._normal_geo = (self.root.winfo_width(), self.root.winfo_height(),
                                self.root.winfo_x(), self.root.winfo_y())
            self._maxed = True
            left, top, right, bottom = _work_area()
            self.root.geometry(f"{right - left}x{bottom - top}+{left}+{top}")
        self.root.after(30, self._round_region)

    def _check(self, parent, text, var, cmd, tip=None):
        """胶囊开关 + 文字：点开关或文字都能切换。

        tip：这一项的说明，点完立刻显示在底边栏（可传字符串或返回字符串的函数）。
        """
        def fire() -> None:
            cmd()
            if tip:
                t = tip() if callable(tip) else tip
                self.set_status(f"{'已开启' if var.get() else '已关闭'} · {t}")

        box = tk.Frame(parent, bg=BG, cursor="hand2")
        sw = Toggle(box, var, fire)
        sw.pack(side="left", pady=px(1))
        if not text:
            self._tap_bind(box, lambda e: (var.set(not var.get()), fire()))
            return box
        lbl = tk.Label(box, text=text, bg=BG, fg=INK, font=self.f_small,
                       cursor="hand2")
        lbl.pack(side="left", padx=(px(7), 0))

        def toggle(_e=None):
            var.set(not var.get())
            fire()

        for w in (box, lbl):
            self._tap_bind(w, toggle)
        return box

    def _tap_bind(self, w, fn) -> None:
        """只有“真的单击”才执行 fn；按下后拖动了窗口就不再算点击。

        不这样做的话，开关行整条都吃掉了按下事件，面板上大部分区域就没法拖着走了。
        """
        def press(e):
            self._tap_pos = (e.x_root, e.y_root)

        def release(e):
            p = getattr(self, "_tap_pos", None)
            if p and abs(e.x_root - p[0]) <= px(4) and abs(e.y_root - p[1]) <= px(4):
                fn(e)

        w.bind("<Button-1>", press, add="+")
        w.bind("<ButtonRelease-1>", release, add="+")

    def _spin(self, parent, var, lo, hi):
        """数字微调框：白底输入框 + 自绘抗锯齿三角，点箭头或直接输入。"""
        return NumSpin(parent, var, lo, hi, self.apply_quick,
                       font=(FONT_FAMILY, -px(12)))

    # ================= 砖块刷新 =================
    def refresh_list(self) -> None:
        """只把「已置顶」的窗口收进砖块区（不再枚举所有进程）。"""
        if not hasattr(self, "chips"):
            return
        try:
            wins = W.snapshot(exclude_pids={self.self_pid})
        except Exception as exc:
            self.set_status(f"枚举窗口失败：{exc}")
            return

        top = [w for w in wins if w.topmost]
        self._topmost_hwnds = {w.hwnd for w in top}
        top.sort(key=lambda w: w.title.lower())
        self.chips.set_items([(w.hwnd, w.title) for w in top])
        self.lbl_count.config(text=f"{len(top)} 个" if top else "")
        if hasattr(self, "btn_clear"):
            self.btn_clear.set_enabled(bool(top))
        self._icon_state(bool(top))

    def set_status(self, text: str) -> None:
        self.status.config(text=text)

    # ================= 操作 =================
    def _mark_pinned(self, hwnd: int) -> None:
        """记录置顶时刻，供「N 小时后自动取消」倒计时。"""
        self._pinned_at[hwnd] = time.time()

    def _unpin_one(self, hwnd: int) -> None:
        """点砖块右侧的垃圾桶：把这个窗口从置顶里摘掉。"""
        if not W.user32.IsWindow(hwnd):
            self.refresh_list()
            return
        title = W.get_title(hwnd)
        W.set_topmost(hwnd, False)
        self._pinned_at.pop(hwnd, None)
        self.config.save()
        self.refresh_list()
        self.set_status(f"已取消置顶：{title[:34]}")

    def _activate_one(self, hwnd: int) -> None:
        """点砖块正文：把那个窗口提到最前（最小化的先还原）。"""
        if not W.user32.IsWindow(hwnd):
            self.refresh_list()
            return
        try:
            if W.user32.IsIconic(hwnd):
                W.user32.ShowWindow(hwnd, 9)      # SW_RESTORE
            W.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        self.set_status(f"已切到：{W.get_title(hwnd)[:34]}")

    def _chip_hover(self, hwnd: int) -> None:
        """鼠标停在砖块上时，状态栏显示完整标题（砖块里是省略过的）。"""
        if not hwnd:
            return
        try:
            self.set_status(f"{W.get_title(hwnd)[:52]}")
        except Exception:
            pass

    def _chip_menu(self, event, hwnd: int) -> None:
        cls = W.get_class(hwnd)
        title = W.get_title(hwnd)
        excluded = cls.lower() in {c.lower() for c in self.config.no_mark()}
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="切到这个窗口",
                         command=lambda: self._activate_one(hwnd))
        menu.add_command(label="取消置顶",
                         command=lambda: self._unpin_one(hwnd))
        menu.add_separator()
        menu.add_command(
            label=f"{'✓ ' if excluded else ''}不画色条 / 不参与抖动置顶",
            command=lambda: self._toggle_no_mark(cls, title, excluded))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def action_clear_all(self) -> None:
        n = W.clear_all_topmost()
        self._pinned_at.clear()
        self.config.save()
        self.refresh_list()
        self.set_status(f"已清除 {n} 个窗口的置顶状态")

    # ================= 热键（主热键 / 白名单热键共用一套录入逻辑） =================
    # 三行“修饰键”框：和全局热键一样，点进去按真键录（只录修饰键）
    _MODS_SPEC = {
        "wheel": ("wheel_mods", "var_wheel_mods", "ent_wmods"),
        "triple": ("triple_mods", "var_triple_mods", "ent_tmods"),
        "shot": ("shot_mods", "var_shot_mods", "ent_shmods"),
    }

    def _mods_attr(self, kind: str, slot: int):
        return getattr(self, self._MODS_SPEC[kind][slot])

    def _mods_bind(self, ent, kind: str) -> None:
        """修饰键框：不走键盘输入，全部靠按键钩子录。"""
        ent.bind("<Button-1>", lambda e: ent.focus_set())
        ent.bind("<FocusIn>", lambda e: self._mods_focus(kind))
        ent.bind("<FocusOut>", lambda e: self._mods_blur(kind))
        ent.bind("<KeyPress>", lambda e: self._mods_keypress(e, kind))

    def _mods_focus(self, kind: str) -> None:
        # 全局热键框可能还在录，先让它收尾
        if self._hotkey_edit:
            self._hotkey_blur("main")
        self._mods_kind = kind
        self._mods_held = {m for m, vk in _MOD_VK.items() if W.is_key_down(vk)}
        self._mods_pick = set(self._mods_held)
        ent = self._mods_attr(kind, 2)
        try:
            ent.selection_range(0, "end")
        except Exception:
            pass
        try:
            ent.configure(style="ModsEdit.TEntry")
        except Exception:
            pass
        self._show_mods_pick()
        self.set_status("按住要用的修饰键，松手即生效（Ctrl / Alt / Shift / Win 可叠加）；Esc 取消")

    def _show_mods_pick(self) -> None:
        kind = self._mods_kind
        if not kind:
            return
        mods = [m for m in _MOD_ORDER if m in self._mods_pick]
        if not mods:
            return                      # 还没按就保留原来的值，不闪“…” 
        self._mods_attr(kind, 1).set("+".join(mods))

    def _mods_keyup_all(self) -> None:
        """修饰键全松开 → 落定（钩子线程投递过来）。"""
        if self._mods_kind and not self._mods_held:
            self._mods_commit()

    def _mods_commit(self) -> None:
        kind = self._mods_kind
        if not kind:
            return
        mods = [m for m in _MOD_ORDER if m in self._mods_pick]
        self._mods_kind = None
        self._mods_style(kind, "Mods.TEntry")
        if not mods:
            self._mods_attr(kind, 1).set(self.config.get(self._MODS_SPEC[kind][0]))
            self.set_status("至少要按住一个修饰键：Ctrl、Alt、Shift、Win")
        else:
            self._mods_attr(kind, 1).set("+".join(mods))
            self.apply_quick()
        self.chips.focus_set()

    def _mods_cancel(self) -> None:
        kind = self._mods_kind
        if not kind:
            return
        self._mods_kind = None
        self._mods_style(kind, "Mods.TEntry")
        val = self.config.get(self._MODS_SPEC[kind][0])
        self._mods_attr(kind, 1).set(val)
        self.set_status("已取消，保持 " + val)
        self.chips.focus_set()

    def _mods_style(self, kind: str, name: str) -> None:
        try:
            self._mods_attr(kind, 2).configure(style=name)
        except Exception:
            pass

    def _mods_blur(self, kind: str) -> None:
        if self._mods_kind == kind:
            self._mods_commit()

    def _mods_keypress(self, event, kind: str) -> str:
        """Tk 兜底：输入框一律不接收字符，只认 Esc。"""
        if event.keysym == "Escape" and self._mods_kind == kind:
            self._mods_cancel()
            return "break"
        if event.keysym in ("Return", "KP_Enter") and self._mods_kind == kind:
            self._mods_commit()
            return "break"
        return "break"

    _HK_SPEC = {
        "main": ("hotkey", "var_hotkey", "ent_hotkey", "hotkey"),
    }

    def _hk_attr(self, kind: str, slot: int):
        key = self._HK_SPEC[kind][slot]
        return getattr(self, key)

    def _register_hotkey(self, silent: bool = False, kind: str = "main") -> bool:
        cfg_key, _var, _ent, listener_name = self._HK_SPEC[kind]
        text = self.config.get(cfg_key)
        parsed = HK.parse_hotkey(text)
        if not parsed:
            if not silent:
                messagebox.showwarning("热键格式不对",
                                       f"「{text}」无法识别，试试 Ctrl+Alt+T 这种写法")
            return False
        ok = getattr(self, listener_name).start(*parsed)
        self._hotkey_style("Hotkey.TEntry" if ok else "HotkeyBad.TEntry", kind)
        if not silent:
            self.set_status(f"热键 {text} 已生效" if ok else
                            f"热键 {text} 注册失败（可能被其他软件占用，改一下输入框里的组合）")
        return ok


    def _hotkey_style(self, name: str, kind: str = "main") -> None:
        """热键框三态：正常深色 / 被占用偏红 / 录入中描蓝边。"""
        try:
            self._hk_attr(kind, 2).configure(style=name)
        except Exception:
            pass

    def _hotkey_focus(self, kind: str = "main") -> None:
        """点进输入框就开始“录键”：期间用键盘钩子抓真实按键，Alt 也能抓到。"""
        self._hotkey_edit = True
        self._edit_kind = kind
        self._mods_held = {m for m, vk in _MOD_VK.items() if W.is_key_down(vk)}
        ent = self._hk_attr(kind, 2)
        try:
            ent.selection_range(0, "end")
        except Exception:
            pass
        # 录入期间先释放这条热键，避免自己触发自己
        getattr(self, self._HK_SPEC[kind][3]).stop()
        self._hotkey_style("HotkeyEdit.TEntry", kind)
        self.set_status("直接按组合键，例如 Ctrl+Shift+F8（Alt 也可以）；Esc 取消")

    def _hotkey_blur(self, kind: str = "main") -> None:
        self._hotkey_edit = False
        if not getattr(self, self._HK_SPEC[kind][3]).ok:
            self._register_hotkey(silent=True, kind=kind)
        else:
            self._hotkey_style("Hotkey.TEntry", kind)

    def _down_mods(self) -> list[str]:
        """当前按住的修饰键（由键盘钩子自己记录，注入键也准）。"""
        held = self._mods_held
        return [m for m in _MOD_ORDER if m in held]

    def _on_key(self, vk: int, down: bool) -> bool:
        """键盘钩子回调（钩子线程）：录入状态下吞掉按键，转成热键字符串。"""
        name = _VK_MOD.get(vk)
        if name:
            if down:
                self._mods_held.add(name)
            else:
                self._mods_held.discard(name)
            if self._mods_kind:
                if down:
                    self._mods_pick.add(name)
                    self._msg_q.put(("ui", self._show_mods_pick))
                elif not self._mods_held:
                    self._msg_q.put(("ui", self._mods_keyup_all))
                return False
            if self._hotkey_edit and down:
                self._msg_q.put(("ui", lambda m=self._down_mods(): self._show_mods(m)))
            return False
        if self._mods_kind:
            if down and vk == 0x1B:                     # Esc 取消
                self._msg_q.put(("ui", self._mods_cancel))
            return True                                  # 只录修饰键，其它键吞掉
        if not self._hotkey_edit or not down:
            return False
        if vk == 0x1B:                                  # Esc
            self._msg_q.put(("ui", self._cancel_edit))
            return True
        mods = self._down_mods()
        token = HK.format_key(vk)
        self._msg_q.put(("ui", lambda m=mods, t=token: self._commit_hotkey(m, t)))
        return True

    def _edit_var(self):
        return self._hk_attr(getattr(self, "_edit_kind", "main"), 1)

    def _show_mods(self, mods: list[str]) -> None:
        if mods:
            self._edit_var().set("+".join(mods + ["…"]))

    def _cancel_edit(self) -> None:
        kind = getattr(self, "_edit_kind", "main")
        cfg_key = self._HK_SPEC[kind][0]
        self._hk_attr(kind, 1).set(self.config.get(cfg_key))
        self.set_status("已取消，热键保持 " + self.config.get(cfg_key))
        self.chips.focus_set()

    def _commit_hotkey(self, mods: list[str], token: str) -> None:
        var = self._edit_var()
        if token.startswith("VK"):
            self.set_status(f"这个键（{token}）暂不支持，换字母、数字或 F1-F12 试试")
            return
        if not mods:
            var.set(token)
            self.set_status("热键至少要带一个修饰键：Ctrl、Alt、Shift、Win")
            return
        combo = "+".join(mods + [token])
        if not HK.parse_hotkey(combo):
            self.set_status(f"「{combo}」无法注册，换一个键试试")
            return
        now = time.time()
        if combo == self._last_key[0] and now - self._last_key[1] < 0.6:
            return                      # 长按产生的重复 keydown
        self._last_key = (combo, now)
        var.set(combo)
        self.apply_hotkey()
        self.chips.focus_set()           # 结束录入

    def _hotkey_keypress(self, event, kind: str = "main") -> str:
        """兜底：万一钩子被别的程序挡住，用 Tk 事件也能录（Alt 支持较差）。"""
        if not self._hotkey_edit:
            return ""
        key = event.keysym
        if key in ("Escape",):
            self._cancel_edit()
            return "break"
        mods = self._down_mods()
        token = _KEYSYM_TOKEN.get(key) or (key.upper() if len(key) == 1 else None)
        if token:
            self._commit_hotkey(mods, token)
        return "break"

    def apply_hotkey(self) -> None:
        kind = getattr(self, "_edit_kind", "main")
        return self.apply_hotkey_kind(kind)

    def apply_hotkey_kind(self, kind: str) -> None:
        cfg_key = self._HK_SPEC[kind][0]
        text = self._hk_attr(kind, 1).get().strip()
        if not HK.parse_hotkey(text):
            messagebox.showwarning("格式不对", "示例：Ctrl+Alt+T、Ctrl+Shift+F8、Alt+Space")
            return
        self.config.set(cfg_key, text)
        self.config.save()
        self._register_hotkey(kind=kind)

    def _on_hotkey_fired(self) -> None:
        self._msg_q.put(("hotkey", None))


    # ================= 快捷功能 =================
    def apply_quick(self) -> None:
        self.config.set("shake_pin", "1" if self.var_shake.get() else "0")
        self.config.set("marker", "1" if self.var_marker.get() else "0")
        self.config.set("click_ring", "1" if self.var_ring.get() else "0")
        self.config.set("auto_unpin", "1" if self.var_autounpin.get() else "0")
        self.config.set("wheel_alpha", "1" if self.var_wheel.get() else "0")
        self.config.set("triple_clear", "1" if self.var_triple.get() else "0")
        for var, key, lo, hi in (
            (self.var_shake_times, "shake_times", 2, 6),
            (self.var_unpin_min, "unpin_minutes", 1, 1440),
        ):
            try:
                v = max(lo, min(hi, int(float(var.get()))))
            except (ValueError, TypeError):
                v = self.config.get_int(key)
            var.set(str(v))
            self.config.set(key, str(v))
        mods = _norm_mods(self.var_wheel_mods.get())
        if not mods:
            mods = self.config.get("wheel_mods")
            self.set_status("滚轮热键至少要有 Ctrl、Alt、Shift、Win 其中一个")
        self.var_wheel_mods.set(mods)
        self.config.set("wheel_mods", mods)
        tmods = _norm_mods(self.var_triple_mods.get())
        if not tmods:
            tmods = self.config.get("triple_mods")
            self.set_status("清屏热键至少要有 Ctrl、Alt、Shift、Win 其中一个")
        self.var_triple_mods.set(tmods)
        self.config.set("triple_mods", tmods)
        shmods = _norm_mods(self.var_shot_mods.get())
        if not shmods:
            shmods = self.config.get("shot_mods")
            self.set_status("截屏热键至少要有 Ctrl、Alt、Shift、Win 其中一个")
        self.var_shot_mods.set(shmods)
        self.config.set("shot_mods", shmods)
        self.config.set("shot_pin", "1" if self.var_shot.get() else "0")
        auto_upd = bool(self.var_update.get())
        was_upd = self.config.get_bool("auto_update")
        self.config.set("auto_update", "1" if auto_upd else "0")
        self.config.save()
        if auto_upd and not was_upd:
            self.check_updates()
        self._shake_reset()
        try:
            self._sync_markers()
        except Exception:
            pass
        if not self.var_ring.get():
            self._ring_hide()
        bits = []
        if self.var_shake.get():
            bits.append(f"拖拽窗口抖动 {self.var_shake_times.get()} 次置顶/取消")
        if self.var_marker.get():
            bits.append("顶部色条")
        if self.var_ring.get():
            bits.append("未置顶窗口黄边")
        if self.var_autounpin.get():
            bits.append(f"{self.var_unpin_min.get()} 分钟后自动取消")
        if self.var_wheel.get():
            bits.append(f"{mods}+滚轮调整选定窗口透明度")
        if self.var_triple.get():
            bits.append(f"{tmods}+右键三击清屏")
        if self.var_shot.get():
            bits.append(f"{shmods}+右键拖框截屏置顶")
        # 底边栏只在点开关时播报单项说明，这里不再堆一长串功能名
        self.set_status(f"设置已保存 · {len(bits)} 项功能开启" if bits
                        else "设置已保存 · 全部功能关闭")

    # ---------- 顶部色条 ----------
    def _bar_allowed(self, hwnd: int) -> bool:
        """该窗口要不要画色条 / 参与抖动置顶：不规则窗口与手工排除的类名都不要。"""
        if W.get_class(hwnd).lower() in {c.lower() for c in self.config.no_mark()}:
            return False
        # 全屏游戏 / 无边框全屏播放器：色条会挡画面，直接不画（置顶照旧）
        if W.is_fullscreen(hwnd):
            return False
        return not W.is_irregular(hwnd)

    def _toggle_no_mark(self, cls: str, title: str, excluded: bool) -> None:
        self.config.set_no_mark(cls, not excluded)
        self.config.save()
        self._sync_markers()
        self.set_status(f"{cls}（{title[:20]}）" +
                        ("已恢复画色条、参与悬停" if excluded
                         else "已设为不画色条、不参与抖动置顶"))

    def _bar_color(self) -> str:
        return self.config.get("marker_color") or ACCENT

    def _marker_save(self) -> None:
        self._marker_save_job = None
        try:
            self.config.save()
        except Exception:
            pass

    def pick_marker_color(self, color: str) -> None:
        """悬停或点击色带即时换色条颜色（已有色条当场变色）。"""
        if not color:
            return
        self.config.set("marker_color", color)
        # 悬停取色时鼠标一晃就是几十个事件，落盘做 400ms 防抖，别把 ini 写穿
        job = getattr(self, "_marker_save_job", None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._marker_save_job = self.root.after(400, self._marker_save)
        try:
            self.pick_marker.set_value(color)
        except Exception:
            pass
        try:
            self.chips.set_accent(color)
        except Exception:
            pass
        for bar in self._bars.values():
            try:
                self._bar_paint(bar, color=color)
            except Exception:
                pass
        try:
            self._sync_markers()
        except Exception:
            pass
        self.set_status(f"色条颜色已改为 {color}")

    def _marker_tick(self) -> None:
        if self._closing:
            return
        # 只要鼠标还按着（正在拖窗口 / 拉边框），就完全不碰别人的窗口，
        # 否则 120ms 一次的 SetWindowPos 会把对方的拖动、缩放循环打断。
        if getattr(self, "_press", None) is None:
            try:
                self._sync_markers()
            except Exception:
                pass
            try:
                self._edge_tick()
            except Exception:
                pass
            try:
                self._hold_topmost()
            except Exception:
                pass
        self.root.after(120, self._marker_tick)

    def _hold_topmost(self) -> None:
        """看护置顶状态：有些程序（企业微信、部分 Chromium 应用）会自己
        把 WS_EX_TOPMOST 抹掉，这里发现掉了就立刻补回去。只补用户自己钉的窗口，
        不会去动别的窗口。"""
        for hwnd in list(self._pinned_at):
            if not W.user32.IsWindow(hwnd):
                self._pinned_at.pop(hwnd, None)
                self._hold_tries.pop(hwnd, None)
                continue
            if W.is_topmost(hwnd):
                self._hold_tries[hwnd] = 0
                continue
            tries = self._hold_tries.get(hwnd, 0) + 1
            self._hold_tries[hwnd] = tries
            if tries > 60:
                # 死活顶不上去的窗口就别再较劲了
                self._pinned_at.pop(hwnd, None)
                self._hold_tries.pop(hwnd, None)
                self.set_status("这个窗口不允许置顶，已放弃")
                continue
            W.set_topmost(hwnd, True)
            if hwnd not in self._hold_warned:
                self._hold_warned.add(hwnd)
                self.set_status("该程序会自己取消置顶，已自动重新压到最前")

    def _sync_markers(self) -> None:
        if not hasattr(self, "_bars"):
            return
        if not self.config.get_bool("marker"):
            for hwnd in list(self._bars):
                self._destroy_bar(hwnd)
            return
        for hwnd in list(self._bars):
            if hwnd not in self._topmost_hwnds:
                self._destroy_bar(hwnd)
        for hwnd in list(self._topmost_hwnds):
            self._place_bar(hwnd)

    def _bar_rem_ratio(self, hwnd: int) -> float | None:
        """自动取消置顶开着时，返回这个窗口色条还该留多长（0~1）。

        没开自动取消、或者这个窗口不在倒计时里，返回 None = 色条画满整宽。
        """
        try:
            if not self.config.get_bool("auto_unpin"):
                return None
            ts = self._pinned_at.get(hwnd)
            if not ts:
                return None
            minutes = self.config.get_float("unpin_minutes")
            if minutes <= 0:
                return None
            total = minutes * 60.0
            left = total - (time.time() - ts)
            return max(0.0, min(1.0, left / total))
        except Exception:
            return None

    def _place_bar(self, hwnd: int) -> None:
        alive = (W.user32.IsWindow(hwnd) and W.user32.IsWindowVisible(hwnd)
                 and not W.user32.IsIconic(hwnd)
                 # 少数程序会自己把 WS_EX_TOPMOST 抹掉（Foxmail、企微等），
                 # 只要是我们钉的窗口就继续画，置顶由 _hold_topmost 补回去
                 and (W.is_topmost(hwnd) or hwnd in self._pinned_at))
        if not alive:
            self._destroy_bar(hwnd)
            return
        # 不规则形状窗口 / 用户手工排除的类名：不画色条
        if not self._bar_allowed(hwnd):
            self._dbg(f"bar skip allowed hwnd={hwnd:#x}")
            self._destroy_bar(hwnd)
            return
        left, top, right, bottom = W.get_frame_rect(hwnd)
        # 最大化窗口的边框会报到屏幕外（Foxmail 最大化时报的是 -14），
        # 色条画在那儿等于看不见，所以贴回所在显示器的可用区
        try:
            wl, wt, wr, wb = W.work_area(hwnd)
            if top < wt:
                top = wt
            if left < wl:
                left = wl
            if right > wr:
                right = wr
        except Exception:
            pass
        width = right - left
        if width <= px(20) or bottom <= top:
            return
        # 窗口被藏到屏幕外（被最小化没设图标、或者跨到负坐标的副屏）
        # 时不要画色条：Tk 会把负坐标当成“从右边/下边算”，色条就会跑到别处
        if left < -px(800) or top < -px(800) or right < -px(600):
            self._destroy_bar(hwnd)
            return
        bar = self._bars.get(hwnd)
        if bar is None:
            bar = self._create_bar()
            if bar is None:
                return
            self._bars[hwnd] = bar
        # 色条只做自己的事：不动宿主窗口的 owner 和样式。
        # 位置和大小由 UpdateLayeredWindow 一起写（物理坐标，负坐标/跨屏都对），
        # 不走 Tk 的 geometry 字符串——那里 "-N" 表示“距右边 N 像素”。
        try:
            key = (left, top, width, self.BAR_H)
            meta = self._bar_meta.get(bar)
            if meta is None:
                return
            meta["full_w"] = width            # 宿主窗口整宽，倒计时按它换算
            # 开了“自动取消置顶”时，色条按剩余时间从右往左缩，时间到正好消失。
            # 注意：分层窗口的尺寸始终是整宽，缩短只是把右边画成透明，
            # 不然每 60ms 改一次窗口大小，看起来就是一直在闪。
            ratio = self._bar_rem_ratio(hwnd)
            draw_w = width if ratio is None else max(2, int(round(width * ratio)))
            changed = meta.get("draw_w") != draw_w
            if meta["geo"] != key:
                meta["geo"] = key
                changed = True
            if changed:
                meta["draw_w"] = draw_w
                self._bar_paint(bar)
            W.raise_topmost(meta["hwnd"])
        except Exception:
            import traceback
            self._dbg("place_bar fail: " + traceback.format_exc().replace("\n", " | "))

    def _bar_of(self, bar) -> int:
        """反查：这条色条是哪个窗口的。"""
        for h, b in self._bars.items():
            if b is bar:
                return h
        return 0

    def _bar_click(self, bar) -> None:
        """单击色条 = 取消这个窗口的置顶（延迟一点点，好和双击区分）。"""
        hwnd = self._bar_of(bar)
        if not hwnd:
            return
        self._bar_click_hwnd = hwnd
        self._bar_click_after = self.root.after(280, lambda: self._bar_single(hwnd))

    def _bar_single(self, hwnd: int) -> None:
        self._bar_click_after = None
        if not W.user32.IsWindow(hwnd) or not W.is_topmost(hwnd):
            return
        self._unpin_one(hwnd)          # 内部会 refresh_list → 色条随即销毁

    def _bar_double(self, bar) -> None:
        """双击色条 = 跳到那个窗口（不取消置顶）。"""
        after = getattr(self, "_bar_click_after", None)
        if after:
            try:
                self.root.after_cancel(after)
            except Exception:
                pass
            self._bar_click_after = None
        hwnd = self._bar_of(bar)
        if hwnd:
            self._activate_one(hwnd)

    # ---------- 色条呼吸灯 ----------
    BREATH_MS = 60          # 刷新间隔
    BREATH_SEC = 2.8        # 一个完整明暗周期
    BREATH_MIN = 0.45       # 最暗时的不透明度

    def _breath_tick(self) -> None:
        """让所有色条像呼吸一样缓慢明暗：只改贴图时的整体不透明度，位图复用不重画。"""
        nxt = 400                     # 没色条时降到 400ms 一拍，几乎不占 CPU
        if self.config.get_bool("bar_breath") and self._bars:
            nxt = self.BREATH_MS
            ph = (time.time() - self._breath_t0) % self.BREATH_SEC
            k = 0.5 - 0.5 * math.cos(2 * math.pi * ph / self.BREATH_SEC)
            alpha = round(self.BREATH_MIN + (1.0 - self.BREATH_MIN) * k, 3)
            for bar in self._bars.values():
                if bar is getattr(self, "_bar_hover", None):
                    continue                     # 鼠标压着的时候保持全亮，好点
                try:
                    self._bar_paint(bar, opacity=alpha)
                except Exception:
                    pass
        if self._bars:
            self._shrink_tick()
        self.root.after(nxt, self._breath_tick)

    def _shrink_tick(self) -> None:
        """自动取消置顶倒计时：色条右端随时间左移，宽度变了才重贴一次。"""
        if not self.config.get_bool("auto_unpin"):
            return
        expired = False
        for hwnd, bar in list(self._bars.items()):
            ratio = self._bar_rem_ratio(hwnd)
            if ratio is None:
                continue
            if ratio <= 0.0:
                expired = True                  # 色条已经缩没了，到点就取消置顶
                continue
            meta = self._bar_meta.get(bar)
            if not meta or not meta.get("full_w"):
                continue
            target = max(2, int(round(meta["full_w"] * ratio)))
            if abs(target - (meta.get("draw_w") or 0)) >= 2:
                self._place_bar(hwnd)        # 过 2 像素才重贴，避免噪声抖动
        if expired:
            self._check_auto_unpin()

    def _bar_enter(self, bar) -> None:
        """鼠标移到色条上：亮一点 + 手型，明确“这个能点”；呼吸暂停、回到全亮。"""
        self._bar_hover = bar
        try:
            bar.configure(cursor="hand2")
            self._bar_paint(bar, opacity=1.0,
                            color=_mix(self._bar_color(), "#ffffff", 0.35))
        except Exception:
            pass

    def _bar_leave(self, bar) -> None:
        if getattr(self, "_bar_hover", None) is bar:
            self._bar_hover = None
        try:
            bar.configure(cursor="")
            self._bar_paint(bar, opacity=1.0, color=self._bar_color())
        except Exception:
            pass

    def _create_bar(self):
        try:
            bar = tk.Toplevel(self.root)
            bar.overrideredirect(True)
            bar.configure(bg=self._bar_color(), cursor="hand2")
            bar.attributes("-topmost", True)
            # 先摆在屏幕外的一小块，别用 ShowWindow(0) 藏起来：
            # UpdateLayeredWindow 对隐藏窗口会直接失败（之后即使再显示也一直失败），
            # 所以这里让窗口保持“可见但看不见”，第一帧由 _bar_paint 连位置一起写
            bar.geometry("1x1+-4000+-4000")
            bar.update_idletasks()
            hwnd = W.root_window(int(bar.winfo_id()))
            self._dbg(f"bar created tid={bar.winfo_id()} hwnd={hwnd:#x} BAR_H={self.BAR_H}")
            ex = W.get_exstyle(hwnd)
            # 这里**不能**再用 WS_EX_TRANSPARENT：透明窗口收不到鼠标消息，
            # 色条就永远点不动。只留 NOACTIVATE，点它不会把焦点从目标窗口抢走。
            W.set_exstyle(hwnd, (ex & ~W.WS_EX_TRANSPARENT)
                          | W.WS_EX_NOACTIVATE | W.WS_EX_TOOLWINDOW)
            # 转成逐像素透明的分层窗口：颜色由我们自己贴位图，两端才能是圆角
            W.make_layered(hwnd)
            self._bar_meta[bar] = {"hwnd": hwnd, "geo": (0, 0, 0, self.BAR_H),
                                   "img": None, "img_key": None, "img_color": None,
                                   "full_w": 0, "draw_w": 0, "opacity": 1.0,
                                   "shown": False}
            bar.bind("<Button-1>", lambda e: self._bar_click(bar))
            bar.bind("<Double-Button-1>", lambda e: self._bar_double(bar))
            bar.bind("<Enter>", lambda e: self._bar_enter(bar))
            bar.bind("<Leave>", lambda e: self._bar_leave(bar))
            return bar
        except Exception:
            import traceback
            self._dbg("create_bar fail: " + traceback.format_exc().replace("\n", " | "))
            return None

    # ---------- 色条位图（两端圆角的胶囊）----------
    BAR_H = px(5)

    @staticmethod
    def _bar_bgra(w: int, h: int, color: str) -> bytes:
        """画一条两端全圆角的胶囊，返回预乘 alpha 的 BGRA 字节。

        纯 ctypes / 纯 Python 算，不依赖 Pillow：打包成 EXE 后 Pillow 不一定被带上，
        之前就是在这一行抛 ModuleNotFoundError 导致色条整条画不出来。
        抗锯齿用「到边缘的距离」直接换算覆盖度，边缘 1 像素内平滑过渡。
        """
        w, h = max(1, int(w)), max(1, int(h))
        hexs = color.lstrip("#")
        if len(hexs) == 3:
            hexs = "".join(c * 2 for c in hexs)
        cr = int(hexs[0:2], 16) & 255
        cg = int(hexs[2:4], 16) & 255
        cb = int(hexs[4:6], 16) & 255
        r = h / 2.0                      # 端头半径 = 半高，中间就是一条直线
        cy = h / 2.0
        xl, xr = r, w - r                # 两个半圆的圆心
        if w <= h:
            # 倒计时快结束时色条会缩到比高度还窄，这时两端的半圆已经重叠，
            # 当成一个半径 = 半宽的小胶囊画（逐像素，面积很小，随便算）
            r2 = w / 2.0
            cxm, cym = r2, cy
            hw, hh = w / 2.0 - r2, h / 2.0 - r2
            out = bytearray()
            for y in range(h):
                dy = max(0.0, abs(y + 0.5 - cym) - hh)
                for x in range(w):
                    dx = max(0.0, abs(x + 0.5 - cxm) - hw)
                    a = 0.5 + (r2 - math.hypot(dx, dy))
                    a = 0.0 if a <= 0.0 else (1.0 if a >= 1.0 else a)
                    ai = int(a * 255 + 0.5)
                    out += bytes(((cb * ai) // 255, (cg * ai) // 255,
                                  (cr * ai) // 255, ai))
            return bytes(out)
        solid = bytes((cb, cg, cr, 255))
        out = bytearray()
        n_cap = min(int(math.ceil(xl)), w)   # 左侧需要逐像素算的列数
        mid_end = max(n_cap, min(int(math.floor(xr)), w))   # 中间直线段右边界
        hypot = math.hypot
        for y in range(h):
            py = y + 0.5
            dy = py - cy
            row = bytearray()
            for x in range(n_cap):
                d = r - hypot(xl - (x + 0.5), dy)
                a = 0.5 + d                       # 1 像素宽的过渡带
                a = 0.0 if a <= 0.0 else (1.0 if a >= 1.0 else a)
                ai = int(a * 255 + 0.5)
                row += bytes(((cb * ai) // 255, (cg * ai) // 255,
                              (cr * ai) // 255, ai))
            # 中间整段是不透明的直线段，直接成批铺，不用逐像素算
            row += solid * (mid_end - n_cap)
            for x in range(mid_end, w):
                d = r - hypot((x + 0.5) - xr, dy)
                a = 0.5 + d
                a = 0.0 if a <= 0.0 else (1.0 if a >= 1.0 else a)
                ai = int(a * 255 + 0.5)
                row += bytes(((cb * ai) // 255, (cg * ai) // 255,
                              (cr * ai) // 255, ai))
            out += row
        return bytes(out)

    @classmethod
    def _bar_bgra_pad(cls, full_w: int, draw_w: int, h: int, color: str) -> bytes:
        """整宽缓冲：左边 draw_w 是个胶囊，右边剩下的画成全透明。

        窗口尺寸保持宿主窗口整宽不变，倒计时只换位图内容 —— 一直改窗口大小
        会让分层窗口每帧重建，看上去就是频闪。
        """
        cap = cls._bar_bgra(draw_w, h, color)
        if draw_w >= full_w:
            return cap
        pad = b"\x00" * ((full_w - draw_w) * 4)
        step = draw_w * 4
        out = bytearray()
        for y in range(h):
            out += cap[y * step:(y + 1) * step] + pad
        return bytes(out)

    def _bar_paint(self, bar, opacity: float | None = None,
                   color: str | None = None) -> None:
        """把色条贴到分层窗口上；尺寸/颜色变了才重画位图，只改透明度时复用。

        opacity 传 None 表示“沿用上一拍”，这样倒计时重贴位图时不会把呼吸灯的
        当前亮度顶回 1.0（那会看成一下一下地闪）。
        """
        meta = self._bar_meta.get(bar)
        if not meta:
            return
        x, y, w, h = meta["geo"]
        if w <= 1:
            return
        if opacity is not None:
            meta["opacity"] = max(0.0, min(1.0, opacity))
        op = meta.get("opacity", 1.0)
        col = color or self._bar_color()
        draw_w = max(2, min(w, meta.get("draw_w") or w))
        key = (w, draw_w, h, col)
        if meta["img"] is None or meta["img_key"] != key:
            meta["img"] = self._bar_bgra_pad(w, draw_w, h, col)
            meta["img_color"] = col
            meta["img_key"] = key
        W.layered_paint(meta["hwnd"], meta["img"], w, h, x, y,
                        int(round(max(0.0, min(1.0, op)) * 255)))
        if not W.user32.IsWindow(meta["hwnd"]):
            self._dbg(f"bar paint: hwnd invalid {meta['hwnd']} geo={(x, y, w, h)}")

    def _destroy_bar(self, hwnd: int) -> None:
        bar = self._bars.pop(hwnd, None)
        if bar is not None:
            self._bar_owner.pop(bar, None)
            self._bar_geo.pop(bar, None)
            self._bar_meta.pop(bar, None)
            try:
                bar.destroy()
            except Exception:
                pass

    # ---------- 未置顶窗口：点开时描一圈黄边 ----------
    RING_SEC = 2.0

    def _pinned_covers(self, hwnd: int) -> bool:
        """是否真被置顶窗口压住了（有交叠才算，避免没被遮挡时也闪黄框）。"""
        try:
            left, top, right, bottom = W.get_frame_rect(hwnd)
            for h in W.list_windows(include_hidden=True):
                if h == hwnd or not W.get_title(h):
                    continue
                if W.get_pid(h) == self.self_pid:
                    continue
                if not W.is_topmost(h) or W.user32.IsIconic(h):
                    continue
                l2, t2, r2, b2 = W.get_frame_rect(h)
                if (min(right, r2) - max(left, l2) > px(20)
                        and min(bottom, b2) - max(top, t2) > px(20)):
                    return True
        except Exception:
            pass
        return False

    def _ring_create(self) -> None:
        if self._ring:
            return
        for _ in range(4):
            try:
                win = tk.Toplevel(self.root)
                win.overrideredirect(True)
                win.configure(bg="#ffc400")
                win.attributes("-topmost", True)
                win.geometry("1x1+0+0")
                win.withdraw()
                win.update_idletasks()
                hwnd = W.root_window(int(win.winfo_id()))
                ex = W.get_exstyle(hwnd)
                W.set_exstyle(hwnd, ex | W.WS_EX_TRANSPARENT | W.WS_EX_NOACTIVATE
                              | W.WS_EX_TOOLWINDOW)
                self._ring.append(win)
            except Exception:
                return

    def _ring_show(self, hwnd: int) -> None:
        self._ring_create()
        if len(self._ring) < 4:
            return
        self._ring_hwnd = hwnd
        self._ring_until = time.time() + self.RING_SEC
        self._ring_place()

    def _ring_place(self) -> None:
        hwnd = self._ring_hwnd
        if not hwnd:
            return
        if (not W.user32.IsWindow(hwnd) or not W.user32.IsWindowVisible(hwnd)
                or W.user32.IsIconic(hwnd) or W.is_topmost(hwnd)):
            self._ring_hide()
            return
        left, top, right, bottom = W.get_frame_rect(hwnd)
        if right - left < px(40) or bottom - top < px(40):
            self._ring_hide()
            return
        t = px(3)
        w, h = right - left, bottom - top
        geo = (
            f"{w}x{t}+{left}+{top}",                    # 上
            f"{w}x{t}+{left}+{bottom - t}",             # 下
            f"{t}x{h - 2 * t}+{left}+{top + t}",        # 左
            f"{t}x{h - 2 * t}+{right - t}+{top + t}",   # 右
        )
        for win, g in zip(self._ring, geo):
            try:
                win.geometry(g)
                win.deiconify()
                win.lift()
            except Exception:
                pass

    def _ring_hide(self) -> None:
        self._ring_hwnd = 0
        self._ring_until = 0.0
        for win in self._ring:
            try:
                win.withdraw()
            except Exception:
                pass

    def _edge_tick(self) -> None:
        """前台切到「未置顶」窗口时，给它的四条边描黄，2 秒后自动消失。"""
        if not hasattr(self, "var_ring"):
            return
        if not self.var_ring.get():
            if self._ring_hwnd:
                self._ring_hide()
            self._last_fg = W.foreground_window()
            return
        fg = W.foreground_window()
        if fg != self._last_fg:
            self._last_fg = fg
            try:
                if (fg and W.get_pid(fg) != self.self_pid and W.get_title(fg)
                        and not W.user32.IsIconic(fg) and not W.is_topmost(fg)
                        and self._pinned_covers(fg)):
                    self._ring_show(fg)
            except Exception:
                pass
        if self._ring_hwnd:
            if time.time() >= self._ring_until:
                self._ring_hide()
            else:
                self._ring_place()

    # ---------- 拖拽窗口「抖动」置顶 ----------
    def _shake_reset(self) -> None:
        """一次拖拽的抖动状态：方向、当前段长度、最近几次反向的时间。"""
        self._shake = {"hwnd": 0, "dir": 0, "seg": 0.0, "revs": [], "done": False,
                       "cap": False, "tried": False, "skip": "",
                       "px": 0, "py": 0}

    # ---------- 按住 Ctrl+Alt 拖窗口边缘：等比缩放（内容跟着放大缩小） ----------
    def _mods_down(self, spec: str) -> bool:
        """钩子线程：判断一组修饰键是不是都按着。"""
        try:
            for name in str(spec).split("+"):
                vk = _MOD_VK.get(name.strip())
                if vk is None or not W.is_key_down(vk):
                    return False
            return True
        except Exception:
            return False
        self._msg_q.put(("ui", _show))

    def _owner_window(self, hwnd: int, x: int, y: int) -> int:
        """把“按到的那个小窗”换算成它所属的应用主窗。

        企业微信把自绘标题栏做成了独立的顶层窗（TitleBarWindow），点在标题栏上
        WindowFromPoint 拿到的是那条 56px 高的细窗，既画不了色条也没法置顶。
        这里按同一进程 + 该点落在窗口矩形内 + 面积够大，找回真正要钉的窗口。
        """
        if not hwnd:
            return hwnd
        try:
            if not W.is_irregular(hwnd):
                return hwnd
            pid = W.get_pid(hwnd)
            if not pid:
                return hwnd
            best, best_area = hwnd, 0
            for w in W.snapshot(exclude_pids={self.self_pid}):
                if w.pid != pid:
                    continue
                r = W.get_rect(w.hwnd)
                if not (r[0] - px(2) <= x <= r[2] + px(2)
                        and r[1] - px(2) <= y <= r[3] + px(2)):
                    continue
                area = (r[2] - r[0]) * (r[3] - r[1])
                if area > best_area and not W.is_irregular(w.hwnd):
                    best, best_area = w.hwnd, area
            return best
        except Exception:
            return hwnd

    def _shake_prepare(self, x: int, y: int) -> None:
        """按下那一刻把目标窗口的信息取好。

        运行在鼠标钩子线程，所以这里只做「不发消息给别的窗口」的查询：
        取窗口和窗口矩形都是内核调用，不会因为对方卡住而阻塞。
        """
        st = getattr(self, "_shake", None)
        if not st:
            return
        if not self.config.get_bool("shake_pin"):
            return
        try:
            hwnd = int(W.root_window(W.window_from_point(x, y)) or 0)
        except Exception:
            return
        # 命中的可能是程序自己的“标题栏辅助窗 / 阴影层”（企业微信的
        # TitleBarWindow 就是一条 56px 高的独立顶层窗）。这种情况沿着同一个
        # 进程往上找：谁是这个点下面真正的大窗口，就钉谁。
        hwnd = self._owner_window(hwnd, x, y)
        st["hwnd"] = hwnd
        if not hwnd or W.get_pid(hwnd) == self.self_pid:
            st["hwnd"] = 0
            return
        try:
            # 钩子线程里绝对不能用 DWM 查询（DwmGetWindowAttribute 会同步等对方
            # 窗口线程，对方一旦在拖拽/缩放循环里就会把所有鼠标事件卡住——表现
            # 就是“钉住一个 Excel 窗口后，别的窗口拖不动、拉不大”）。
            # GetWindowRect 是内核侧调用，不会发消息给对方。
            rect0 = W.get_rect(hwnd)
        except Exception:
            st["hwnd"] = 0
            return
        st["left0"], st["top0"] = rect0[0], rect0[1]
        st["px"], st["py"] = x, y
        st["cls"] = W.get_class(hwnd)
        if st["cls"].lower() in _NO_SHAKE:
            # 桌面、任务栏这些窗口没有“被拖动”的概念，晃鼠标不该置顶任何东西
            st["hwnd"] = 0
            st["skip"] = "桌面 / 任务栏不参与抖动置顶"
            return
        excluded = {c.lower() for c in self.config.no_mark()}
        if st["cls"].lower() in excluded:
            # 不再“静悄悄不响应”：抖了却什么都没发生最让人困惑
            st["hwnd"] = 0
            st["skip"] = f"{st['cls']} 已设为「不画色条 / 不参与抖动」——砖块右键可恢复"
            self._dbg(f"skip {st['cls']} 在 NoMark 里")
            return
        if W.is_irregular(hwnd):
            st["hwnd"] = 0
            st["skip"] = f"{st['cls']} 是不规则窗口（桌宠/挂件类），不参与抖动置顶"
            return
        # 按在标题栏上就是在拖窗口（资源管理器等窗口挪动时矩形更新滞后，
        # 不能只靠“窗口确实移动了”来判断）
        try:
            band = max(W.user32.GetSystemMetrics(4), px(26))
            cap = (rect0[0] - px(4) <= x <= rect0[2] + px(4)
                   and rect0[1] - px(4) <= y <= rect0[1] + band + px(2)
                   and not _immovable(hwnd))
        except Exception:
            cap = False
        st["cap"] = bool(cap)
        self._dbg(f"press hwnd={hwnd:#x} cls={st['cls']} rect={rect0} cap={cap}")

    @staticmethod
    def _shake_dragged(st: dict, x: int, y: int) -> bool:
        """窗口是不是跟着鼠标一起走了（而不是只有鼠标在晃）。

        真拖窗口时窗口左上角会朝着光标方向移动；在窗口里划选文字、
        在桌面上晃鼠标，窗口一动不动，这里就判为“不是拖拽”。
        一旦确认过一次就记住（拖拽过程中窗口会稍滞后于光标，逐帧比较会误判）。
        """
        if st.get("drag_ok"):
            return True
        try:
            r = W.get_rect(st["hwnd"])
        except Exception:
            return False
        dxw = r[0] - st.get("left0", 0)
        dyw = r[1] - st.get("top0", 0)
        dxm = x - st.get("px", 0)
        dym = y - st.get("py", 0)
        if (abs(dxw) >= px(10) and dxw * dxm > 0) or \
                (abs(dyw) >= px(10) and dyw * dym > 0):
            st["drag_ok"] = True
            return True
        return False

    def _dbg(self, msg: str) -> None:
        """调试日志：INI 里 debug = 1 时才写 TopMostPro.log。"""
        try:
            if not self.config.get_bool("debug"):
                return
        except Exception:
            return
        try:
            with open(_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + msg + "\n")
        except Exception:
            pass

    def _shake_feed(self, x: int, y: int) -> None:
        """运行在鼠标钩子线程：判断这次拖动像不像「来回抖」。

        和正常拖动要区分开，所以卡三件事：
        ① 每段横向位移至少 px(24)（轻微手抖不算）；
        ② 连续的反向必须发生在 0.8 秒内（慢慢来回拖不算）；
        ③ 反向次数到了设定值才触发，且一次拖拽只触发一次。
        """
        st = getattr(self, "_shake", None)
        if not st or st["done"] or not self._moved:
            return
        if not self.config.get_bool("shake_pin"):
            return

        if not st["hwnd"]:
            if st.get("tried"):
                return
            st["tried"] = True
            self._shake_prepare(x, y)
            if not st["hwnd"]:
                st["done"] = True
                return

        dx = x - self._last_xy[0]
        if abs(dx) < px(3):
            return
        d = 1 if dx > 0 else -1
        if st["dir"] == 0:
            st["dir"] = d
            st["seg"] = dx
            return
        if d == st["dir"]:
            st["seg"] += dx
            return

        # 方向反了：上一段够长才算一次有效反向
        if abs(st["seg"]) >= px(24):
            # 只有「窗口本身被拖动」才算：划选文字、在桌面上晃鼠标、
            # 按在最大化窗口里乱晃都不会让窗口矩形变化，一律不计次数。
            if not self._shake_dragged(st, x, y):
                self._dbg(f"rev 跳过：窗口没跟着鼠标走 seg={dx}")
                st["dir"] = d
                return
            now = time.time()
            st["revs"] = [t for t in st["revs"] if now - t <= 0.8]
            st["revs"].append(now)
            self._dbg(f"rev #{len(st['revs'])} seg={st['seg']:.0f} cap={st['cap']}"
                      f" hwnd={st['hwnd']:#x}")
            need = max(2, self.config.get_int("shake_times"))
            if len(st["revs"]) >= need:
                st["done"] = True
                self._msg_q.put(("pin_shake", st["hwnd"]))
        st["dir"] = d
        st["seg"] = dx

    def _pin_shake(self, hwnd: int) -> None:
        """同一个手势两个结果：没置顶就置顶，已置顶就取消。"""
        if not W.user32.IsWindow(hwnd):
            self._dbg(f"pin hwnd={hwnd:#x} 已不存在")
            return
        self._dbg(f"pin hwnd={hwnd:#x} topmost={W.is_topmost(hwnd)}")
        title = W.get_title(hwnd)
        if W.is_topmost(hwnd):
            if not W.set_topmost(hwnd, False):
                return
            self._pinned_at.pop(hwnd, None)
            action = "已取消置顶"
        else:
            if not W.set_topmost(hwnd, True):
                return
            self._mark_pinned(hwnd)
            action = "已置顶"
        self.config.save()
        self.refresh_list()
        self.set_status(f"窗口抖动 {self.config.get('shake_times')} 次，"
                        f"{action}：{title[:26]}"
                        + ("（全屏窗口不画色条）"
                           if action == "已置顶" and W.is_fullscreen(hwnd) else ""))

    # ---------- 白名单：无视其它窗口的置顶遮挡 ----------
    # ---------- 鼠标钩子：拖拽识别 + 滚轮调透明度 ----------
    def _on_mouse(self, kind: str, x: int, y: int, delta: int) -> bool:
        """运行在钩子线程：不能碰 Tk，只更新状态 / 入队。"""
        try:
            if kind == "down":
                self._press = (x, y)
                self._moved = False
                self._mv = 0
                self._last_xy = (x, y)
                t0 = time.perf_counter()
                self._shake_reset()
                self._shake_prepare(x, y)
                dt = (time.perf_counter() - t0) * 1000
                if dt > 40:
                    self._dbg(f"press 慢 {dt:.0f}ms（钩子线程被拖住）")
                return False
            if kind == "move":
                if self._rstate["shot"]:
                    self._shot_move(x, y)
                    return False
                if self._press:
                    if not self._moved:
                        if (abs(x - self._press[0]) > px(6)
                                or abs(y - self._press[1]) > px(6)):
                            self._moved = True
                            self._dbg(f"drag 起手 hwnd={self._shake['hwnd']:#x}"
                                      f" cap={self._shake['cap']}")
                    if self._moved:
                        self._mv += 1
                        t0 = time.perf_counter()
                        self._shake_feed(x, y)
                        dt = (time.perf_counter() - t0) * 1000
                        if dt > 40:
                            self._dbg(f"feed 慢 {dt:.0f}ms")
                self._last_xy = (x, y)
                return False
            if kind == "up":
                if self._moved and self._shake.get("skip"):
                    msg = self._shake["skip"]
                    self._msg_q.put(("ui", lambda m=msg: self.set_status(m)))
                if self._moved:
                    self._dbg(f"up moves={self._mv} revs={len(self._shake['revs'])}"
                              f" done={self._shake['done']}")
                self._press, self._moved = None, False
                self._shake_reset()
                return False
            if kind == "rdown":
                return self._r_down(x, y)
            if kind == "rup":
                return self._r_up(x, y)
            if kind == "wheel":
                return self._wheel_alpha(x, y, delta)
        except Exception:
            return False
        return False

    def _wheel_alpha(self, x: int, y: int, delta: int) -> bool:
        if not self.config.get_bool("wheel_alpha") or delta == 0:
            return False
        mods = self.config.get("wheel_mods")
        for name in mods.split("+"):
            vk = _MOD_VK.get(name)
            if vk is None or not W.is_key_down(vk):
                return False
        hwnd = W.root_window(W.window_from_point(x, y))
        if not hwnd or W.get_pid(hwnd) == self.self_pid:
            return False
        title = W.get_title(hwnd)
        if not title:
            return False
        step = max(1, self.config.get_int("wheel_step"))
        now = self._alpha_now.get(hwnd, W.get_alpha(hwnd))
        pct = max(40, min(100, now + (step if delta > 0 else -step)))
        if abs(pct - now) < 1:
            return True
        if W.set_alpha(hwnd, pct):
            self._alpha_now[hwnd] = pct
            self._msg_q.put(("ui", lambda p=pct, t=title: self._after_wheel(p, t)))
        return True

    def _after_wheel(self, pct: int, title: str) -> None:
        self.var_alpha.set(pct)
        self.config.set("alpha", pct)
        self.config.save()
        self.set_status(f"透明度 {pct}%：{title[:20]}")

    # ---------- 修饰键 + 右键三击：清屏（只留当前窗口） ----------
    TRIPLE_GAP = 0.9        # 相邻两下右键的最长间隔（秒）

    def _triple_mods_down(self) -> bool:
        """清屏功能开着、且配置的修饰键正按着？钩子线程里调用。"""
        try:
            if not self.config.get_bool("triple_clear"):
                return False
            names = (self.config.get("triple_mods") or "").split("+")
            for name in names:
                vk = _MOD_VK.get(name)
                if vk is None or not W.is_key_down(vk):
                    return False
            return True
        except Exception:
            return False

    def _triple_click(self, x: int, y: int) -> bool:
        """右键按下的回调（钩子线程）：数到第三下就清屏，并把右键吞掉。"""
        if not self._triple_mods_down():
            return False
        try:
            hwnd = W.root_window(W.window_from_point(x, y))
            if not hwnd or W.get_pid(hwnd) == self.self_pid:
                return False
            now = time.time()
            st = self._triple
            if st["hwnd"] != hwnd or now - st["t"] > self.TRIPLE_GAP:
                st["hwnd"], st["n"] = hwnd, 0
            st["t"] = now
            st["n"] += 1
            if st["n"] >= 3:
                st["hwnd"], st["n"] = 0, 0
                self._msg_q.put(("ui", lambda h=hwnd: self._clear_screen(h)))
            return True             # 吞掉右键，三下期间不会弹上下文菜单
        except Exception:
            return False

    def _clear_screen(self, keep: int) -> None:
        """UI 线程：除了 keep 这个窗口，其余能看见的窗口全部最小化。"""
        n = 0
        skip_cls = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
                    "windows.ui.core.corewindow"}
        try:
            for hwnd in W.list_windows():
                if hwnd == keep:
                    continue
                try:
                    if W.get_pid(hwnd) == self.self_pid:
                        continue
                    if not W.user32.IsWindowVisible(hwnd):
                        continue
                    if W.user32.IsIconic(hwnd):
                        continue
                    if W.get_class(hwnd).lower() in skip_cls:
                        continue
                    if W.user32.ShowWindow(hwnd, 6):        # SW_MINIMIZE
                        n += 1
                except Exception:
                    continue
            if W.user32.IsIconic(keep):
                W.user32.ShowWindow(keep, 9)
            W.user32.BringWindowToTop(keep)
            self.set_status(f"已清屏，其余 {n} 个窗口最小化：{W.get_title(keep)[:20]}")
        except Exception:
            self.set_status("清屏失败")

    # ---------- 修饰键 + 右键拖框：截屏贴图（保持置顶、可拖动） ----------
    R_DRAG_MIN = 10         # 按下后挪动超过这么多像素才算“拉框”，否则算单击

    def _shot_mods_down(self) -> bool:
        """截屏功能开着、且配置的修饰键正按着？钩子线程里调用。"""
        try:
            if not self.config.get_bool("shot_pin"):
                return False
            for name in (self.config.get("shot_mods") or "").split("+"):
                vk = _MOD_VK.get(name)
                if vk is None or not W.is_key_down(vk):
                    return False
            return True
        except Exception:
            return False

    def _r_down(self, x: int, y: int) -> bool:
        st = self._rstate
        st.update(shot=self._shot_mods_down(), tri=self._triple_mods_down(),
                  x0=x, y0=y, x1=x, y1=y, armed=False)
        return bool(st["shot"] or st["tri"])   # 修饰键按着就把右键吞掉

    def _shot_move(self, x: int, y: int) -> None:
        st = self._rstate
        st["x1"], st["y1"] = x, y
        if not st["armed"]:
            if (abs(x - st["x0"]) <= self.R_DRAG_MIN
                    and abs(y - st["y0"]) <= self.R_DRAG_MIN):
                return
            st["armed"] = True
            self._msg_q.put(("ui", self._shot_overlay_show))
        self._msg_q.put(("ui", lambda p=(x, y): self._shot_overlay_rect(*p)))

    def _r_up(self, x: int, y: int) -> bool:
        st = self._rstate
        was_shot, was_tri, armed = st["shot"], st["tri"], st["armed"]
        st.update(shot=False, tri=False, armed=False)
        if not (was_shot or was_tri):
            return False
        if armed:
            rect = self._shot_rect(x, y)
            self._msg_q.put(("ui", self._shot_overlay_hide))
            if rect:
                self._msg_q.put(("ui", lambda r=rect: self._shot_finish(r)))
        elif was_tri:
            self._triple_click(st["x0"], st["y0"])
        return True

    def _shot_rect(self, x: int, y: int):
        """把起止两点整理成 (x, y, w, h)，并夹在整个虚拟桌面里。"""
        st = self._rstate
        vx, vy, vw, vh = W.virtual_screen()
        x0 = max(vx, min(vx + vw, st["x0"]))
        y0 = max(vy, min(vy + vh, st["y0"]))
        x1 = max(vx, min(vx + vw, x))
        y1 = max(vy, min(vy + vh, y))
        left, top = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w < self.R_DRAG_MIN or h < self.R_DRAG_MIN:
            return None
        return left, top, w, h

    def _shot_overlay_show(self) -> None:
        if self._shot_win is not None:
            return
        vx, vy, vw, vh = W.virtual_screen()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.geometry(f"{vw}x{vh}+{vx}+{vy}")
        win.configure(bg="#000000", cursor="crosshair")
        try:
            win.attributes("-topmost", True)
            win.attributes("-alpha", 0.30)
        except Exception:
            pass
        cv = tk.Canvas(win, bg="#000000", highlightthickness=0)
        cv.pack(fill="both", expand=True)
        self._shot_win, self._shot_cv, self._shot_org = win, cv, (vx, vy)
        cv.create_rectangle(0, 0, vw, vh, outline="#ffffff",
                            width=px(1), dash=(px(4), px(4)))
        self._shot_box = cv.create_rectangle(0, 0, 0, 0, outline="#ffffff",
                                             width=px(2))

    def _shot_overlay_rect(self, x: int, y: int) -> None:
        if self._shot_win is None or self._shot_cv is None:
            return
        ox, oy = self._shot_org
        st = self._rstate
        try:
            self._shot_cv.coords(self._shot_box,
                                 st["x0"] - ox, st["y0"] - oy, x - ox, y - oy)
        except Exception:
            pass

    def _shot_overlay_hide(self) -> None:
        win, self._shot_win = self._shot_win, None
        self._shot_cv = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _shot_finish(self, rect) -> None:
        """遮罩先撤掉，等一帧合成完再抓，免得把遮罩本身拍进去。"""
        self._shot_overlay_hide()
        self.root.after(90, lambda r=rect: self._shot_grab(r))

    def _shot_grab(self, rect) -> None:
        x, y, w, h = rect
        got = W.grab_screen(x, y, w, h)
        if not got:
            self.set_status("截屏失败，这块区域取不到画面")
            return
        try:
            img = tk.PhotoImage(data=_png_b64(*got), format="png")
        except Exception as exc:
            self.set_status(f"截屏失败：{exc}")
            return
        win = tk.Toplevel(self.root)
        win.title("截屏贴图")          # 别叫“窗口置顶助手”，否则会被当成主窗

        win.overrideredirect(True)
        win.configure(bg=ACCENT)
        win.geometry(f"{w + px(2)}x{h + px(2)}+{x}+{y}")
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        lbl = tk.Label(win, image=img, bd=0, bg="#000000", cursor="fleur")
        lbl.pack(padx=px(1), pady=px(1))
        self._shots.append((win, img))

        # 贴图自身的状态：原始像素、当前窗口尺寸、正在拖哪条边
        st = {"w": w, "h": h, "buf": got[2], "img": img, "edge": "",
              "L": x, "T": y, "R": x + w + px(2), "B": y + h + px(2)}

        drag = {"dx": 0, "dy": 0}
        MINI = px(48)                   # 缩到最小留这么多，别缩没了
        HOT = px(7)                     # 边缘多宽算“按在边上”

        def _edge_at(ex, ey):
            """按在图里的哪个部位：返回 'l'/'r'/'t'/'b' 的组合，中间返回空串。"""
            iw, ih = lbl.winfo_width(), lbl.winfo_height()
            l = ex <= HOT
            r = ex >= iw - HOT
            t = ey <= HOT
            b = ey >= ih - HOT
            if (l and r) or (t and b):      # 太小了，别判边
                return ""
            return ("l" if l else "r" if r else "") + ("t" if t else "b" if b else "")

        def _cursor_of(edge):
            return {"lt": "size_nw_se", "rb": "size_nw_se",
                    "rt": "size_ne_sw", "lb": "size_ne_sw",
                    "l": "sb_h_double_arrow", "r": "sb_h_double_arrow",
                    "t": "sb_v_double_arrow", "b": "sb_v_double_arrow"}.get(
                        edge, "fleur")

        def _press(e):
            edge = _edge_at(e.x, e.y)
            st["edge"] = edge
            if not edge:
                drag["dx"] = e.x_root - win.winfo_x()
                drag["dy"] = e.y_root - win.winfo_y()
            else:
                st["L"], st["T"] = win.winfo_x(), win.winfo_y()
                st["R"] = st["L"] + win.winfo_width()
                st["B"] = st["T"] + win.winfo_height()

        def _move(e):
            edge = st["edge"]
            if not edge:
                win.geometry(f"+{e.x_root - drag['dx']}+{e.y_root - drag['dy']}")
                return
            L, T, R, B = st["L"], st["T"], st["R"], st["B"]
            if "l" in edge:
                L = min(e.x_root, R - MINI)
            elif "r" in edge:
                R = max(e.x_root, L + MINI)
            if "t" in edge:
                T = min(e.y_root, B - MINI)
            elif "b" in edge:
                B = max(e.y_root, T + MINI)
            win.geometry(f"{R - L}x{B - T}+{L}+{T}")

        def _rescale(iw, ih):
            """按目标像素尺寸从原图重采样一次，返回是否成功。"""
            iw, ih = max(1, int(iw)), max(1, int(ih))
            if iw == st["w"] and ih == st["h"]:
                return False
            buf = W.scale_bgra(st["w"], st["h"], st["buf"], iw, ih)
            if not buf:
                return False
            try:
                new = tk.PhotoImage(data=_png_b64(iw, ih, buf), format="png")
            except Exception:
                return False
            lbl.configure(image=new)
            st["img"] = new
            for i, (wnd, _im) in enumerate(self._shots):
                if wnd is win:
                    self._shots[i] = (win, new)
                    break
            return True

        def _release(e):
            if not st["edge"]:
                return
            st["edge"] = ""
            # 松手才真的重算像素：拖动过程中只改窗口大小，跟手不卡
            _rescale(max(MINI, win.winfo_width() - px(2)),
                     max(MINI, win.winfo_height() - px(2)))

        def _wheel(e):
            """滚轮等比放大 / 缩小，鼠标指的那个点保持不动。"""
            num = getattr(e, "num", 0)
            up = (num == 4) or (getattr(e, "delta", 0) > 0)
            down = (num == 5) or (getattr(e, "delta", 0) < 0)
            if not (up or down):
                return "break"
            iw, ih = lbl.winfo_width(), lbl.winfo_height()
            if iw <= 1 or ih <= 1:
                return "break"
            f = 1.10 if up else 1 / 1.10
            nw = max(MINI, int(round(iw * f)))
            nh = max(MINI, int(round(ih * f)))
            # 夹在原图 5%–400% 之间，再大再小都没意义
            cap_w, cap_h = st["w"] * 4, st["h"] * 4
            lo_w, lo_h = max(MINI, int(st["w"] * 0.05)), max(MINI, int(st["h"] * 0.05))
            nw = max(lo_w, min(cap_w, nw))
            nh = max(lo_h, min(cap_h, nh))
            if nw == iw and nh == ih:
                return "break"
            # 让光标下的那块画面留在光标下
            rx, ry = e.x_root - win.winfo_x(), e.y_root - win.winfo_y()
            kx, ky = nw / float(iw), nh / float(ih)
            nx = e.x_root - int(rx * kx)
            ny = e.y_root - int(ry * ky)
            win.geometry(f"{nw + px(2)}x{nh + px(2)}+{nx}+{ny}")
            _rescale(nw, nh)
            pct = int(round(nw / float(st["w"]) * 100))
            self.set_status(f"贴图缩放 {pct}% · 滚轮继续调 / 拖边自由拉 / 双击关闭")
            return "break"

        def _hover(e):
            lbl.configure(cursor=_cursor_of(_edge_at(e.x, e.y)))

        def _close(_e=None):
            try:
                win.destroy()
            except Exception:
                pass
            for i, (wnd, _im) in enumerate(list(self._shots)):
                if wnd is win:
                    self._shots.pop(i)
                    break
            self.set_status("截屏已关闭")

        lbl.bind("<Button-1>", _press)
        lbl.bind("<B1-Motion>", _move)
        lbl.bind("<ButtonRelease-1>", _release)
        lbl.bind("<Motion>", _hover)
        lbl.bind("<MouseWheel>", _wheel)      # 滚轮等比缩放（Windows 只有一个 delta）
        lbl.bind("<Button-4>", _wheel)        # 少数环境走 X11 风格滚轮事件
        lbl.bind("<Button-5>", _wheel)
        lbl.bind("<Double-Button-1>", _close)
        lbl.bind("<Button-3>", _close)
        win.bind("<Escape>", _close)
        self.set_status(f"已截屏 {w}×{h} 并贴在最前 · 拖中间移动、拖边/角缩放、滚轮等比缩放、双击关闭")

    # ---------- 自动更新 ----------
    def update_on_start(self) -> None:
        """启动 4 秒后：有待装更新就提示，否则按开关自动查一次。"""
        if self._closing:
            return
        ready = self.config.get("update_ready").strip()
        if ready and self._update_state != "ready":
            self._update_state = "ready"
            self._set_update_text(f"v{ready.lstrip('vV')} 已下载 · 点此重启", ACCENT)
        elif self.config.get_bool("auto_update"):
            self.check_updates()

    def update_click(self) -> None:
        """点状态文字：已下好就重启生效，否则立刻手动查一次。"""
        if self._update_state == "ready":
            self.apply_update()
        else:
            self.check_updates(manual=True)

    def check_updates(self, manual: bool = False) -> None:
        """后台线程查一次 GitHub Releases；结果回主线程显示。不会阻塞界面。"""
        if self._update_state == "checking":
            if manual:
                self.set_status("正在检查更新…")
            return
        if not getattr(sys, "frozen", False) and not manual:
            # 源码态没有可替换的 exe，自动检查跳过；手动仍可查版本号
            self._set_update_text("", MUTED)
            return
        self._update_state = "checking"
        self._set_update_text("检查中…" if manual else "", MUTED)
        if manual:
            self.set_status("正在检查更新…")

        def work() -> None:
            try:
                import updater
                res = updater.check(VERSION)
            except Exception as exc:
                res = {"status": "error", "error": str(exc)}
            self.ui_call(lambda: self._update_done(res, manual))

        threading.Thread(target=work, daemon=True).start()

    def _update_done(self, res: dict, manual: bool) -> None:
        if self._closing:
            return
        state = res.get("status")
        if state == "ready":
            ver = res.get("version", "")
            self._update_state = "ready"
            self.config.set("update_ready", ver)
            self.config.save()
            self._set_update_text(f"v{ver.lstrip('vV')} 已下载 · 点此重启", ACCENT)
            self.set_status(f"新版本 v{ver.lstrip('vV')} 已下载，点左侧提示重启后生效")
            try:
                self.tray.icon.balloon("发现新版本", f"v{ver.lstrip('vV')} 已下载，重启后生效")
            except Exception:
                pass
        elif state == "latest":
            self._update_state = "idle"
            self._set_update_text("已是最新" if manual else "", MUTED)
            if manual:
                self.set_status(f"已是最新版本 v{VERSION}")
        else:
            self._update_state = "idle"
            if manual:
                err = res.get("error", "检查失败")
                self._set_update_text("检查失败", MUTED)
                self.set_status(err)
            elif self.config.get_bool("auto_update") and not self._update_retried:
                # 网络抖动/刚发布时的 CDN 延迟：过 5 分钟自己再试一次
                self._update_retried = True
                self.root.after(300000, self.check_updates)

    def _set_update_text(self, text: str, color: str) -> None:
        try:
            self.lbl_update.config(text=text, fg=color)
        except Exception:
            pass

    def apply_update(self) -> None:
        """用下载好的新 exe 替换自己：新进程等旧进程退出后覆盖文件。"""
        try:
            import updater
            new = updater.new_exe_path()
            if not new.exists():
                self._update_state = "idle"
                self._set_update_text("", MUTED)
                self.set_status("更新包不存在，已重新检查")
                self.check_updates(manual=True)
                return
            if not updater.restart_to_apply(new):
                self.set_status("无法启动更新进程，请手动重启后生效")
                return
        except Exception as exc:
            self.set_status(f"更新启动失败：{exc}")
            return
        self.set_status("正在重启以完成更新…")
        self.root.after(120, self.quit)

    # ---------- 定时取消置顶 ----------
    def _periodic(self) -> None:
        if self._closing:
            return
        if getattr(self, "_press", None) is None:
            try:
                self.refresh_list()
                self._check_auto_unpin()
            except Exception:
                pass
        self.root.after(3000, self._periodic)

    def _check_auto_unpin(self) -> None:
        if not self.config.get_bool("auto_unpin"):
            return
        minutes = self.config.get_float("unpin_minutes")
        if minutes <= 0:
            return
        limit = minutes * 60
        now = time.time()
        changed = 0
        for hwnd, ts in list(self._pinned_at.items()):
            if not W.user32.IsWindow(hwnd):
                self._pinned_at.pop(hwnd, None)
                continue
            if now - ts < limit:
                continue
            W.set_topmost(hwnd, False)
            self._pinned_at.pop(hwnd, None)
            changed += 1
        if changed:
            self.config.save()
            self.refresh_list()
            self.set_status(f"已按设置自动取消 {changed} 个窗口的置顶")

    # ================= 主线程消息 =================
    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self._msg_q.get_nowait()
                if kind == "hotkey":
                    self.toggle_foreground()
                elif kind == "pin_shake":
                    self._pin_shake(payload)
                elif kind == "ui" and callable(payload):
                    try:
                        payload()
                    except Exception:
                        pass
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(80, self._drain_queue)

    def ui_call(self, fn) -> None:
        """供托盘线程安全地把回调排到 UI 线程执行（只入队，不碰 Tk）。"""
        self._msg_q.put(("ui", fn))

    # ================= 托盘/全局动作 =================
    def toggle_foreground(self) -> None:
        hwnd = W.foreground_window()
        if not hwnd or W.get_pid(hwnd) == self.self_pid:
            self.set_status("当前前台窗口不可用（先把鼠标点到目标窗口上）")
            return
        state = W.toggle_topmost(hwnd)
        cls, title = W.get_class(hwnd), W.get_title(hwnd)
        if state:
            self._mark_pinned(hwnd)
        else:
            self._pinned_at.pop(hwnd, None)
        self.config.save()
        self.refresh_list()
        self.set_status(f"{'已置顶' if state else '已取消置顶'}：{title[:40]}"
                        + ("（全屏窗口不画色条）"
                           if state and W.is_fullscreen(hwnd) else ""))

    def clear_all(self) -> None:
        self.action_clear_all()

    def toggle_autostart_from_tray(self) -> None:
        enabled = not self.config.autostart_enabled()
        if self.config.set_autostart(enabled):
            self.var_autostart.set(enabled)
            self.config.save()
            self.set_status(f"开机自启已{'开启' if enabled else '关闭'}")
            self.tray.refresh()

    def apply_autostart(self) -> None:
        if self.config.set_autostart(self.var_autostart.get()):
            self.config.save()
            self.tray.refresh()
            self.set_status(f"开机自启已{'开启' if self.var_autostart.get() else '关闭'}")
        else:
            self.set_status("写入注册表失败，可能需要管理员权限")

    # ================= 窗口显示 =================
    def show_window(self) -> None:
        try:
            hwnd = W.root_window(int(self.root.winfo_id()))
            W.user32.ShowWindow(hwnd, 9)          # SW_RESTORE（从最小化回来）
        except Exception:
            pass
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.refresh_list()
        self.root.after(30, self._round_region)
        # 窗口重新映射后 Tk 会刷回自己的图标，这里补一次
        self.root.after(60, lambda: self._set_icon(
            getattr(self, "_icon_want", True)))

    def hide_to_tray(self, toast: str = "") -> None:
        """收进托盘。托盘不可用时绝不隐藏，否则窗口就彻底找不回来了。"""
        if getattr(self.tray, "icon", None) is None:
            self.set_status("托盘图标没建起来，窗口保持显示（重启程序可再试）")
            return
        self.root.withdraw()
        # 收进托盘时回收一次循环垃圾（定时器回调会不断产生小对象）
        try:
            import gc
            gc.collect()
        except Exception:
            pass
        try:
            self.tray.icon.notify(toast or "已最小化到托盘，双击图标可显示",
                                  "窗口置顶助手")
        except Exception:
            pass

    def restore_alphas(self) -> None:
        """把所有被滚轮调过透明度的窗口还原成不透明。"""
        n = 0
        for hwnd in list(self._alpha_now):
            if W.user32.IsWindow(hwnd):
                if W.set_alpha(hwnd, 100):
                    n += 1
            self._alpha_now.pop(hwnd, None)
        self.var_alpha.set(100)
        if n:
            self.set_status(f"已把 {n} 个窗口还原为不透明")
        else:
            self.set_status("没有需要还原的窗口")
        self.refresh_list()

    def _first_hide_hint(self) -> None:
        try:
            self.tray.icon.notify("已在后台运行，热键 "
                                  f"{self.config.get('hotkey')} 可置顶当前窗口",
                                  "窗口置顶助手")
        except Exception:
            pass

    def quit(self) -> None:
        self._closing = True
        self._hook_stop.set()
        self._key_stop.set()
        # 退出前把调过透明度的窗口还原，别留下一个“半透明/看不见”的窗口
        try:
            self.restore_alphas()
        except Exception:
            pass
        for hwnd in list(self._bars):
            self._destroy_bar(hwnd)
        try:
            self.hotkey.stop()
        except Exception:
            pass
        try:
            self.tray.stop()
        except Exception:
            pass
        self.config.save()
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.root.mainloop()

