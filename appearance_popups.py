# -*- coding: utf-8 -*-
"""归位 · 外观 4 项独立配置弹窗（收纳盒壁纸 / 边框 / 颜色 / 动效）。

采用与主设置窗一致的暖宣纸 + 朱砂设计令牌（WCAG AA >= 4.5:1，零 Emoji 矢量图标），
独立自洽控件以彻底避免与 settings_dialog.py 产生循环导入。
"""

from __future__ import annotations

import copy
import inspect
import math
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
import tkinter.font as tkfont
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageOps, ImageTk

from core import COLORS as BOX_BADGE_COLORS, blend
from liquid_glass import DesktopBackdropProvider, LiquidGlassRenderer
from settings_store import (
    APPEARANCE_SUBSECTIONS,
    APPEARANCE_SUBSECTION_KEYS,
    BOX_MOTION_SPEED_MAP,
    BOX_WALLPAPER_SCRIMS,
    CORNER_RADIUS_MAP,
    THEME_PRESETS,
    default_appearance_subsection,
    is_valid_hex_color,
    normalize_appearance_subsection,
    normalize_hex_color,
    normalize_settings,
    resolve_appearance_palette,
    validate_appearance_subsection,
)

# ---------- 暖宣纸 + 朱砂设计令牌（全部文字对比度 >= 4.5:1） ----------
BG_CONTENT = "#fffdf8"
BG_STAGE = "#efe8d9"
BG_CARD = "#faf5eb"
BG_HOVER = "#ede4d3"
BG_ACTIVE = "#f4e3db"
BG_TRACK = "#dfd5c3"
BG_INPUT = "#fffaf0"
BG_BTN_SEC = "#ece4d4"
BG_BTN_SEC_HOVER = "#e1d6c1"

INK = "#27261f"
INK2 = "#575247"
INK3 = "#686153"          # 在 BG_CARD/BG_CONTENT/BG_HOVER 上均稳定 >= 4.9:1
LINE = "#e4dccb"
LINE2 = "#d2c6b0"

ACCENT = "#c6502f"        # 装饰/描边/轨道高亮
ACCENT_DARK = "#a44022"   # 文本/错误提示（BG_CONTENT 上 7.1:1，BG_CARD 上 6.7:1）
GREEN = "#3f6348"         # 状态提示文本（BG_CONTENT 上 6.8:1，BG_CARD 上 6.3:1）
DARK = "#27261f"
WHITE_WARM = "#fff8ea"

_SUBSECTION_META = {item["key"]: item for item in APPEARANCE_SUBSECTIONS}

_BORDER_SWATCHES: tuple[tuple[str, str], ...] = (
    ("#d7ccb8", "宣纸褐"),
    ("#b8cabf", "青瓷灰"),
    ("#b8c4d4", "素霜蓝"),
    ("#9fb1ad", "墨青灰"),
    ("#c6502f", "朱砂红"),
    ("#a97b2b", "金桂褐"),
    ("#5f8068", "青苔绿"),
    ("#575247", "松烟墨"),
)

_CARD_BG_SWATCHES: tuple[tuple[str, str], ...] = (
    ("#fffdf8", "暖宣纸"),
    ("#f6faf7", "雅青瓷"),
    ("#fafbfc", "素霜白"),
    ("#eef2f1", "墨青雾"),
    ("#fdf6e9", "古笺米"),
    ("#fcf5f2", "淡桃笺"),
)

_INBOX_BG_SWATCHES: tuple[tuple[str, str], ...] = (
    ("#f8f2e7", "暖宣底"),
    ("#eaf3ec", "青瓷底"),
    ("#eff2f6", "霜白底"),
    ("#e3eae8", "墨雾底"),
    ("#f4ead8", "杏纸底"),
    ("#f3e9e4", "陶土底"),
)

_ACCENT_SWATCHES: tuple[tuple[str, str], ...] = (
    ("#c6502f", "朱砂"),
    ("#4c7356", "青瓷"),
    ("#4f6488", "暮蓝"),
    ("#3d5a58", "墨青"),
    ("#9a6b21", "金桂"),
    ("#7e4f79", "紫藤"),
)

_SAMPLE_BADGES: tuple[tuple[str, str, str], ...] = (
    ("01", "coral", "朱砂"),
    ("02", "amber", "金桂"),
    ("03", "sage", "青苔"),
    ("04", "indigo", "暮蓝"),
)


# ---------- 色彩、对比度与几何辅助 ----------

def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = str(color or "").strip().lstrip("#")
    if len(c) != 6:
        return (255, 253, 248)
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    except ValueError:
        return (255, 253, 248)


def _relative_luminance(color: str) -> float:
    r, g, b = _hex_to_rgb(color)

    def _chan(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(r) + 0.7152 * _chan(g) + 0.0722 * _chan(b)


def contrast_ratio(fg: str, bg: str) -> float:
    """计算两组 6 位 HEX 色彩的 WCAG 2.1 对比度比值。"""
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _readable_ink_on(bg_hex: str) -> str:
    """为任意底色选择对比度更高的深墨或暖白前景字色。"""
    c_dark = contrast_ratio(INK, bg_hex)
    c_light = contrast_ratio(WHITE_WARM, bg_hex)
    return INK if c_dark >= c_light else WHITE_WARM


def _rounded_points(x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 6) -> list[float]:
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    pts: list[float] = []
    for cx, cy, start in (
        (x2 - r, y1 + r, -90),
        (x2 - r, y2 - r, 0),
        (x1 + r, y2 - r, 90),
        (x1 + r, y1 + r, 180),
    ):
        for i in range(steps + 1):
            ang = math.radians(start + 90.0 * i / steps)
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def _ease_out_cubic(t: float) -> float:
    clamped = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - clamped) ** 3


def _draw_popup_header_icon(canvas: tk.Canvas, sub_key: str, size: int, scale: float) -> None:
    """用纯矢量线条绘制 4 个外观弹窗的专属徽章图标（零 Emoji）。"""
    canvas.delete("all")
    s = float(size)
    u = s / 34.0
    pts = _rounded_points(1, 1, s - 1, s - 1, max(6.0, 9.0 * scale), steps=5)
    canvas.create_polygon(*pts, fill=BG_ACTIVE, outline=LINE2, width=max(1.0, scale))

    fg = ACCENT_DARK
    lw = max(1.4, 1.8 * scale)

    if sub_key == "box_wallpaper":
        # 圆角画框 + 山峦 + 暖日
        frame = _rounded_points(7.5 * u, 8.5 * u, 26.5 * u, 25.5 * u, 2.5 * u, steps=4)
        canvas.create_polygon(*frame, fill="", outline=fg, width=lw)
        canvas.create_oval(20.0 * u, 11.5 * u, 23.2 * u, 14.7 * u, fill=fg, outline="")
        canvas.create_line(
            9.2 * u, 23.0 * u, 14.5 * u, 16.6 * u, 18.4 * u, 20.4 * u, 21.6 * u, 17.6 * u, 25.0 * u, 23.0 * u,
            fill=fg, width=lw, capstyle="round", joinstyle="round",
        )
    elif sub_key == "box_border":
        # 双层细框 + 角落强调点
        outer = _rounded_points(7.0 * u, 7.0 * u, 27.0 * u, 27.0 * u, 3.5 * u, steps=4)
        inner = _rounded_points(11.2 * u, 11.2 * u, 22.8 * u, 22.8 * u, 2.0 * u, steps=4)
        canvas.create_polygon(*outer, fill="", outline=fg, width=lw)
        canvas.create_polygon(*inner, fill="", outline=fg, width=max(1.1, 1.3 * scale), dash=(3, 2))
    elif sub_key == "box_color":
        # 交叠双圆色盘 + 徽章点
        canvas.create_oval(7.2 * u, 9.5 * u, 19.6 * u, 21.9 * u, fill=BG_CONTENT, outline=fg, width=lw)
        canvas.create_oval(14.4 * u, 12.1 * u, 26.8 * u, 24.5 * u, fill=ACCENT, outline=fg, width=lw)
        canvas.create_oval(11.0 * u, 13.4 * u, 14.0 * u, 16.4 * u, fill=GREEN, outline="")
    elif sub_key == "box_motion":
        # 滑行卡片 + 速度流线
        card = _rounded_points(14.2 * u, 9.2 * u, 26.8 * u, 24.8 * u, 3.0 * u, steps=4)
        canvas.create_polygon(*card, fill=BG_CONTENT, outline=fg, width=lw)
        canvas.create_line(6.5 * u, 12.6 * u, 11.8 * u, 12.6 * u, fill=fg, width=lw, capstyle="round")
        canvas.create_line(4.8 * u, 17.0 * u, 11.8 * u, 17.0 * u, fill=fg, width=lw, capstyle="round")
        canvas.create_line(7.8 * u, 21.4 * u, 11.8 * u, 21.4 * u, fill=fg, width=lw, capstyle="round")


# ---------- 自洽基础控件（样式与 settings_dialog.py 严格一致） ----------

class _ToggleSwitch(tk.Canvas):
    """药丸形开关，支持点击与 Space/Return 键盘切换。"""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        value: bool,
        scale: float,
        bg: str = BG_CARD,
        on_change: Callable[[bool], None] | None = None,
    ):
        self._scale = scale
        self._width = int(round(46 * scale))
        self._height = int(round(26 * scale))
        self._enabled_state = True
        super().__init__(
            parent,
            width=self._width,
            height=self._height,
            bg=bg,
            highlightthickness=2,
            highlightbackground=bg,
            highlightcolor=ACCENT,
            bd=0,
            cursor="hand2",
            takefocus=1,
        )
        self._value = bool(value)
        self._on_change = on_change
        self.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self._draw()

    @property
    def value(self) -> bool:
        return self._value

    def set_enabled(self, enabled: bool) -> None:
        self._enabled_state = bool(enabled)
        self.configure(cursor=("hand2" if self._enabled_state else "arrow"))
        self._draw()

    def set_value(self, value: bool, notify: bool = False) -> None:
        new_val = bool(value)
        if new_val == self._value and not notify:
            return
        self._value = new_val
        self._draw()
        if notify and self._on_change is not None:
            self._on_change(self._value)

    def _toggle(self, _event=None) -> str:
        if not self._enabled_state:
            return "break"
        self.focus_set()
        self.set_value(not self._value, notify=True)
        return "break"

    def _draw(self) -> None:
        self.delete("all")
        pad = max(2, int(round(2 * self._scale)))
        x1, y1 = pad, pad
        x2, y2 = self._width - pad, self._height - pad
        r = (y2 - y1) / 2.0
        if self._enabled_state:
            track_fill = ACCENT if self._value else BG_TRACK
        else:
            track_fill = blend(ACCENT, BG_TRACK, 0.35) if self._value else BG_TRACK
        pts = _rounded_points(x1, y1, x2, y2, r, steps=6)
        self.create_polygon(*pts, fill=track_fill, outline="")
        knob_pad = max(2, int(round(3 * self._scale)))
        d = (y2 - y1) - 2 * knob_pad
        kx = (x2 - knob_pad - d) if self._value else (x1 + knob_pad)
        ky = y1 + knob_pad
        self.create_oval(kx, ky, kx + d, ky + d, fill=BG_CONTENT, outline="")


class _SegmentedControl(tk.Frame):
    """圆角分段单选控件。"""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        options: list[tuple[Any, str]],
        value: Any,
        font: tkfont.Font,
        scale: float,
        padx: int = 10,
        on_change: Callable[[Any], None] | None = None,
    ):
        super().__init__(parent, bg=BG_HOVER, highlightthickness=1, highlightbackground=LINE)
        self._choices = options
        self._value = value
        self._on_change = on_change
        self._buttons: dict[Any, tk.Button] = {}
        pad = max(2, int(round(2 * scale)))
        for idx, (opt_val, opt_label) in enumerate(options):
            btn = tk.Button(
                self,
                text=opt_label,
                font=font,
                relief="flat",
                bd=0,
                cursor="hand2",
                takefocus=1,
                padx=int(round(padx * scale)),
                pady=int(round(5 * scale)),
                highlightthickness=1,
                highlightcolor=ACCENT,
                command=lambda v=opt_val: self.set_value(v, notify=True),
            )
            btn.pack(side="left", padx=(pad if idx == 0 else 0, pad), pady=pad)
            self._buttons[opt_val] = btn
        self._sync_styles()

    @property
    def value(self) -> Any:
        return self._value

    def set_value(self, value: Any, notify: bool = False) -> None:
        if value not in self._buttons:
            return
        self._value = value
        self._sync_styles()
        if notify and self._on_change is not None:
            self._on_change(self._value)

    def _sync_styles(self) -> None:
        for val, btn in self._buttons.items():
            selected = val == self._value
            btn.configure(
                bg=(BG_CONTENT if selected else BG_HOVER),
                fg=(ACCENT_DARK if selected else INK2),
                activebackground=(BG_CONTENT if selected else BG_ACTIVE),
                activeforeground=INK,
                highlightbackground=(ACCENT if selected else BG_HOVER),
            )


