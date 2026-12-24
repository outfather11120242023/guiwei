# -*- coding: utf-8 -*-
"""归位 · 侧边栏导航设置窗口（原生 Tkinter / 10 项导航 / 外观二级栏联动 / 高 DPI 自适应 / 零 Emoji）。"""

from __future__ import annotations

import copy
import math
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
import tkinter.font as tkfont
from typing import Any, Callable

try:
    from PIL import Image, ImageFilter, ImageGrab, ImageTk
except Exception:  # pragma: no cover - 运行环境内置 Pillow
    Image = None
    ImageFilter = None
    ImageGrab = None
    ImageTk = None

from settings_perspective import (
    FLOOR_BOTTOM,
    FLOOR_TOP,
    LINE_CREASE,
    StageGeometry,
    build_skewed_button_poly,
    compose_anim_stage_frame,
    compute_stage_geometry,
    map_point_to_source,
    map_source_to_stage,
    point_in_polygon,
    render_ceiling_image,
    render_collapsed_sidebar_shadow,
    render_subbar_flat,
    render_subbar_wall,
)
from settings_store import (
    APPEARANCE_SUBSECTION_KEYS,
    APPEARANCE_SUBSECTIONS,
    AUDIO_BAR_COLOR_PRESETS,
    BOX_MOTION_SPEED_MAP,
    BOX_WALLPAPER_SCRIMS,
    SECTION_KEYS,
    SETTINGS_SECTIONS,
    THEME_PRESETS,
    default_settings,
    is_valid_hex_color,
    merge_appearance_subsection,
    normalize_hex_color,
    normalize_settings,
    resolve_appearance_palette,
    validate_settings,
)
from wallpaper_engine import (
    WALLPAPER_TYPE_LABELS,
    WallpaperEntry,
    load_preview_pil,
)

# 与主界面一致的暖宣纸 + 朱砂设计令牌（全部文本配对满足 WCAG AA >= 4.5:1）
BG_CONTENT = "#fffdf8"
BG_SIDEBAR = "#f5efe3"
BG_SUBBAR = "#faf4e9"
BG_CARD = "#faf5eb"
BG_HOVER = "#ede4d3"
BG_ACTIVE = "#f4e3db"
BG_TRACK = "#dfd5c3"
BG_INPUT = "#fffaf0"
BG_BTN_SEC = "#ece4d4"
BG_BTN_SEC_HOVER = "#e1d6c1"

INK = "#27261f"
INK2 = "#575247"
INK3 = "#665f52"
LINE = "#e4dccb"
LINE2 = "#d2c6b0"

ACCENT = "#c6502f"
ACCENT_DARK = "#a44022"
GREEN = "#4c7356"
DARK = "#27261f"
WHITE_WARM = "#fff8ea"

APP_VERSION_LABEL = "归位桌面收纳盒 · 设置架构 v2"

_AUDIO_BAR_QUICK_SWATCHES: tuple[tuple[str, str], ...] = (
    ("#c6502f", "朱砂"),
    ("#27261f", "松烟"),
    ("#4c7356", "青瓷"),
    ("#4f6488", "靛青"),
    ("#a96f2d", "琥珀"),
    ("#7b5476", "藕紫"),
)

_FIT_MODE_LABELS = {
    "cover": "铺满裁切",
    "contain": "居中适应",
    "stretch": "拉伸填充",
    "tile": "平铺",
}

_BORDER_STYLE_LABELS = {
    "solid": "实线",
    "dashed": "虚线",
    "double": "双层细框",
    "none": "无边框",
}

_BLUR_LABELS = {
    "none": "无模糊",
    "soft": "轻柔",
    "medium": "中度",
}


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    clean = normalize_hex_color(hx, "#27261f").lstrip("#")
    return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))


def _blend_hex(fg_hex: str, bg_hex: str, alpha: float) -> str:
    a = max(0.0, min(1.0, float(alpha)))
    fr, fg, fb = _hex_to_rgb(fg_hex)
    br, bg, bb = _hex_to_rgb(bg_hex)
    r = int(round(fr * a + br * (1.0 - a)))
    g = int(round(fg * a + bg * (1.0 - a)))
    b = int(round(fb * a + bb * (1.0 - a)))
    return f"#{r:02x}{g:02x}{b:02x}"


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


def _draw_chevron(
    canvas: tk.Canvas,
    size: int,
    direction: str,
    color: str,
    scale: float,
) -> None:
    """绘制极简矢量展开/收起折线箭头（零 Emoji）。"""
    canvas.delete("all")
    s = float(size)
    u = s / 16.0
    lw = max(1.3, 1.55 * scale)
    if direction == "left":
        canvas.create_line(10.5 * u, 3.8 * u, 5.8 * u, 8.0 * u, 10.5 * u, 12.2 * u, fill=color, width=lw, capstyle="round", joinstyle="round")
    elif direction == "double_left":
        canvas.create_line(8.2 * u, 4.0 * u, 4.2 * u, 8.0 * u, 8.2 * u, 12.0 * u, fill=color, width=lw, capstyle="round", joinstyle="round")
        canvas.create_line(12.2 * u, 4.0 * u, 8.2 * u, 8.0 * u, 12.2 * u, 12.0 * u, fill=color, width=lw, capstyle="round", joinstyle="round")
    else:
        canvas.create_line(5.8 * u, 3.8 * u, 10.5 * u, 8.0 * u, 5.8 * u, 12.2 * u, fill=color, width=lw, capstyle="round", joinstyle="round")


def _draw_nav_icon(
    canvas: tk.Canvas,
    kind: str,
    size: int,
    color: str,
    scale: float,
    bg: str = BG_SIDEBAR,
) -> None:
    """用几何矢量线条在 Canvas 上绘制 10 个一级分类与 4 个外观子分类图标（零 Emoji）。"""
    canvas.delete("all")
    s = float(size)
    u = s / 20.0
    lw = max(1.3, 1.65 * scale)

    if kind == "appearance":
        # 调色/光晕同心圆与四角星点
        canvas.create_oval(3.5 * u, 3.5 * u, 16.5 * u, 16.5 * u, outline=color, width=lw)
        canvas.create_oval(7.5 * u, 7.5 * u, 12.5 * u, 12.5 * u, fill=color, outline="")
        canvas.create_line(10 * u, 1.2 * u, 10 * u, 3.0 * u, fill=color, width=lw, capstyle="round")
        canvas.create_line(10 * u, 17.0 * u, 10 * u, 18.8 * u, fill=color, width=lw, capstyle="round")
        canvas.create_line(1.2 * u, 10 * u, 3.0 * u, 10 * u, fill=color, width=lw, capstyle="round")
        canvas.create_line(17.0 * u, 10 * u, 18.8 * u, 10 * u, fill=color, width=lw, capstyle="round")
    elif kind == "wallpaper":
        # 圆角风景画框 + 远山折线 + 左上小圆日
        pts = _rounded_points(2.4 * u, 3.6 * u, 17.6 * u, 16.4 * u, 2.4 * u, steps=4)
        canvas.create_polygon(*pts, fill="", outline=color, width=lw)
        r = max(1.2, 1.45 * u)
        canvas.create_oval(6.8 * u - r, 7.5 * u - r, 6.8 * u + r, 7.5 * u + r, fill=color, outline="")
        canvas.create_line(
            3.6 * u, 14.6 * u,
            7.8 * u, 10.6 * u,
            10.8 * u, 13.0 * u,
            13.6 * u, 9.6 * u,
            16.5 * u, 14.6 * u,
            fill=color, width=lw, capstyle="round", joinstyle="round",
        )
    elif kind == "pet":
        # 极简猫耳轮廓 + 双眼
        pts = [
            4.0 * u, 15.5 * u,
            4.0 * u, 6.2 * u,
            7.4 * u, 8.8 * u,
            12.6 * u, 8.8 * u,
            16.0 * u, 6.2 * u,
            16.0 * u, 15.5 * u,
            12.8 * u, 17.2 * u,
            7.2 * u, 17.2 * u,
        ]
        canvas.create_polygon(*pts, fill="", outline=color, width=lw, joinstyle="round")
        r = max(1.2, 1.15 * u)
        canvas.create_oval(7.7 * u - r, 12.4 * u - r, 7.7 * u + r, 12.4 * u + r, fill=color, outline="")
        canvas.create_oval(12.3 * u - r, 12.4 * u - r, 12.3 * u + r, 12.4 * u + r, fill=color, outline="")
    elif kind == "audio":
        # 扬声器 + 双声波弧
        pts = [
            3.0 * u, 8.0 * u,
            6.5 * u, 8.0 * u,
            10.6 * u, 4.5 * u,
            10.6 * u, 15.5 * u,
            6.5 * u, 12.0 * u,
            3.0 * u, 12.0 * u,
        ]
        canvas.create_polygon(*pts, fill="", outline=color, width=lw, joinstyle="round")
        canvas.create_arc(11.2 * u, 6.5 * u, 15.2 * u, 13.5 * u, start=-50, extent=100, style="arc", outline=color, width=lw)
        canvas.create_arc(12.2 * u, 4.2 * u, 18.0 * u, 15.8 * u, start=-50, extent=100, style="arc", outline=color, width=lw)
    elif kind == "audio_bar":
        # 五段律动频谱竖条 + 底部基线
        bars = ((4.0, 9.2), (7.0, 5.2), (10.0, 3.2), (13.0, 6.8), (16.0, 10.6))
        bar_w = max(1.5, 1.85 * scale)
        for bx, top_y in bars:
            canvas.create_line(bx * u, top_y * u, bx * u, 15.6 * u, fill=color, width=bar_w, capstyle="round")
        canvas.create_line(2.4 * u, 17.4 * u, 17.6 * u, 17.4 * u, fill=color, width=lw, capstyle="round")
    elif kind == "interaction":
        # 双轨调节滑块
        canvas.create_line(3.0 * u, 6.5 * u, 17.0 * u, 6.5 * u, fill=color, width=lw, capstyle="round")
        canvas.create_oval(5.2 * u, 4.4 * u, 9.4 * u, 8.6 * u, fill=bg, outline=color, width=lw)
        canvas.create_line(3.0 * u, 13.5 * u, 17.0 * u, 13.5 * u, fill=color, width=lw, capstyle="round")
        canvas.create_oval(10.6 * u, 11.4 * u, 14.8 * u, 15.6 * u, fill=bg, outline=color, width=lw)
    elif kind == "ai":
        # 四芒星 + 右上微星
        star = [
            9.2 * u, 2.8 * u,
            11.0 * u, 8.2 * u,
            16.2 * u, 10.0 * u,
            11.0 * u, 11.8 * u,
            9.2 * u, 17.2 * u,
            7.4 * u, 11.8 * u,
            2.2 * u, 10.0 * u,
            7.4 * u, 8.2 * u,
        ]
        canvas.create_polygon(*star, fill="", outline=color, width=lw, joinstyle="round")
        r = max(1.1, 1.15 * u)
        canvas.create_oval(16.0 * u - r, 4.4 * u - r, 16.0 * u + r, 4.4 * u + r, fill=color, outline="")
    elif kind == "popup":
        # 圆角消息窗口 + 顶栏线
        pts = _rounded_points(2.6 * u, 4.0 * u, 17.4 * u, 15.2 * u, 2.4 * u, steps=4)
        canvas.create_polygon(*pts, fill="", outline=color, width=lw)
        canvas.create_line(2.8 * u, 7.6 * u, 17.2 * u, 7.6 * u, fill=color, width=lw)
        canvas.create_line(5.8 * u, 11.4 * u, 14.2 * u, 11.4 * u, fill=color, width=lw, capstyle="round")
    elif kind == "clipboard":
        # 剪贴板轮廓 + 顶夹 + 文本线
        pts = _rounded_points(4.2 * u, 4.6 * u, 15.8 * u, 17.4 * u, 2.0 * u, steps=4)
        canvas.create_polygon(*pts, fill="", outline=color, width=lw)
        clip = _rounded_points(7.2 * u, 2.6 * u, 12.8 * u, 6.2 * u, 1.2 * u, steps=3)
        canvas.create_polygon(*clip, fill=bg, outline=color, width=lw)
        canvas.create_line(6.8 * u, 10.0 * u, 13.2 * u, 10.0 * u, fill=color, width=lw, capstyle="round")
        canvas.create_line(6.8 * u, 13.4 * u, 11.4 * u, 13.4 * u, fill=color, width=lw, capstyle="round")
    elif kind == "general":
        # 八向齿轮：外齿放射线 + 主圆环 + 镂空中心圆（填 bg 避免补丁）
        cx, cy = 10.0 * u, 10.0 * u
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            x1 = cx + 5.6 * u * math.cos(rad)
            y1 = cy + 5.6 * u * math.sin(rad)
            x2 = cx + 7.7 * u * math.cos(rad)
            y2 = cy + 7.7 * u * math.sin(rad)
            canvas.create_line(x1, y1, x2, y2, fill=color, width=max(1.5, 1.8 * scale), capstyle="round")
        canvas.create_oval(4.4 * u, 4.4 * u, 15.6 * u, 15.6 * u, fill=bg, outline=color, width=lw)
        canvas.create_oval(7.4 * u, 7.4 * u, 12.6 * u, 12.6 * u, fill=bg, outline=color, width=lw)
    elif kind == "box_wallpaper":
        # 收纳盒壁纸：盒体顶栏 + 盒内山水折线
        pts = _rounded_points(2.6 * u, 3.2 * u, 17.4 * u, 16.8 * u, 2.5 * u, steps=4)
        canvas.create_polygon(*pts, fill="", outline=color, width=lw)
        canvas.create_line(2.8 * u, 7.0 * u, 17.2 * u, 7.0 * u, fill=color, width=lw)
        r = max(1.0, 1.15 * u)
        canvas.create_oval(13.8 * u - r, 9.8 * u - r, 13.8 * u + r, 9.8 * u + r, fill=color, outline="")
        canvas.create_line(
            4.2 * u, 15.0 * u,
            8.0 * u, 11.2 * u,
            11.0 * u, 13.4 * u,
            15.6 * u, 15.0 * u,
            fill=color, width=lw, capstyle="round", joinstyle="round",
        )
    elif kind == "box_border":
        # 收纳盒边框：外层虚线感框架 + 四角强调转角
        pts = _rounded_points(4.4 * u, 4.4 * u, 15.6 * u, 15.6 * u, 1.8 * u, steps=3)
        canvas.create_polygon(*pts, fill=bg, outline=color, width=max(1.1, 1.2 * scale))
        c_lw = max(1.6, 1.9 * scale)
        # 四个加粗角标
        canvas.create_line(2.4 * u, 6.2 * u, 2.4 * u, 2.4 * u, 6.2 * u, 2.4 * u, fill=color, width=c_lw, capstyle="round", joinstyle="round")
        canvas.create_line(13.8 * u, 2.4 * u, 17.6 * u, 2.4 * u, 17.6 * u, 6.2 * u, fill=color, width=c_lw, capstyle="round", joinstyle="round")
        canvas.create_line(2.4 * u, 13.8 * u, 2.4 * u, 17.6 * u, 6.2 * u, 17.6 * u, fill=color, width=c_lw, capstyle="round", joinstyle="round")
        canvas.create_line(13.8 * u, 17.6 * u, 17.6 * u, 17.6 * u, 17.6 * u, 13.8 * u, fill=color, width=c_lw, capstyle="round", joinstyle="round")
    elif kind == "box_color":
        # 收纳盒颜色：调色盘外环 + 三个色点 + 镂空拇指孔
        canvas.create_oval(2.8 * u, 3.0 * u, 17.2 * u, 17.0 * u, fill="", outline=color, width=lw)
        r = max(1.2, 1.25 * u)
        for px, py in ((7.2, 7.6), (11.6, 6.8), (13.4, 10.6)):
            canvas.create_oval(px * u - r, py * u - r, px * u + r, py * u + r, fill=color, outline="")
        canvas.create_oval(6.8 * u, 11.4 * u, 10.6 * u, 15.0 * u, fill=bg, outline=color, width=lw)
    elif kind == "box_motion":
        # 收纳盒动效：错位滑动前景盒 + 左侧速度流线
        back = _rounded_points(7.2 * u, 3.6 * u, 17.4 * u, 13.8 * u, 2.2 * u, steps=4)
        canvas.create_polygon(*back, fill="", outline=color, width=max(1.1, 1.25 * scale))
        front = _rounded_points(4.4 * u, 6.4 * u, 14.6 * u, 16.6 * u, 2.2 * u, steps=4)
        canvas.create_polygon(*front, fill=bg, outline=color, width=lw)
        canvas.create_line(2.0 * u, 9.2 * u, 3.4 * u, 9.2 * u, fill=color, width=lw, capstyle="round")
        canvas.create_line(1.6 * u, 12.2 * u, 3.4 * u, 12.2 * u, fill=color, width=lw, capstyle="round")
        canvas.create_line(2.4 * u, 15.0 * u, 3.6 * u, 15.0 * u, fill=color, width=lw, capstyle="round")


class _ToggleSwitch(tk.Canvas):
    """自定义药丸形开关，支持键盘焦点、Space/Return 切换与高 DPI 渲染。"""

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

    def set_value(self, value: bool, notify: bool = False) -> None:
        new_val = bool(value)
        if new_val == self._value and not notify:
            return
        self._value = new_val
        self._draw()
        if notify and self._on_change is not None:
            self._on_change(self._value)

    def _toggle(self, _event=None) -> str:
        self.focus_set()
        self.set_value(not self._value, notify=True)
        return "break"

    def _draw(self) -> None:
        self.delete("all")
        pad = max(2, int(round(2 * self._scale)))
        x1, y1 = pad, pad
        x2, y2 = self._width - pad, self._height - pad
        r = (y2 - y1) / 2.0
        track_fill = ACCENT if self._value else BG_TRACK
        pts = _rounded_points(x1, y1, x2, y2, r, steps=6)
        self.create_polygon(*pts, fill=track_fill, outline="")
        knob_pad = max(2, int(round(3 * self._scale)))
        d = (y2 - y1) - 2 * knob_pad
        kx = (x2 - knob_pad - d) if self._value else (x1 + knob_pad)
        ky = y1 + knob_pad
        self.create_oval(kx, ky, kx + d, ky + d, fill=BG_CONTENT, outline="")