class _SliderControl(tk.Frame):
    """高清晰度水平滑块 + 数值胶囊，支持鼠标拖拽、点击与左右方向键。"""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        minimum: int,
        maximum: int,
        step: int,
        value: int,
        unit: str,
        font: tkfont.Font,
        scale: float,
        bg: str = BG_CARD,
        width_px: int = 160,
        on_change: Callable[[int], None] | None = None,
    ):
        super().__init__(parent, bg=bg)
        self._min = minimum
        self._max = maximum
        self._step = max(1, step)
        self._unit = unit
        self._scale = scale
        self._on_change = on_change
        self._value = max(minimum, min(maximum, int(value)))

        self._width = int(round(width_px * scale))
        self._height = int(round(28 * scale))
        self._canvas = tk.Canvas(
            self,
            width=self._width,
            height=self._height,
            bg=bg,
            highlightthickness=2,
            highlightbackground=bg,
            highlightcolor=ACCENT,
            bd=0,
            cursor="hand2",
            takefocus=1,
        )
        self._canvas.pack(side="left")
        self._badge = tk.Label(
            self,
            text=f"{self._value}{self._unit}",
            font=font,
            bg=BG_HOVER,
            fg=INK,
            width=6,
            padx=int(round(6 * scale)),
            pady=int(round(3 * scale)),
        )
        self._badge.pack(side="left", padx=(int(round(10 * scale)), 0))

        self._canvas.bind("<Button-1>", self._on_pointer)
        self._canvas.bind("<B1-Motion>", self._on_pointer)
        self._canvas.bind("<Left>", lambda _e: self._nudge(-self._step))
        self._canvas.bind("<Right>", lambda _e: self._nudge(self._step))
        self._draw()

    @property
    def value(self) -> int:
        return self._value

    def set_value(self, value: int, notify: bool = False) -> None:
        snapped = self._snap(value)
        self._value = snapped
        self._badge.configure(text=f"{self._value}{self._unit}")
        self._draw()
        if notify and self._on_change is not None:
            self._on_change(self._value)

    def _snap(self, raw: float) -> int:
        clamped = max(self._min, min(self._max, raw))
        steps = round((clamped - self._min) / self._step)
        return max(self._min, min(self._max, int(self._min + steps * self._step)))

    def _nudge(self, delta: int) -> str:
        self._canvas.focus_set()
        self.set_value(self._value + delta, notify=True)
        return "break"

    def _on_pointer(self, event) -> None:
        self._canvas.focus_set()
        pad = int(round(10 * self._scale))
        span = max(1, self._width - 2 * pad)
        ratio = max(0.0, min(1.0, (event.x - pad) / span))
        val = self._min + ratio * (self._max - self._min)
        self.set_value(val, notify=True)

    def _draw(self) -> None:
        c = self._canvas
        c.delete("all")
        pad = int(round(10 * self._scale))
        cy = self._height / 2.0
        track_h = max(3, int(round(4 * self._scale)))
        ratio = (self._value - self._min) / max(1, (self._max - self._min))
        kx = pad + ratio * (self._width - 2 * pad)
        c.create_line(pad, cy, self._width - pad, cy, fill=BG_TRACK, width=track_h, capstyle="round")
        c.create_line(pad, cy, kx, cy, fill=ACCENT, width=track_h, capstyle="round")
        r = max(5, int(round(7.5 * self._scale)))
        c.create_oval(kx - r, cy - r, kx + r, cy + r, fill=BG_CONTENT, outline=ACCENT, width=max(1.5, 2 * self._scale))


class _ColorSwatchRow(tk.Frame):
    """快捷色板 + 实时色块 + HEX 输入框 + 即时格式校验行。"""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        value: str,
        swatches: tuple[tuple[str, str], ...],
        font_input: tkfont.Font,
        font_error: tkfont.Font,
        font_hint: tkfont.Font,
        scale: float,
        bg: str = BG_CARD,
        on_change: Callable[[str, bool], None] | None = None,
    ):
        super().__init__(parent, bg=bg)
        self._scale = scale
        self._bg = bg
        self._on_change = on_change
        self._swatches = swatches
        self._suppress_trace = False
        self._swatch_buttons: dict[str, tk.Canvas] = {}

        top = tk.Frame(self, bg=bg)
        top.pack(fill="x")

        # 快捷色块列表
        sw_wrap = tk.Frame(top, bg=bg)
        sw_wrap.pack(side="left")
        sw_sz = max(20, int(round(22 * scale)))
        for hex_val, _label in swatches:
            cv = tk.Canvas(
                sw_wrap,
                width=sw_sz,
                height=sw_sz,
                bg=bg,
                highlightthickness=0,
                bd=0,
                cursor="hand2",
                takefocus=1,
            )
            cv.pack(side="left", padx=(0, max(4, int(round(5 * scale)))))
            cv.bind("<Button-1>", lambda _e, c=hex_val: self._pick_swatch(c))
            cv.bind("<Return>", lambda _e, c=hex_val: self._pick_swatch(c))
            cv.bind("<space>", lambda _e, c=hex_val: self._pick_swatch(c))
            self._swatch_buttons[hex_val.lower()] = cv

        # 右侧当前色预览块 + HEX 输入框
        right = tk.Frame(top, bg=bg)
        right.pack(side="right")

        self._chip = tk.Canvas(
            right,
            width=max(22, int(round(24 * scale))),
            height=max(22, int(round(24 * scale))),
            bg=bg,
            highlightthickness=0,
            bd=0,
        )
        self._chip.pack(side="left", padx=(0, max(6, int(round(7 * scale)))))

        self.var = tk.StringVar(value=str(value))
        self.entry = tk.Entry(
            right,
            textvariable=self.var,
            font=font_input,
            width=10,
            bg=BG_INPUT,
            fg=INK,
            relief="flat",
            highlightthickness=1,
            highlightbackground=LINE2,
            highlightcolor=ACCENT,
            insertbackground=INK,
        )
        self.entry.pack(side="left", ipady=max(3, int(round(4 * scale))))
        self.entry.bind("<FocusOut>", lambda _e: self._validate_live(show_error=True))

        self.error_var = tk.StringVar(value="")
        self._error_label = tk.Label(
            self,
            textvariable=self.error_var,
            font=font_error,
            bg=bg,
            fg=ACCENT_DARK,
            anchor="w",
        )
        self._error_label.pack(fill="x", pady=(max(2, int(round(3 * scale))), 0))

        self.hint_label = tk.Label(
            self,
            text="",
            font=font_hint,
            bg=bg,
            fg=INK3,
            anchor="w",
        )

        self.var.trace_add("write", self._on_var_write)
        self._render_swatches(str(value).strip().lower())
        self._render_chip(str(value).strip())

    def set_value(self, hex_value: str, notify: bool = False) -> None:
        self._suppress_trace = True
        try:
            self.var.set(str(hex_value))
        finally:
            self._suppress_trace = False
        self.error_var.set("")
        self.entry.configure(highlightbackground=LINE2)
        clean = str(hex_value).strip().lower()
        self._render_swatches(clean)
        self._render_chip(clean)
        if notify and self._on_change is not None:
            self._on_change(self.var.get(), False)

    def set_error(self, msg: str) -> None:
        self.error_var.set(msg)
        self.entry.configure(highlightbackground=(ACCENT_DARK if msg else LINE2))

    def _pick_swatch(self, hex_val: str) -> str:
        self._suppress_trace = True
        try:
            self.var.set(hex_val.lower())
        finally:
            self._suppress_trace = False
        self.set_error("")
        self._render_swatches(hex_val.lower())
        self._render_chip(hex_val.lower())
        if self._on_change is not None:
            self._on_change(hex_val.lower(), True)
        return "break"

    def _on_var_write(self, *_args) -> None:
        if self._suppress_trace:
            return
        raw = self.var.get().strip()
        if is_valid_hex_color(raw):
            self.set_error("")
            self._render_swatches(raw.lower())
            self._render_chip(raw.lower())
        else:
            self._render_swatches("")
            if raw and len(raw) >= 7:
                self.set_error("请输入 6 位 HEX 色值，例如 #c6502f。")
            elif self.error_var.get() and not raw:
                self.set_error("")
        if self._on_change is not None:
            self._on_change(self.var.get(), False)

    def _validate_live(self, *, show_error: bool) -> bool:
        raw = self.var.get().strip()
        if is_valid_hex_color(raw):
            self.set_error("")
            return True
        if show_error:
            self.set_error("请输入 6 位 HEX 色值，例如 #c6502f。")
        return False

    def _render_swatches(self, active_hex: str) -> None:
        for hex_val, cv in self._swatch_buttons.items():
            cv.delete("all")
            w = int(cv.cget("width"))
            h = int(cv.cget("height"))
            selected = hex_val == active_hex
            r = max(4.0, 5.0 * self._scale)
            if selected:
                outer = _rounded_points(1, 1, w - 1, h - 1, r + 1, steps=4)
                cv.create_polygon(*outer, fill="", outline=ACCENT_DARK, width=max(1.5, 2.0 * self._scale))
                pad = max(3, int(round(3.5 * self._scale)))
            else:
                pad = max(2, int(round(2 * self._scale)))
            inner = _rounded_points(pad, pad, w - pad, h - pad, max(3.0, r - 1.0), steps=4)
            cv.create_polygon(*inner, fill=hex_val, outline=LINE2, width=1)

    def _render_chip(self, color_text: str) -> None:
        cv = self._chip
        cv.delete("all")
        w = int(cv.cget("width"))
        h = int(cv.cget("height"))
        fill = color_text.lower() if is_valid_hex_color(color_text) else BG_HOVER
        pts = _rounded_points(1, 1, w - 1, h - 1, max(4.0, 5.0 * self._scale), steps=4)
        cv.create_polygon(*pts, fill=fill, outline=LINE2, width=1)
        if not is_valid_hex_color(color_text):
            cv.create_line(4, h - 4, w - 4, 4, fill=ACCENT_DARK, width=max(1.2, 1.5 * self._scale))


# ---------- 外观独立弹窗公共基类 ----------