class _SegmentedControl(tk.Frame):
    """圆角分段选择器，用于有限枚举项的清晰单选。"""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        options: list[tuple[Any, str]],
        value: Any,
        font: tkfont.Font,
        scale: float,
        on_change: Callable[[Any], None] | None = None,
    ):
        super().__init__(parent, bg=BG_HOVER, highlightthickness=1, highlightbackground=LINE)
        self._choices = options
        self._value = value
        self._on_change = on_change
        self._buttons: dict[Any, tk.Button] = {}
        pad = max(2, int(round(2 * scale)))
        btn_px = int(round((8 if len(options) >= 4 else 11) * scale))
        for idx, (opt_val, opt_label) in enumerate(options):
            btn = tk.Button(
                self,
                text=opt_label,
                font=font,
                relief="flat",
                bd=0,
                cursor="hand2",
                takefocus=1,
                padx=btn_px,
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
    """自定义高清晰度水平滑块 + 数值胶囊标签，支持拖拽、点击和左右方向键。"""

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

        self._width = int(round(148 * scale))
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
        self._badge.pack(side="left", padx=(int(round(8 * scale)), 0))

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


class _StageStatusProxy:
    """兼容旧版 status_label 接口的 Canvas 状态文本代理（支持 .configure(fg=...)）。"""

    def __init__(self, dialog: "SettingsDialog"):
        self._dialog = dialog

    def configure(self, **kwargs) -> None:
        if "fg" in kwargs:
            self._dialog._set_status_fg(str(kwargs["fg"]))

    config = configure

    def cget(self, key: str) -> Any:
        if key == "fg":
            return self._dialog._status_fg
        return ""

    def winfo_exists(self) -> int:
        return 0 if self._dialog._closed else 1


class _StageButtonProxy:
    """兼容旧版 save_btn / cancel_btn 接口的多边形按钮代理。"""

    def __init__(self, dialog: "SettingsDialog", key: str, label: str, command: Callable[[], Any]):
        self._dialog = dialog
        self._key = key
        self._label = label
        self._command = command

    def invoke(self) -> Any:
        return self._command()

    def configure(self, **kwargs) -> None:
        if "text" in kwargs:
            self._label = str(kwargs["text"])
            self._dialog._refresh_floor_only()

    config = configure

    def cget(self, key: str) -> Any:
        if key == "text":
            return self._label
        return ""

    def winfo_exists(self) -> int:
        return 0 if self._dialog._closed else 1


class SettingsDialog(tk.Toplevel):
    """归位侧边栏导航设置页：10 项一级导航 + 3D 折页「外观精调」斜壁与独立弹窗联动。"""

    def __init__(
        self,
        app,
        initial_section: str = "appearance",
        *,
        file_picker: Callable[[], str] | None = None,
        dir_picker: Callable[[], str] | None = None,
        we_file_picker: Callable[[], str] | None = None,
        exe_picker: Callable[[], str] | None = None,
        initial_expanded: bool = False,
        on_close_morph: Callable[[dict[str, Any]], None] | None = None,
    ):
        super().__init__(app.root)
        self.app = app
        self.file_picker = file_picker
        self.dir_picker = dir_picker
        self.we_file_picker = we_file_picker
        self.exe_picker = exe_picker
        self._on_close_morph = on_close_morph
        self.scale = max(1.0, min(4.0, float(self.winfo_fpixels("1i")) / 96.0))
        self._closed = False
        self._dirty = False
        self._syncing_controls = False

        # 注册为模态窗口（防止 ToolbarVisibilityController 误隐「归」印）
        app._begin_modal(self)
        self.title("归位 · 设置")
        self.configure(bg=BG_CONTENT)
        self.resizable(False, False)
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self._close)

        # 草稿数据（主窗修改在点击「保存设置」时统一提交；外观独立弹窗确定时立即合并落盘）
        self.original_data = normalize_settings(app.settings)
        self.draft = copy.deepcopy(self.original_data)
        self.active_section = initial_section if initial_section in SECTION_KEYS else SECTION_KEYS[0]

        self._nav_items: dict[str, dict[str, Any]] = {}
        self._subnav_summaries: dict[str, str] = {}
        self._summary_widgets: dict[str, dict[str, Any]] = {}
        self._page_frames: dict[str, tk.Frame] = {}
        self._controls: dict[str, Any] = {}
        self._string_vars: dict[str, tk.StringVar] = {}
        self._error_vars: dict[str, tk.StringVar] = {}
        self._entry_widgets: dict[str, tk.Entry] = {}
        self._wrap_targets: list[tuple[tk.Label, str]] = []
        self._show_api_key = False

        # 外观 3D 折页二级栏（p2=0.0 收起 / p1=1.0 摊开）与独立弹窗状态
        self.subbar_expanded = False
        self.stage_progress: float = 0.0
        self._subbar_anim_after: str | None = None
        self._in_subbar_anim = False
        self._anim_frame_item: int | None = None
        self._anim_prebaked: list[Any] = []
        self._sub_popup: tk.Toplevel | None = None
        self._sub_popup_key: str | None = None
        self._nav_hover_key: str | None = None
        self._stage_hover_target: str | None = None
        self._stage_photos: dict[str, Any] = {}
        self._stage_geom: StageGeometry | None = None
        self._wall_hotspots: dict[str, tuple[float, float, float, float]] = {}
        self._wall_flat_size: tuple[int, int] = (0, 0)
        self._wall_flat_cache_key: Any = None
        self._wall_flat_cache: tuple[Any, Any, dict[str, tuple[float, float, float, float]]] | None = None
        self._button_polys: dict[str, list[tuple[float, float]]] = {}
        self._status_fg: str = GREEN

        # 预览画布状态（壁纸、Wallpaper Engine 壁纸库与音频条）
        self._wallpaper_preview_canvas: tk.Canvas | None = None
        self._wallpaper_preview_photo: Any = None
        self._we_entries: list[WallpaperEntry] = []
        self._we_selected_id: str | None = None
        self._we_filter_type: str = "all"
        self._we_search_var: tk.StringVar | None = None
        self._we_filter_ctrl: _SegmentedControl | None = None
        self._we_page: int = 0
        self._we_page_size: int = 6
        self._we_grid_frame: tk.Frame | None = None
        self._we_status_var: tk.StringVar | None = None
        self._we_count_var: tk.StringVar | None = None
        self._we_page_var: tk.StringVar | None = None
        self._we_prev_btn: tk.Button | None = None
        self._we_next_btn: tk.Button | None = None
        self._we_thumb_cache: dict[tuple[str, int, int], Any] = {}
        self._we_thumb_photos: list[Any] = []
        self._audio_bar_canvas: tk.Canvas | None = None
        self._audio_bar_swatch_canvas: tk.Canvas | None = None
        self._audio_bar_play_btn: tk.Button | None = None
        self._audio_bar_playing = False
        self._audio_bar_phase = 0.0
        self._audio_bar_anim_after: str | None = None

        self._init_fonts()
        self._build_layout()
        # 初始打开设置页：由 5 块 3D 聚合动效落地时直接呈展开态，常规直开保持 p2 收起态
        self.select_section(
            self.active_section,
            animate_subbar=False,
            expand_appearance=bool(initial_expanded and self.active_section == "appearance"),
        )
        self._bind_shortcuts()
        self._present()

    @property
    def active_sub_popup(self) -> tk.Toplevel | None:
        """返回当前存活的外观独立子弹窗（供宿主模态/HWND 管理读取）。"""
        if self._sub_popup is not None:
            try:
                if self._sub_popup.winfo_exists():
                    return self._sub_popup
            except Exception:
                pass
        return None

    def _s(self, px: float) -> int:
        return max(1, int(round(px * self.scale)))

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
            "seal_sm": f(serif, 15, True),
            "brand": f(serif, 16, True),
            "kicker": f(mono, 9, True),
            "nav": f(sans, 11.5, False),
            "nav_active": f(sans, 11.5, True),
            "sub_title": f(serif, 14, True),
            "sub_nav": f(sans, 11, True),
            "sub_meta": f(sans, 9.5, False),
            "page_title": f(serif, 21, True),
            "page_sub": f(sans, 10.5, False),
            "card_title": f(sans, 10.5, True),
            "row_title": f(sans, 11.5, True),
            "row_desc": f(sans, 10, False),
            "control": f(sans, 10.5, False),
            "input": f(sans, 10.5, False),
            "mono_val": f(mono, 10, False),
            "error": f(sans, 9.5, False),
            "btn": f(sans, 10.5, True),
            "status": f(sans, 10, False),
        }

    # ---------- 整体舞台布局（左侧浮起一级栏 + 右侧 3D 透视舞台） ----------

    def _build_layout(self) -> None:
        max_w = max(320, int(self.app.Wp) - self._s(24))
        max_h = max(320, int(self.app.Hp) - self._s(24))
        target_h = min(self._s(580), int(self.app.Hp * 0.88), max_h)
        min_w = min(self._s(680), max_w)
        min_h = min(self._s(440), max_h)

        # 动态窗宽：p2 收起态更精致（默认 840×580），p1 摊开态向右扩宽（默认 980×580），保持主内容区恒宽
        self.win_h = min(max_h, max(min_h, target_h))
        self.win_w_collapsed = min(max_w, max(min_w, min(self._s(840), int(self.app.Wp * 0.86), max_w)))
        self._wall_expand_delta = min(self._s(140), max(0, max_w - self.win_w_collapsed))
        self.win_w_expanded = min(max_w, self.win_w_collapsed + self._wall_expand_delta)
        self.win_w = self.win_w_collapsed
        self._wall_target_w: int | None = self._wall_expand_delta if self._wall_expand_delta >= self._s(80) else None

        # 一级左侧导航栏固定宽度，开合 p1/p2 时不发生跳动
        self._sidebar_w = min(self._s(192), max(self._s(146), int(self.win_w_collapsed * 0.22)))
        self._stage_w = max(240, self.win_w - self._sidebar_w - 2)
        self._stage_h = self.win_h
        self._content_w = max(220, self._stage_w - self._s(18))

        self._container = tk.Frame(self, bg=BG_CONTENT, width=self.win_w, height=self.win_h)
        self._container.pack(fill="both", expand=True)
        self._container.pack_propagate(False)

        self.sidebar = tk.Frame(self._container, bg=BG_SIDEBAR, width=self._sidebar_w)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        # 一级栏右侧 1px 宣纸高光厚边 + 1px 暖灰外边线（p2 浮起卡片质感）
        tk.Frame(self._container, bg="#fbf7ef", width=1).pack(side="left", fill="y")
        tk.Frame(self._container, bg=LINE2, width=1).pack(side="left", fill="y")

        # 右侧 3D 透视舞台画布（承载顶棚、透视斜壁、地面与斜切操作按钮）
        self.stage_canvas = tk.Canvas(
            self._container,
            bg=BG_CONTENT,
            width=self._stage_w,
            height=self._stage_h,
            highlightthickness=0,
            bd=0,
        )
        self.stage_canvas.pack(side="left", fill="both", expand=True)
        self.stage_canvas.bind("<Configure>", self._on_stage_configure)
        self.stage_canvas.bind("<Motion>", self._on_stage_motion)
        self.stage_canvas.bind("<Leave>", self._on_stage_leave)
        self.stage_canvas.bind("<Button-1>", self._on_stage_click)

        # 主面板（页头 + 可滚动页面区），由 _apply_stage_progress 放置于舞台 content_rect
        self.main_pane = tk.Frame(self.stage_canvas, bg=BG_CONTENT)

        # p2 收起态紧贴一级栏右侧的柔和渐变浮起阴影条
        self._collapsed_shadow_cv = tk.Canvas(
            self.stage_canvas,
            bg=BG_CONTENT,
            highlightthickness=0,
            bd=0,
        )

        # 底部状态与斜切按钮兼容代理
        self.status_var = tk.StringVar(value="所有更改已保存")
        self.status_var.trace_add("write", lambda *_a: self._refresh_floor_only())
        self.status_label = _StageStatusProxy(self)
        self.cancel_btn = _StageButtonProxy(self, "cancel", "取消", self._close)
        self.save_btn = _StageButtonProxy(self, "save", "保存设置", self._save)

        self._build_sidebar()
        self._build_main_pane()
        self._apply_stage_progress(self.stage_progress)

    def _build_sidebar(self) -> None:
        # 顶部品牌区
        brand = tk.Frame(self.sidebar, bg=BG_SIDEBAR)
        brand.pack(side="top", fill="x", padx=self._s(14), pady=(self._s(16), self._s(12)))

        seal_sz = self._s(32)
        seal_cv = tk.Canvas(brand, width=seal_sz, height=seal_sz, bg=BG_SIDEBAR, highlightthickness=0, bd=0)
        seal_cv.pack(side="left")
        pts = _rounded_points(1, 1, seal_sz - 1, seal_sz - 1, self._s(9), steps=5)
        seal_cv.create_polygon(*pts, fill=ACCENT_DARK, outline="")
        seal_cv.create_text(seal_sz / 2, seal_sz / 2, text="归", font=self.ui_fonts["seal_sm"], fill=WHITE_WARM)

        title_col = tk.Frame(brand, bg=BG_SIDEBAR)
        title_col.pack(side="left", padx=(self._s(9), 0))
        tk.Label(title_col, text="归位设置", font=self.ui_fonts["brand"], bg=BG_SIDEBAR, fg=INK, anchor="w").pack(anchor="w")
        tk.Label(title_col, text="PREFERENCES", font=self.ui_fonts["kicker"], bg=BG_SIDEBAR, fg=ACCENT_DARK, anchor="w").pack(anchor="w")

        tk.Frame(self.sidebar, bg=LINE, height=1).pack(side="top", fill="x", padx=self._s(12), pady=(0, self._s(6)))

        # 先固定底部区域（恢复默认 + 快捷键与版本说明），保证任何分辨率/高 DPI 绝不被挤丢
        footer_side = tk.Frame(self.sidebar, bg=BG_SIDEBAR)
        footer_side.pack(side="bottom", fill="x", padx=self._s(12), pady=(self._s(6), self._s(12)))
        tk.Frame(footer_side, bg=LINE, height=1).pack(fill="x", pady=(0, self._s(8)))

        self.reset_btn = tk.Button(
            footer_side,
            text="恢复默认设置",
            command=self._reset_defaults,
            font=self.ui_fonts["btn"],
            bg=BG_BTN_SEC,
            fg=INK2,
            activebackground=BG_BTN_SEC_HOVER,
            activeforeground=INK,
            relief="flat",
            bd=0,
            cursor="hand2",
            pady=self._s(6),
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=ACCENT,
        )
        self.reset_btn.pack(fill="x")
        self.sidebar_hint_label = tk.Label(
            footer_side,
            text="Alt+1~9/0 切换 · Ctrl+S 保存",
            font=self.ui_fonts["status"],
            bg=BG_SIDEBAR,
            fg=INK3,
            anchor="w",
            justify="left",
            wraplength=max(self._s(120), self._sidebar_w - self._s(26)),
        )
        self.sidebar_hint_label.pack(fill="x", pady=(self._s(6), 0))

        # 中间 10 项一级导航可垂直滚动容器（防小屏/高 DPI 裁切）
        nav_scroll_wrap = tk.Frame(self.sidebar, bg=BG_SIDEBAR)
        nav_scroll_wrap.pack(side="top", fill="both", expand=True)

        self.nav_canvas = tk.Canvas(
            nav_scroll_wrap,
            bg=BG_SIDEBAR,
            highlightthickness=0,
            bd=0,
            yscrollincrement=max(10, self._s(16)),
        )
        self.nav_scrollbar = tk.Scrollbar(nav_scroll_wrap, orient="vertical", command=self.nav_canvas.yview)
        self.nav_canvas.configure(yscrollcommand=self.nav_scrollbar.set)
        self.nav_canvas.pack(side="left", fill="both", expand=True)
        self._nav_scrollbar_visible = False

        self.nav_list = tk.Frame(self.nav_canvas, bg=BG_SIDEBAR)
        self._nav_window = self.nav_canvas.create_window((0, 0), window=self.nav_list, anchor="nw")
        self.nav_list.bind("<Configure>", self._on_nav_configure)
        self.nav_canvas.bind("<Configure>", self._on_nav_canvas_configure)

        for idx, sec in enumerate(SETTINGS_SECTIONS):
            key = sec["key"]
            row = tk.Frame(
                self.nav_list,
                bg=BG_SIDEBAR,
                height=self._s(38),
                cursor="hand2",
                takefocus=1,
                highlightthickness=1,
                highlightbackground=BG_SIDEBAR,
                highlightcolor=ACCENT,
            )
            row.pack(fill="x", padx=self._s(8), pady=self._s(1.5))
            row.pack_propagate(False)

            indicator = tk.Frame(row, bg=BG_SIDEBAR, width=self._s(3))
            indicator.pack(side="left", fill="y", pady=self._s(7))

            icon_sz = self._s(18)
            icon_cv = tk.Canvas(row, width=icon_sz, height=icon_sz, bg=BG_SIDEBAR, highlightthickness=0, bd=0, cursor="hand2")
            icon_cv.pack(side="left", padx=(self._s(9), self._s(8)))

            lbl = tk.Label(row, text=sec["label"], font=self.ui_fonts["nav"], bg=BG_SIDEBAR, fg=INK2, anchor="w", cursor="hand2")
            lbl.pack(side="left", fill="x", expand=True)

            chevron_cv = None
            if key == "appearance":
                chev_sz = self._s(14)
                chevron_cv = tk.Canvas(row, width=chev_sz, height=chev_sz, bg=BG_SIDEBAR, highlightthickness=0, bd=0, cursor="hand2")
                chevron_cv.pack(side="right", padx=(self._s(2), self._s(6)))

            shortcut_txt = "0" if idx == 9 else f"{idx + 1}"
            shortcut = tk.Label(
                row,
                text=shortcut_txt,
                font=self.ui_fonts["kicker"],
                bg=BG_SIDEBAR,
                fg=INK3,
                cursor="hand2",
            )
            shortcut.pack(side="right", padx=(0, self._s(4 if chevron_cv is not None else 8)))

            self._nav_items[key] = {
                "row": row,
                "indicator": indicator,
                "icon": icon_cv,
                "icon_size": icon_sz,
                "label": lbl,
                "shortcut": shortcut,
                "chevron": chevron_cv,
                "chevron_size": self._s(14) if chevron_cv is not None else 0,
            }

            bind_widgets = [row, indicator, icon_cv, lbl, shortcut]
            if chevron_cv is not None:
                bind_widgets.append(chevron_cv)
            for w in bind_widgets:
                w.bind("<Button-1>", lambda _e, k=key: self._on_nav_click(k))
                w.bind("<Enter>", lambda _e, k=key: self._on_nav_hover(k, True))
                w.bind("<Leave>", lambda _e, k=key: self._on_nav_hover(k, False))
            row.bind("<Return>", lambda _e, k=key: self._on_nav_click(k))
            row.bind("<space>", lambda _e, k=key: self._on_nav_click(k))

    def _on_nav_configure(self, _event=None) -> None:
        self.nav_canvas.configure(scrollregion=self.nav_canvas.bbox("all"))
        self._sync_nav_scrollbar()

    def _on_nav_canvas_configure(self, event) -> None:
        self.nav_canvas.itemconfigure(self._nav_window, width=event.width)
        self._sync_nav_scrollbar()

    def _sync_nav_scrollbar(self) -> None:
        bbox = self.nav_canvas.bbox("all")
        need = bool(bbox and (bbox[3] - bbox[1]) > max(1, self.nav_canvas.winfo_height()) + 2)
        if need and not self._nav_scrollbar_visible:
            self.nav_scrollbar.pack(side="right", fill="y", before=self.nav_canvas)
            self._nav_scrollbar_visible = True
        elif not need and self._nav_scrollbar_visible:
            self.nav_scrollbar.pack_forget()
            self._nav_scrollbar_visible = False

    def _ensure_nav_visible(self, key: str) -> None:
        item = self._nav_items.get(key)
        if not item:
            return
        self.nav_canvas.update_idletasks()
        bbox = self.nav_canvas.bbox("all")
        if not bbox:
            return
        total_h = max(1, bbox[3] - bbox[1])
        view_h = max(1, self.nav_canvas.winfo_height())
        if total_h <= view_h:
            self.nav_canvas.yview_moveto(0.0)
            return
        row = item["row"]
        y1 = row.winfo_y()
        y2 = y1 + row.winfo_height()
        top_frac, bot_frac = self.nav_canvas.yview()
        cur_top = top_frac * total_h
        cur_bot = bot_frac * total_h
        if y1 < cur_top:
            self.nav_canvas.yview_moveto(max(0.0, (y1 - self._s(4)) / total_h))
        elif y2 > cur_bot:
            self.nav_canvas.yview_moveto(min(1.0, max(0.0, (y2 - view_h + self._s(4)) / total_h)))

    def _build_main_pane(self) -> None:
        # 顶部页头
        header = tk.Frame(self.main_pane, bg=BG_CONTENT)
        header.pack(fill="x", padx=self._s(24), pady=(self._s(16), self._s(11)))

        self.header_kicker = tk.Label(header, text="", font=self.ui_fonts["kicker"], bg=BG_CONTENT, fg=ACCENT_DARK, anchor="w")
        self.header_kicker.pack(fill="x")
        self.header_title = tk.Label(header, text="", font=self.ui_fonts["page_title"], bg=BG_CONTENT, fg=INK, anchor="w")
        self.header_title.pack(fill="x", pady=(self._s(2), 0))
        self.header_sub = tk.Label(
            header,
            text="",
            font=self.ui_fonts["page_sub"],
            bg=BG_CONTENT,
            fg=INK2,
            anchor="w",
            justify="left",
            wraplength=max(self._s(200), self._content_w - self._s(52)),
        )
        self.header_sub.pack(fill="x", pady=(self._s(3), 0))
        self._wrap_targets.append((self.header_sub, "header"))

        tk.Frame(self.main_pane, bg=LINE, height=1).pack(fill="x", padx=self._s(24))

        # 中间滚动内容容器（底部操作栏改为 stage_canvas 3D 地面统一绘制）
        scroll_wrap = tk.Frame(self.main_pane, bg=BG_CONTENT)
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

        self.pages_host = tk.Frame(self.scroll_canvas, bg=BG_CONTENT)
        self._pages_window = self.scroll_canvas.create_window((0, 0), window=self.pages_host, anchor="nw")

        self.pages_host.bind("<Configure>", self._on_pages_configure)
        self.scroll_canvas.bind("<Configure>", self._on_canvas_configure)
        self.bind("<MouseWheel>", self._on_mousewheel)

        # 构建 10 个分类页面
        self._build_all_pages()

    def _on_pages_configure(self, _event=None) -> None:
        self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))

    def _on_canvas_configure(self, event) -> None:
        self.scroll_canvas.itemconfigure(self._pages_window, width=event.width)
        if abs(event.width - self._content_w) >= 4:
            self._content_w = max(220, int(event.width))
            self._sync_wraplengths()
            if self.active_section == "wallpaper":
                self._render_wallpaper_preview()
            elif self.active_section == "audio_bar":
                self._render_audio_bar_preview()

    def _on_mousewheel(self, event) -> None:
        if self._closed or not event.delta:
            return
        step = -1 if event.delta > 0 else 1
        # 如果鼠标位于左侧一级侧边栏内且侧边栏可滚动，则优先滚侧边栏
        try:
            rx = event.x_root
            sx1 = self.sidebar.winfo_rootx()
            sx2 = sx1 + self.sidebar.winfo_width()
            if sx1 <= rx <= sx2:
                nbbox = self.nav_canvas.bbox("all")
                if nbbox and (nbbox[3] - nbbox[1]) > self.nav_canvas.winfo_height():
                    self.nav_canvas.yview_scroll(step * 2, "units")
                    return
        except Exception:
            pass
        bbox = self.scroll_canvas.bbox("all")
        if not bbox or (bbox[3] - bbox[1]) <= self.scroll_canvas.winfo_height():
            return
        self.scroll_canvas.yview_scroll(step * 2, "units")

    def _compute_geom(self, progress: float, *, stage_w: int | None = None, stage_h: int | None = None) -> StageGeometry:
        sw = max(240, int(stage_w if stage_w is not None else self._stage_w))
        sh = max(240, int(stage_h if stage_h is not None else self._stage_h))
        return compute_stage_geometry(
            sw,
            sh,
            progress,
            self.scale,
            wall_w_override=self._wall_target_w,
        )

    def _recompute_content_layout(self) -> None:
        geom = self._stage_geom or self._compute_geom(self.stage_progress)
        self._content_w = max(220, geom.content_rect[2] - self._s(18))
        self._sync_wraplengths()
        try:
            self.update_idletasks()
            cw = self.scroll_canvas.winfo_width()
            if cw > 40:
                self.scroll_canvas.itemconfigure(self._pages_window, width=cw)
            self._on_pages_configure()
        except Exception:
            pass

    def _sync_wraplengths(self) -> None:
        header_wrap = max(self._s(180), self._content_w - self._s(52))
        row_wrap = max(self._s(120), min(self._s(290), self._content_w - self._s(260)))
        block_wrap = max(self._s(180), self._content_w - self._s(84))
        subcard_wrap = max(self._s(110), (self._content_w - self._s(120)) // 2)
        for lbl, kind in self._wrap_targets:
            try:
                if not lbl.winfo_exists():
                    continue
                if kind == "header":
                    lbl.configure(wraplength=header_wrap)
                elif kind == "row":
                    lbl.configure(wraplength=row_wrap)
                elif kind == "subcard":
                    lbl.configure(wraplength=subcard_wrap)
                else:
                    lbl.configure(wraplength=block_wrap)
            except Exception:
                pass

    # ---------- 3D 舞台渲染、斜壁透视交互与 200ms 折页开合动画 ----------

    def _set_status_fg(self, fg: str) -> None:
        self._status_fg = fg
        self._refresh_floor_only()

    def _get_wall_flat_cached(
        self,
        stage_h: int,
        *,
        fast: bool = False,
    ) -> tuple[Any, dict[str, tuple[float, float, float, float]]]:
        active_sub = self._sub_popup_key if self.active_sub_popup is not None else None
        hover_sub = self._stage_hover_target if self._stage_hover_target in APPEARANCE_SUBSECTION_KEYS else None
        collapse_hover = self._stage_hover_target == "collapse"
        summaries_snap = tuple((k, self._subnav_summaries.get(k, "")) for k in APPEARANCE_SUBSECTION_KEYS)
        ck = (int(stage_h), active_sub, hover_sub, collapse_hover, summaries_snap)
        if ck != self._wall_flat_cache_key or self._wall_flat_cache is None:
            flat_w = max(150, int(round(172 * max(1.0, self.scale))))
            flat_img, hotspots = render_subbar_flat(
                flat_w,
                stage_h,
                self.scale,
                APPEARANCE_SUBSECTIONS,
                self._subnav_summaries,
                active_key=active_sub,
                hover_key=hover_sub,
                collapse_hover=collapse_hover,
            )
            fast_img = None
            if flat_img is not None and Image is not None:
                fw, fh = flat_img.size
                fast_img = flat_img.resize(
                    (max(40, fw // 2), max(80, fh // 2)),
                    Image.Resampling.BILINEAR,
                )
            self._wall_flat_cache_key = ck
            self._wall_flat_cache = (flat_img, fast_img, hotspots)

        flat_img, fast_img, hotspots = self._wall_flat_cache
        if fast and fast_img is not None:
            # 1x 降采样图的像素坐标为 2x 原图的一半，对应缩放热区映射即可保持一致
            half_hotspots = {
                k: (v[0] * 0.5, v[1] * 0.5, v[2] * 0.5, v[3] * 0.5)
                for k, v in hotspots.items()
            }
            return fast_img, half_hotspots
        return flat_img, hotspots

    def _apply_window_width(self, target_w: int) -> None:
        """一次性切换设置窗口宽度（绝不逐帧修改 geometry 引起外框闪烁）。"""
        tw = max(320, int(round(target_w)))
        self.win_w = tw
        self._stage_w = max(240, tw - self._sidebar_w - 2)
        self._container.configure(width=tw, height=self.win_h)
        self.stage_canvas.configure(width=self._stage_w, height=self._stage_h)
        try:
            if self.winfo_exists() and self.state() != "withdrawn":
                x = int(self.winfo_x())
                y = int(self.winfo_y())
                max_right = int(self.app.wx + self.app.Wp - self._s(8))
                if x + tw > max_right:
                    x = max(int(self.app.wx), max_right - tw)
                self.geometry(f"{tw}x{self.win_h}+{x}+{y}")
        except Exception:
            pass

    def _capture_main_pane_snapshot(self):
        """动画前抓取 main_pane 真实界面静态快照，异常或不可见时自动返回 None（降级暖宣纸底面）。"""
        if ImageGrab is None or Image is None or self._closed:
            return None
        try:
            if not self.winfo_viewable() or not self.main_pane.winfo_viewable():
                return None
            self.update_idletasks()
            w = int(self.main_pane.winfo_width())
            h = int(self.main_pane.winfo_height())
            if w < 40 or h < 40:
                return None
            x1 = int(self.main_pane.winfo_rootx())
            y1 = int(self.main_pane.winfo_rooty())
            snap = ImageGrab.grab(bbox=(x1, y1, x1 + w, y1 + h))
            if snap.size != (w, h):
                snap = snap.resize((w, h), Image.Resampling.BILINEAR)
            return snap.convert("RGBA")
        except Exception:
            return None

    def _clear_anim_buffer(self) -> None:
        self._anim_frame_item = None
        self._anim_prebaked.clear()
        self._stage_photos.pop("anim_buf", None)
        try:
            self.stage_canvas.delete("anim_buf")
        except Exception:
            pass

    def _build_anim_frame_photo(self, progress: float, snapshot: Any = None) -> tuple[StageGeometry, Any]:
        p = max(0.0, min(1.0, float(progress)))
        g = self._compute_geom(p)
        ceil_img = None
        wall_img = None
        if g.progress > 0.001 and ImageTk is not None:
            ceil_img = render_ceiling_image(g)
            flat_fast = self._get_wall_flat_cached(g.stage_h, fast=True)
            active_sub = self._sub_popup_key if self.active_sub_popup is not None else None
            hover_sub = self._stage_hover_target if self._stage_hover_target in APPEARANCE_SUBSECTION_KEYS else None
            collapse_hover = self._stage_hover_target == "collapse"
            wall_img, hotspots, flat_size = render_subbar_wall(
                g,
                self.scale,
                APPEARANCE_SUBSECTIONS,
                self._subnav_summaries,
                active_key=active_sub,
                hover_key=hover_sub,
                collapse_hover=collapse_hover,
                flat_override=flat_fast,
                fast=True,
            )
            self._wall_hotspots = hotspots
            self._wall_flat_size = flat_size

        rgb_frame = compose_anim_stage_frame(
            g,
            self.scale,
            snapshot=snapshot,
            wall_img=wall_img,
            ceiling_img=ceil_img,
            status_text=self.status_var.get(),
            status_fg=self._status_fg,
            save_label=self.save_btn.cget("text") or "保存设置",
            cancel_label=self.cancel_btn.cget("text") or "取消",
            bg_content=BG_CONTENT,
        )
        photo = ImageTk.PhotoImage(rgb_frame) if (rgb_frame is not None and ImageTk is not None) else None
        return g, photo

    def _show_anim_buffer_photo(self, g: StageGeometry, photo: Any) -> None:
        self.stage_progress = g.progress
        self._stage_geom = g
        c = self.stage_canvas
        if photo is None:
            self._render_floor(g)
            return
        self._stage_photos["anim_buf"] = photo
        if self._anim_frame_item is None:
            c.delete("stage_3d")
            c.delete("floor_layer")
            self._anim_frame_item = c.create_image(0, 0, anchor="nw", image=photo, tags=("anim_buf",))
        else:
            c.itemconfigure(self._anim_frame_item, image=photo)

    def _render_anim_frame(self, progress: float, snapshot: Any = None) -> None:
        """纯 RGB 单图双缓冲帧更新：仅调用 itemconfigure 原子替换，绝不逐层擦除重绘。"""
        if self._closed:
            return
        g, photo = self._build_anim_frame_photo(progress, snapshot)
        self._show_anim_buffer_photo(g, photo)

    def _apply_stage_progress(self, progress: float) -> None:
        self.stage_progress = max(0.0, min(1.0, float(progress)))
        self._clear_anim_buffer()
        geom = self._compute_geom(self.stage_progress)
        self._stage_geom = geom

        cx, cy, cw, ch = geom.content_rect
        self.main_pane.place(x=cx, y=cy, width=cw, height=ch)
        self._content_w = max(220, cw - self._s(18))

        if self.stage_progress <= 0.001:
            self._draw_collapsed_shadow(geom)
        else:
            self._collapsed_shadow_cv.place_forget()

        self._render_stage(geom)

    def _draw_collapsed_shadow(self, geom: StageGeometry) -> None:
        if ImageTk is None:
            self._collapsed_shadow_cv.place_forget()
            return
        sh_img = render_collapsed_sidebar_shadow(geom.shadow_w, geom.stage_h)
        if sh_img is None:
            self._collapsed_shadow_cv.place_forget()
            return
        photo = ImageTk.PhotoImage(sh_img)
        self._stage_photos["collapsed_shadow"] = photo
        self._collapsed_shadow_cv.configure(width=geom.shadow_w, height=geom.stage_h)
        self._collapsed_shadow_cv.delete("all")
        self._collapsed_shadow_cv.create_image(0, 0, anchor="nw", image=photo)
        self._collapsed_shadow_cv.place(x=0, y=0, width=geom.shadow_w, height=max(1, geom.stage_h - geom.bottom_h))
        tk.Misc.lift(self._collapsed_shadow_cv)

    def _render_stage(self, geom: StageGeometry | None = None) -> None:
        if self._closed:
            return
        g = geom or self._stage_geom or self._compute_geom(self.stage_progress)
        self._stage_geom = g
        c = self.stage_canvas
        c.delete("stage_3d")

        if g.progress > 0.001 and ImageTk is not None:
            ceil_img = render_ceiling_image(g)
            if ceil_img is not None:
                ceil_photo = ImageTk.PhotoImage(ceil_img)
                self._stage_photos["ceiling"] = ceil_photo
                c.create_image(0, 0, anchor="nw", image=ceil_photo, tags=("stage_3d",))
            else:
                self._stage_photos.pop("ceiling", None)

            flat_cache = self._get_wall_flat_cached(g.stage_h)
            active_sub = self._sub_popup_key if self.active_sub_popup is not None else None
            hover_sub = self._stage_hover_target if self._stage_hover_target in APPEARANCE_SUBSECTION_KEYS else None
            collapse_hover = self._stage_hover_target == "collapse"
            wall_img, hotspots, flat_size = render_subbar_wall(
                g,
                self.scale,
                APPEARANCE_SUBSECTIONS,
                self._subnav_summaries,
                active_key=active_sub,
                hover_key=hover_sub,
                collapse_hover=collapse_hover,
                flat_override=flat_cache,
            )
            self._wall_hotspots = hotspots
            self._wall_flat_size = flat_size
            if wall_img is not None:
                wall_photo = ImageTk.PhotoImage(wall_img)
                self._stage_photos["wall"] = wall_photo
                c.create_image(0, 0, anchor="nw", image=wall_photo, tags=("stage_3d",))
            else:
                self._stage_photos.pop("wall", None)
        else:
            self._wall_hotspots = {}
            self._wall_flat_size = (0, 0)
            self._stage_photos.pop("ceiling", None)
            self._stage_photos.pop("wall", None)

        self._render_floor(g)

    def _refresh_floor_only(self) -> None:
        if self._closed:
            return
        g = self._stage_geom or self._compute_geom(self.stage_progress)
        self._render_floor(g)

    def _render_floor(self, g: StageGeometry) -> None:
        c = self.stage_canvas
        c.delete("floor_layer")

        sw = g.stage_w
        sh = g.stage_h
        fy_top = sh - g.bottom_h
        c0, c1, c2, c3 = g.floor_quad

        # 立体地面底色多边形（在 p1 时与斜壁底部折角完全吻合，p2 时退化为平直底栏）
        c.create_polygon(
            c0[0], c0[1], c1[0], c1[1], c2[0], c2[1], c3[0], c3[1],
            fill=FLOOR_BOTTOM if g.progress > 0.001 else BG_CONTENT,
            outline="",
            tags=("floor_layer",),
        )
        if g.progress > 0.001:
            # 顶部近折痕处轻浅暖阴影带
            band_h = max(4, int(round(g.bottom_h * 0.34)))
            for dy in range(band_h):
                t = dy / max(1, band_h - 1)
                ratio = (g.bottom_h - dy) / max(1.0, float(g.bottom_h))
                lx = g.cur_wall_w * ratio
                col = _blend_hex(FLOOR_TOP, FLOOR_BOTTOM, 1.0 - t)
                c.create_line(lx, fy_top + dy, sw, fy_top + dy, fill=col, width=1, tags=("floor_layer",))
            # 地面斜角左接缝与顶边分割线
            c.create_line(c0[0], c0[1], c1[0], c1[1], fill=LINE_CREASE, width=1, tags=("floor_layer",))
            c.create_line(c1[0], c1[1], c2[0], c2[1], fill=LINE2, width=1, tags=("floor_layer",))
        else:
            c.create_line(0, fy_top, sw, fy_top, fill=LINE, width=1, tags=("floor_layer",))

        # 左下角状态文本（p1 展开时自动顺延至斜壁右缘之后避开折缝）
        status_x = max(self._s(24), g.cur_wall_w + self._s(22)) if g.progress > 0.001 else self._s(24)
        status_y = fy_top + g.bottom_h * 0.52
        c.create_text(
            status_x,
            status_y,
            text=self.status_var.get(),
            font=self.ui_fonts["status"],
            fill=self._status_fg,
            anchor="w",
            tags=("floor_layer",),
        )

        # 右下角「保存设置 / 取消」多边形按钮（随 progress 从平直矩形平滑过渡至 p1 微斜切透视）
        pad_r = self._s(24)
        gap = self._s(12)
        btn_h = self._s(34)
        cancel_w = self._s(82)
        save_w = self._s(108)
        by1 = fy_top + (g.bottom_h - btn_h) * 0.5
        by2 = by1 + btn_h
        skew = float(g.button_skew)
        half_sk = skew * 0.5

        cx2 = sw - pad_r - half_sk
        cx1 = cx2 - cancel_w
        sx2 = cx1 - gap
        sx1 = sx2 - save_w

        save_poly = build_skewed_button_poly(sx1, by1, sx2, by2, skew)
        cancel_poly = build_skewed_button_poly(cx1, by1, cx2, by2, skew)
        self._button_polys = {"save": save_poly, "cancel": cancel_poly}

        save_hover = self._stage_hover_target == "save"
        cancel_hover = self._stage_hover_target == "cancel"

        s_pts = [coord for pt in save_poly for coord in pt]
        c_pts = [coord for pt in cancel_poly for coord in pt]

        c.create_polygon(
            *s_pts,
            fill=(ACCENT_DARK if save_hover else DARK),
            outline=(ACCENT if save_hover else DARK),
            width=1,
            tags=("floor_layer",),
        )
        c.create_text(
            (sx1 + sx2) * 0.5,
            (by1 + by2) * 0.5,
            text=self.save_btn.cget("text") or "保存设置",
            font=self.ui_fonts["btn"],
            fill=WHITE_WARM,
            tags=("floor_layer",),
        )

        c.create_polygon(
            *c_pts,
            fill=(BG_BTN_SEC_HOVER if cancel_hover else BG_BTN_SEC),
            outline=LINE2,
            width=1,
            tags=("floor_layer",),
        )
        c.create_text(
            (cx1 + cx2) * 0.5,
            (by1 + by2) * 0.5,
            text=self.cancel_btn.cget("text") or "取消",
            font=self.ui_fonts["btn"],
            fill=(INK if cancel_hover else INK2),
            tags=("floor_layer",),
        )

    def _on_stage_configure(self, event) -> None:
        w = max(240, int(event.width))
        h = max(240, int(event.height))
        if abs(w - self._stage_w) >= 2 or abs(h - self._stage_h) >= 2:
            self._stage_w = w
            self._stage_h = h
            self._wall_flat_cache_key = None
            if self._in_subbar_anim:
                return
            self._apply_stage_progress(self.stage_progress)

    def hit_test_stage(self, x: float, y: float) -> str | None:
        """判定舞台坐标 (x, y) 命中的交互目标：save/cancel 或斜壁 collapse/4个子项。"""
        for btn_key in ("save", "cancel"):
            poly = self._button_polys.get(btn_key)
            if poly and point_in_polygon(x, y, poly):
                return btn_key

        g = self._stage_geom
        if g is not None and g.progress > 0.05 and self._wall_flat_size[0] > 0:
            fw, fh = self._wall_flat_size
            src_quad = ((0.0, 0.0), (float(fw), 0.0), (float(fw), float(fh)), (0.0, float(fh)))
            mapped = map_point_to_source(x, y, g.wall_quad, src_quad)
            if mapped is not None:
                u, v = mapped
                for hkey, (x1, y1, x2, y2) in self._wall_hotspots.items():
                    if x1 <= u <= x2 and y1 <= v <= y2:
                        return hkey
        return None

    def get_stage_target_center(self, target: str) -> tuple[float, float] | None:
        """计算舞台上指定交互目标的中心像素坐标（供定位与自动化测试精准命中）。"""
        if target in ("save", "cancel"):
            poly = self._button_polys.get(target)
            if not poly:
                return None
            return (
                sum(pt[0] for pt in poly) / len(poly),
                sum(pt[1] for pt in poly) / len(poly),
            )
        g = self._stage_geom
        if g is None or g.progress <= 0.05 or self._wall_flat_size[0] <= 0:
            return None
        box = self._wall_hotspots.get(target)
        if not box:
            return None
        fw, fh = self._wall_flat_size
        src_quad = ((0.0, 0.0), (float(fw), 0.0), (float(fw), float(fh)), (0.0, float(fh)))
        uc = (box[0] + box[2]) * 0.5
        vc = (box[1] + box[3]) * 0.5
        return map_source_to_stage(uc, vc, g.wall_quad, src_quad)

    def _on_stage_motion(self, event) -> None:
        if self._closed:
            return
        hit = self.hit_test_stage(event.x, event.y)
        if hit == self._stage_hover_target:
            return
        prev = self._stage_hover_target
        self._stage_hover_target = hit
        self.stage_canvas.configure(cursor=("hand2" if hit else ""))
        in_floor = (prev in ("save", "cancel")) or (hit in ("save", "cancel"))
        in_wall = (prev in ("collapse", *APPEARANCE_SUBSECTION_KEYS)) or (hit in ("collapse", *APPEARANCE_SUBSECTION_KEYS))
        if in_wall:
            self._render_stage()
        elif in_floor:
            self._refresh_floor_only()

    def _on_stage_leave(self, _event=None) -> None:
        if self._stage_hover_target is None or self._closed:
            return
        prev = self._stage_hover_target
        self._stage_hover_target = None
        self.stage_canvas.configure(cursor="")
        if prev in ("collapse", *APPEARANCE_SUBSECTION_KEYS):
            self._render_stage()
        else:
            self._refresh_floor_only()

    def _on_stage_click(self, event) -> None:
        if self._closed:
            return
        hit = self.hit_test_stage(event.x, event.y)
        if hit == "collapse":
            self.set_subbar_expanded(False)
        elif hit in APPEARANCE_SUBSECTION_KEYS:
            self.open_appearance_subsection(hit)
        elif hit == "save":
            self._save()
        elif hit == "cancel":
            self._close()

    def _cancel_subbar_anim(self) -> None:
        if self._subbar_anim_after is not None:
            try:
                self.after_cancel(self._subbar_anim_after)
            except Exception:
                pass
            self._subbar_anim_after = None
        self._in_subbar_anim = False
        self._clear_anim_buffer()

    def set_subbar_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        """以 p2 窄窗 ↔ p1 宽窗 + 预合成纯 RGB 双缓冲原子切帧展开/收起（绝对零拖尾）。"""
        want = bool(expanded)
        self._cancel_subbar_anim()
        target_p = 1.0 if want else 0.0
        target_w = self.win_w_expanded if want else self.win_w_collapsed
        if want == self.subbar_expanded and abs(self.stage_progress - target_p) < 1e-3 and self.win_w == target_w:
            self._refresh_nav_styles(hover_key=self._nav_hover_key)
            return

        self.subbar_expanded = want
        self._refresh_nav_styles(hover_key=self._nav_hover_key)

        motion_enabled = bool(self.draft.get("appearance", {}).get("box_motion", {}).get("enabled", True))
        can_animate = False
        if animate and motion_enabled and ImageTk is not None and not self._closed:
            try:
                can_animate = bool(self.winfo_viewable())
            except Exception:
                can_animate = False

        if can_animate:
            snap = self._capture_main_pane_snapshot()
            start_p = self.stage_progress
            self._in_subbar_anim = True
            self._collapsed_shadow_cv.place_forget()
            self.main_pane.place_forget()

            # 展开时先一次性扩宽窗口再播 3D 展开帧；收起时先播折回帧，落地瞬间一次性缩回窄窗
            if want and self.win_w != target_w:
                self._apply_window_width(target_w)

            # 预合成 6 帧纯 RGB 双缓冲图，播放期仅做 1 次 Canvas itemconfigure 原子替换（<1ms/帧）
            sample_ts = (0.16, 0.38, 0.58, 0.76, 0.90, 0.97)
            prebaked: list[tuple[StageGeometry, Any]] = []
            for t in sample_ts:
                p_val = start_p + (target_p - start_p) * t
                prebaked.append(self._build_anim_frame_photo(p_val, snap))
            self._anim_prebaked = [ph for _, ph in prebaked]

            interval_ms = 16

            def _step(idx: int) -> None:
                self._subbar_anim_after = None
                if self._closed or self.subbar_expanded != want:
                    return
                if idx < len(prebaked):
                    g_i, ph_i = prebaked[idx]
                    self._show_anim_buffer_photo(g_i, ph_i)
                    self._subbar_anim_after = self.after(interval_ms, lambda: _step(idx + 1))
                else:
                    self._in_subbar_anim = False
                    if not want and self.win_w != target_w:
                        self._apply_window_width(target_w)
                    self._apply_stage_progress(target_p)
                    self._recompute_content_layout()

            g_0, ph_0 = prebaked[0]
            self._show_anim_buffer_photo(g_0, ph_0)
            self._subbar_anim_after = self.after(interval_ms, lambda: _step(1))
        else:
            if self.win_w != target_w:
                self._apply_window_width(target_w)
            self._apply_stage_progress(target_p)
            self._recompute_content_layout()

    def toggle_appearance_subbar(self) -> bool:
        """在「外观」分类下在 p2（收起）与 p1（3D 摊开）之间切换，返回切换后的展开状态。"""
        if self.active_section != "appearance":
            self.select_section("appearance", animate_subbar=True, expand_appearance=True)
            return self.subbar_expanded
        self.set_subbar_expanded(not self.subbar_expanded)
        return self.subbar_expanded

    def close_appearance_popup(self) -> None:
        """安全关闭当前已打开的外观独立配置弹窗（绝不触发 app._clear_modal）。"""
        popup = self._sub_popup
        self._sub_popup = None
        self._sub_popup_key = None
        if popup is not None:
            try:
                if popup.winfo_exists():
                    if hasattr(popup, "close") and callable(popup.close):
                        popup.close()
                    elif hasattr(popup, "_close") and callable(popup._close):
                        popup._close()
                    else:
                        popup.destroy()
            except Exception:
                pass
        self._refresh_subnav_styles()

    def open_appearance_subsection(
        self,
        sub_key: str,
        *,
        file_picker: Callable[[], str] | None = None,
    ) -> tk.Toplevel | None:
        """打开指定外观精调独立弹窗（同时间仅 1 个；重复点击置顶聚焦；切换先关旧窗）。"""
        if sub_key not in APPEARANCE_SUBSECTION_KEYS or self._closed:
            return None

        existing = self.active_sub_popup
        if existing is not None:
            if self._sub_popup_key == sub_key:
                try:
                    if hasattr(existing, "focus_popup") and callable(existing.focus_popup):
                        existing.focus_popup()
                    else:
                        existing.deiconify()
                        existing.lift()
                        existing.focus_force()
                except Exception:
                    pass
                return existing
            self.close_appearance_popup()

        from appearance_popups import open_appearance_popup

        picker = file_picker if file_picker is not None else self.file_picker
        snapshot = copy.deepcopy(self.draft)

        def _handle_confirm(confirmed_key: str, sub_data: dict[str, Any]) -> None:
            self._on_sub_popup_confirm(confirmed_key, sub_data)

        def _handle_close() -> None:
            self._on_sub_popup_closed(sub_key)

        popup = open_appearance_popup(
            self,
            sub_key,
            snapshot,
            on_confirm=_handle_confirm,
            on_close=_handle_close,
            file_picker=picker,
        )
        self._sub_popup = popup
        self._sub_popup_key = sub_key
        self._refresh_subnav_styles()
        return popup

    def _on_sub_popup_confirm(self, sub_key: str, sub_data: dict[str, Any]) -> None:
        """独立弹窗点击「确定」：立即落盘并刷新桌面收纳盒，同时无损保留主窗其他页草稿。"""
        if sub_key not in APPEARANCE_SUBSECTION_KEYS:
            return

        # 1. 仅把本次确认的外观子块合并到已生效设置并立即落盘与重绘桌面（不提交其他页草稿）
        committed = merge_appearance_subsection(self.app.settings, sub_key, sub_data)
        self.app.apply_settings(committed, persist=True, notify=True)

        # 2. 同步主设置窗的 original_data 与 draft 中对应外观子块，完整保留其他页未保存改动
        self.original_data = normalize_settings(merge_appearance_subsection(self.original_data, sub_key, sub_data))
        self.draft = merge_appearance_subsection(self.draft, sub_key, sub_data)

        # 3. 刷新外观总览摘要卡片、二级栏微状态与脏状态提示
        self._refresh_appearance_summaries()
        self._sync_dirty_status()
        sub_meta = next((s for s in APPEARANCE_SUBSECTIONS if s["key"] == sub_key), None)
        sub_label = sub_meta["label"] if sub_meta else sub_key
        if self._dirty:
            self.status_var.set(f"已立即应用「{sub_label}」，另有未保存更改")
            self.status_label.configure(fg=ACCENT_DARK)
        else:
            self.status_var.set(f"已立即应用「{sub_label}」并保存")
            self.status_label.configure(fg=GREEN)

    def _on_sub_popup_closed(self, sub_key: str) -> None:
        if self._sub_popup_key == sub_key:
            self._sub_popup = None
            self._sub_popup_key = None
        if self._closed:
            return
        self._refresh_subnav_styles()
        # 恢复主设置窗焦点（不加 grab_set，否则 Win32 拦截最小化按钮；绝不触碰 app._clear_modal）
        try:
            if self.winfo_exists() and self.state() not in ("withdrawn", "iconic"):
                self.lift()
                self.focus_force()
        except Exception:
            pass

    # ---------- 页面通用构件 ----------

    def _new_page(self, key: str) -> tk.Frame:
        page = tk.Frame(self.pages_host, bg=BG_CONTENT)
        self._page_frames[key] = page
        return page

    def _card(self, parent: tk.Frame, title: str, *, header_right: Callable[[tk.Frame], None] | None = None) -> tk.Frame:
        wrap = tk.Frame(parent, bg=BG_CONTENT)
        wrap.pack(fill="x", padx=self._s(24), pady=(self._s(13), 0))
        hdr = tk.Frame(wrap, bg=BG_CONTENT)
        hdr.pack(fill="x", pady=(0, self._s(6)))
        tk.Label(hdr, text=title, font=self.ui_fonts["card_title"], bg=BG_CONTENT, fg=INK3, anchor="w").pack(side="left")
        if header_right is not None:
            header_right(hdr)
        card = tk.Frame(wrap, bg=BG_CARD, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="x")
        return card

    def _add_divider(self, card: tk.Frame) -> None:
        tk.Frame(card, bg=LINE, height=1).pack(fill="x", padx=self._s(16))

    def _row_frame(self, card: tk.Frame, title: str, desc: str) -> tk.Frame:
        row = tk.Frame(card, bg=BG_CARD)
        row.pack(fill="x", padx=self._s(16), pady=self._s(11))
        left = tk.Frame(row, bg=BG_CARD)
        left.pack(side="left", fill="x", expand=True, padx=(0, self._s(12)))
        tk.Label(left, text=title, font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        desc_lbl = tk.Label(
            left,
            text=desc,
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
            justify="left",
            wraplength=max(self._s(140), min(self._s(290), self._content_w - self._s(260))),
        )
        desc_lbl.pack(fill="x", pady=(self._s(2), 0))
        self._wrap_targets.append((desc_lbl, "row"))
        right = tk.Frame(row, bg=BG_CARD)
        right.pack(side="right", anchor="e")
        return right

    def _add_toggle(self, card: tk.Frame, section: str, field: str, title: str, desc: str) -> None:
        right = self._row_frame(card, title, desc)
        sw = _ToggleSwitch(
            right,
            value=bool(self.draft[section][field]),
            scale=self.scale,
            bg=BG_CARD,
            on_change=lambda v, s=section, k=field: self._update_field(s, k, v),
        )
        sw.pack(anchor="e")
        self._controls[f"{section}.{field}"] = sw

    def _add_segmented(
        self,
        card: tk.Frame,
        section: str,
        field: str,
        title: str,
        desc: str,
        options: list[tuple[Any, str]],
    ) -> None:
        right = self._row_frame(card, title, desc)
        seg = _SegmentedControl(
            right,
            options=options,
            value=self.draft[section][field],
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=lambda v, s=section, k=field: self._update_field(s, k, v),
        )
        seg.pack(anchor="e")
        self._controls[f"{section}.{field}"] = seg

    def _add_slider(
        self,
        card: tk.Frame,
        section: str,
        field: str,
        title: str,
        desc: str,
        *,
        minimum: int,
        maximum: int,
        step: int,
        unit: str,
    ) -> None:
        right = self._row_frame(card, title, desc)
        sl = _SliderControl(
            right,
            minimum=minimum,
            maximum=maximum,
            step=step,
            value=int(self.draft[section][field]),
            unit=unit,
            font=self.ui_fonts["control"],
            scale=self.scale,
            bg=BG_CARD,
            on_change=lambda v, s=section, k=field: self._update_field(s, k, v),
        )
        sl.pack(anchor="e")
        self._controls[f"{section}.{field}"] = sl

    def _add_entry(
        self,
        card: tk.Frame,
        section: str,
        field: str,
        title: str,
        desc: str,
        *,
        secret: bool = False,
    ) -> None:
        block = tk.Frame(card, bg=BG_CARD)
        block.pack(fill="x", padx=self._s(16), pady=self._s(11))
        tk.Label(block, text=title, font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        desc_lbl = tk.Label(
            block,
            text=desc,
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
            justify="left",
            wraplength=max(self._s(180), self._content_w - self._s(84)),
        )
        desc_lbl.pack(fill="x", pady=(self._s(2), self._s(6)))
        self._wrap_targets.append((desc_lbl, "block"))

        key = f"{section}.{field}"
        var = tk.StringVar(value=str(self.draft[section][field]))
        self._string_vars[key] = var

        input_row = tk.Frame(block, bg=BG_CARD)
        input_row.pack(fill="x")
        entry = tk.Entry(
            input_row,
            textvariable=var,
            font=self.ui_fonts["input"],
            bg=BG_INPUT,
            fg=INK,
            relief="flat",
            highlightthickness=1,
            highlightbackground=LINE2,
            highlightcolor=ACCENT,
            insertbackground=INK,
            show=("•" if secret else ""),
        )
        entry.pack(side="left", fill="x", expand=True, ipady=self._s(5))
        self._entry_widgets[key] = entry

        if secret:
            def _toggle_secret(e=entry):
                self._show_api_key = not self._show_api_key
                e.configure(show=("" if self._show_api_key else "•"))
                toggle_btn.configure(text=("隐藏" if self._show_api_key else "显示"))

            toggle_btn = tk.Button(
                input_row,
                text="显示",
                command=_toggle_secret,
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
            )
            toggle_btn.pack(side="left", padx=(self._s(8), 0))

        err_var = tk.StringVar(value="")
        self._error_vars[key] = err_var
        tk.Label(block, textvariable=err_var, font=self.ui_fonts["error"], bg=BG_CARD, fg=ACCENT_DARK, anchor="w").pack(
            fill="x", pady=(self._s(3), 0)
        )

        var.trace_add("write", lambda *_a, s=section, k=field, v=var: self._on_entry_write(s, k, v))

    def _on_entry_write(self, section: str, field: str, var: tk.StringVar) -> None:
        if self._syncing_controls:
            return
        key = f"{section}.{field}"
        if key in self._error_vars and self._error_vars[key].get():
            self._error_vars[key].set("")
        self._update_field(section, field, var.get())

    # ---------- 10 大分类页面构建 ----------

    def _build_all_pages(self) -> None:
        self._build_appearance_page()
        self._build_wallpaper_page()
        self._build_pet_page()
        self._build_audio_page()
        self._build_audio_bar_page()
        self._build_interaction_page()
        self._build_ai_page()
        self._build_popup_page()
        self._build_clipboard_page()
        self._build_general_page()

        self._refresh_appearance_summaries()
        self._render_wallpaper_preview()
        self._render_audio_bar_preview()

    def _build_appearance_page(self) -> None:
        p = self._new_page("appearance")

        # 4 张精巧的当前状态摘要卡（2x2 网格，可直达对应独立配置弹窗）
        wrap = tk.Frame(p, bg=BG_CONTENT)
        wrap.pack(fill="x", padx=self._s(24), pady=(self._s(13), 0))
        hdr = tk.Frame(wrap, bg=BG_CONTENT)
        hdr.pack(fill="x", pady=(0, self._s(6)))
        tk.Label(hdr, text="收纳盒外观精调（独立弹窗 · 确定即刻生效）", font=self.ui_fonts["card_title"], bg=BG_CONTENT, fg=INK3, anchor="w").pack(side="left")

        grid = tk.Frame(wrap, bg=BG_CONTENT)
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1, uniform="subcard")
        grid.columnconfigure(1, weight=1, uniform="subcard")

        for idx, sub in enumerate(APPEARANCE_SUBSECTIONS):
            skey = sub["key"]
            r, c = divmod(idx, 2)
            cell_pad = (0, self._s(6)) if c == 0 else (self._s(6), 0)
            card = tk.Frame(grid, bg=BG_CARD, highlightthickness=1, highlightbackground=LINE)
            card.grid(row=r, column=c, sticky="nsew", padx=cell_pad, pady=(0 if r == 0 else self._s(8), 0))

            top = tk.Frame(card, bg=BG_CARD)
            top.pack(fill="x", padx=self._s(12), pady=(self._s(10), self._s(4)))

            ic_sz = self._s(18)
            ic_cv = tk.Canvas(top, width=ic_sz, height=ic_sz, bg=BG_CARD, highlightthickness=0, bd=0)
            ic_cv.pack(side="left", padx=(0, self._s(7)))
            _draw_nav_icon(ic_cv, skey, ic_sz, ACCENT_DARK, self.scale, bg=BG_CARD)

            tk.Label(top, text=sub["label"], font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(side="left", fill="x", expand=True)

            cfg_btn = tk.Button(
                top,
                text="配置…",
                command=lambda k=skey: self.open_appearance_subsection(k),
                font=self.ui_fonts["control"],
                bg=BG_BTN_SEC,
                fg=INK2,
                activebackground=BG_BTN_SEC_HOVER,
                activeforeground=INK,
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=self._s(9),
                pady=self._s(3),
                highlightthickness=1,
                highlightbackground=LINE,
                highlightcolor=ACCENT,
            )
            cfg_btn.pack(side="right")

            body = tk.Frame(card, bg=BG_CARD)
            body.pack(fill="x", padx=self._s(12), pady=(0, self._s(10)))

            summary_lbl = tk.Label(
                body,
                text="",
                font=self.ui_fonts["row_desc"],
                bg=BG_CARD,
                fg=INK2,
                anchor="w",
                justify="left",
                wraplength=max(self._s(110), (self._content_w - self._s(120)) // 2),
            )
            summary_lbl.pack(fill="x")
            self._wrap_targets.append((summary_lbl, "subcard"))

            swatch_cv = None
            if skey in ("box_color", "box_border"):
                swatch_cv = tk.Canvas(body, width=self._s(120), height=self._s(18), bg=BG_CARD, highlightthickness=0, bd=0)
                swatch_cv.pack(fill="x", pady=(self._s(5), 0))

            self._summary_widgets[skey] = {
                "card": card,
                "label": summary_lbl,
                "button": cfg_btn,
                "swatch": swatch_cv,
            }

        # 基础总览：圆角风格 + 留白密度
        c1 = self._card(p, "基础布局")
        self._add_segmented(
            c1, "appearance", "corner_style",
            "收纳盒圆角", "控制桌面收纳盒与待归位窗口的圆角弧度。",
            [("soft", "柔和"), ("classic", "经典"), ("sharp", "利落")],
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "appearance", "spacing_density",
            "桌面留白密度", "调整工作区边距与盒子最小安全间距，保持布局清爽不拥挤。",
            [("compact", "紧凑"), ("standard", "标准"), ("spacious", "宽敞")],
        )

        # 界面元素：盒编号显示 + 「归」印仅桌面显示
        c2 = self._card(p, "界面元素")
        self._add_toggle(
            c2, "appearance", "show_box_index",
            "显示盒子序号徽章", "在每个收纳盒标题栏左侧显示 01、02 独立序号色标。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "appearance", "toolbar_desktop_only",
            "「归」印仅在桌面可见", "切换到其他应用时自动隐藏右上角朱砂「归」印，回到桌面立即浮现。",
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_wallpaper_page(self) -> None:
        p = self._new_page("wallpaper")

        # 1. 顶部收纳盒壁纸预览与播放控制卡片
        c_prev = self._card(p, "收纳盒壁纸预览与控制（仅作用于收纳盒，不改电脑壁纸）")
        prev_wrap = tk.Frame(c_prev, bg=BG_CARD)
        prev_wrap.pack(fill="x", padx=self._s(16), pady=(self._s(12), self._s(8)))
        self._wallpaper_preview_canvas = tk.Canvas(
            prev_wrap,
            width=max(self._s(260), self._content_w - self._s(82)),
            height=self._s(146),
            bg=BG_SUBBAR,
            highlightthickness=1,
            highlightbackground=LINE2,
            bd=0,
        )
        self._wallpaper_preview_canvas.pack(fill="x")
        self._wallpaper_preview_canvas.bind("<Configure>", lambda _e: self._render_wallpaper_preview())

        ctrl_row = tk.Frame(prev_wrap, bg=BG_CARD)
        ctrl_row.pack(fill="x", pady=(self._s(10), 0))
        self.we_run_btn = tk.Button(
            ctrl_row,
            text="应用到收纳盒",
            command=self._run_selected_we_wallpaper,
            font=self.ui_fonts["control"],
            bg=ACCENT,
            fg=WHITE_WARM,
            activebackground=ACCENT_DARK,
            activeforeground=WHITE_WARM,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(14),
            pady=self._s(5),
        )
        self.we_run_btn.pack(side="left")

        def _make_sec_btn(parent_f: tk.Frame, text: str, cmd: Callable[[], None]) -> tk.Button:
            b = tk.Button(
                parent_f,
                text=text,
                command=cmd,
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
                highlightcolor=ACCENT,
            )
            b.pack(side="left", padx=(self._s(6), 0))
            return b

        self.we_pause_btn = _make_sec_btn(ctrl_row, "暂停", self._toggle_we_pause)
        self.we_stop_btn = _make_sec_btn(ctrl_row, "恢复默认（清除）", lambda: self._we_control("clear"))

        # 2. Wallpaper Engine 壁纸库卡片（扫描、导入、筛选、分页缩略图网格）
        c_we = self._card(p, "Wallpaper Engine 壁纸库（导入后渲染在收纳盒内）")
        we_status_row = tk.Frame(c_we, bg=BG_CARD)
        we_status_row.pack(fill="x", padx=self._s(16), pady=(self._s(10), self._s(6)))
        self._we_status_var = tk.StringVar(value="已就绪 · 仅渲染在桌面收纳盒内，不改动电脑壁纸")
        tk.Label(
            we_status_row,
            textvariable=self._we_status_var,
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK2,
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        imp_row = tk.Frame(c_we, bg=BG_CARD)
        imp_row.pack(fill="x", padx=self._s(16), pady=(self._s(2), self._s(10)))
        self.we_scan_btn = tk.Button(
            imp_row,
            text="扫描 Steam 壁纸库",
            command=self._scan_we_library,
            font=self.ui_fonts["control"],
            bg=BG_BTN_SEC,
            fg=INK,
            activebackground=BG_BTN_SEC_HOVER,
            activeforeground=INK,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(10),
            pady=self._s(4),
            highlightthickness=1,
            highlightbackground=LINE2,
            highlightcolor=ACCENT,
        )
        self.we_scan_btn.pack(side="left")
        self.we_import_dir_btn = _make_sec_btn(imp_row, "导入壁纸文件夹…", self._import_we_dir)
        self.we_import_file_btn = _make_sec_btn(imp_row, "导入 project.json…", self._import_we_file)

        self._add_divider(c_we)

        filter_row = tk.Frame(c_we, bg=BG_CARD)
        filter_row.pack(fill="x", padx=self._s(16), pady=(self._s(10), self._s(8)))
        self._we_filter_ctrl = _SegmentedControl(
            filter_row,
            options=[
                ("all", "全部"),
                ("scene", "场景"),
                ("video", "视频"),
                ("web", "网页"),
                ("imported", "已导入"),
            ],
            value=self._we_filter_type,
            font=self.ui_fonts["control"],
            scale=self.scale,
            on_change=self._on_we_filter_change,
        )
        self._we_filter_ctrl.pack(side="left")

        self._we_search_var = tk.StringVar(value="")
        search_entry = tk.Entry(
            filter_row,
            textvariable=self._we_search_var,
            font=self.ui_fonts["input"],
            bg=BG_INPUT,
            fg=INK,
            relief="flat",
            highlightthickness=1,
            highlightbackground=LINE2,
            highlightcolor=ACCENT,
            insertbackground=INK,
            width=14,
        )
        search_entry.pack(side="right", fill="x", expand=True, padx=(self._s(8), 0), ipady=self._s(3))
        self._we_search_var.trace_add("write", lambda *_a: self._on_we_search_change())

        self._we_count_var = tk.StringVar(value="共 0 个壁纸（移除仅删列表索引，不删原文件）")
        tk.Label(
            c_we,
            textvariable=self._we_count_var,
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
        ).pack(fill="x", padx=self._s(16), pady=(0, self._s(6)))

        self._we_grid_frame = tk.Frame(c_we, bg=BG_CARD)
        self._we_grid_frame.pack(fill="x", padx=self._s(16), pady=(0, self._s(6)))

        pager_row = tk.Frame(c_we, bg=BG_CARD)
        pager_row.pack(fill="x", padx=self._s(16), pady=(self._s(2), self._s(12)))
        self._we_prev_btn = tk.Button(
            pager_row,
            text="上一页",
            command=lambda: self._step_we_page(-1),
            font=self.ui_fonts["control"],
            bg=BG_BTN_SEC,
            fg=INK2,
            activebackground=BG_BTN_SEC_HOVER,
            activeforeground=INK,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(10),
            pady=self._s(3),
            highlightthickness=1,
            highlightbackground=LINE,
        )
        self._we_prev_btn.pack(side="left")
        self._we_page_var = tk.StringVar(value="第 1 / 1 页")
        tk.Label(
            pager_row,
            textvariable=self._we_page_var,
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK2,
        ).pack(side="left", padx=self._s(12))
        self._we_next_btn = tk.Button(
            pager_row,
            text="下一页",
            command=lambda: self._step_we_page(1),
            font=self.ui_fonts["control"],
            bg=BG_BTN_SEC,
            fg=INK2,
            activebackground=BG_BTN_SEC_HOVER,
            activeforeground=INK,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=self._s(10),
            pady=self._s(3),
            highlightthickness=1,
            highlightbackground=LINE,
        )
        self._we_next_btn.pack(side="left")

        # 3. 保留原有静态图片壁纸与节能配置（100% 兼容既有控件与设置）
        c1 = self._card(p, "静态图片壁纸（面板预览）")
        self._add_toggle(
            c1, "wallpaper", "enabled",
            "启用壁纸配置", "开启后在预览中展示所选图片效果，并将偏好保存至 settings.json。",
        )
        self._add_divider(c1)

        # 本地图片路径选择行（含选择文件按钮与清除按钮）
        path_block = tk.Frame(c1, bg=BG_CARD)
        path_block.pack(fill="x", padx=self._s(16), pady=self._s(11))
        tk.Label(path_block, text="本地图片路径", font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        path_desc = tk.Label(
            path_block,
            text="支持 PNG、JPG、JPEG、BMP、WebP 或 GIF；可随时清除为空恢复宣纸默认底纹。",
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
            justify="left",
            wraplength=max(self._s(180), self._content_w - self._s(84)),
        )
        path_desc.pack(fill="x", pady=(self._s(2), self._s(6)))
        self._wrap_targets.append((path_desc, "block"))

        wp_var = tk.StringVar(value=str(self.draft["wallpaper"]["image_path"]))
        self._string_vars["wallpaper.image_path"] = wp_var

        path_row = tk.Frame(path_block, bg=BG_CARD)
        path_row.pack(fill="x")
        wp_entry = tk.Entry(
            path_row,
            textvariable=wp_var,
            font=self.ui_fonts["input"],
            bg=BG_INPUT,
            fg=INK,
            relief="flat",
            highlightthickness=1,
            highlightbackground=LINE2,
            highlightcolor=ACCENT,
            insertbackground=INK,
        )
        wp_entry.pack(side="left", fill="x", expand=True, ipady=self._s(5))
        self._entry_widgets["wallpaper.image_path"] = wp_entry

        self.wallpaper_pick_btn = tk.Button(
            path_row,
            text="选择文件…",
            command=self._pick_wallpaper_file,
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
            highlightcolor=ACCENT,
        )
        self.wallpaper_pick_btn.pack(side="left", padx=(self._s(8), 0))

        self.wallpaper_clear_btn = tk.Button(
            path_row,
            text="清除",
            command=self._clear_wallpaper_file,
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
            highlightcolor=ACCENT,
        )
        self.wallpaper_clear_btn.pack(side="left", padx=(self._s(6), 0))

        wp_err = tk.StringVar(value="")
        self._error_vars["wallpaper.image_path"] = wp_err
        tk.Label(path_block, textvariable=wp_err, font=self.ui_fonts["error"], bg=BG_CARD, fg=ACCENT_DARK, anchor="w").pack(
            fill="x", pady=(self._s(3), 0)
        )
        wp_var.trace_add("write", lambda *_a, v=wp_var: self._on_entry_write("wallpaper", "image_path", v))

        self._add_divider(c1)
        self._add_segmented(
            c1, "wallpaper", "fit_mode",
            "填充方式", "决定图片在桌面预览画布中的缩放与裁切方式。",
            [("cover", "铺满"), ("contain", "适应"), ("stretch", "拉伸"), ("tile", "平铺")],
        )

        c2 = self._card(p, "画面质感与节能")
        self._add_slider(
            c2, "wallpaper", "dim_percent",
            "暗化遮罩", "叠加柔和暗罩以降低壁纸明度，避免干扰桌面文字识别。",
            minimum=0, maximum=80, step=5, unit="%",
        )
        self._add_divider(c2)
        self._add_segmented(
            c2, "wallpaper", "blur_level",
            "柔化模糊档位", "适度虚化壁纸背景细节，突出前景收纳盒层次感。",
            [("none", "无模糊"), ("soft", "轻柔"), ("medium", "中度")],
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "wallpaper", "pause_on_battery",
            "电池模式暂停动态壁纸", "笔记本使用电池供电时暂停动态效果，降低后台电量消耗。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "wallpaper", "auto_apply_on_start",
            "启动时自动恢复上次壁纸", "默认关闭以避免覆盖你在 Wallpaper Engine 内手动切换的壁纸。",
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

        # 初始化加载壁纸索引（仅读本地 JSON，不自动扫描外部磁盘）
        self._reload_we_library(refresh_status=True)

    def _build_pet_page(self) -> None:
        p = self._new_page("pet")
        c1 = self._card(p, "桌宠基础")
        self._add_toggle(
            c1, "pet", "enabled",
            "启用桌面宠物", "在桌面角落常驻一只轻量级伴侣形象，陪伴日常整理。",
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "pet", "style",
            "伴侣形象", "选择符合「归位」东方美学风格的桌宠外观。",
            [("cinnabar_cat", "朱砂灵猫"), ("ink_mochi", "墨玉团子"), ("paper_crane", "纸鹤书童")],
        )
        self._add_divider(c1)
        self._add_slider(
            c1, "pet", "scale_percent",
            "显示比例", "按百分比缩放桌宠大小，适配不同分辨率显示器。",
            minimum=80, maximum=150, step=5, unit="%",
        )

        c2 = self._card(p, "行为与避让")
        self._add_segmented(
            c2, "pet", "dock_position",
            "默认停靠位置", "决定桌宠启动后的初始停驻区域。",
            [("bottom_right", "右下角"), ("bottom_left", "左下角"), ("free", "自由漫游")],
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "pet", "hide_on_fullscreen",
            "全屏应用时自动隐藏", "运行全屏视频、演示或游戏时自动退避，不遮挡画面。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "pet", "interactive",
            "允许拖拽与点击互动", "开启后可拖动桌宠移动位置，或点击触发轻反馈。",
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_audio_page(self) -> None:
        p = self._new_page("audio")
        c1 = self._card(p, "声音控制")
        self._add_toggle(
            c1, "audio", "enabled",
            "启用提示音效", "为归盒、吸附与提醒提供克制柔和的听觉反馈。",
        )
        self._add_divider(c1)
        self._add_slider(
            c1, "audio", "master_volume",
            "主音量", "独立调节归位应用内的提示音音量大小。",
            minimum=0, maximum=100, step=5, unit="%",
        )

        c2 = self._card(p, "场景音效")
        self._add_toggle(
            c2, "audio", "box_action_sound",
            "归盒与拖拽音效", "图标落入收纳盒或完成批量整理时播放轻柔提示音。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "audio", "popup_sound",
            "弹窗通知提示音", "出现重要提醒或错误提示时伴随提示音。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "audio", "dnd_mute",
            "勿扰静音模式", "一键临时静音所有应用内声音，不影响系统音量。",
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_audio_bar_page(self) -> None:
        p = self._new_page("audio_bar")

        def _preview_btn(hdr: tk.Frame) -> None:
            btn = tk.Button(
                hdr,
                text="试播律动",
                command=self._toggle_audio_bar_preview_anim,
                font=self.ui_fonts["control"],
                bg=BG_BTN_SEC,
                fg=INK2,
                activebackground=BG_BTN_SEC_HOVER,
                activeforeground=INK,
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=self._s(10),
                pady=self._s(2),
                highlightthickness=1,
                highlightbackground=LINE,
                highlightcolor=ACCENT,
            )
            btn.pack(side="right")
            self._audio_bar_play_btn = btn

        c_prev = self._card(p, "频谱条缩略预览", header_right=_preview_btn)
        prev_wrap = tk.Frame(c_prev, bg=BG_CARD)
        prev_wrap.pack(fill="x", padx=self._s(16), pady=self._s(12))
        self._audio_bar_canvas = tk.Canvas(
            prev_wrap,
            height=self._s(122),
            bg=BG_SUBBAR,
            highlightthickness=1,
            highlightbackground=LINE2,
            bd=0,
        )
        self._audio_bar_canvas.pack(fill="x")
        self._audio_bar_canvas.bind("<Configure>", lambda _e: self._render_audio_bar_preview())

        c1 = self._card(p, "形态与停靠")
        self._add_toggle(
            c1, "audio_bar", "enabled",
            "启用桌面音频条", "在屏幕边缘呈现克制柔和的音频可视化频谱条。",
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "audio_bar", "style",
            "视觉样式", "切换柱状均衡器、连绵波浪或点阵阶梯表现形式。",
            [("bars", "柱状"), ("wave", "波浪"), ("dots", "点阵")],
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "audio_bar", "position",
            "屏幕停靠位置", "选择频谱条依附的桌面边缘方位。",
            [("bottom", "底部"), ("top", "顶部"), ("left", "左侧"), ("right", "右侧")],
        )

        c2 = self._card(p, "频谱参数")
        self._add_slider(
            c2, "audio_bar", "bar_count",
            "频谱柱数", "调整频段切分密度，数值越高波形越细腻。",
            minimum=12, maximum=64, step=2, unit="根",
        )
        self._add_divider(c2)
        self._add_slider(
            c2, "audio_bar", "height_px",
            "频谱高度", "控制频谱条最大伸展高度或厚度。",
            minimum=24, maximum=140, step=4, unit="px",
        )
        self._add_divider(c2)
        self._add_slider(
            c2, "audio_bar", "sensitivity",
            "响应灵敏度", "控制音律起伏的动态放大程度。",
            minimum=20, maximum=100, step=5, unit="%",
        )
        self._add_divider(c2)
        self._add_slider(
            c2, "audio_bar", "opacity_percent",
            "整体透明度", "柔和融入桌面壁纸与收纳盒视觉层次。",
            minimum=20, maximum=100, step=5, unit="%",
        )

        c3 = self._card(p, "配色方案")
        self._add_segmented(
            c3, "audio_bar", "color_mode",
            "主题配色", "选择预设东方色调，或切换至自定义 HEX 颜色。",
            [("cinnabar", "朱砂"), ("ink", "松烟"), ("celadon", "青瓷"), ("custom", "自定义")],
        )
        self._add_divider(c3)

        # 自定义色板 + HEX 输入框
        color_block = tk.Frame(c3, bg=BG_CARD)
        color_block.pack(fill="x", padx=self._s(16), pady=self._s(11))
        tk.Label(color_block, text="自定义颜色（HEX）", font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
        c_desc = tk.Label(
            color_block,
            text="配色方案选为「自定义」时生效；点击快捷色块可一键填入并切换为自定义模式。",
            font=self.ui_fonts["row_desc"],
            bg=BG_CARD,
            fg=INK3,
            anchor="w",
            justify="left",
            wraplength=max(self._s(180), self._content_w - self._s(84)),
        )
        c_desc.pack(fill="x", pady=(self._s(2), self._s(6)))
        self._wrap_targets.append((c_desc, "block"))

        swatch_row = tk.Frame(color_block, bg=BG_CARD)
        swatch_row.pack(fill="x", pady=(0, self._s(8)))
        for hx, label in _AUDIO_BAR_QUICK_SWATCHES:
            sw_btn = tk.Button(
                swatch_row,
                text=label,
                command=lambda col=hx: self._pick_audio_bar_swatch(col),
                font=self.ui_fonts["sub_meta"],
                bg=BG_BTN_SEC,
                fg=INK,
                activebackground=BG_BTN_SEC_HOVER,
                activeforeground=INK,
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=self._s(8),
                pady=self._s(4),
                highlightthickness=2,
                highlightbackground=hx,
                highlightcolor=ACCENT,
            )
            sw_btn.pack(side="left", padx=(0, self._s(6)))

        ab_var = tk.StringVar(value=str(self.draft["audio_bar"]["custom_color"]))
        self._string_vars["audio_bar.custom_color"] = ab_var

        hex_row = tk.Frame(color_block, bg=BG_CARD)
        hex_row.pack(fill="x")
        sw_sz = self._s(26)
        self._audio_bar_swatch_canvas = tk.Canvas(
            hex_row,
            width=sw_sz,
            height=sw_sz,
            bg=BG_CARD,
            highlightthickness=1,
            highlightbackground=LINE2,
            bd=0,
        )
        self._audio_bar_swatch_canvas.pack(side="left", padx=(0, self._s(8)))
        self._refresh_audio_bar_swatch()

        ab_entry = tk.Entry(
            hex_row,
            textvariable=ab_var,
            font=self.ui_fonts["mono_val"],
            bg=BG_INPUT,
            fg=INK,
            relief="flat",
            highlightthickness=1,
            highlightbackground=LINE2,
            highlightcolor=ACCENT,
            insertbackground=INK,
            width=14,
        )
        ab_entry.pack(side="left", ipady=self._s(5))
        self._entry_widgets["audio_bar.custom_color"] = ab_entry

        ab_err = tk.StringVar(value="")
        self._error_vars["audio_bar.custom_color"] = ab_err
        tk.Label(color_block, textvariable=ab_err, font=self.ui_fonts["error"], bg=BG_CARD, fg=ACCENT_DARK, anchor="w").pack(
            fill="x", pady=(self._s(3), 0)
        )
        ab_var.trace_add("write", lambda *_a, v=ab_var: self._on_entry_write("audio_bar", "custom_color", v))
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_interaction_page(self) -> None:
        p = self._new_page("interaction")
        c1 = self._card(p, "拖拽与吸附")
        self._add_toggle(
            c1, "interaction", "corner_snap",
            "四角自动吸附", "拖动收纳盒靠近工作区四角时自动对齐并保留安全留白。",
        )
        self._add_divider(c1)
        self._add_slider(
            c1, "interaction", "snap_threshold",
            "吸附灵敏度", "控制靠近角落多少像素内触发自动吸附。",
            minimum=24, maximum=80, step=4, unit="px",
        )
        self._add_divider(c1)
        self._add_slider(
            c1, "interaction", "wheel_step",
            "盒子滚轮步长", "在较长的收纳盒内滚动鼠标滚轮时，每次滚动的行数。",
            minimum=1, maximum=3, step=1, unit="行",
        )

        c2 = self._card(p, "快捷入口与桌面接管")
        self._add_toggle(
            c2, "interaction", "double_click_settings",
            "双击「归」印打开设置", "开启后双击右上角朱砂「归」印直达设置页，单击仍打开快捷菜单。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "interaction", "auto_hide_desktop_icons",
            "启动时自动隐藏系统桌面图标", "隐藏原系统图标层以呈现原生悬浮画布，退出时自动恢复。",
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_ai_page(self) -> None:
        p = self._new_page("ai")
        c1 = self._card(p, "智能引擎")
        self._add_toggle(
            c1, "ai", "enabled",
            "启用 AI 智能整理助手", "根据文件名与类型语义提供更精准的收纳盒分组建议。",
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "ai", "provider",
            "模型服务提供方", "默认使用离线本地规则引擎；也可接入 OpenAI 兼容或自定义接口。",
            [("local", "本地规则"), ("openai", "OpenAI"), ("deepseek", "DeepSeek"), ("custom", "自定义")],
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "ai", "suggestion_mode",
            "归类建议风格", "控制智能整理时自动合并或新建收纳盒的积极程度。",
            [("conservative", "保守"), ("balanced", "平衡"), ("proactive", "积极")],
        )

        c2 = self._card(p, "接口凭据（远程服务可选）")
        self._add_entry(
            c2, "ai", "base_url",
            "接口地址（Base URL）", "例如 https://api.openai.com/v1；使用本地规则引擎时可留空。",
        )
        self._add_divider(c2)
        self._add_entry(
            c2, "ai", "model",
            "模型名称", "远程推理使用的模型标识，如 gpt-4o-mini 或 deepseek-chat。",
        )
        self._add_divider(c2)
        self._add_entry(
            c2, "ai", "api_key",
            "API Key", "仅保存在本机 data/settings.json，不会上传至任何第三方服务器。",
            secret=True,
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_popup_page(self) -> None:
        p = self._new_page("popup")
        c1 = self._card(p, "提示条（Toast）")
        self._add_toggle(
            c1, "popup", "toast_enabled",
            "显示操作提示条", "归盒、撤销、重排后在屏幕边缘显示轻量提示条（错误提示始终显示）。",
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "popup", "toast_duration_ms",
            "提示停留时长", "设置普通提示条自动消失的等待时间。",
            [(3000, "3 秒"), (6800, "标准"), (10000, "10 秒")],
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "popup", "toast_position",
            "提示条位置", "选择提示条在桌面工作区内的弹出方位。",
            [("bottom_center", "底部居中"), ("bottom_right", "右下角"), ("top_center", "顶部居中")],
        )

        c2 = self._card(p, "确认与防打扰")
        self._add_toggle(
            c2, "popup", "confirm_delete_box",
            "删除盒子前二次确认", "防止误点删除收纳盒（仅解散盒子，不删除文件）。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "popup", "desktop_only_popup",
            "仅在桌面可见时弹出非关键通知", "专注使用其他软件时不打断当前工作流。",
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_clipboard_page(self) -> None:
        p = self._new_page("clipboard")
        c1 = self._card(p, "历史记录")
        self._add_toggle(
            c1, "clipboard", "enabled",
            "启用剪切板历史", "自动记录最近复制的文本与内容，便于快速回溯粘贴。",
        )
        self._add_divider(c1)
        self._add_slider(
            c1, "clipboard", "max_history",
            "最大保存条数", "超出上限时自动清理最早的历史记录，保持轻量低占用。",
            minimum=20, maximum=200, step=10, unit="条",
        )
        self._add_divider(c1)
        self._add_segmented(
            c1, "clipboard", "hotkey",
            "唤起快捷键", "按下全局快捷键快速呼出剪切板历史浮层。",
            [("Ctrl+Shift+V", "Ctrl+Shift+V"), ("Alt+V", "Alt+V"), ("Ctrl+Alt+C", "Ctrl+Alt+C")],
        )

        c2 = self._card(p, "隐私与媒体")
        self._add_toggle(
            c2, "clipboard", "ignore_sensitive",
            "自动忽略敏感与密码内容", "识别密码管理器等隐私剪贴板标记，避免明文落盘。",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "clipboard", "cache_images",
            "支持图片剪贴板缓存", "允许记录截图与复制的图片，方便快速拖入收纳盒。",
        )
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _build_general_page(self) -> None:
        p = self._new_page("general")
        c1 = self._card(p, "启动与托盘偏好")
        self._add_toggle(
            c1, "general", "launch_at_startup",
            "开机自动启动", "切换开关立即写入/删除当前用户注册表启动项（免管理员，无需点击保存）。",
        )
        self._add_divider(c1)
        self._add_toggle(
            c1, "general", "minimize_to_tray",
            "最小化到系统托盘", "关闭设置或收起面板时保持轻量驻留，随时呼出整理。",
        )
        self._add_divider(c1)
        self._add_toggle(
            c1, "general", "check_updates",
            "自动检查版本更新", "启动后记录更新检查偏好，保持离线优先无打扰。",
        )

        c2 = self._card(p, "语言与数据维护")
        self._add_segmented(
            c2, "general", "language",
            "界面语言", "选择归位界面的显示语言偏好。",
            [("zh_CN", "简体中文"), ("en_US", "English")],
        )
        self._add_divider(c2)
        self._add_slider(
            c2, "general", "backup_interval_days",
            "自动备份周期", "定期留存收纳盒布局与配置快照的建议天数。",
            minimum=1, maximum=30, step=1, unit="天",
        )
        self._add_divider(c2)
        self._add_toggle(
            c2, "general", "telemetry_opt_in",
            "匿名诊断统计", "默认关闭；开启仅记录偏好配置，不采集任何个人桌面文件内容。",
        )

        # 应用版本与只读数据路径展示卡片
        c3 = self._card(p, "应用版本与数据目录（只读）")
        info_rows = [
            ("应用版本", APP_VERSION_LABEL),
            ("数据目录", self._resolve_data_dir_text()),
            ("配置文件", self._resolve_settings_file_text()),
        ]
        for idx, (label, val) in enumerate(info_rows):
            if idx > 0:
                self._add_divider(c3)
            row = tk.Frame(c3, bg=BG_CARD)
            row.pack(fill="x", padx=self._s(16), pady=self._s(10))
            tk.Label(row, text=label, font=self.ui_fonts["row_title"], bg=BG_CARD, fg=INK, anchor="w").pack(fill="x")
            val_lbl = tk.Label(
                row,
                text=val,
                font=self.ui_fonts["mono_val"],
                bg=BG_SUBBAR,
                fg=INK2,
                anchor="w",
                justify="left",
                padx=self._s(10),
                pady=self._s(6),
                wraplength=max(self._s(180), self._content_w - self._s(96)),
            )
            val_lbl.pack(fill="x", pady=(self._s(4), 0))
            self._wrap_targets.append((val_lbl, "block"))
        tk.Frame(p, bg=BG_CONTENT, height=self._s(20)).pack()

    def _resolve_data_dir_text(self) -> str:
        store = getattr(self.app, "settings_store", None)
        if store is not None and getattr(store, "data_dir", None):
            return str(store.data_dir)
        core = getattr(self.app, "core", None)
        if core is not None and getattr(core, "data_dir", None):
            return str(core.data_dir)
        return str(Path.cwd() / "data")

    def _resolve_settings_file_text(self) -> str:
        store = getattr(self.app, "settings_store", None)
        if store is not None and getattr(store, "file_path", None):
            return str(store.file_path)
        return str(Path(self._resolve_data_dir_text()) / "settings.json")

    # ---------- 外观总览摘要 & 二级栏微状态刷新 ----------

    def _format_appearance_summary(self, sub_key: str) -> tuple[str, str]:
        """返回 (卡片详情摘要, 二级侧边栏短状态)。"""
        norm = normalize_settings(self.draft)
        app_cfg = norm["appearance"]

        if sub_key == "box_wallpaper":
            bw = app_cfg["box_wallpaper"]
            if not bw["enabled"]:
                return ("未启用（使用纯色底）", "未启用")
            raw_path = str(bw.get("image_path") or "").strip()
            fname = Path(raw_path).name if raw_path else "未选择图片"
            if len(fname) > 18:
                fname = fname[:15] + "…"
            fit_lbl = _FIT_MODE_LABELS.get(bw["fit_mode"], bw["fit_mode"])
            scrim_lbl = BOX_WALLPAPER_SCRIMS.get(bw["scrim_color"], {}).get("label", bw["scrim_color"])
            detail = f"已启用 · {fname} · {fit_lbl} · {scrim_lbl}"
            short = f"已启用 · {fit_lbl}" if raw_path else "已启用 · 待选图"
            return (detail, short)

        if sub_key == "box_border":
            bb = app_cfg["box_border"]
            st_lbl = _BORDER_STYLE_LABELS.get(bb["style"], bb["style"])
            if bb["style"] == "none":
                return ("无边框模式（保持极简通透）", "无边框")
            color_lbl = f"自定义 {bb['custom_color']}" if bb["color_mode"] == "custom" else "跟随主题"
            return (f"{st_lbl} · {bb['width']}px · {color_lbl}", f"{st_lbl} · {bb['width']}px")

        if sub_key == "box_color":
            pal = resolve_appearance_palette(norm)
            badge_note = "保留独立编号徽章色" if pal["preserve_box_badges"] else "统一徽章风格"
            return (f"{pal['label']} · {badge_note}", pal["label"])

        if sub_key == "box_motion":
            bm = app_cfg["box_motion"]
            if not bm["enabled"]:
                return ("已关闭全部收纳盒动效", "已关闭")
            sp_lbl = BOX_MOTION_SPEED_MAP.get(bm["speed"], {}).get("label", bm["speed"])
            active_parts = []
            if bm["fold_animation"]:
                active_parts.append("折叠")
            if bm["hover_feedback"]:
                active_parts.append("悬停")
            if bm["snap_animation"]:
                active_parts.append("吸附")
            parts_txt = " / ".join(active_parts) if active_parts else "无细分启用"
            return (f"已开启 · {sp_lbl}速度 · {parts_txt}", f"{sp_lbl} · {len(active_parts)}/3")

        return ("", "")

    def _refresh_appearance_summaries(self) -> None:
        norm = normalize_settings(self.draft)
        pal = resolve_appearance_palette(norm)
        bb = norm["appearance"]["box_border"]

        for skey in APPEARANCE_SUBSECTION_KEYS:
            detail, short = self._format_appearance_summary(skey)
            self._subnav_summaries[skey] = short
            if skey in self._summary_widgets:
                self._summary_widgets[skey]["label"].configure(text=detail)
                sw_cv = self._summary_widgets[skey]["swatch"]
                if sw_cv is not None:
                    self._draw_summary_swatch(sw_cv, skey, pal, bb)
        if self.stage_progress > 0.001:
            self._render_stage()

    def _draw_summary_swatch(
        self,
        canvas: tk.Canvas,
        sub_key: str,
        pal: dict[str, Any],
        box_border: dict[str, Any],
    ) -> None:
        canvas.delete("all")
        h = max(14, self._s(18))
        if sub_key == "box_color":
            x = self._s(2)
            box_sz = self._s(12)
            cy = h / 2.0
            if pal.get("preset") == "liquid_glass":
                # 液态玻璃迷你示意块：冷雾蓝渐变 + 左上菲涅尔亮边 + 右下回光
                canvas.create_rectangle(x, cy - box_sz / 2, x + box_sz * 2 + self._s(6), cy + box_sz / 2, fill="#d9eaf7", outline="#6e9dc0", width=1)
                canvas.create_line(x + 1, cy - box_sz / 2 + 1, x + box_sz * 2 + self._s(4), cy - box_sz / 2 + 1, fill="#ffffff", width=1.5)
                canvas.create_line(x + 1, cy - box_sz / 2 + 1, x + 1, cy + box_sz / 2 - 1, fill="#f5fbff", width=1.2)
                canvas.create_line(x + self._s(4), cy + box_sz / 2 - 2, x + box_sz * 2 + self._s(4), cy - box_sz / 2 + 2, fill="#eef7ff", width=1)
                x += box_sz * 2 + self._s(12)
                canvas.create_rectangle(x, cy - box_sz / 2, x + box_sz, cy + box_sz / 2, fill=pal["accent_color"], outline=LINE2, width=1)
                x += box_sz + self._s(6)
            else:
                swatches = (
                    (pal["card_bg"], "盒体"),
                    (pal["inbox_bg"], "待归位"),
                    (pal["accent_color"], "强调"),
                )
                for hex_col, _name in swatches:
                    canvas.create_rectangle(x, cy - box_sz / 2, x + box_sz, cy + box_sz / 2, fill=hex_col, outline=LINE2, width=1)
                    x += box_sz + self._s(6)
            # 独立编号徽章示意色点
            for bcol in ("#c6502f", "#4c7356", "#4f6488"):
                r = self._s(4)
                canvas.create_oval(x, cy - r, x + 2 * r, cy + r, fill=bcol, outline="")
                x += 2 * r + self._s(4)
        elif sub_key == "box_border":
            cy = h / 2.0
            x1 = self._s(2)
            x2 = self._s(110)
            style = box_border["style"]
            width = max(1, int(box_border["width"]))
            col = pal["border_color"]
            if style == "none":
                canvas.create_line(x1, cy, x2, cy, fill=LINE, width=1, dash=(3, 4))
            elif style == "dashed":
                canvas.create_line(x1, cy, x2, cy, fill=col, width=max(1.5, width * self.scale), dash=(6, 4))
            elif style == "double":
                gap = max(2, int(round((width + 1.5) * self.scale)))
                lw = max(1.0, min(2.0, width * 0.7) * self.scale)
                canvas.create_line(x1, cy - gap / 2, x2, cy - gap / 2, fill=col, width=lw)
                canvas.create_line(x1, cy + gap / 2, x2, cy + gap / 2, fill=col, width=lw)
            else:
                canvas.create_line(x1, cy, x2, cy, fill=col, width=max(1.5, width * self.scale))

    # ---------- 壁纸页操作与迷你预览 ----------

    def _pick_wallpaper_file(self) -> None:
        if self.file_picker is not None:
            chosen = self.file_picker()
        else:
            chosen = filedialog.askopenfilename(
                parent=self,
                title="选择桌面壁纸图片（仅用于面板预览）",
                filetypes=[
                    ("图片文件", "*.png *.jpg *.jpeg *.bmp *.webp *.gif"),
                    ("所有文件", "*.*"),
                ],
            )
        if chosen:
            self._string_vars["wallpaper.image_path"].set(str(chosen))

    def _clear_wallpaper_file(self) -> None:
        self._string_vars["wallpaper.image_path"].set("")
        if "wallpaper.image_path" in self._error_vars:
            self._error_vars["wallpaper.image_path"].set("")

    # ---------- Wallpaper Engine 壁纸库与播放控制 ----------

    def _reload_we_library(self, *, refresh_status: bool = False) -> None:
        lib = getattr(self.app, "wallpaper_library", None)
        if lib is not None:
            try:
                self._we_entries = lib.load()
            except Exception:
                self._we_entries = []
        else:
            self._we_entries = []

        if self._we_selected_id is None and self._we_entries:
            active_proj = str(self.draft["wallpaper"].get("active_project_json") or "").strip()
            matched = next((e for e in self._we_entries if e.project_json == active_proj), None)
            self._we_selected_id = (matched or self._we_entries[0]).id
        elif self._we_selected_id and not any(e.id == self._we_selected_id for e in self._we_entries):
            self._we_selected_id = self._we_entries[0].id if self._we_entries else None

        if refresh_status:
            self._refresh_we_engine_status()
        self._sync_we_control_labels()
        self._render_we_grid()

    def _refresh_we_engine_status(self) -> None:
        if self._we_status_var is None:
            return
        active_title = str(self.draft.get("wallpaper", {}).get("active_title") or "").strip()
        src_mode = str(self.draft.get("wallpaper", {}).get("source_mode") or "image")
        player = getattr(self.app, "box_we_player", None)
        if src_mode == "wallpaper_engine" and active_title:
            kind = "动态" if (player is not None and player.is_animated) else "静态"
            paused = " · 已暂停" if getattr(self.app, "_we_paused", False) else ""
            self._we_status_var.set(f"当前收纳盒壁纸：{active_title}（{kind}{paused}）· 不改动电脑壁纸")
        else:
            self._we_status_var.set("已就绪 · 导入的壁纸仅渲染在桌面收纳盒内，不改动电脑壁纸")

    def _sync_we_control_labels(self) -> None:
        paused = bool(getattr(self.app, "_we_paused", False))
        if hasattr(self, "we_pause_btn") and self.we_pause_btn is not None:
            try:
                self.we_pause_btn.configure(text=("恢复" if paused else "暂停"))
            except Exception:
                pass

    def _selected_we_entry(self) -> WallpaperEntry | None:
        if not self._we_selected_id:
            return None
        return next((e for e in self._we_entries if e.id == self._we_selected_id), None)

    def _filtered_we_entries(self) -> list[WallpaperEntry]:
        q = (self._we_search_var.get() if self._we_search_var is not None else "").strip().lower()
        ft = self._we_filter_type
        out: list[WallpaperEntry] = []
        for entry in self._we_entries:
            if ft == "imported":
                if entry.source != "imported":
                    continue
            elif ft == "video":
                if entry.wp_type not in ("video", "video_file"):
                    continue
            elif ft != "all" and entry.wp_type != ft:
                continue
            if q and q not in entry.title.lower() and q not in entry.type_label.lower():
                continue
            out.append(entry)
        return out

    def _on_we_filter_change(self, value: str) -> None:
        self._we_filter_type = value
        self._we_page = 0
        self._render_we_grid()

    def _on_we_search_change(self) -> None:
        self._we_page = 0
        self._render_we_grid()

    def _step_we_page(self, delta: int) -> None:
        filtered = self._filtered_we_entries()
        total_pages = max(1, (len(filtered) + self._we_page_size - 1) // self._we_page_size)
        self._we_page = max(0, min(total_pages - 1, self._we_page + delta))
        self._render_we_grid()

    def _select_we_entry(self, entry_id: str) -> None:
        self._we_selected_id = entry_id
        self.draft["wallpaper"]["source_mode"] = "wallpaper_engine"
        self._render_we_grid()
        self._render_wallpaper_preview()

    def _pick_we_exe(self) -> None:
        if self.exe_picker is not None:
            chosen = self.exe_picker()
        else:
            chosen = filedialog.askopenfilename(
                parent=self,
                title="选择 Wallpaper Engine 主程序（wallpaper64.exe）",
                filetypes=[("可执行程序", "*.exe"), ("所有文件", "*.*")],
            )
        if not chosen:
            return
        exe_str = str(chosen).strip()
        self.draft["wallpaper"]["engine_exe"] = exe_str
        self.original_data["wallpaper"]["engine_exe"] = exe_str
        try:
            updated = normalize_settings(self.app.settings)
            updated["wallpaper"]["engine_exe"] = exe_str
            self.app.settings = self.app.settings_store.save(updated)
            self.app.wallpaper_controller.set_custom_exe(exe_str)
        except Exception:
            pass
        if "wallpaper.engine_exe" in self._error_vars:
            self._error_vars["wallpaper.engine_exe"].set("")
        self._refresh_we_engine_status()
        self.status_var.set(f"已指定程序：{Path(exe_str).name}")
        self.status_label.configure(fg=GREEN)

    def _scan_we_library(self) -> None:
        if not hasattr(self.app, "scan_wallpaper_engine_library"):
            return
        entries, added = self.app.scan_wallpaper_engine_library()
        self._we_entries = entries
        self._we_page = 0
        self._reload_we_library(refresh_status=True)
        self._render_wallpaper_preview()
        self.status_var.set(f"扫描完成：共 {len(entries)} 个壁纸（新增 {added} 个）")
        self.status_label.configure(fg=GREEN)

    def _import_we_dir(self) -> None:
        if self.dir_picker is not None:
            chosen = self.dir_picker()
        else:
            chosen = filedialog.askdirectory(
                parent=self,
                title="选择 Wallpaper Engine 壁纸文件夹（支持单个或批量子目录）",
            )
        if not chosen:
            return
        self._finish_we_import(str(chosen))

    def _import_we_file(self) -> None:
        if self.we_file_picker is not None:
            chosen = self.we_file_picker()
        else:
            chosen = filedialog.askopenfilename(
                parent=self,
                title="导入 project.json、动图或图片作为收纳盒壁纸",
                filetypes=[
                    ("壁纸 / 动图 / 图片", "project.json *.gif *.png *.jpg *.jpeg *.webp *.bmp *.mp4 *.webm"),
                    ("所有文件", "*.*"),
                ],
            )
        if not chosen:
            return
        self._finish_we_import(str(chosen))

    def _finish_we_import(self, target_path: str) -> None:
        entries, added = self.app.import_wallpaper_engine_path(target_path)
        self._we_entries = entries
        if added > 0 and entries:
            self.draft["wallpaper"]["source_mode"] = "wallpaper_engine"
            # 选中刚导入的条目
            newest = max(entries, key=lambda e: e.added_at)
            self._we_selected_id = newest.id
            self._we_page = 0
            self.status_var.set(f"已导入 {added} 个壁纸，共 {len(entries)} 个")
            self.status_label.configure(fg=GREEN)
        elif entries and target_path:
            self.status_var.set("所选壁纸已在列表中或已更新信息")
            self.status_label.configure(fg=INK2)
        else:
            self.status_var.set("未在该路径下找到有效的 project.json 或视频文件")
            self.status_label.configure(fg=ACCENT_DARK)
        self._render_we_grid()
        self._render_wallpaper_preview()

    def _remove_we_entry(self, entry_id: str) -> None:
        ok = self.app.remove_wallpaper_engine_entry(entry_id)
        if ok:
            self._we_entries = [e for e in self._we_entries if e.id != entry_id]
            if self._we_selected_id == entry_id:
                self._we_selected_id = self._we_entries[0].id if self._we_entries else None
            self.status_var.set("已从壁纸库列表移除（磁盘原文件未删除）")
            self.status_label.configure(fg=INK2)
            self._render_we_grid()
            self._render_wallpaper_preview()

    def _run_selected_we_wallpaper(self) -> None:
        entry = self._selected_we_entry()
        if entry is not None:
            self._run_we_entry(entry)
            return
        active_proj = str(self.draft["wallpaper"].get("active_project_json") or "").strip()
        if active_proj:
            res = self.app.apply_wallpaper_engine_to_boxes(
                active_proj,
                title=str(self.draft["wallpaper"].get("active_title") or ""),
            )
            self._on_we_run_result(res, str(self.draft["wallpaper"].get("active_title") or "收纳盒壁纸"))
            return
        self.status_var.set("请先扫描或导入并选中一个壁纸")
        self.status_label.configure(fg=ACCENT_DARK)

    def _run_we_entry(self, entry: WallpaperEntry) -> None:
        self._we_selected_id = entry.id
        res = self.app.apply_wallpaper_engine_to_boxes(entry)
        self._on_we_run_result(res, entry.title)

    def _on_we_run_result(self, res: dict[str, Any], title: str) -> None:
        if res.get("ok"):
            for key in ("source_mode", "active_project_json", "active_title"):
                val = self.app.settings["wallpaper"].get(key)
                self.draft["wallpaper"][key] = val
                self.original_data["wallpaper"][key] = val
            self._sync_we_control_labels()
            self._refresh_we_engine_status()
            self._render_we_grid()
            self._render_wallpaper_preview()
            kind_note = "（动态）" if res.get("animated") else ""
            self.status_var.set(f"收纳盒已应用壁纸：{title}{kind_note}")
            self.status_label.configure(fg=GREEN)
        else:
            self.status_var.set(str(res.get("error") or "应用收纳盒壁纸失败"))
            self.status_label.configure(fg=ACCENT_DARK)

    def _toggle_we_pause(self) -> None:
        paused = bool(getattr(self.app, "_we_paused", False))
        self._we_control("play" if paused else "pause")

    def _we_control(self, action: str) -> None:
        res = self.app.control_wallpaper_engine(action)
        if res.get("ok"):
            if action in ("clear", "stop"):
                for key in ("source_mode", "active_project_json", "active_title"):
                    val = self.app.settings["wallpaper"].get(key)
                    self.draft["wallpaper"][key] = val
                    self.original_data["wallpaper"][key] = val
            self._sync_we_control_labels()
            self._refresh_we_engine_status()
            self._render_we_grid()
            self._render_wallpaper_preview()
            label_map = {
                "pause": "已暂停收纳盒动态壁纸",
                "play": "已恢复收纳盒动态壁纸",
                "clear": "已清除收纳盒壁纸，恢复默认样式",
                "stop": "已清除收纳盒壁纸，恢复默认样式",
            }
            self.status_var.set(label_map.get(action, "操作已生效"))
            self.status_label.configure(fg=GREEN)
        else:
            self.status_var.set(str(res.get("error") or "操作失败"))
            self.status_label.configure(fg=ACCENT_DARK)

    def _get_we_thumb_photo(self, entry: WallpaperEntry, tw: int, th: int) -> Any:
        if ImageTk is None or not entry.preview_path:
            return None
        key = (entry.preview_path, tw, th)
        if key in self._we_thumb_cache:
            return self._we_thumb_cache[key]
        img = load_preview_pil(entry.preview_path, tw, th)
        if img is None:
            return None
        try:
            photo = ImageTk.PhotoImage(img, master=self)
        except Exception:
            return None
        if len(self._we_thumb_cache) >= 96:
            self._we_thumb_cache.clear()
        self._we_thumb_cache[key] = photo
        return photo

    def _render_we_grid(self) -> None:
        grid = self._we_grid_frame
        if grid is None:
            return
        try:
            if not grid.winfo_exists():
                return
        except Exception:
            return
        for child in grid.winfo_children():
            child.destroy()
        self._we_thumb_photos = []

        filtered = self._filtered_we_entries()
        total = len(filtered)
        total_pages = max(1, (total + self._we_page_size - 1) // self._we_page_size)
        self._we_page = max(0, min(total_pages - 1, self._we_page))

        if self._we_count_var is not None:
            self._we_count_var.set(
                f"当前 {total} 个壁纸（库内共 {len(self._we_entries)} 个 · 移除仅删索引，不删原文件）"
            )
        if self._we_page_var is not None:
            self._we_page_var.set(f"第 {self._we_page + 1} / {total_pages} 页")
        if self._we_prev_btn is not None:
            self._we_prev_btn.configure(state=("normal" if self._we_page > 0 else "disabled"))
        if self._we_next_btn is not None:
            self._we_next_btn.configure(state=("normal" if self._we_page + 1 < total_pages else "disabled"))

        if not filtered:
            empty = tk.Frame(grid, bg=BG_SUBBAR, highlightthickness=1, highlightbackground=LINE, bd=0)
            empty.pack(fill="x", pady=self._s(4))
            tk.Label(
                empty,
                text="暂无匹配的壁纸",
                font=self.ui_fonts["row_title"],
                bg=BG_SUBBAR,
                fg=INK2,
            ).pack(pady=(self._s(16), self._s(3)))
            tk.Label(
                empty,
                text="点击上方「扫描 Steam 壁纸库」自动加载创意工坊，或点击「导入壁纸文件夹…」。",
                font=self.ui_fonts["row_desc"],
                bg=BG_SUBBAR,
                fg=INK3,
            ).pack(pady=(0, self._s(16)))
            return

        start = self._we_page * self._we_page_size
        page_items = filtered[start:start + self._we_page_size]
        active_proj = str(self.draft["wallpaper"].get("active_project_json") or "").strip()

        cols = 2
        grid.columnconfigure(0, weight=1, uniform="we_col")
        grid.columnconfigure(1, weight=1, uniform="we_col")
        thumb_w = max(self._s(120), int((self._content_w - self._s(110)) / 2) - self._s(14))
        thumb_h = max(self._s(68), int(round(thumb_w * 9 / 16)))

        for idx, entry in enumerate(page_items):
            r = idx // cols
            c = idx % cols
            is_selected = (entry.id == self._we_selected_id)
            is_active = bool(active_proj and entry.project_json == active_proj)
            border_col = ACCENT if (is_active or is_selected) else LINE
            border_w = 2 if is_active else 1

            card = tk.Frame(
                grid,
                bg=BG_CONTENT,
                highlightthickness=border_w,
                highlightbackground=border_col,
                bd=0,
            )
            card.grid(row=r, column=c, sticky="nsew", padx=(0 if c == 0 else self._s(5), self._s(5) if c == 0 else 0), pady=self._s(4))

            cv = tk.Canvas(card, width=thumb_w, height=thumb_h, bg=BG_SUBBAR, highlightthickness=0, bd=0, cursor="hand2")
            cv.pack(fill="x", padx=self._s(4), pady=(self._s(4), self._s(3)))
            photo = self._get_we_thumb_photo(entry, thumb_w, thumb_h)
            if photo is not None:
                self._we_thumb_photos.append(photo)
                cv.create_image(0, 0, image=photo, anchor="nw")
            else:
                cv.create_rectangle(0, 0, thumb_w, thumb_h, fill=BG_SUBBAR, outline="")
                cv.create_text(thumb_w / 2, thumb_h / 2, text=entry.type_label, font=self.ui_fonts["sub_meta"], fill=INK3)

            if is_active:
                tag = "使用中"
                tw = self.ui_fonts["sub_meta"].measure(tag)
                cv.create_rectangle(self._s(4), self._s(4), self._s(12) + tw, self._s(20), fill=ACCENT, outline="")
                cv.create_text(self._s(8) + tw / 2, self._s(12), text=tag, font=self.ui_fonts["sub_meta"], fill=WHITE_WARM)
            elif entry.is_probably_animated:
                tag = "动态"
                tw = self.ui_fonts["sub_meta"].measure(tag)
                cv.create_rectangle(self._s(4), self._s(4), self._s(12) + tw, self._s(20), fill=DARK, outline="")
                cv.create_text(self._s(8) + tw / 2, self._s(12), text=tag, font=self.ui_fonts["sub_meta"], fill=WHITE_WARM)

            cv.bind("<Button-1>", lambda _e, eid=entry.id: self._select_we_entry(eid))
            cv.bind("<Double-Button-1>", lambda _e, ent=entry: self._run_we_entry(ent))

            title_txt = entry.title if len(entry.title) <= 18 else (entry.title[:17] + "…")
            lbl = tk.Label(
                card,
                text=title_txt,
                font=self.ui_fonts["row_title"],
                bg=BG_CONTENT,
                fg=INK,
                anchor="w",
            )
            lbl.pack(fill="x", padx=self._s(6))
            lbl.bind("<Button-1>", lambda _e, eid=entry.id: self._select_we_entry(eid))
            lbl.bind("<Double-Button-1>", lambda _e, ent=entry: self._run_we_entry(ent))

            meta_row = tk.Frame(card, bg=BG_CONTENT)
            meta_row.pack(fill="x", padx=self._s(6), pady=(self._s(2), self._s(5)))
            tk.Label(
                meta_row,
                text=f"{entry.type_label} · {entry.source_label}",
                font=self.ui_fonts["sub_meta"],
                bg=BG_CONTENT,
                fg=INK3,
                anchor="w",
            ).pack(side="left", fill="x", expand=True)

            tk.Button(
                meta_row,
                text="移除",
                command=lambda eid=entry.id: self._remove_we_entry(eid),
                font=self.ui_fonts["sub_meta"],
                bg=BG_BTN_SEC,
                fg=INK2,
                activebackground=BG_BTN_SEC_HOVER,
                activeforeground=INK,
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=self._s(6),
                pady=self._s(1),
            ).pack(side="right", padx=(self._s(4), 0))
            tk.Button(
                meta_row,
                text="应用",
                command=lambda ent=entry: self._run_we_entry(ent),
                font=self.ui_fonts["sub_meta"],
                bg=ACCENT,
                fg=WHITE_WARM,
                activebackground=ACCENT_DARK,
                activeforeground=WHITE_WARM,
                relief="flat",
                bd=0,
                cursor="hand2",
                padx=self._s(7),
                pady=self._s(1),
            ).pack(side="right")

    def _build_wallpaper_preview_image(self, path_str: str, w: int, h: int, cfg: dict[str, Any]) -> Any:
        if Image is None or ImageTk is None or not path_str:
            return None
        p = Path(path_str)
        if not p.is_file():
            return None
        try:
            with Image.open(p) as raw_img:
                src = raw_img.convert("RGB")
                fit = cfg.get("fit_mode", "cover")
                if fit == "stretch":
                    canvas_img = src.resize((w, h), Image.LANCZOS)
                elif fit == "contain":
                    canvas_img = Image.new("RGB", (w, h), _hex_to_rgb(BG_SUBBAR))
                    sw, sh = src.size
                    ratio = min(w / max(1, sw), h / max(1, sh))
                    nw = max(1, int(round(sw * ratio)))
                    nh = max(1, int(round(sh * ratio)))
                    resized = src.resize((nw, nh), Image.LANCZOS)
                    canvas_img.paste(resized, ((w - nw) // 2, (h - nh) // 2))
                elif fit == "tile":
                    canvas_img = Image.new("RGB", (w, h), _hex_to_rgb(BG_SUBBAR))
                    sw, sh = src.size
                    th = max(24, min(h // 2, 56))
                    tw = max(24, int(round(sw * (th / max(1, sh)))))
                    tile = src.resize((tw, th), Image.LANCZOS)
                    for ty in range(0, h, th):
                        for tx in range(0, w, tw):
                            canvas_img.paste(tile, (tx, ty))
                else:  # cover
                    sw, sh = src.size
                    ratio = max(w / max(1, sw), h / max(1, sh))
                    nw = max(w, int(round(sw * ratio)))
                    nh = max(h, int(round(sh * ratio)))
                    resized = src.resize((nw, nh), Image.LANCZOS)
                    left = max(0, (nw - w) // 2)
                    top = max(0, (nh - h) // 2)
                    canvas_img = resized.crop((left, top, left + w, top + h))

                blur = cfg.get("blur_level", "none")
                if ImageFilter is not None:
                    if blur == "soft":
                        canvas_img = canvas_img.filter(ImageFilter.GaussianBlur(radius=2.0))
                    elif blur == "medium":
                        canvas_img = canvas_img.filter(ImageFilter.GaussianBlur(radius=4.5))

                dim = max(0, min(80, int(cfg.get("dim_percent", 0))))
                if dim > 0:
                    overlay = Image.new("RGB", (w, h), (22, 21, 18))
                    canvas_img = Image.blend(canvas_img, overlay, dim / 100.0)

                return ImageTk.PhotoImage(canvas_img, master=self)
        except Exception:
            return None

    def _render_wallpaper_preview(self) -> None:
        cv = self._wallpaper_preview_canvas
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
        except Exception:
            return
        cv.delete("all")
        self._wallpaper_preview_photo = None

        w = max(self._s(260), cv.winfo_width() if cv.winfo_width() > 20 else self._content_w - self._s(82))
        h = max(self._s(110), cv.winfo_height() if cv.winfo_height() > 20 else self._s(138))

        cfg = normalize_settings(self.draft)["wallpaper"]
        enabled = bool(cfg["enabled"])
        img_path = str(cfg.get("image_path") or "").strip()
        dim = int(cfg["dim_percent"])
        fit_lbl = _FIT_MODE_LABELS.get(cfg["fit_mode"], cfg["fit_mode"])
        blur_lbl = _BLUR_LABELS.get(cfg["blur_level"], cfg["blur_level"])
        source_mode = str(cfg.get("source_mode") or "image")

        photo = None
        we_entry = self._selected_we_entry() if source_mode == "wallpaper_engine" else None
        if we_entry is not None and we_entry.preview_path:
            we_pil = load_preview_pil(we_entry.preview_path, w, h)
            if we_pil is not None and ImageTk is not None:
                if ImageFilter is not None:
                    blur = cfg.get("blur_level", "none")
                    if blur == "soft":
                        we_pil = we_pil.filter(ImageFilter.GaussianBlur(radius=2.0))
                    elif blur == "medium":
                        we_pil = we_pil.filter(ImageFilter.GaussianBlur(radius=4.5))
                if dim > 0 and Image is not None:
                    we_pil = Image.blend(we_pil, Image.new("RGB", (w, h), (22, 21, 18)), dim / 100.0)
                try:
                    photo = ImageTk.PhotoImage(we_pil, master=self)
                except Exception:
                    photo = None
        elif enabled and img_path:
            photo = self._build_wallpaper_preview_image(img_path, w, h, cfg)

        if photo is not None:
            self._wallpaper_preview_photo = photo
            cv.create_image(0, 0, image=photo, anchor="nw")
        else:
            # 雅致宣纸山岚默认底图（按 dim_percent 模拟暗化）
            sky = _blend_hex("#1e1d18", "#efe7d7", (dim / 100.0) if enabled else 0.0)
            hill1 = _blend_hex("#1e1d18", "#d8cdb8", (dim / 100.0) if enabled else 0.0)
            hill2 = _blend_hex("#1e1d18", "#c4b69d", (dim / 100.0) if enabled else 0.0)
            sun = _blend_hex("#1e1d18", "#d98262", (dim / 100.0) if enabled else 0.0)
            cv.create_rectangle(0, 0, w, h, fill=sky, outline="")
            r = self._s(14)
            cv.create_oval(w * 0.78 - r, h * 0.28 - r, w * 0.78 + r, h * 0.28 + r, fill=sun, outline="")
            cv.create_polygon(0, h, w * 0.22, h * 0.52, w * 0.54, h * 0.76, w * 0.82, h * 0.44, w, h * 0.66, w, h, fill=hill1, outline="")
            cv.create_polygon(0, h, w * 0.14, h * 0.72, w * 0.44, h * 0.58, w * 0.72, h * 0.80, w, h * 0.62, w, h, fill=hill2, outline="")

        # 叠加两个微型桌面收纳盒示意 + 底部任务栏示意
        bx1, by1 = self._s(14), self._s(14)
        bw, bh = self._s(88), self._s(58)
        cv.create_polygon(*_rounded_points(bx1, by1, bx1 + bw, by1 + bh, self._s(8), steps=4), fill=BG_CONTENT, outline=LINE2, width=1)
        cv.create_rectangle(bx1 + self._s(8), by1 + self._s(8), bx1 + self._s(20), by1 + self._s(20), fill=ACCENT, outline="")
        cv.create_line(bx1 + self._s(25), by1 + self._s(14), bx1 + self._s(70), by1 + self._s(14), fill=INK2, width=max(1.5, 2 * self.scale))
        cv.create_rectangle(bx1 + self._s(10), by1 + self._s(28), bx1 + self._s(34), by1 + self._s(48), fill=BG_HOVER, outline="")
        cv.create_rectangle(bx1 + self._s(42), by1 + self._s(28), bx1 + self._s(66), by1 + self._s(48), fill=BG_HOVER, outline="")

        # 底部任务栏细条
        tb_h = self._s(14)
        cv.create_rectangle(0, h - tb_h, w, h, fill=DARK, outline="")

        # 右上角高对比状态徽标（DARK 底 + WHITE_WARM 字，对比度 14.36:1）
        if we_entry is not None:
            is_active_this = (str(cfg.get("active_project_json") or "") == we_entry.project_json)
            state_txt = "使用中" if is_active_this else "已选中"
            title_short = we_entry.title if len(we_entry.title) <= 14 else (we_entry.title[:13] + "…")
            kind_txt = f"{we_entry.type_label}·动态" if we_entry.is_probably_animated else we_entry.type_label
            tag_text = f"收纳盒 · {kind_txt} · {title_short}（{state_txt}）"
        elif enabled:
            tag_text = f"已启用 · {fit_lbl} · 暗化 {dim}% · {blur_lbl}"
            if img_path and photo is None:
                tag_text = "图片无法读取 · 回退默认预览"
        else:
            tag_text = "未启用 · 仅面板内预览"
        pad_x = self._s(10)
        pill_h = self._s(22)
        tw = self.ui_fonts["sub_meta"].measure(tag_text)
        px2 = w - self._s(10)
        px1 = max(self._s(10), px2 - tw - 2 * pad_x)
        py1 = self._s(10)
        cv.create_polygon(*_rounded_points(px1, py1, px2, py1 + pill_h, pill_h / 2.0, steps=4), fill=DARK, outline="")
        cv.create_text((px1 + px2) / 2.0, py1 + pill_h / 2.0, text=tag_text, font=self.ui_fonts["sub_meta"], fill=WHITE_WARM)

    # ---------- 音频条页操作与频谱缩略预览 ----------

    def _pick_audio_bar_swatch(self, hex_color: str) -> None:
        self._controls["audio_bar.color_mode"].set_value("custom", notify=True)
        self._string_vars["audio_bar.custom_color"].set(hex_color)

    def _resolve_audio_bar_color(self, cfg: dict[str, Any]) -> str:
        mode = cfg.get("color_mode", "cinnabar")
        if mode == "custom":
            raw = str(self.draft["audio_bar"].get("custom_color") or "")
            return normalize_hex_color(raw, ACCENT)
        return AUDIO_BAR_COLOR_PRESETS.get(mode, AUDIO_BAR_COLOR_PRESETS["cinnabar"])["color"]

    def _refresh_audio_bar_swatch(self) -> None:
        cv = self._audio_bar_swatch_canvas
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
        except Exception:
            return
        raw = str(self.draft["audio_bar"].get("custom_color") or "").strip()
        col = raw if is_valid_hex_color(raw) else BG_HOVER
        cv.delete("all")
        w = int(cv.cget("width"))
        h = int(cv.cget("height"))
        cv.create_rectangle(2, 2, w - 2, h - 2, fill=col, outline="")

    def _stop_audio_bar_anim(self) -> None:
        if self._audio_bar_anim_after is not None:
            try:
                self.after_cancel(self._audio_bar_anim_after)
            except Exception:
                pass
            self._audio_bar_anim_after = None
        self._audio_bar_playing = False
        if self._audio_bar_play_btn is not None:
            try:
                if self._audio_bar_play_btn.winfo_exists():
                    self._audio_bar_play_btn.configure(text="试播律动")
            except Exception:
                pass

    def _toggle_audio_bar_preview_anim(self) -> None:
        if self._audio_bar_playing:
            self._stop_audio_bar_anim()
            return
        self._audio_bar_playing = True
        if self._audio_bar_play_btn is not None:
            self._audio_bar_play_btn.configure(text="暂停试播")
        self._tick_audio_bar_anim()

    def _tick_audio_bar_anim(self) -> None:
        self._audio_bar_anim_after = None
        if self._closed or not self._audio_bar_playing or self.active_section != "audio_bar":
            self._stop_audio_bar_anim()
            return
        self._audio_bar_phase += 0.35
        self._render_audio_bar_preview()
        self._audio_bar_anim_after = self.after(90, self._tick_audio_bar_anim)

    def _render_audio_bar_preview(self) -> None:
        cv = self._audio_bar_canvas
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
        except Exception:
            return
        cv.delete("all")

        w = max(self._s(260), cv.winfo_width() if cv.winfo_width() > 20 else self._content_w - self._s(82))
        h = max(self._s(100), cv.winfo_height() if cv.winfo_height() > 20 else self._s(122))

        cfg = normalize_settings(self.draft)["audio_bar"]
        enabled = bool(cfg["enabled"])
        style = cfg["style"]
        pos = cfg["position"]
        bar_count = int(cfg["bar_count"])
        height_px = int(cfg["height_px"])
        sensitivity = int(cfg["sensitivity"])
        opacity = int(cfg["opacity_percent"]) / 100.0

        stage_bg = BG_SUBBAR
        cv.create_rectangle(0, 0, w, h, fill=stage_bg, outline="")

        base_col = self._resolve_audio_bar_color(cfg) if enabled else "#9b9384"
        draw_col = _blend_hex(base_col, stage_bg, opacity if enabled else 0.55)
        soft_col = _blend_hex(base_col, stage_bg, (opacity * 0.32) if enabled else 0.18)

        # 生成自然律动包络
        n = max(10, min(48, int(round(bar_count * 0.75))))
        sens_k = 0.45 + 0.55 * ((sensitivity - 20) / 80.0)
        amp_k = 0.24 + 0.58 * ((height_px - 24) / 116.0)
        samples: list[float] = []
        for i in range(n):
            t = i / max(1, n - 1)
            envelope = math.sin(math.pi * t) ** 0.75
            wave = (
                0.52
                + 0.30 * math.sin(t * 7.2 + self._audio_bar_phase)
                + 0.18 * math.cos(t * 15.0 - self._audio_bar_phase * 1.4)
            )
            val = max(0.10, min(1.0, envelope * wave * sens_k))
            samples.append(val)

        pad = self._s(14)
        horizontal = pos in ("bottom", "top")
        if horizontal:
            span = max(40, w - 2 * pad)
            max_len = max(self._s(16), int((h - 2 * pad) * amp_k))
            step = span / n
            bw = max(2.0, min(step * 0.62, self._s(8)))
            base_y = (h - pad) if pos == "bottom" else pad
            direction = -1.0 if pos == "bottom" else 1.0

            if style == "wave":
                pts: list[float] = [pad, base_y]
                line_pts: list[float] = []
                for i, v in enumerate(samples):
                    x = pad + (i + 0.5) * step
                    y = base_y + direction * (v * max_len)
                    pts.extend((x, y))
                    line_pts.extend((x, y))
                pts.extend((pad + span, base_y))
                cv.create_polygon(*pts, fill=soft_col, outline="")
                cv.create_line(*line_pts, fill=draw_col, width=max(1.8, 2.2 * self.scale), smooth=True, capstyle="round")
            elif style == "dots":
                dot_s = max(2.5, min(bw, self._s(4.5)))
                dot_gap = dot_s + self._s(2.5)
                for i, v in enumerate(samples):
                    cx = pad + (i + 0.5) * step
                    total_l = v * max_len
                    cnt = max(1, int(total_l // dot_gap))
                    for d in range(cnt):
                        cy = base_y + direction * (d * dot_gap + dot_s / 2.0)
                        cv.create_rectangle(
                            cx - dot_s / 2.0, cy - dot_s / 2.0,
                            cx + dot_s / 2.0, cy + dot_s / 2.0,
                            fill=draw_col, outline="",
                        )
            else:
                for i, v in enumerate(samples):
                    cx = pad + (i + 0.5) * step
                    y2 = base_y + direction * (v * max_len)
                    cv.create_line(cx, base_y, cx, y2, fill=draw_col, width=bw, capstyle="round")
        else:
            span = max(36, h - 2 * pad)
            max_len = max(self._s(18), int((w - 2 * pad) * 0.42 * amp_k))
            step = span / n
            bw = max(2.0, min(step * 0.62, self._s(6)))
            base_x = pad if pos == "left" else (w - pad)
            direction = 1.0 if pos == "left" else -1.0

            if style == "wave":
                pts = [base_x, pad]
                line_pts = []
                for i, v in enumerate(samples):
                    y = pad + (i + 0.5) * step
                    x = base_x + direction * (v * max_len)
                    pts.extend((x, y))
                    line_pts.extend((x, y))
                pts.extend((base_x, pad + span))
                cv.create_polygon(*pts, fill=soft_col, outline="")
                cv.create_line(*line_pts, fill=draw_col, width=max(1.8, 2.2 * self.scale), smooth=True, capstyle="round")
            elif style == "dots":
                dot_s = max(2.5, min(bw, self._s(4.0)))
                dot_gap = dot_s + self._s(2.5)
                for i, v in enumerate(samples):
                    cy = pad + (i + 0.5) * step
                    cnt = max(1, int((v * max_len) // dot_gap))
                    for d in range(cnt):
                        cx = base_x + direction * (d * dot_gap + dot_s / 2.0)
                        cv.create_rectangle(
                            cx - dot_s / 2.0, cy - dot_s / 2.0,
                            cx + dot_s / 2.0, cy + dot_s / 2.0,
                            fill=draw_col, outline="",
                        )
            else:
                for i, v in enumerate(samples):
                    cy = pad + (i + 0.5) * step
                    x2 = base_x + direction * (v * max_len)
                    cv.create_line(base_x, cy, x2, cy, fill=draw_col, width=bw, capstyle="round")

        # 角落高对比状态胶囊
        pos_map = {"bottom": "底部", "top": "顶部", "left": "左侧", "right": "右侧"}
        style_map = {"bars": "柱状", "wave": "波浪", "dots": "点阵"}
        badge = (
            f"已启用 · {style_map.get(style, style)} · {pos_map.get(pos, pos)} · {bar_count} 根"
            if enabled
            else "未启用 · 调整参数可实时预览形态"
        )
        tw = self.ui_fonts["sub_meta"].measure(badge)
        px1 = self._s(10)
        py1 = self._s(8) if pos != "top" else (h - self._s(30))
        px2 = min(w - self._s(10), px1 + tw + self._s(18))
        py2 = py1 + self._s(21)
        cv.create_polygon(*_rounded_points(px1, py1, px2, py2, (py2 - py1) / 2.0, steps=4), fill=DARK, outline="")
        cv.create_text((px1 + px2) / 2.0, (py1 + py2) / 2.0, text=badge, font=self.ui_fonts["sub_meta"], fill=WHITE_WARM)

    # ---------- 导航与状态同步 ----------

    def _on_nav_click(self, key: str) -> None:
        if key == "appearance" and self.active_section == "appearance":
            self.toggle_appearance_subbar()
            return
        self.select_section(key, animate_subbar=True, expand_appearance=(key == "appearance"))

    def select_section(
        self,
        key: str,
        *,
        animate_subbar: bool = True,
        expand_appearance: bool = True,
    ) -> None:
        if key not in self._page_frames:
            return
        prev = self.active_section
        self.active_section = key
        sec = next(s for s in SETTINGS_SECTIONS if s["key"] == key)
        self.header_kicker.configure(text=sec["kicker"])
        self.header_title.configure(text=sec["label"])
        self.header_sub.configure(text=sec["subtitle"])

        if prev == "audio_bar" and key != "audio_bar":
            self._stop_audio_bar_anim()

        for k, frame in self._page_frames.items():
            if k == key:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()

        if key == "appearance":
            if expand_appearance:
                self.set_subbar_expanded(True, animate=animate_subbar)
        else:
            if self.active_sub_popup is not None:
                self.close_appearance_popup()
            self.set_subbar_expanded(False, animate=animate_subbar)

        self._refresh_nav_styles(hover_key=self._nav_hover_key)
        self._ensure_nav_visible(key)
        self.scroll_canvas.yview_moveto(0.0)
        self.update_idletasks()
        self._on_pages_configure()

        if key == "wallpaper":
            self._reload_we_library(refresh_status=True)
            self._render_wallpaper_preview()
        elif key == "audio_bar":
            self._render_audio_bar_preview()

    def _refresh_nav_styles(self, hover_key: str | None = None) -> None:
        for key, item in self._nav_items.items():
            active = key == self.active_section
            hovered = (not active) and (key == hover_key)
            bg = BG_ACTIVE if active else (BG_HOVER if hovered else BG_SIDEBAR)
            fg = INK if active else INK2
            icon_color = ACCENT_DARK if active else (INK if hovered else INK2)
            ind_bg = ACCENT if active else bg
            item["row"].configure(bg=bg, highlightbackground=bg)
            item["indicator"].configure(bg=ind_bg)
            item["icon"].configure(bg=bg)
            item["label"].configure(
                bg=bg,
                fg=fg,
                font=(self.ui_fonts["nav_active"] if active else self.ui_fonts["nav"]),
            )
            item["shortcut"].configure(bg=bg, fg=(ACCENT_DARK if active else INK3))
            _draw_nav_icon(item["icon"], key, item["icon_size"], icon_color, self.scale, bg=bg)
            if item["chevron"] is not None:
                item["chevron"].configure(bg=bg)
                direction = "left" if (active and self.subbar_expanded) else "right"
                _draw_chevron(item["chevron"], item["chevron_size"], direction, icon_color, self.scale)

    def _refresh_subnav_styles(self, hover_key: str | None = None) -> None:
        if self.stage_progress > 0.001:
            self._render_stage()

    def _on_nav_hover(self, key: str, entering: bool) -> None:
        self._nav_hover_key = key if entering else None
        self._refresh_nav_styles(hover_key=self._nav_hover_key)

    def _update_field(self, section: str, field: str, value: Any) -> None:
        self.draft[section][field] = value
        if section == "general" and field == "launch_at_startup" and not self._syncing_controls:
            self._apply_launch_at_startup_immediately(bool(value))
            return
        self._sync_dirty_status()
        if section == "wallpaper":
            self._render_wallpaper_preview()
        elif section == "audio_bar":
            if field == "custom_color":
                self._refresh_audio_bar_swatch()
            self._render_audio_bar_preview()

    def _apply_launch_at_startup_immediately(self, want: bool) -> None:
        """拨动「开机自动启动」开关时立即写入/删除注册表并同步落盘（不影响其他页草稿）。"""
        mgr = getattr(self.app, "startup_manager", None)
        if mgr is not None:
            res = mgr.set_enabled(want)
            if not res.get("ok"):
                actual = bool(mgr.is_enabled())
                self.draft["general"]["launch_at_startup"] = actual
                self.original_data["general"]["launch_at_startup"] = actual
                self.app.settings["general"]["launch_at_startup"] = actual
                ctrl = self._controls.get("general.launch_at_startup")
                if ctrl is not None:
                    self._syncing_controls = True
                    try:
                        ctrl.set_value(actual, notify=False)
                    finally:
                        self._syncing_controls = False
                core = getattr(self.app, "core", None)
                if core is not None and hasattr(core, "log_error"):
                    try:
                        core.log_error(f"即时更新开机自动启动失败：{res.get('error')}")
                    except Exception:
                        pass
                self._sync_dirty_status()
                self.status_var.set("开机自动启动更新失败，请查看 data\\error.log")
                self.status_label.configure(fg=ACCENT_DARK)
                return

        self.draft["general"]["launch_at_startup"] = want
        self.original_data["general"]["launch_at_startup"] = want
        committed = copy.deepcopy(self.app.settings)
        committed.setdefault("general", {})["launch_at_startup"] = want
        store = getattr(self.app, "settings_store", None)
        if store is not None:
            try:
                committed = store.save(committed)
            except Exception:
                pass
        self.app.settings = committed
        self._sync_dirty_status()
        if want:
            msg = "已开启开机自动启动（已写入注册表）"
        else:
            msg = "已关闭开机自动启动（已删除注册表启动项）"
        if self._dirty:
            msg += "，另有未保存更改"
            self.status_label.configure(fg=ACCENT_DARK)
        else:
            self.status_label.configure(fg=GREEN)
        self.status_var.set(msg)

    def _sync_dirty_status(self) -> None:
        normalized_draft = normalize_settings(self.draft)
        self._dirty = normalized_draft != self.original_data
        if self._dirty:
            self.status_var.set("有未保存的更改")
            self.status_label.configure(fg=ACCENT_DARK)
        else:
            self.status_var.set("所有更改已保存")
            self.status_label.configure(fg=GREEN)

    def sync_external_startup_state(self, enabled: bool) -> None:
        """当外部（如任务管理器）变更系统启动状态且用户未手动改动草稿时，刷新弹窗显示。"""
        val = bool(enabled)
        prev_orig = bool(self.original_data["general"].get("launch_at_startup", False))
        prev_draft = bool(self.draft["general"].get("launch_at_startup", False))
        self.original_data["general"]["launch_at_startup"] = val
        if prev_draft == prev_orig:
            self.draft["general"]["launch_at_startup"] = val
            ctrl = self._controls.get("general.launch_at_startup")
            if ctrl is not None:
                self._syncing_controls = True
                try:
                    ctrl.set_value(val, notify=False)
                finally:
                    self._syncing_controls = False
        self._sync_dirty_status()

    def _apply_draft_to_controls(self) -> None:
        self._syncing_controls = True
        try:
            for key, ctrl in self._controls.items():
                sec, field = key.split(".", 1)
                ctrl.set_value(self.draft[sec][field], notify=False)
            for key, var in self._string_vars.items():
                sec, field = key.split(".", 1)
                var.set(str(self.draft[sec][field]))
            for err_var in self._error_vars.values():
                err_var.set("")
        finally:
            self._syncing_controls = False
        self._refresh_appearance_summaries()
        self._refresh_audio_bar_swatch()
        self._render_wallpaper_preview()
        self._render_audio_bar_preview()

    def _reset_defaults(self) -> None:
        self.draft = default_settings()
        self._apply_draft_to_controls()
        self._sync_dirty_status()
        if not self._dirty:
            self.status_var.set("当前已是默认设置")
            self.status_label.configure(fg=INK2)
        else:
            self.status_var.set("已恢复默认草稿，点击「保存设置」生效")
            self.status_label.configure(fg=ACCENT_DARK)

    def _save(self) -> bool:
        for err_var in self._error_vars.values():
            err_var.set("")
        # 先校验原始草稿（避免 normalize 把非法 HEX 静默吞掉）
        ok, errors = validate_settings(self.draft)
        if not ok:
            first_key = next(iter(errors))
            for k, msg in errors.items():
                if k in self._error_vars:
                    self._error_vars[k].set(msg)
            sec = first_key.split(".", 1)[0]
            if sec in self._page_frames:
                self.select_section(sec)
            self.status_var.set(errors[first_key])
            self.status_label.configure(fg=ACCENT_DARK)
            if first_key in self._entry_widgets:
                self._entry_widgets[first_key].focus_set()
            return False

        candidate = normalize_settings(self.draft)
        self.app.apply_settings(candidate, persist=True, notify=True)
        applied = normalize_settings(self.app.settings)
        self.original_data = copy.deepcopy(applied)
        self.draft = copy.deepcopy(applied)
        self._dirty = False
        self._close()
        return True

    def _bind_shortcuts(self) -> None:
        self.bind("<Escape>", lambda _e: self._close())
        self.bind("<Control-s>", lambda _e: (self._save(), "break")[1])
        self.bind("<Control-S>", lambda _e: (self._save(), "break")[1])
        for idx, key in enumerate(SECTION_KEYS):
            digit = "0" if idx == 9 else str(idx + 1)
            self.bind(f"<Alt-Key-{digit}>", lambda _e, k=key: (self.select_section(k), "break")[1])
        self.bind("<Up>", lambda e: self._step_section(-1, e))
        self.bind("<Down>", lambda e: self._step_section(1, e))

    def _step_section(self, delta: int, event) -> str | None:
        if isinstance(event.widget, tk.Entry):
            return None
        idx = SECTION_KEYS.index(self.active_section)
        nxt = SECTION_KEYS[(idx + delta) % len(SECTION_KEYS)]
        self.select_section(nxt)
        nav_rows = {item["row"] for item in self._nav_items.values()}
        if event.widget in nav_rows:
            self._nav_items[nxt]["row"].focus_set()
        return "break"

    def _present(self) -> None:
        self.update_idletasks()
        x = self.app.wx + max(0, (self.app.Wp - self.win_w) // 2)
        y = self.app.wy + max(0, (self.app.Hp - self.win_h) // 2)
        self.geometry(f"{self.win_w}x{self.win_h}+{int(x)}+{int(y)}")
        self.deiconify()
        self.lift()
        try:
            self.attributes("-topmost", True)
            self.focus_force()
        except Exception:
            pass

    def _close(self, *, trigger_morph: bool = True) -> None:
        if self._closed:
            return
        self._closed = True
        morph_cb = self._on_close_morph if trigger_morph else None
        morph_geom = None
        if morph_cb is not None:
            try:
                if self.winfo_viewable():
                    morph_geom = {
                        "x": float(self.winfo_rootx()),
                        "y": float(self.winfo_rooty()),
                        "w": float(max(self.win_w, self.winfo_width())),
                        "h": float(max(self.win_h, self.winfo_height())),
                        "scale": float(self.scale),
                    }
            except Exception:
                morph_geom = None
        self._cancel_subbar_anim()
        self._stop_audio_bar_anim()
        self.close_appearance_popup()
        try:
            self.unbind("<MouseWheel>")
        except Exception:
            pass
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.app._clear_modal(self)
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        if morph_cb is not None and morph_geom is not None:
            try:
                morph_cb(morph_geom)
            except Exception:
                pass