class BaseAppearancePopup(tk.Toplevel):
    """外观子项独立配置弹窗基类：高 DPI、小屏钳制、滚动保护、确定/取消/恢复默认。"""

    sub_key: str = ""
    target_width: int = 580
    target_height: int = 610

    def __init__(
        self,
        parent_dialog: tk.Misc,
        current_settings: dict[str, Any] | None,
        *,
        on_confirm: Callable[[str, dict[str, Any]], Any],
        on_close: Callable[..., Any] | None = None,
        file_picker: Callable[[], str | None] | None = None,
    ):
        super().__init__(parent_dialog)
        self.parent_dialog = parent_dialog
        self.app = getattr(parent_dialog, "app", None)
        self._on_confirm = on_confirm
        self._on_close = on_close
        self._file_picker = file_picker
        self._closed = False
        self._after_ids: set[str] = set()
        self._error_widgets: dict[str, tk.Widget] = {}

        # 高 DPI 缩放因子（优先继承主设置窗，否则自测并钳制在 1.0..4.0）
        parent_scale = getattr(parent_dialog, "scale", None)
        if isinstance(parent_scale, (int, float)) and parent_scale > 0:
            self.scale = max(1.0, min(4.0, float(parent_scale)))
        else:
            try:
                self.scale = max(1.0, min(4.0, float(self.winfo_fpixels("1i")) / 96.0))
            except Exception:
                self.scale = 1.0

        self.settings_snapshot = normalize_settings(current_settings)
        self.original_sub = copy.deepcopy(self.settings_snapshot["appearance"][self.sub_key])
        self.draft: dict[str, Any] = copy.deepcopy(self.original_sub)

        meta = _SUBSECTION_META[self.sub_key]
        self.title(f"归位 · {meta['label']}")
        self.configure(bg=BG_CONTENT)
        self.resizable(False, False)
        try:
            self.transient(parent_dialog)
        except Exception:
            pass
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self.cancel)

        self._init_fonts()
        self._compute_window_size()
        self._build_shell(meta)
        self._build_body(self.body_frame)
        self._bind_shortcuts()
        self._refresh_preview()
        self._present()

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _s(self, px: float) -> int:
        return max(1, int(round(px * self.scale)))

    def _schedule_after(self, delay_ms: int, callback: Callable[[], None]) -> str | None:
        if self._closed:
            return None
        holder: list[str] = []

        def _wrapped() -> None:
            if holder:
                self._after_ids.discard(holder[0])
            if self._closed:
                return
            callback()

        aid = self.after(max(1, int(delay_ms)), _wrapped)
        holder.append(aid)
        self._after_ids.add(aid)
        return aid

    def _cancel_after(self, aid: str | None) -> None:
        if not aid:
            return
        self._after_ids.discard(aid)
        try:
            self.after_cancel(aid)
        except Exception:
            pass

    def _cancel_all_afters(self) -> None:
        for aid in list(self._after_ids):
            try:
                self.after_cancel(aid)
            except Exception:
                pass
        self._after_ids.clear()

    def _init_fonts(self) -> None:
        fam = getattr(self.app, "family", None) or {}
        serif = fam.get("serif", "SimSun")
        sans = fam.get("sans", "Segoe UI")
        mono = fam.get("mono", "Consolas")

        def f(family: str, px: float, bold: bool = False) -> tkfont.Font:
            return tkfont.Font(
                root=self,
                family=family,
                size=-max(1, int(round(px * self.scale))),
                weight="bold" if bold else "normal",
            )

        self.ui_fonts = {
            "kicker": f(mono, 9, True),
            "title": f(serif, 20, True),
            "subtitle": f(sans, 10.5, False),
            "section": f(sans, 10.5, True),
            "row_title": f(sans, 11.5, True),
            "row_desc": f(sans, 10, False),
            "control": f(sans, 10.5, False),
            "input": f(mono, 10.5, False),
            "path": f(sans, 10.5, False),
            "error": f(sans, 10, False),
            "btn": f(sans, 11, True),
            "status": f(sans, 10, False),
            "preview_badge": f(mono, 10, True),
            "preview_title": f(sans, 11, True),
            "preview_sub": f(sans, 9.5, False),
            "preview_tile": f(sans, 9, False),
        }

    def _work_area_bounds(self) -> tuple[int, int, int, int]:
        if self.app is not None and hasattr(self.app, "Wp") and hasattr(self.app, "Hp"):
            wx = int(getattr(self.app, "wx", 0))
            wy = int(getattr(self.app, "wy", 0))
            wp = max(360, int(self.app.Wp))
            hp = max(360, int(self.app.Hp))
            return wx, wy, wp, hp
        try:
            sw = max(360, int(self.winfo_screenwidth()))
            sh = max(360, int(self.winfo_screenheight()))
            return 0, 0, sw, sh
        except Exception:
            return 0, 0, 1280, 720

    def _compute_window_size(self) -> None:
        _, _, wp, hp = self._work_area_bounds()
        max_w = max(320, wp - self._s(24))
        max_h = max(320, hp - self._s(24))
        desired_w = min(self._s(self.target_width), int(wp * 0.90), max_w)
        desired_h = min(self._s(self.target_height), int(hp * 0.88), max_h)
        min_w = min(self._s(440), max_w)
        min_h = min(self._s(400), max_h)
        self.win_w = min(max_w, max(min_w, desired_w))
        self.win_h = min(max_h, max(min_h, desired_h))
        self._inner_w = max(260, self.win_w - self._s(52))

    def _build_shell(self, meta: dict[str, str]) -> None:
        container = tk.Frame(self, bg=BG_CONTENT, width=self.win_w, height=self.win_h)
        container.pack(fill="both", expand=True)
        container.pack_propagate(False)

        # 顶栏 Header
        header = tk.Frame(container, bg=BG_CONTENT)
        header.pack(fill="x", padx=self._s(22), pady=(self._s(16), self._s(12)))

        icon_sz = self._s(34)
        self.header_icon = tk.Canvas(header, width=icon_sz, height=icon_sz, bg=BG_CONTENT, highlightthickness=0, bd=0)
        self.header_icon.pack(side="left", anchor="n", pady=(self._s(2), 0))
        _draw_popup_header_icon(self.header_icon, self.sub_key, icon_sz, self.scale)

        title_col = tk.Frame(header, bg=BG_CONTENT)
        title_col.pack(side="left", fill="x", expand=True, padx=(self._s(12), 0))
        tk.Label(
            title_col,
            text=meta["kicker"],
            font=self.ui_fonts["kicker"],
            bg=BG_CONTENT,
            fg=ACCENT_DARK,
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            title_col,
            text=meta["label"],
            font=self.ui_fonts["title"],
            bg=BG_CONTENT,
            fg=INK,
            anchor="w",
        ).pack(fill="x", pady=(self._s(1), 0))
        tk.Label(
            title_col,
            text=meta["subtitle"],
            font=self.ui_fonts["subtitle"],
            bg=BG_CONTENT,
            fg=INK2,
            anchor="w",
            justify="left",
            wraplength=max(self._s(220), self._inner_w - self._s(50)),
        ).pack(fill="x", pady=(self._s(2), 0))

        tk.Frame(container, bg=LINE, height=1).pack(fill="x", padx=self._s(22))

        # 中部滚动内容区（保证小屏 / 高 DPI 不裁切）
        scroll_wrap = tk.Frame(container, bg=BG_CONTENT)
        scroll_wrap.pack(fill="both", expand=True)

        self.scroll_canvas = tk.Canvas(
            scroll_wrap,
            bg=BG_CONTENT,
            highlightthickness=0,
            bd=0,
            yscrollincrement=max(12, self._s(18)),
        )
        self.scrollbar = tk.Scrollbar(scroll_wrap, orient="vertical", command=self.scroll_canvas.yview)
        self.scroll_canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.scroll_canvas.pack(side="left", fill="both", expand=True)

        self.body_frame = tk.Frame(self.scroll_canvas, bg=BG_CONTENT)
        self._body_window = self.scroll_canvas.create_window((0, 0), window=self.body_frame, anchor="nw")
        self.body_frame.bind("<Configure>", self._on_body_configure)
        self.scroll_canvas.bind("<Configure>", self._on_scroll_canvas_configure)
        self.bind("<MouseWheel>", self._on_mousewheel)

        # 底栏 Footer（固定不滚动）
        tk.Frame(container, bg=LINE, height=1).pack(fill="x")
        footer = tk.Frame(container, bg=BG_CONTENT)
        footer.pack(fill="x", padx=self._s(22), pady=self._s(12))

        self.reset_btn = tk.Button(
            footer,
            text="恢复本项默认",
            command=self.reset_defaults,
            font=self.ui_fonts["control"],
            bg=BG_BTN_SEC,
            fg=INK2,
            activebackground=BG_BTN_SEC_HOVER,
            activeforeground=INK,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(12),
            pady=self._s(7),
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=ACCENT,
        )
        self.reset_btn.pack(side="left")

        self.status_var = tk.StringVar(value="点「确定」保存并即时生效")
        self.status_label = tk.Label(
            footer,
            textvariable=self.status_var,
            font=self.ui_fonts["status"],
            bg=BG_CONTENT,
            fg=INK3,
            anchor="w",
            justify="left",
            wraplength=max(self._s(130), self.win_w - self._s(310)),
        )
        self.status_label.pack(side="left", fill="x", expand=True, padx=(self._s(10), self._s(10)))

        self.cancel_btn = tk.Button(
            footer,
            text="取消",
            command=self.cancel,
            font=self.ui_fonts["btn"],
            bg=BG_BTN_SEC,
            fg=INK2,
            activebackground=BG_BTN_SEC_HOVER,
            activeforeground=INK,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(15),
            pady=self._s(7),
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=ACCENT,
        )
        self.cancel_btn.pack(side="right", padx=(self._s(8), 0))

        self.confirm_btn = tk.Button(
            footer,
            text="确定",
            command=self.confirm,
            font=self.ui_fonts["btn"],
            bg=DARK,
            fg=WHITE_WARM,
            activebackground=ACCENT_DARK,
            activeforeground=WHITE_WARM,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(20),
            pady=self._s(7),
            highlightthickness=1,
            highlightbackground=DARK,
            highlightcolor=ACCENT,
        )
        self.confirm_btn.pack(side="right")

    def _on_body_configure(self, _event=None) -> None:
        if self._closed:
            return
        self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))

    def _on_scroll_canvas_configure(self, event) -> None:
        if self._closed:
            return
        self.scroll_canvas.itemconfigure(self._body_window, width=event.width)

    def _on_mousewheel(self, event) -> None:
        if self._closed or not event.delta:
            return
        bbox = self.scroll_canvas.bbox("all")
        if not bbox or (bbox[3] - bbox[1]) <= self.scroll_canvas.winfo_height():
            return
        step = -1 if event.delta > 0 else 1
        self.scroll_canvas.yview_scroll(step * 2, "units")

    # ---------- 布局辅助组件 ----------

    def _section_card(self, parent: tk.Frame, title: str, *, pad_top: int = 12) -> tk.Frame:
        wrap = tk.Frame(parent, bg=BG_CONTENT)
        wrap.pack(fill="x", padx=self._s(22), pady=(self._s(pad_top), 0))
        tk.Label(wrap, text=title, font=self.ui_fonts["section"], bg=BG_CONTENT, fg=INK3, anchor="w").pack(
            fill="x", pady=(0, self._s(5))
        )
        card = tk.Frame(wrap, bg=BG_CARD, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="x")
        return card

    def _add_divider(self, card: tk.Frame) -> None:
        tk.Frame(card, bg=LINE, height=1).pack(fill="x", padx=self._s(14))

    def _row_frame(self, card: tk.Frame, title: str, desc: str) -> tk.Frame:
        row = tk.Frame(card, bg=BG_CARD)
        row.pack(fill="x", padx=self._s(14), pady=self._s(10))
        left = tk.Frame(row, bg=BG_CARD)
        left.pack(side="left", fill="x", expand=True, padx=(0, self._s(12)))
        tk.Label(left, text=title, font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        tk.Label(
            left,
            text=desc,
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
            justify="left",
            wraplength=max(self._s(160), self._inner_w - self._s(240)),
        ).pack(fill="x", pady=(self._s(2), 0))
        right = tk.Frame(row, bg=BG_CARD)
        right.pack(side="right", anchor="e")
        return right

    def _set_status(self, text: str, color: str = INK3) -> None:
        self.status_var.set(text)
        self.status_label.configure(fg=color)

    # ---------- 子类钩子 ----------

    def _build_body(self, parent: tk.Frame) -> None:
        raise NotImplementedError

    def _collect_draft(self) -> dict[str, Any]:
        return copy.deepcopy(self.draft)

    def _apply_draft_to_ui(self) -> None:
        raise NotImplementedError

    def _clear_field_errors(self) -> None:
        pass

    def _show_field_errors(self, errors: dict[str, str]) -> None:
        pass

    def _refresh_preview(self) -> None:
        pass

    # ---------- 交互与生命周期 ----------

    def reset_defaults(self) -> None:
        self.draft = default_appearance_subsection(self.sub_key)
        self._clear_field_errors()
        self._apply_draft_to_ui()
        self._refresh_preview()
        self._set_status("已恢复本项默认，点「确定」立即生效", ACCENT_DARK)

    def confirm(self) -> bool:
        if self._closed:
            return False
        self._clear_field_errors()
        raw = self._collect_draft()
        ok, errors = validate_appearance_subsection(self.sub_key, raw)
        if not ok:
            self._show_field_errors(errors)
            first_field = next(iter(errors))
            self._set_status(errors[first_field], ACCENT_DARK)
            target = self._error_widgets.get(first_field)
            if target is not None:
                try:
                    target.focus_set()
                except Exception:
                    pass
            return False

        normalized = normalize_appearance_subsection(self.sub_key, raw)
        self.draft = copy.deepcopy(normalized)
        self._on_confirm(self.sub_key, normalized)
        self.close()
        return True

    def cancel(self) -> None:
        self.close()

    def _on_escape(self, _event=None) -> str:
        self.cancel()
        return "break"

    def _on_ctrl_s(self, _event=None) -> str:
        self.confirm()
        return "break"

    def _bind_shortcuts(self) -> None:
        self.bind("<Escape>", self._on_escape)
        self.bind("<Control-s>", self._on_ctrl_s)
        self.bind("<Control-S>", self._on_ctrl_s)

    def _compute_geometry(self) -> str:
        wx, wy, wp, hp = self._work_area_bounds()
        try:
            self.parent_dialog.update_idletasks()
            pw = self.parent_dialog.winfo_width()
            ph = self.parent_dialog.winfo_height()
            px = self.parent_dialog.winfo_rootx()
            py = self.parent_dialog.winfo_rooty()
            if pw > 100 and ph > 100:
                cx = px + (pw - self.win_w) // 2
                cy = py + (ph - self.win_h) // 2
            else:
                cx = wx + (wp - self.win_w) // 2
                cy = wy + (hp - self.win_h) // 2
        except Exception:
            cx = wx + (wp - self.win_w) // 2
            cy = wy + (hp - self.win_h) // 2

        x = max(wx, min(wx + max(0, wp - self.win_w), int(cx)))
        y = max(wy, min(wy + max(0, hp - self.win_h), int(cy)))
        return f"{self.win_w}x{self.win_h}+{x}+{y}"

    def focus_popup(self) -> None:
        """将已打开的弹窗置顶聚焦（供主设置窗重复点击同一二级项时调用）。"""
        if self._closed:
            return
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _present(self) -> None:
        self.update_idletasks()
        self._on_body_configure()
        self.geometry(self._compute_geometry())
        self.deiconify()
        self.lift()
        try:
            self.attributes("-topmost", True)
            self.grab_set()
            self.focus_force()
        except Exception:
            pass

    def _invoke_on_close(self) -> None:
        cb = self._on_close
        if cb is None:
            return
        try:
            sig = inspect.signature(cb)
            positional = [
                p for p in sig.parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
            if has_varargs or len(positional) >= 1:
                cb(self.sub_key)
            else:
                cb()
        except Exception:
            try:
                cb()
            except Exception:
                pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_all_afters()
        try:
            self.unbind("<MouseWheel>")
        except Exception:
            pass
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        # 若主设置窗依然存活且未最小化，平稳把焦点交还主设置窗（不加 grab_set 以免拦截最小化；绝不调用 app._clear_modal）
        try:
            if self.parent_dialog is not None and self.parent_dialog.winfo_exists():
                if not getattr(self.parent_dialog, "_closed", False):
                    if self.parent_dialog.state() not in ("withdrawn", "iconic"):
                        self.parent_dialog.focus_set()
        except Exception:
            pass
        self._invoke_on_close()

    _close = close


# ---------- 1. 收纳盒壁纸弹窗 ----------

class BoxWallpaperDialog(BaseAppearancePopup):
    """收纳盒壁纸配置弹窗：本地图片选择、填充模式、透明度、防遮字遮罩与实时 Pillow 缩略预览。"""

    sub_key = "box_wallpaper"
    target_width = 590
    target_height = 640

    def __init__(self, *args, **kwargs):
        self._source_cache: tuple[str, int, Image.Image] | None = None
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._preview_mode_tag: str = "fallback"
        self._suppress_path_trace = False
        super().__init__(*args, **kwargs)

    def _build_body(self, parent: tk.Frame) -> None:
        # 实时预览区
        preview_card = self._section_card(parent, "实时收纳盒预览", pad_top=12)
        pv_wrap = tk.Frame(preview_card, bg=BG_CARD)
        pv_wrap.pack(fill="x", padx=self._s(12), pady=self._s(10))

        self._preview_w = max(self._s(320), self._inner_w - self._s(32))
        self._preview_h = self._s(158)
        self.preview_canvas = tk.Canvas(
            pv_wrap,
            width=self._preview_w,
            height=self._preview_h,
            bg=BG_STAGE,
            highlightthickness=1,
            highlightbackground=LINE2,
            bd=0,
        )
        self.preview_canvas.pack(fill="x")

        self.readability_var = tk.StringVar(value="")
        self.readability_label = tk.Label(
            pv_wrap,
            textvariable=self.readability_var,
            font=self.ui_fonts["status"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
        )
        self.readability_label.pack(fill="x", pady=(self._s(6), 0))

        # 基础与图片选择卡片
        c1 = self._section_card(parent, "图片来源", pad_top=12)
        r_en = self._row_frame(c1, "启用收纳盒壁纸", "开启后为桌面收纳盒铺设本地图片背景，无图或读取失败时自动回退宣纸底色。")
        self.enabled_switch = _ToggleSwitch(
            r_en,
            value=bool(self.draft["enabled"]),
            scale=self.scale,
            bg=BG_CARD,
            on_change=self._on_enabled_change,
        )
        self.enabled_switch.pack(anchor="e")

        self._add_divider(c1)

        path_block = tk.Frame(c1, bg=BG_CARD)
        path_block.pack(fill="x", padx=self._s(14), pady=self._s(10))
        tk.Label(path_block, text="本地图片路径", font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        tk.Label(
            path_block,
            text="支持 PNG、JPG、JPEG、BMP、WebP、GIF 图片，仅在本地渲染读取。",
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
        ).pack(fill="x", pady=(self._s(2), self._s(6)))

        path_row = tk.Frame(path_block, bg=BG_CARD)
        path_row.pack(fill="x")

        self.path_var = tk.StringVar(value=str(self.draft.get("image_path", "")))
        self.path_entry = tk.Entry(
            path_row,
            textvariable=self.path_var,
            font=self.ui_fonts["path"],
            bg=BG_INPUT,
            fg=INK,
            relief="flat",
            highlightthickness=1,
            highlightbackground=LINE2,
            highlightcolor=ACCENT,
            insertbackground=INK,
        )
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=self._s(5))
        self._error_widgets["image_path"] = self.path_entry

        self.pick_btn = tk.Button(
            path_row,
            text="选择图片",
            command=self.pick_image,
            font=self.ui_fonts["control"],
            bg=DARK,
            fg=WHITE_WARM,
            activebackground=ACCENT_DARK,
            activeforeground=WHITE_WARM,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(12),
            pady=self._s(5),
        )
        self.pick_btn.pack(side="left", padx=(self._s(8), 0))

        self.clear_btn = tk.Button(
            path_row,
            text="清除图片",
            command=self.clear_image,
            font=self.ui_fonts["control"],
            bg=BG_BTN_SEC,
            fg=INK2,
            activebackground=BG_BTN_SEC_HOVER,
            activeforeground=INK,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(10),
            pady=self._s(5),
            highlightthickness=1,
            highlightbackground=LINE,
        )
        self.clear_btn.pack(side="left", padx=(self._s(6), 0))

        self.path_error_var = tk.StringVar(value="")
        tk.Label(
            path_block,
            textvariable=self.path_error_var,
            font=self.ui_fonts["error"],
            bg=BG_CARD,
            fg=ACCENT_DARK,
            anchor="w",
        ).pack(fill="x", pady=(self._s(3), 0))

        self.path_var.trace_add("write", self._on_path_write)

        # 显示与防遮字遮罩卡片
        c2 = self._section_card(parent, "填充与防遮字遮罩", pad_top=12)
        r_fit = self._row_frame(c2, "填充模式", "控制图片在收纳盒内的裁剪或重复方式。")
        self.fit_seg = _SegmentedControl(
            r_fit,
            options=[("cover", "铺满裁切"), ("contain", "居中适应"), ("tile", "平铺")],
            value=self.draft["fit_mode"],
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=lambda v: self._set_draft("fit_mode", v),
        )
        self.fit_seg.pack(anchor="e")

        self._add_divider(c2)
        r_op = self._row_frame(c2, "壁纸透明度", "数值越高壁纸越鲜明；降低透明度可透出更多宣纸底色。")
        self.opacity_slider = _SliderControl(
            r_op,
            minimum=15,
            maximum=100,
            step=1,
            value=int(self.draft["opacity_percent"]),
            unit="%",
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=lambda v: self._set_draft("opacity_percent", v),
        )
        self.opacity_slider.pack(anchor="e")

        self._add_divider(c2)
        r_scrim = self._row_frame(c2, "遮罩色调", "在壁纸与图标文字之间叠加柔和薄罩，确保文件名清晰可读。")
        self.scrim_seg = _SegmentedControl(
            r_scrim,
            options=[("warm", "暖纸柔光"), ("dark", "雅墨柔暗"), ("none", "无遮罩")],
            value=self.draft["scrim_color"],
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=lambda v: self._set_draft("scrim_color", v),
        )
        self.scrim_seg.pack(anchor="e")

        self._add_divider(c2)
        r_sop = self._row_frame(c2, "遮罩强度", "调节柔光或暗罩的覆盖浓度，建议保持 35%–60%。")
        self.scrim_opacity_slider = _SliderControl(
            r_sop,
            minimum=0,
            maximum=85,
            step=5,
            value=int(self.draft["scrim_opacity"]),
            unit="%",
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=lambda v: self._set_draft("scrim_opacity", v),
        )
        self.scrim_opacity_slider.pack(anchor="e")

        tk.Frame(parent, bg=BG_CONTENT, height=self._s(16)).pack()

    def _on_enabled_change(self, val: bool) -> None:
        self.draft["enabled"] = bool(val)
        if not val:
            self._clear_field_errors()
        self._refresh_preview()

    def _on_path_write(self, *_args) -> None:
        if self._suppress_path_trace:
            return
        self.draft["image_path"] = self.path_var.get().strip()
        if self.path_error_var.get():
            self.path_error_var.set("")
            self.path_entry.configure(highlightbackground=LINE2)
        self._refresh_preview()

    def _set_draft(self, field: str, value: Any) -> None:
        self.draft[field] = value
        self._refresh_preview()

    def pick_image(self) -> str:
        """打开本地图片选择器（测试可注入 file_picker 回调）。"""
        if self._file_picker is not None:
            chosen = self._file_picker()
        else:
            chosen = filedialog.askopenfilename(
                parent=self,
                title="选择收纳盒壁纸图片",
                filetypes=[
                    ("图片文件", "*.png *.jpg *.jpeg *.bmp *.webp *.gif"),
                    ("所有文件", "*.*"),
                ],
            )
        chosen_str = str(chosen or "").strip()
        if chosen_str:
            self._suppress_path_trace = True
            try:
                self.path_var.set(chosen_str)
            finally:
                self._suppress_path_trace = False
            self.draft["image_path"] = chosen_str
            if not self.draft["enabled"]:
                self.draft["enabled"] = True
                self.enabled_switch.set_value(True, notify=False)
            self._clear_field_errors()
            self._set_status("已载入壁纸预览，点「确定」保存生效", GREEN)
            self._refresh_preview()
        return chosen_str

    def clear_image(self) -> None:
        """一键清空壁纸图片路径并刷新宣纸底纹预览。"""
        self._suppress_path_trace = True
        try:
            self.path_var.set("")
        finally:
            self._suppress_path_trace = False
        self.draft["image_path"] = ""
        self._source_cache = None
        self._clear_field_errors()
        self._set_status("已清除壁纸图片，点「确定」后恢复纯色宣纸底", INK2)
        self._refresh_preview()

    def _apply_draft_to_ui(self) -> None:
        self.enabled_switch.set_value(bool(self.draft["enabled"]), notify=False)
        self._suppress_path_trace = True
        try:
            self.path_var.set(str(self.draft.get("image_path", "")))
        finally:
            self._suppress_path_trace = False
        self.fit_seg.set_value(self.draft["fit_mode"], notify=False)
        self.opacity_slider.set_value(int(self.draft["opacity_percent"]), notify=False)
        self.scrim_seg.set_value(self.draft["scrim_color"], notify=False)
        self.scrim_opacity_slider.set_value(int(self.draft["scrim_opacity"]), notify=False)

    def _clear_field_errors(self) -> None:
        self.path_error_var.set("")
        self.path_entry.configure(highlightbackground=LINE2)

    def _show_field_errors(self, errors: dict[str, str]) -> None:
        if "image_path" in errors:
            self.path_error_var.set(errors["image_path"])
            self.path_entry.configure(highlightbackground=ACCENT_DARK)

    def _load_source_image(self, path_str: str) -> Image.Image | None:
        if not path_str:
            return None
        p = Path(path_str)
        if not p.is_file():
            return None
        try:
            mtime = p.stat().st_mtime_ns
        except OSError:
            return None
        if self._source_cache is not None and self._source_cache[0] == path_str and self._source_cache[1] == mtime:
            return self._source_cache[2]
        try:
            with Image.open(p) as raw:
                img = raw.convert("RGBA")
            self._source_cache = (path_str, mtime, img)
            return img
        except Exception:
            return None

    def _compose_wallpaper_preview(
        self,
        src: Image.Image,
        w: int,
        h: int,
        radius: int,
        base_hex: str,
    ) -> ImageTk.PhotoImage:
        pw = max(8, int(w))
        ph = max(8, int(h))
        base_rgb = _hex_to_rgb(base_hex)
        canvas_img = Image.new("RGBA", (pw, ph), (*base_rgb, 255))

        fit = self.draft.get("fit_mode", "cover")
        if fit == "cover":
            fitted = ImageOps.fit(src, (pw, ph), method=Image.LANCZOS, centering=(0.5, 0.5))
        elif fit == "contain":
            fitted = Image.new("RGBA", (pw, ph), (*base_rgb, 0))
            cp = src.copy()
            cp.thumbnail((pw, ph), Image.LANCZOS)
            ox = (pw - cp.width) // 2
            oy = (ph - cp.height) // 2
            fitted.paste(cp, (ox, oy), cp)
        else:
            # tile
            tile_max = max(24, min(pw // 2, ph // 2))
            tile = src.copy()
            if tile.width > tile_max or tile.height > tile_max:
                tile.thumbnail((tile_max, tile_max), Image.LANCZOS)
            tw, th = max(1, tile.width), max(1, tile.height)
            fitted = Image.new("RGBA", (pw, ph), (*base_rgb, 0))
            for ty in range(0, ph, th):
                for tx in range(0, pw, tw):
                    fitted.paste(tile, (tx, ty), tile)

        op = max(15, min(100, int(self.draft.get("opacity_percent", 78)))) / 100.0
        if op < 1.0:
            r, g, b, a = fitted.split()
            a = a.point(lambda px: int(round(px * op)))
            fitted = Image.merge("RGBA", (r, g, b, a))

        composed = Image.alpha_composite(canvas_img, fitted)

        scrim_key = self.draft.get("scrim_color", "warm")
        scrim_info = BOX_WALLPAPER_SCRIMS.get(scrim_key, BOX_WALLPAPER_SCRIMS["warm"])
        scrim_hex = scrim_info["color"]
        scrim_op = max(0, min(85, int(self.draft.get("scrim_opacity", 45)))) / 100.0
        if scrim_hex and scrim_op > 0.0:
            sr, sg, sb = _hex_to_rgb(scrim_hex)
            overlay = Image.new("RGBA", (pw, ph), (sr, sg, sb, int(round(255 * scrim_op))))
            composed = Image.alpha_composite(composed, overlay)

        # 圆角蒙版（2x 超采样抗锯齿）
        ss = 2
        mask = Image.new("L", (pw * ss, ph * ss), 0)
        draw = ImageDraw.Draw(mask)
        rr = max(0, min(int(radius * ss), min(pw, ph) * ss // 2))
        draw.rounded_rectangle((0, 0, pw * ss - 1, ph * ss - 1), radius=rr, fill=255)
        mask = mask.resize((pw, ph), Image.LANCZOS)
        composed.putalpha(mask)
        return ImageTk.PhotoImage(composed)

    def _refresh_preview(self) -> None:
        c = self.preview_canvas
        c.delete("all")
        w, h = self._preview_w, self._preview_h
        palette = resolve_appearance_palette(self.settings_snapshot)
        card_bg = palette["card_bg"]
        border_col = palette["border_color"]
        corner_style = self.settings_snapshot["appearance"].get("corner_style", "soft")
        radius = int(round(min(18, CORNER_RADIUS_MAP.get(corner_style, 16)) * self.scale))

        # 桌面托盘底纹点阵
        step = max(14, self._s(18))
        for gx in range(step, w, step):
            for gy in range(step, h, step):
                c.create_oval(gx - 1, gy - 1, gx + 1, gy + 1, fill=LINE2, outline="")

        # 微型收纳盒区域
        bx1 = self._s(26)
        by1 = self._s(16)
        bx2 = w - self._s(26)
        by2 = h - self._s(16)
        bw = max(80, bx2 - bx1)
        bh = max(70, by2 - by1)

        # 轻微投影层
        shadow = _rounded_points(bx1 + self._s(2), by1 + self._s(3), bx2 + self._s(2), by2 + self._s(3), radius)
        c.create_polygon(*shadow, fill=blend(INK, BG_STAGE, 0.14), outline="")

        enabled = bool(self.draft.get("enabled", False))
        path_str = str(self.draft.get("image_path", "")).strip()
        src = self._load_source_image(path_str) if enabled and path_str else None

        scrim_key = self.draft.get("scrim_color", "warm")
        scrim_op = int(self.draft.get("scrim_opacity", 45))

        if src is not None:
            self._preview_photo = self._compose_wallpaper_preview(src, bw, bh, radius, card_bg)
            self._preview_mode_tag = "image"
            c.create_image(bx1, by1, image=self._preview_photo, anchor="nw")
            box_pts = _rounded_points(bx1, by1, bx2, by2, radius)
            c.create_polygon(*box_pts, fill="", outline=border_col, width=max(1.2, 1.5 * self.scale))
        else:
            self._preview_photo = None
            self._preview_mode_tag = "fallback"
            box_pts = _rounded_points(bx1, by1, bx2, by2, radius)
            c.create_polygon(*box_pts, fill=card_bg, outline=border_col, width=max(1.2, 1.5 * self.scale))
            # 宣纸细纤维底纹线
            fiber = blend(LINE2, card_bg, 0.45)
            for idx in range(1, 5):
                fy = by1 + int(bh * idx / 5.0)
                c.create_line(bx1 + self._s(14), fy, bx2 - self._s(14), fy, fill=fiber, width=1, dash=(3, 5))

        # 决定预览盒内部文字颜色（深暗遮罩高浓度时自动转暖白展示可读性）
        dark_surface = (src is not None and scrim_key == "dark" and scrim_op >= 45)
        text_primary = WHITE_WARM if dark_surface else INK

        # 盒子顶栏：独立编号徽章 01 + 名称 + 计数胶囊
        badge_tone = BOX_BADGE_COLORS["coral"]["tone"]
        b_sz = self._s(24)
        b_pts = _rounded_points(bx1 + self._s(12), by1 + self._s(10), bx1 + self._s(12) + b_sz, by1 + self._s(10) + b_sz, self._s(7))
        c.create_polygon(*b_pts, fill=badge_tone, outline="")
        c.create_text(
            bx1 + self._s(12) + b_sz / 2,
            by1 + self._s(10) + b_sz / 2,
            text="01",
            font=self.ui_fonts["preview_badge"],
            fill=WHITE_WARM,
        )
        c.create_text(
            bx1 + self._s(44),
            by1 + self._s(22),
            text="设计稿件",
            font=self.ui_fonts["preview_title"],
            fill=text_primary,
            anchor="w",
        )

        # 右上角状态标签
        status_chip = "壁纸已开启" if src is not None else ("待选图片" if enabled else "宣纸底纹")
        chip_w = self._s(76)
        chip_h = self._s(20)
        cx2 = bx2 - self._s(12)
        cx1 = cx2 - chip_w
        cy1 = by1 + self._s(12)
        c_pts = _rounded_points(cx1, cy1, cx2, cy1 + chip_h, self._s(8))
        c.create_polygon(*c_pts, fill=BG_CONTENT, outline=LINE2, width=1)
        c.create_text(cx1 + chip_w / 2, cy1 + chip_h / 2, text=status_chip, font=self.ui_fonts["preview_tile"], fill=INK2)

        # 模拟 3 个文件瓷砖（验证壁纸与遮罩下文件名清晰度）
        tile_samples = [
            ("文", "#e7eaf4", "#404f7a", "需求方案.pdf"),
            ("图", "#f5ead2", "#87611d", "封面稿.png"),
            ("夹", "#e3ede1", "#3f6348", "交付素材"),
        ]
        tile_y = by1 + self._s(44)
        tile_w = max(self._s(68), int((bw - self._s(36)) / 3))
        for idx, (glyph, bg_i, fg_i, fname) in enumerate(tile_samples):
            tx = bx1 + self._s(14) + idx * tile_w
            ic_x1 = tx + (tile_w - self._s(28)) / 2
            ic_y1 = tile_y + self._s(4)
            ic_pts = _rounded_points(ic_x1, ic_y1, ic_x1 + self._s(28), ic_y1 + self._s(28), self._s(7))
            c.create_polygon(*ic_pts, fill=bg_i, outline=LINE, width=1)
            c.create_text(ic_x1 + self._s(14), ic_y1 + self._s(14), text=glyph, font=self.ui_fonts["preview_title"], fill=fg_i)
            c.create_text(
                tx + tile_w / 2,
                ic_y1 + self._s(38),
                text=fname,
                font=self.ui_fonts["preview_tile"],
                fill=text_primary,
                anchor="n",
            )

        # 更新可读性提示
        if not enabled:
            self.readability_var.set("当前预览：未启用壁纸，使用宣纸纯色底纹。")
            self.readability_label.configure(fg=INK3)
        elif not path_str:
            self.readability_var.set("当前预览：已开启壁纸开关，请点击「选择图片」载入本地图片。")
            self.readability_label.configure(fg=INK2)
        elif src is None:
            self.readability_var.set("提示：当前路径图片无法读取，已安全回退为宣纸底纹预览。")
            self.readability_label.configure(fg=ACCENT_DARK)
        elif scrim_key == "none" or scrim_op < 20:
            self.readability_var.set("可读性建议：当前遮罩较弱，若背景图对比复杂建议开启 35%–55% 暖纸柔光遮罩。")
            self.readability_label.configure(fg=ACCENT_DARK)
        else:
            scrim_lbl = BOX_WALLPAPER_SCRIMS[scrim_key]["label"]
            self.readability_var.set(f"可读性良好：{scrim_lbl} {scrim_op}% 遮罩已启用，文件名清晰易读。")
            self.readability_label.configure(fg=GREEN)


# ---------- 2. 收纳盒边框弹窗 ----------

class BoxBorderDialog(BaseAppearancePopup):
    """收纳盒边框配置弹窗：实线/虚线/双层/无框、1-4px 粗细、主题/自定义颜色与实时预览。"""

    sub_key = "box_border"
    target_width = 580
    target_height = 590

    def _build_body(self, parent: tk.Frame) -> None:
        # 实时边框预览
        preview_card = self._section_card(parent, "实时边框效果预览", pad_top=12)
        pv_wrap = tk.Frame(preview_card, bg=BG_CARD)
        pv_wrap.pack(fill="x", padx=self._s(12), pady=self._s(10))

        self._preview_w = max(self._s(320), self._inner_w - self._s(32))
        self._preview_h = self._s(150)
        self.preview_canvas = tk.Canvas(
            pv_wrap,
            width=self._preview_w,
            height=self._preview_h,
            bg=BG_STAGE,
            highlightthickness=1,
            highlightbackground=LINE2,
            bd=0,
        )
        self.preview_canvas.pack(fill="x")

        # 边框样式与粗细卡片
        c1 = self._section_card(parent, "边框样式与粗细", pad_top=12)
        r_style = self._row_frame(c1, "边框样式", "为桌面收纳盒选择最贴合桌面的描边质感。")
        self.style_seg = _SegmentedControl(
            r_style,
            options=[("solid", "实线"), ("dashed", "虚线"), ("double", "双层细框"), ("none", "无边框")],
            value=self.draft["style"],
            font=self.ui_fonts["control"],
            scale=self.scale,
            padx=9,
            on_change=lambda v: self._set_draft("style", v),
        )
        self.style_seg.pack(anchor="e")

        self._add_divider(c1)
        r_width = self._row_frame(c1, "边框粗细", "调整描边线宽（1–4px），无边框模式下自动隐藏。")
        self.width_slider = _SliderControl(
            r_width,
            minimum=1,
            maximum=4,
            step=1,
            value=int(self.draft["width"]),
            unit="px",
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=lambda v: self._set_draft("width", v),
        )
        self.width_slider.pack(anchor="e")

        # 边框颜色卡片
        c2 = self._section_card(parent, "边框配色", pad_top=12)
        palette = resolve_appearance_palette(self.settings_snapshot)
        r_mode = self._row_frame(
            c2,
            "颜色模式",
            f"「跟随主题」自动匹配当前色调边框（{palette['theme_border']}），或切换「自定义」自由选色。",
        )
        self.color_mode_seg = _SegmentedControl(
            r_mode,
            options=[("theme", "跟随主题"), ("custom", "自定义")],
            value=self.draft["color_mode"],
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=self._on_color_mode_change,
        )
        self.color_mode_seg.pack(anchor="e")

        self._add_divider(c2)
        color_block = tk.Frame(c2, bg=BG_CARD)
        color_block.pack(fill="x", padx=self._s(14), pady=self._s(10))
        tk.Label(color_block, text="自定义边框颜色", font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        tk.Label(
            color_block,
            text="点选快捷色板或输入 6 位 HEX 色值（选择色块会自动切换为自定义模式）。",
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
        ).pack(fill="x", pady=(self._s(2), self._s(8)))

        self.color_swatch = _ColorSwatchRow(
            color_block,
            value=str(self.draft["custom_color"]),
            swatches=_BORDER_SWATCHES,
            font_input=self.ui_fonts["input"],
            font_error=self.ui_fonts["error"],
            font_hint=self.ui_fonts["row_desc"],
            scale=self.scale,
            bg=BG_CARD,
            on_change=self._on_custom_color_change,
        )
        self.color_swatch.pack(fill="x")
        self._error_widgets["custom_color"] = self.color_swatch.entry

        tk.Frame(parent, bg=BG_CONTENT, height=self._s(16)).pack()

    def _set_draft(self, field: str, value: Any) -> None:
        self.draft[field] = value
        self._refresh_preview()

    def _on_color_mode_change(self, mode: str) -> None:
        self.draft["color_mode"] = mode
        if mode == "theme":
            self._clear_field_errors()
        self._refresh_preview()

    def _on_custom_color_change(self, raw_value: str, from_swatch: bool) -> None:
        self.draft["custom_color"] = raw_value.strip()
        if from_swatch or (self.draft["color_mode"] != "custom" and raw_value.strip()):
            self.draft["color_mode"] = "custom"
            self.color_mode_seg.set_value("custom", notify=False)
        self._refresh_preview()

    def select_swatch(self, hex_color: str) -> None:
        """点击指定快捷色块（便于外部或测试触发）。"""
        self.color_swatch._pick_swatch(hex_color)

    def set_custom_color(self, text: str) -> None:
        """设置自定义边框颜色文本并切换自定义模式。"""
        self.draft["color_mode"] = "custom"
        self.color_mode_seg.set_value("custom", notify=False)
        self.color_swatch.var.set(text)

    def _apply_draft_to_ui(self) -> None:
        self.style_seg.set_value(self.draft["style"], notify=False)
        self.width_slider.set_value(int(self.draft["width"]), notify=False)
        self.color_mode_seg.set_value(self.draft["color_mode"], notify=False)
        self.color_swatch.set_value(str(self.draft["custom_color"]), notify=False)

    def _clear_field_errors(self) -> None:
        self.color_swatch.set_error("")

    def _show_field_errors(self, errors: dict[str, str]) -> None:
        if "custom_color" in errors:
            self.color_swatch.set_error(errors["custom_color"])

    def _effective_border_color(self) -> str:
        palette = resolve_appearance_palette(self.settings_snapshot)
        if self.draft.get("color_mode") == "custom":
            raw = str(self.draft.get("custom_color", "")).strip()
            if is_valid_hex_color(raw):
                return raw.lower()
        return palette["theme_border"]

    def _refresh_preview(self) -> None:
        c = self.preview_canvas
        c.delete("all")
        w, h = self._preview_w, self._preview_h
        palette = resolve_appearance_palette(self.settings_snapshot)
        card_bg = palette["card_bg"]
        corner_style = self.settings_snapshot["appearance"].get("corner_style", "soft")
        radius = int(round(min(18, CORNER_RADIUS_MAP.get(corner_style, 16)) * self.scale))

        # 轻微托盘底线
        bx1 = self._s(34)
        by1 = self._s(20)
        bx2 = w - self._s(34)
        by2 = h - self._s(20)

        # 微投影
        sh_pts = _rounded_points(bx1 + self._s(2), by1 + self._s(3), bx2 + self._s(2), by2 + self._s(3), radius)
        c.create_polygon(*sh_pts, fill=blend(INK, BG_STAGE, 0.12), outline="")

        # 盒体填充
        outer_pts = _rounded_points(bx1, by1, bx2, by2, radius)
        c.create_polygon(*outer_pts, fill=card_bg, outline="")

        style = self.draft.get("style", "solid")
        width_px = max(1, min(4, int(self.draft.get("width", 1))))
        draw_w = max(1.0, width_px * self.scale)
        border_col = self._effective_border_color()

        if style == "solid":
            c.create_polygon(*outer_pts, fill="", outline=border_col, width=draw_w, tags=("border_preview",))
        elif style == "dashed":
            dash_on = max(5, int(round((5 + width_px) * self.scale)))
            dash_off = max(3, int(round((3 + width_px * 0.6) * self.scale)))
            c.create_polygon(
                *outer_pts,
                fill="",
                outline=border_col,
                width=draw_w,
                dash=(dash_on, dash_off),
                tags=("border_preview",),
            )
        elif style == "double":
            outer_w = max(1.0, max(1.0, width_px * 0.72) * self.scale)
            inner_w = max(1.0, max(1.0, width_px * 0.55) * self.scale)
            inset = max(self._s(4), int(round((3.0 + width_px * 1.1) * self.scale)))
            inner_r = max(2.0, radius - inset * 0.75)
            inner_pts = _rounded_points(bx1 + inset, by1 + inset, bx2 - inset, by2 - inset, inner_r)
            c.create_polygon(*outer_pts, fill="", outline=border_col, width=outer_w, tags=("border_preview", "border_outer"))
            c.create_polygon(*inner_pts, fill="", outline=border_col, width=inner_w, tags=("border_preview", "border_inner"))

        # 盒内示例元素
        badge_tone = BOX_BADGE_COLORS["indigo"]["tone"]
        b_sz = self._s(24)
        b_pts = _rounded_points(bx1 + self._s(16), by1 + self._s(14), bx1 + self._s(16) + b_sz, by1 + self._s(14) + b_sz, self._s(7))
        c.create_polygon(*b_pts, fill=badge_tone, outline="")
        c.create_text(
            bx1 + self._s(16) + b_sz / 2,
            by1 + self._s(14) + b_sz / 2,
            text="02",
            font=self.ui_fonts["preview_badge"],
            fill=WHITE_WARM,
        )
        c.create_text(
            bx1 + self._s(48),
            by1 + self._s(26),
            text="项目文档",
            font=self.ui_fonts["preview_title"],
            fill=INK,
            anchor="w",
        )

        # 底部参数摘要条
        style_names = {"solid": "实线", "dashed": "虚线", "double": "双层细框", "none": "无边框"}
        if style == "none":
            spec_text = "无边框 · 仅保留柔和宣纸层次"
        else:
            mode_lbl = "跟随主题" if self.draft.get("color_mode") == "theme" else "自定义"
            spec_text = f"{style_names.get(style, style)} · {width_px}px · {mode_lbl}（{border_col}）"

        bar_y = by1 + self._s(52)
        bar_pts = _rounded_points(bx1 + self._s(16), bar_y, bx2 - self._s(16), by2 - self._s(16), self._s(9))
        c.create_polygon(*bar_pts, fill=BG_CARD, outline=LINE, width=1)
        c.create_text(
            (bx1 + bx2) / 2,
            (bar_y + by2 - self._s(16)) / 2,
            text=spec_text,
            font=self.ui_fonts["preview_sub"],
            fill=INK2,
        )


# ---------- 3. 收纳盒颜色弹窗 ----------

class BoxColorDialog(BaseAppearancePopup):
    """收纳盒颜色配置弹窗：色调预设（含液体玻璃） + 自定义色板，明确保留独立编号徽章色。"""

    sub_key = "box_color"
    target_width = 620
    target_height = 668

    def __init__(
        self,
        parent_dialog: tk.Misc,
        current_settings: dict[str, Any] | None,
        *,
        on_confirm: Callable[[str, dict[str, Any]], Any],
        on_close: Callable[..., Any] | None = None,
        file_picker: Callable[[], str | None] | None = None,
    ):
        app_arg = getattr(parent_dialog, "app", None)
        self._live_preview_backup: dict[str, Any] | None = None
        if app_arg is not None and hasattr(app_arg, "settings"):
            try:
                self._live_preview_backup = copy.deepcopy(app_arg.settings)
            except Exception:
                self._live_preview_backup = None
        elif isinstance(current_settings, dict):
            self._live_preview_backup = normalize_settings(current_settings)
        self._live_preview_active = False
        self._preview_glass_renderer = LiquidGlassRenderer(max_entries=16)
        self._preview_backdrop_cache: tuple[int, int, Any] | None = None
        self._preview_photos: list[Any] = []

        def _wrapped_confirm(sub_key: str, normalized: dict[str, Any]) -> None:
            # 即将正式落盘，关闭时不再回滚桌面预览
            self._live_preview_active = False
            on_confirm(sub_key, normalized)

        super().__init__(
            parent_dialog,
            current_settings,
            on_confirm=_wrapped_confirm,
            on_close=on_close,
            file_picker=file_picker,
        )

    def _apply_live_preview(self) -> None:
        if self._closed or self.app is None or not hasattr(self.app, "apply_settings"):
            return
        try:
            merged = copy.deepcopy(self._live_preview_backup if self._live_preview_backup is not None else self.app.settings)
            app_sec = merged.setdefault("appearance", {})
            bc = copy.deepcopy(app_sec.get("box_color") or {})
            bc["preset"] = self.draft.get("preset", "xuanzhi")
            bc["card_bg"] = normalize_hex_color(self.draft.get("card_bg"), THEME_PRESETS["xuanzhi"]["card"])
            bc["inbox_bg"] = normalize_hex_color(self.draft.get("inbox_bg"), THEME_PRESETS["xuanzhi"]["inbox"])
            bc["accent_color"] = normalize_hex_color(self.draft.get("accent_color"), THEME_PRESETS["xuanzhi"]["accent"])
            bc["preserve_box_badges"] = True
            app_sec["box_color"] = bc
            app_sec["theme"] = bc["preset"]
            self.app.apply_settings(merged, persist=False, notify=False)
            self._live_preview_active = True
        except Exception:
            pass

    def _restore_live_preview(self) -> None:
        if not self._live_preview_active:
            return
        self._live_preview_active = False
        if self._live_preview_backup is None or self.app is None or not hasattr(self.app, "apply_settings"):
            return
        try:
            self.app.apply_settings(copy.deepcopy(self._live_preview_backup), persist=False, notify=False)
        except Exception:
            pass

    def close(self) -> None:
        self._restore_live_preview()
        try:
            self._preview_glass_renderer.clear()
        except Exception:
            pass
        self._preview_photos.clear()
        super().close()

    _close = close

    def _build_body(self, parent: tk.Frame) -> None:
        # 实时配色与独立徽章色预览
        preview_card = self._section_card(parent, "实时配色与独立编号徽章预览", pad_top=12)
        pv_wrap = tk.Frame(preview_card, bg=BG_CARD)
        pv_wrap.pack(fill="x", padx=self._s(12), pady=self._s(10))

        self._preview_w = max(self._s(340), self._inner_w - self._s(32))
        self._preview_h = self._s(164)
        self.preview_canvas = tk.Canvas(
            pv_wrap,
            width=self._preview_w,
            height=self._preview_h,
            bg=BG_STAGE,
            highlightthickness=1,
            highlightbackground=LINE2,
            bd=0,
        )
        self.preview_canvas.pack(fill="x")

        # 明确说明并展示独立徽章色保留规则
        badge_note = tk.Frame(pv_wrap, bg=BG_CARD)
        badge_note.pack(fill="x", pady=(self._s(7), 0))
        tk.Label(
            badge_note,
            text="独立编号徽章色已保留：",
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK2,
        ).pack(side="left")
        for num, color_key, color_label in _SAMPLE_BADGES:
            tone = BOX_BADGE_COLORS[color_key]["tone"]
            chip = tk.Frame(badge_note, bg=BG_CARD)
            chip.pack(side="left", padx=(self._s(6), 0))
            dot = tk.Canvas(chip, width=self._s(12), height=self._s(12), bg=BG_CARD, highlightthickness=0, bd=0)
            dot.pack(side="left", pady=(self._s(1), 0))
            dot.create_oval(1, 1, self._s(11), self._s(11), fill=tone, outline="")
            tk.Label(
                chip,
                text=f"{num} {color_label}",
                font=self.ui_fonts["row_desc"],
                bg=BG_CARD,
                fg=INK3,
            ).pack(side="left", padx=(self._s(3), 0))

        # 色调预设卡片
        c1 = self._section_card(parent, "色调预设", pad_top=12)
        preset_block = tk.Frame(c1, bg=BG_CARD)
        preset_block.pack(fill="x", padx=self._s(14), pady=self._s(10))
        tk.Label(preset_block, text="全局盒体风格", font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        tk.Label(
            preset_block,
            text="快速套用纸墨预设或「液体玻璃」，点击预设可实时预览桌面效果，点「确定」保存。",
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
        ).pack(fill="x", pady=(self._s(2), self._s(8)))

        self.preset_seg = _SegmentedControl(
            preset_block,
            options=[
                ("xuanzhi", "暖宣纸"),
                ("celadon", "雅青瓷"),
                ("frost", "素霜白"),
                ("ink_mist", "墨青雾"),
                ("liquid_glass", "液体玻璃"),
                ("custom", "自定义"),
            ],
            value=self.draft["preset"],
            font=self.ui_fonts["control"],
            scale=self.scale,
            padx=7,
            on_change=self.select_preset,
        )
        self.preset_seg.pack(anchor="w")

        # 3 组自定义色板卡片
        c2 = self._section_card(parent, "精细配色（HEX 即时校验）", pad_top=12)
        self.color_rows: dict[str, _ColorSwatchRow] = {}
        color_specs = [
            ("card_bg", "盒体底色", "桌面收纳盒主背景色，建议选择柔和浅色以保障文件名高可读性。", _CARD_BG_SWATCHES),
            ("inbox_bg", "待归位底色", "「待归位」暂存区的底色，建议比盒体底色略深一阶形成层次。", _INBOX_BG_SWATCHES),
            ("accent_color", "强调色", "用于高亮边框、选中状态与操作按钮的视觉强调点缀。", _ACCENT_SWATCHES),
        ]
        for idx, (field, title, desc, swatches) in enumerate(color_specs):
            if idx > 0:
                self._add_divider(c2)
            blk = tk.Frame(c2, bg=BG_CARD)
            blk.pack(fill="x", padx=self._s(14), pady=self._s(10))
            tk.Label(blk, text=title, font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
            tk.Label(blk, text=desc, font=self.ui_fonts["row_desc"], bg=BG_CARD, fg=INK3, anchor="w").pack(
                fill="x", pady=(self._s(2), self._s(6))
            )
            row = _ColorSwatchRow(
                blk,
                value=str(self.draft[field]),
                swatches=swatches,
                font_input=self.ui_fonts["input"],
                font_error=self.ui_fonts["error"],
                font_hint=self.ui_fonts["row_desc"],
                scale=self.scale,
                bg=BG_CARD,
                on_change=lambda val, from_sw, f=field: self._on_color_field_change(f, val, from_sw),
            )
            row.pack(fill="x")
            self.color_rows[field] = row
            self._error_widgets[field] = row.entry

        tk.Frame(parent, bg=BG_CONTENT, height=self._s(16)).pack()

    def select_preset(self, preset_key: str) -> None:
        self.draft["preset"] = preset_key
        self.preset_seg.set_value(preset_key, notify=False)
        if preset_key in THEME_PRESETS:
            p = THEME_PRESETS[preset_key]
            self.draft["card_bg"] = p["card"]
            self.draft["inbox_bg"] = p["inbox"]
            self.draft["accent_color"] = p["accent"]
            self.color_rows["card_bg"].set_value(p["card"], notify=False)
            self.color_rows["inbox_bg"].set_value(p["inbox"], notify=False)
            self.color_rows["accent_color"].set_value(p["accent"], notify=False)
            self._clear_field_errors()
        self.draft["preserve_box_badges"] = True
        self._refresh_preview()
        self._apply_live_preview()

    def set_color_field(self, field: str, text: str) -> None:
        if field in self.color_rows:
            self.color_rows[field].var.set(text)

    def _on_color_field_change(self, field: str, raw_val: str, _from_swatch: bool) -> None:
        self.draft[field] = raw_val.strip()
        self.draft["preset"] = "custom"
        self.draft["preserve_box_badges"] = True
        self.preset_seg.set_value("custom", notify=False)
        self._refresh_preview()

    def _collect_draft(self) -> dict[str, Any]:
        out = copy.deepcopy(self.draft)
        out["preserve_box_badges"] = True
        return out

    def _apply_draft_to_ui(self) -> None:
        self.preset_seg.set_value(self.draft["preset"], notify=False)
        for field in ("card_bg", "inbox_bg", "accent_color"):
            self.color_rows[field].set_value(str(self.draft[field]), notify=False)

    def _clear_field_errors(self) -> None:
        for row in self.color_rows.values():
            row.set_error("")

    def _show_field_errors(self, errors: dict[str, str]) -> None:
        for field, msg in errors.items():
            if field in self.color_rows:
                self.color_rows[field].set_error(msg)

    def _safe_color(self, field: str, fallback: str) -> str:
        return normalize_hex_color(self.draft.get(field), fallback)

    def _refresh_preview(self) -> None:
        c = self.preview_canvas
        c.delete("all")
        w, h = self._preview_w, self._preview_h

        card_bg = self._safe_color("card_bg", THEME_PRESETS["xuanzhi"]["card"])
        inbox_bg = self._safe_color("inbox_bg", THEME_PRESETS["xuanzhi"]["inbox"])
        accent = self._safe_color("accent_color", THEME_PRESETS["xuanzhi"]["accent"])
        corner_style = self.settings_snapshot["appearance"].get("corner_style", "soft")
        radius = int(round(min(16, CORNER_RADIUS_MAP.get(corner_style, 14)) * self.scale))

        gap = self._s(12)
        pad = self._s(16)
        left_w = int((w - 2 * pad - gap) * 0.60)
        bx1, by1 = pad, self._s(14)
        bx2, by2 = bx1 + left_w, h - self._s(14)

        ix1, iy1 = bx2 + gap, self._s(14)
        ix2, iy2 = w - pad, h - self._s(14)

        card_ink = _readable_ink_on(card_bg)
        inbox_ink = _readable_ink_on(inbox_bg)
        accent_ink = _readable_ink_on(accent)

        # 左卡片：收纳盒预览（带独立编号徽章色；液体玻璃模式下渲染真实折射底图）
        self._preview_photos.clear()
        is_glass = self.draft.get("preset") == "liquid_glass"
        if is_glass:
            if self._preview_backdrop_cache is None or self._preview_backdrop_cache[:2] != (w, h):
                self._preview_backdrop_cache = (w, h, DesktopBackdropProvider.build_preview_backdrop(w, h))
            backdrop_img = self._preview_backdrop_cache[2]
            bg_photo = ImageTk.PhotoImage(backdrop_img, master=c)
            self._preview_photos.append(bg_photo)
            c.create_image(0, 0, image=bg_photo, anchor="nw", tags=("preview_glass_bg",))

            box_w_px, box_h_px = max(16, bx2 - bx1), max(16, by2 - by1)
            g_box, g_box_lum, g_box_dark = self._preview_glass_renderer.render_pil(
                bx1,
                by1,
                box_w_px,
                box_h_px,
                scale=1.0,
                radius=radius,
                screen_size=(w, h),
                badge_tone=BOX_BADGE_COLORS["coral"]["tone"],
                custom_backdrop=backdrop_img,
                premultiply_backdrop=False,
            )
            g_box_photo = ImageTk.PhotoImage(g_box, master=c)
            self._preview_photos.append(g_box_photo)
            c.create_image(bx1, by1, image=g_box_photo, anchor="nw", tags=("preview_box", "preview_glass_box"))

            inbox_w_px, inbox_h_px = max(16, ix2 - ix1), max(16, iy2 - iy1)
            g_inbox, _g_in_lum, g_in_dark = self._preview_glass_renderer.render_pil(
                ix1,
                iy1,
                inbox_w_px,
                inbox_h_px,
                scale=1.0,
                radius=radius,
                screen_size=(w, h),
                custom_backdrop=backdrop_img,
                is_inbox=True,
                premultiply_backdrop=False,
            )
            g_inbox_photo = ImageTk.PhotoImage(g_inbox, master=c)
            self._preview_photos.append(g_inbox_photo)
            c.create_image(ix1, iy1, image=g_inbox_photo, anchor="nw", tags=("preview_inbox", "preview_glass_inbox"))

            card_ink = "#1b2430" if g_box_dark else "#f6f9ff"
            inbox_ink = "#1b2430" if g_in_dark else "#f6f9ff"
            _ = g_box_lum
        else:
            b_pts = _rounded_points(bx1, by1, bx2, by2, radius)
            c.create_polygon(*b_pts, fill=card_bg, outline=blend(accent, card_bg, 0.35), width=max(1.2, 1.5 * self.scale), tags=("preview_box",))

        b_sz = self._s(24)
        badge_tone = BOX_BADGE_COLORS["coral"]["tone"]
        bg_pts = _rounded_points(bx1 + self._s(12), by1 + self._s(12), bx1 + self._s(12) + b_sz, by1 + self._s(12) + b_sz, self._s(7))
        c.create_polygon(*bg_pts, fill=badge_tone, outline="", tags=("preview_badge_01",))
        c.create_text(
            bx1 + self._s(12) + b_sz / 2,
            by1 + self._s(12) + b_sz / 2,
            text="01",
            font=self.ui_fonts["preview_badge"],
            fill=WHITE_WARM,
        )
        c.create_text(
            bx1 + self._s(44),
            by1 + self._s(24),
            text="常用资料",
            font=self.ui_fonts["preview_title"],
            fill=card_ink,
            anchor="w",
        )

        # 强调色计数标签
        pill_w = self._s(44)
        pill_h = self._s(18)
        px2 = bx2 - self._s(12)
        px1 = px2 - pill_w
        py1 = by1 + self._s(15)
        p_pts = _rounded_points(px1, py1, px2, py1 + pill_h, self._s(8))
        c.create_polygon(*p_pts, fill=accent, outline="", tags=("preview_accent",))
        c.create_text(px1 + pill_w / 2, py1 + pill_h / 2, text="6 项", font=self.ui_fonts["preview_tile"], fill=accent_ink)

        # 盒内示例行 + 独立多色徽章对照
        inner_y1 = by1 + self._s(46)
        inner_y2 = by2 - self._s(14)
        if not is_glass:
            in_pts = _rounded_points(bx1 + self._s(12), inner_y1, bx2 - self._s(12), inner_y2, self._s(9))
            c.create_polygon(*in_pts, fill=blend(card_bg, BG_STAGE, 0.2), outline=LINE, width=1)

        c.create_text(
            bx1 + self._s(22),
            inner_y1 + self._s(15),
            text="多盒独立徽章色保持原样",
            font=self.ui_fonts["preview_tile"],
            fill=card_ink,
            anchor="w",
        )
        # 绘制 4 枚迷你独立编号徽章（展示不随盒底色改变）
        mini_sz = self._s(22)
        for idx, (num, ckey, _lbl) in enumerate(_SAMPLE_BADGES):
            mx = bx1 + self._s(22) + idx * (mini_sz + self._s(8))
            my = inner_y1 + self._s(30)
            tone = BOX_BADGE_COLORS[ckey]["tone"]
            m_pts = _rounded_points(mx, my, mx + mini_sz, my + mini_sz, self._s(6))
            c.create_polygon(*m_pts, fill=tone, outline="", tags=(f"badge_sample_{num}",))
            c.create_text(mx + mini_sz / 2, my + mini_sz / 2, text=num, font=self.ui_fonts["preview_tile"], fill=WHITE_WARM)

        # 右卡片：待归位底色预览
        if not is_glass:
            ib_pts = _rounded_points(ix1, iy1, ix2, iy2, radius)
            c.create_polygon(*ib_pts, fill=inbox_bg, outline=blend(accent, inbox_bg, 0.28), width=1, tags=("preview_inbox",))
        c.create_text(ix1 + self._s(14), iy1 + self._s(22), text="待归位", font=self.ui_fonts["preview_title"], fill=inbox_ink, anchor="w")
        c.create_text(
            ix1 + self._s(14),
            iy1 + self._s(44),
            text="新文件暂存区",
            font=self.ui_fonts["preview_tile"],
            fill=inbox_ink,
            anchor="w",
        )
        # 强调色按钮示意
        btn_y2 = iy2 - self._s(16)
        btn_y1 = btn_y2 - self._s(26)
        ab_pts = _rounded_points(ix1 + self._s(14), btn_y1, ix2 - self._s(14), btn_y2, self._s(8))
        c.create_polygon(*ab_pts, fill=accent, outline="", tags=("preview_accent_btn",))
        c.create_text((ix1 + ix2) / 2, (btn_y1 + btn_y2) / 2, text="智能归位", font=self.ui_fonts["preview_tile"], fill=accent_ink)


# ---------- 4. 收纳盒动效弹窗 ----------

class BoxMotionDialog(BaseAppearancePopup):
    """收纳盒动效配置弹窗：总开关、3 项细分开关、速度档位与可点击试播动效预览。"""

    sub_key = "box_motion"
    target_width = 570
    target_height = 610

    def __init__(self, *args, **kwargs):
        self._anim_after_id: str | None = None
        self._anim_running: bool = False
        self._anim_state: dict[str, Any] = {
            "hovered": False,
            "collapse_t": 0.0,   # 0=展开, 1=折叠
            "slide_t": 0.0,      # 0=左侧起点, 1=右下吸附终点
            "phase_label": "点击「预览动效」体验当前动效与速度",
        }
        super().__init__(*args, **kwargs)

    @property
    def is_animating(self) -> bool:
        return self._anim_running

    def _build_body(self, parent: tk.Frame) -> None:
        # 可试播动效预览区
        preview_card = self._section_card(parent, "动效实时试播舞台", pad_top=12)
        pv_wrap = tk.Frame(preview_card, bg=BG_CARD)
        pv_wrap.pack(fill="x", padx=self._s(12), pady=self._s(10))

        top_bar = tk.Frame(pv_wrap, bg=BG_CARD)
        top_bar.pack(fill="x", pady=(0, self._s(8)))

        self.phase_var = tk.StringVar(value=self._anim_state["phase_label"])
        tk.Label(
            top_bar,
            textvariable=self.phase_var,
            font=self.ui_fonts["status"],
            bg=BG_CARD,
            fg=INK2,
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        self.play_btn = tk.Button(
            top_bar,
            text="预览动效",
            command=self.play_preview,
            font=self.ui_fonts["control"],
            bg=DARK,
            fg=WHITE_WARM,
            activebackground=ACCENT_DARK,
            activeforeground=WHITE_WARM,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(12),
            pady=self._s(5),
        )
        self.play_btn.pack(side="right")

        self._preview_w = max(self._s(320), self._inner_w - self._s(32))
        self._preview_h = self._s(156)
        self.preview_canvas = tk.Canvas(
            pv_wrap,
            width=self._preview_w,
            height=self._preview_h,
            bg=BG_STAGE,
            highlightthickness=1,
            highlightbackground=LINE2,
            bd=0,
        )
        self.preview_canvas.pack(fill="x")

        # 动效总开关与细分开关卡片
        c1 = self._section_card(parent, "动效开关", pad_top=12)
        r_en = self._row_frame(c1, "启用收纳盒动效", "关闭后所有桌面收纳盒交互立即切换，不运行过渡动画。")
        self.enabled_switch = _ToggleSwitch(
            r_en,
            value=bool(self.draft["enabled"]),
            scale=self.scale,
            bg=BG_CARD,
            on_change=self._on_master_toggle,
        )
        self.enabled_switch.pack(anchor="e")

        self._add_divider(c1)
        r_fold = self._row_frame(c1, "折叠 / 展开平滑过渡", "点击收纳盒标题栏收起或展开时平滑过渡高度。")
        self.fold_switch = _ToggleSwitch(
            r_fold,
            value=bool(self.draft["fold_animation"]),
            scale=self.scale,
            bg=BG_CARD,
            on_change=lambda v: self._set_draft("fold_animation", bool(v)),
        )
        self.fold_switch.pack(anchor="e")

        self._add_divider(c1)
        r_hover = self._row_frame(c1, "悬停微高亮反馈", "鼠标移入收纳盒时边框柔和提亮，清晰指示当前焦点。")
        self.hover_switch = _ToggleSwitch(
            r_hover,
            value=bool(self.draft["hover_feedback"]),
            scale=self.scale,
            bg=BG_CARD,
            on_change=lambda v: self._set_draft("hover_feedback", bool(v)),
        )
        self.hover_switch.pack(anchor="e")

        self._add_divider(c1)
        r_snap = self._row_frame(c1, "角落吸附平滑滑动", "拖动松手靠近角落或自动避让时平滑滑行至落点。")
        self.snap_switch = _ToggleSwitch(
            r_snap,
            value=bool(self.draft["snap_animation"]),
            scale=self.scale,
            bg=BG_CARD,
            on_change=lambda v: self._set_draft("snap_animation", bool(v)),
        )
        self.snap_switch.pack(anchor="e")

        # 速度档位卡片
        c2 = self._section_card(parent, "动效节奏", pad_top=12)
        r_spd = self._row_frame(c2, "动效速度档位", "控制展开、折叠与角落吸附的缓动时长。")
        self.speed_seg = _SegmentedControl(
            r_spd,
            options=[("fast", "轻快"), ("normal", "标准"), ("smooth", "舒缓")],
            value=self.draft["speed"],
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=lambda v: self._set_draft("speed", v),
        )
        self.speed_seg.pack(anchor="e")

        self._sync_sub_toggle_states()
        tk.Frame(parent, bg=BG_CONTENT, height=self._s(16)).pack()

    def _sync_sub_toggle_states(self) -> None:
        master_on = bool(self.draft.get("enabled", True))
        self.fold_switch.set_enabled(master_on)
        self.hover_switch.set_enabled(master_on)
        self.snap_switch.set_enabled(master_on)

    def _on_master_toggle(self, val: bool) -> None:
        self.draft["enabled"] = bool(val)
        self.stop_preview()
        self._sync_sub_toggle_states()
        if not val:
            self._anim_state["phase_label"] = "动效已关闭 · 交互将即时响应"
        else:
            self._anim_state["phase_label"] = "点击「预览动效」体验当前动效与速度"
        self.phase_var.set(self._anim_state["phase_label"])
        self._refresh_preview()

    def _set_draft(self, field: str, value: Any) -> None:
        self.draft[field] = value
        self.stop_preview()
        spd = BOX_MOTION_SPEED_MAP.get(self.draft["speed"], BOX_MOTION_SPEED_MAP["normal"])
        if self.draft["enabled"]:
            self._anim_state["phase_label"] = f"当前档位：{spd['label']}（{spd['duration_ms']}ms）· 点击「预览动效」试播"
        else:
            self._anim_state["phase_label"] = "动效已关闭 · 交互将即时响应"
        self.phase_var.set(self._anim_state["phase_label"])
        self._refresh_preview()

    def _apply_draft_to_ui(self) -> None:
        self.stop_preview()
        self.enabled_switch.set_value(bool(self.draft["enabled"]), notify=False)
        self.fold_switch.set_value(bool(self.draft["fold_animation"]), notify=False)
        self.hover_switch.set_value(bool(self.draft["hover_feedback"]), notify=False)
        self.snap_switch.set_value(bool(self.draft["snap_animation"]), notify=False)
        self.speed_seg.set_value(self.draft["speed"], notify=False)
        self._sync_sub_toggle_states()
        self._anim_state = {
            "hovered": False,
            "collapse_t": 0.0,
            "slide_t": 0.0,
            "phase_label": "点击「预览动效」体验当前动效与速度",
        }
        self.phase_var.set(self._anim_state["phase_label"])

    def stop_preview(self) -> None:
        """安全停止正在运行的试播动画并清理 after 定时器。"""
        self._cancel_after(self._anim_after_id)
        self._anim_after_id = None
        self._anim_running = False
        self._anim_state["hovered"] = False
        self._anim_state["collapse_t"] = 0.0
        self._anim_state["slide_t"] = 0.0
        if not self._closed:
            try:
                self.play_btn.configure(text="预览动效")
            except Exception:
                pass

    def play_preview(self) -> None:
        """点击试播：依次演示悬停微高亮 -> 折叠/展开 -> 角落平滑吸附。"""
        if self._closed:
            return
        self.stop_preview()

        master_on = bool(self.draft.get("enabled", True))
        fold_on = master_on and bool(self.draft.get("fold_animation", True))
        hover_on = master_on and bool(self.draft.get("hover_feedback", True))
        snap_on = master_on and bool(self.draft.get("snap_animation", True))

        speed_spec = BOX_MOTION_SPEED_MAP.get(self.draft.get("speed", "normal"), BOX_MOTION_SPEED_MAP["normal"])
        dur_ms = int(speed_spec["duration_ms"])
        steps = max(4, int(speed_spec["steps"]))
        frame_ms = max(16, int(round(dur_ms / steps)))

        if not master_on:
            self._anim_state = {
                "hovered": False,
                "collapse_t": 0.0,
                "slide_t": 1.0,
                "phase_label": "动效已关闭 · 已即时切换至目标落点",
            }
            self.phase_var.set(self._anim_state["phase_label"])
            self._refresh_preview()
            self._anim_after_id = self._schedule_after(420, self._finish_instant_preview)
            return

        # 构建多阶段关键帧序列：(hovered, collapse_t, slide_t, label, delay_ms)
        frames: list[tuple[bool, float, float, str, int]] = []

        # 阶段 1：悬停反馈
        if hover_on:
            frames.append((True, 0.0, 0.0, "试播中：悬停微高亮反馈", max(140, dur_ms)))
        else:
            frames.append((False, 0.0, 0.0, "试播中：悬停高亮已关闭", 120))

        # 阶段 2：折叠与展开
        if fold_on:
            for i in range(1, steps + 1):
                t = _ease_out_cubic(i / steps)
                frames.append((hover_on, t, 0.0, f"试播中：平滑折叠（{speed_spec['label']} {dur_ms}ms）", frame_ms))
            frames.append((hover_on, 1.0, 0.0, f"试播中：已折叠（{speed_spec['label']}）", 120))
            for i in range(1, steps + 1):
                t = 1.0 - _ease_out_cubic(i / steps)
                frames.append((hover_on, t, 0.0, f"试播中：平滑展开（{speed_spec['label']} {dur_ms}ms）", frame_ms))
        else:
            frames.append((False, 1.0, 0.0, "试播中：折叠动效已关闭（即时收起）", 150))
            frames.append((False, 0.0, 0.0, "试播中：折叠动效已关闭（即时展开）", 130))

        # 阶段 3：角落吸附滑动
        if snap_on:
            for i in range(1, steps + 1):
                t = _ease_out_cubic(i / steps)
                frames.append((False, 0.0, t, f"试播中：角落吸附平滑滑动（{speed_spec['label']} {dur_ms}ms）", frame_ms))
            frames.append((False, 0.0, 1.0, "试播完成：已平滑吸附至角落留白位", 320))
        else:
            frames.append((False, 0.0, 1.0, "试播完成：吸附动效已关闭（即时落位）", 320))

        self._anim_running = True
        self.play_btn.configure(text="重播动效")
        self._step_animation(frames, 0)

    def _finish_instant_preview(self) -> None:
        self._anim_after_id = None
        self._anim_state["slide_t"] = 0.0
        self._refresh_preview()

    def _step_animation(self, frames: list[tuple[bool, float, float, str, int]], idx: int) -> None:
        if self._closed or not self._anim_running:
            return
        if idx >= len(frames):
            self._anim_running = False
            self._anim_after_id = None
            self._anim_state["hovered"] = False
            self._anim_state["collapse_t"] = 0.0
            self._anim_state["slide_t"] = 0.0
            spd = BOX_MOTION_SPEED_MAP.get(self.draft.get("speed", "normal"), BOX_MOTION_SPEED_MAP["normal"])
            self._anim_state["phase_label"] = f"试播结束 · 当前档位：{spd['label']}（{spd['duration_ms']}ms）"
            self.phase_var.set(self._anim_state["phase_label"])
            self.play_btn.configure(text="预览动效")
            self._refresh_preview()
            return

        hovered, collapse_t, slide_t, label, delay_ms = frames[idx]
        self._anim_state["hovered"] = hovered
        self._anim_state["collapse_t"] = collapse_t
        self._anim_state["slide_t"] = slide_t
        self._anim_state["phase_label"] = label
        self.phase_var.set(label)
        self._refresh_preview()
        self._anim_after_id = self._schedule_after(delay_ms, lambda: self._step_animation(frames, idx + 1))

    def _refresh_preview(self) -> None:
        c = self.preview_canvas
        c.delete("all")
        w, h = self._preview_w, self._preview_h
        palette = resolve_appearance_palette(self.settings_snapshot)
        card_bg = palette["card_bg"]
        accent = palette["accent_color"]
        border_base = palette["border_color"]
        radius = self._s(13)

        # 右下角吸附留白虚线目标框
        margin = self._s(14)
        box_w = self._s(158)
        full_h = self._s(110)
        collapsed_h = self._s(38)
        cur_h = full_h - (full_h - collapsed_h) * float(self._anim_state["collapse_t"])

        target_x = w - margin - box_w
        target_y = h - margin - full_h
        t_pts = _rounded_points(target_x, target_y, target_x + box_w, target_y + full_h, radius)
        c.create_polygon(*t_pts, fill="", outline=LINE2, width=1.2, dash=(4, 3))
        c.create_text(
            target_x + box_w / 2,
            target_y + full_h / 2,
            text="角落留白吸附区",
            font=self.ui_fonts["preview_tile"],
            fill=INK3,
        )

        # 当前收纳盒位置插值
        start_x = self._s(20)
        start_y = self._s(18)
        end_x = target_x
        end_y = h - margin - cur_h
        st = float(self._anim_state["slide_t"])
        bx = start_x + (end_x - start_x) * st
        by = start_y + (end_y - start_y) * st

        hovered = bool(self._anim_state["hovered"])
        outline = accent if hovered else border_base
        lw = max(1.8, 2.2 * self.scale) if hovered else max(1.0, 1.3 * self.scale)

        b_pts = _rounded_points(bx, by, bx + box_w, by + cur_h, radius)
        c.create_polygon(*b_pts, fill=card_bg, outline=outline, width=lw, tags=("motion_box",))

        # 独立编号徽章 03 + 标题
        tone = BOX_BADGE_COLORS["sage"]["tone"]
        b_sz = self._s(20)
        bg_pts = _rounded_points(bx + self._s(10), by + self._s(9), bx + self._s(10) + b_sz, by + self._s(9) + b_sz, self._s(6))
        c.create_polygon(*bg_pts, fill=tone, outline="")
        c.create_text(bx + self._s(10) + b_sz / 2, by + self._s(9) + b_sz / 2, text="03", font=self.ui_fonts["preview_tile"], fill=WHITE_WARM)
        c.create_text(bx + self._s(38), by + self._s(19), text="灵感卡片", font=self.ui_fonts["preview_sub"], fill=INK, anchor="w")

        # 折叠箭头
        chev_x = bx + box_w - self._s(16)
        chev_y = by + self._s(19)
        if self._anim_state["collapse_t"] >= 0.5:
            pts = [chev_x - self._s(3), chev_y - self._s(4), chev_x + self._s(3), chev_y, chev_x - self._s(3), chev_y + self._s(4)]
        else:
            pts = [chev_x - self._s(4), chev_y - self._s(2), chev_x, chev_y + self._s(3), chev_x + self._s(4), chev_y - self._s(2)]
        c.create_line(*pts, fill=INK3, width=max(1.3, 1.5 * self.scale), capstyle="round", joinstyle="round")

        # 展开态示意文件块
        if cur_h > collapsed_h + self._s(18):
            body_y1 = by + self._s(38)
            body_y2 = by + cur_h - self._s(10)
            in_pts = _rounded_points(bx + self._s(10), body_y1, bx + box_w - self._s(10), body_y2, self._s(8))
            c.create_polygon(*in_pts, fill=BG_CARD, outline=LINE, width=1)
            if body_y2 - body_y1 >= self._s(28):
                c.create_text(
                    bx + box_w / 2,
                    (body_y1 + body_y2) / 2,
                    text=("悬停高亮激活" if hovered else "3 个文件"),
                    font=self.ui_fonts["preview_tile"],
                    fill=(ACCENT_DARK if hovered else INK2),
                )

    def close(self) -> None:
        self._anim_running = False
        self._anim_after_id = None
        super().close()


# ---------- 统一导出映射与入口函数 ----------

APPEARANCE_POPUP_CLASSES: dict[str, type[BaseAppearancePopup]] = {
    "box_wallpaper": BoxWallpaperDialog,
    "box_border": BoxBorderDialog,
    "box_color": BoxColorDialog,
    "box_motion": BoxMotionDialog,
}


def open_appearance_popup(
    parent_dialog: tk.Misc,
    sub_key: str,
    current_settings: dict[str, Any] | None,
    *,
    on_confirm: Callable[[str, dict[str, Any]], Any],
    on_close: Callable[..., Any] | None = None,
    file_picker: Callable[[], str | None] | None = None,
) -> tk.Toplevel:
    """按外观二级导航键打开对应独立配置弹窗，返回创建的 Toplevel 实例。"""
    if sub_key not in APPEARANCE_POPUP_CLASSES:
        raise ValueError(f"未知的外观子分类弹窗: {sub_key!r}（支持：{', '.join(APPEARANCE_SUBSECTION_KEYS)}）")
    cls = APPEARANCE_POPUP_CLASSES[sub_key]
    return cls(
        parent_dialog,
        current_settings,
        on_confirm=on_confirm,
        on_close=on_close,
        file_picker=file_picker,
    )


__all__ = [
    "APPEARANCE_POPUP_CLASSES",
    "BaseAppearancePopup",
    "BoxWallpaperDialog",
    "BoxBorderDialog",
    "BoxColorDialog",
    "BoxMotionDialog",
    "open_appearance_popup",
    "contrast_ratio",
]
