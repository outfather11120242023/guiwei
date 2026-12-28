# -*- coding: utf-8 -*-
"""归位 ·《星月夜》昼夜双模式 3D 倾斜与流光动效设置面板（正式集成模块）。

特性：
1. 启动 & 展开动效：金星珠绽放星云旋涡核心 -> 流云画卷向右波浪舒展 -> 控件柔光淡入（~780ms）；
2. 最小化动效：3D 彗星丝绸斜切卷收 -> 桌面悬浮发光旋转金星珠（背景 Alpha=0 穿透桌面，可拖拽/单击再绽放/右键关闭）；
3. 标题栏昼夜切换：420ms 无缝交叉溶变 + 金紫涟漪扫过，并即时持久化 general.settings_ui_theme；
4. 阻尼弹性 ±8.5° 指尖 3D 倾斜 + 6/4.5 真 3D 双平面微视差 + 反向贴板投影 + 18 颗呼吸星尘 + 4 层油画流光羽浪；
5. 新月金色旋涡光环沿弧滑行 + 3x 超采样贝塞尔叶形玻璃开关平滑滑动 + 切页柔和淡入；
6. 同线程 Tk `after` 非阻塞帧循环驱动，完整对接正式 10 项设置读写与剪切板清空。
"""

from __future__ import annotations

from collections import deque
import colorsys
import copy
import ctypes
from ctypes import wintypes as wt
import json
import math
from pathlib import Path
import random
import sys
import time
import tkinter as tk
from tkinter import filedialog
from typing import Any, Callable
import weakref

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

try:
    import numpy as np
except Exception:
    np = None  # type: ignore[assignment]

from desktop_pet import PET_STYLE_ORDER, get_pet_style_meta, render_pet_frame_rgba
from flow_glow import build_flow_strip, build_starry_flow_paths, draw_flow_paths_cpu
from settings_store import (
    BOX_STYLE_OPTIONS,
    SETTINGS_SECTIONS,
    THEME_PRESETS,
    default_settings,
    normalize_settings,
    validate_settings,
)

try:
    from starry_gl_compositor import OpenGLHardwareCompositor
except Exception:
    OpenGLHardwareCompositor = None  # type: ignore[assignment]


def _resolve_asset_path(filename: str) -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / "assets" / filename
        if p.is_file():
            return p
    return Path(__file__).resolve().parent / "assets" / filename


ART_W = 1080
CANVAS_W = 1220
CANVAS_H = 580
PIVOT_X = 610.0
PIVOT_Y = 290.0
MAX_TILT_DEG = 8.5
PERSP_FOCAL_RATIO = 2.25
UI_FLOAT_Z = -44.0
PARALLAX_X = 6.0
PARALLAX_Y = 4.5
ORB_DEFAULT_X = 860.0
ORB_DEFAULT_Y = 108.0
SWIRL_CENTER_X = 310.0
SWIRL_CENTER_Y = 278.0

ARC_SLOTS = (
    (112.0, 112.0),
    (84.0, 174.0),
    (69.0, 245.0),
    (69.0, 322.0),
    (84.0, 393.0),
    (114.0, 456.0),
)


# ---------------- 缓动函数与 3D 单应变换 ----------------

def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def _ease_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _ease_out_back(t: float) -> float:
    t = _clamp01(t)
    c1 = 1.15
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def _solve_homography(src: list[tuple[float, float]], dst: list[tuple[float, float]]) -> tuple[float, ...]:
    """根据 4 对点求解 Pillow PERSP 所需 8 系数（dst -> src）。"""
    matrix: list[list[float]] = []
    rhs: list[float] = []
    for (sx, sy), (dx, dy) in zip(src, dst):
        matrix.append([dx, dy, 1.0, 0.0, 0.0, 0.0, -sx * dx, -sx * dy])
        rhs.append(sx)
        matrix.append([0.0, 0.0, 0.0, dx, dy, 1.0, -sy * dx, -sy * dy])
        rhs.append(sy)

    n = 8
    aug = [matrix[i] + [rhs[i]] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        if abs(div) < 1e-12:
            return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
        for j in range(col, n + 1):
            aug[col][j] /= div
        for r in range(n):
            if r != col and abs(aug[r][col]) > 1e-12:
                factor = aug[r][col]
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]
    return tuple(aug[i][n] for i in range(n))


def project_corners_3d(
    w: float,
    h: float,
    rx_deg: float,
    ry_deg: float,
    cx: float | None = None,
    cy: float | None = None,
    z_offset: float = 0.0,
) -> list[tuple[float, float]]:
    if cx is None:
        cx = w * 0.5
    if cy is None:
        cy = h * 0.5
    focal = w * PERSP_FOCAL_RATIO
    rx = math.radians(rx_deg)
    ry = math.radians(ry_deg)
    cos_x, sin_x = math.cos(rx), math.sin(rx)
    cos_y, sin_y = math.cos(ry), math.sin(ry)

    out: list[tuple[float, float]] = []
    for px, py in ((0.0, 0.0), (w, 0.0), (w, h), (0.0, h)):
        x0 = px - cx
        y0 = py - cy
        y1 = y0 * cos_x + z_offset * sin_x
        z1 = -y0 * sin_x + z_offset * cos_x
        x2 = x0 * cos_y + z1 * sin_y
        z2 = -x0 * sin_y + z1 * cos_y
        denom = max(focal * 0.35, focal + z2)
        sc = focal / denom
        out.append((cx + x2 * sc, cy + y1 * sc))
    return out


def compute_tilt_coeffs(
    w: float,
    h: float,
    rx_deg: float,
    ry_deg: float,
    z_offset: float = 0.0,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    src = [(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))]
    dst = project_corners_3d(float(w), float(h), rx_deg, ry_deg, z_offset=z_offset)
    return _solve_homography(src, dst), _solve_homography(dst, src)


def apply_homography(coeffs: tuple[float, ...], x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f, g, h = coeffs
    den = g * x + h * y + 1.0
    if abs(den) < 1e-8:
        return x, y
    return (a * x + b * y + c) / den, (d * x + e * y + f) / den


def _cubic_bezier(p0, p1, p2, p3, steps: int) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        x = (mt ** 3) * p0[0] + 3 * (mt ** 2) * t * p1[0] + 3 * mt * (t ** 2) * p2[0] + (t ** 3) * p3[0]
        y = (mt ** 3) * p0[1] + 3 * (mt ** 2) * t * p1[1] + 3 * mt * (t ** 2) * p2[1] + (t ** 3) * p3[1]
        pts.append((x, y))
    return pts


def _load_font(size_px: int, *, bold: bool = False, serif: bool = False, italic: bool = False) -> ImageFont.FreeTypeFont:
    win_fonts = Path(r"C:\Windows\Fonts")
    if italic:
        candidates = ["georgiai.ttf", "palai.ttf", "timesi.ttf", "msyh.ttc"]
    elif serif:
        candidates = ["STKAITI.TTF", "simkai.ttf", "STZHONGS.TTF", "SIMSUN.TTC", "msyh.ttc"]
    elif bold:
        candidates = ["msyhbd.ttc", "msyh.ttc", "segoeuib.ttf", "simhei.ttf"]
    else:
        candidates = ["msyh.ttc", "Deng.ttf", "segoeui.ttf", "simsun.ttc"]
    for name in candidates:
        fp = win_fonts / name
        if fp.is_file():
            try:
                return ImageFont.truetype(str(fp), max(10, int(round(size_px))))
            except Exception:
                pass
    return ImageFont.load_default()


# ---------------- 矢量图标 ----------------

def _draw_nav_vector_icon(draw: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, r: float, color: tuple[int, int, int, int], lw: int) -> None:
    u = r / 10.0
    if kind == "appearance":
        g = 3.2 * u
        rad = max(1, int(round(1.2 * u)))
        for ox in (-g, g):
            for oy in (-g, g):
                draw.rounded_rectangle([cx + ox - 2.3 * u, cy + oy - 2.3 * u, cx + ox + 2.3 * u, cy + oy + 2.3 * u], radius=rad, outline=color, width=lw)
    elif kind == "wallpaper":
        draw.rounded_rectangle([cx - 7 * u, cy - 5.5 * u, cx + 7 * u, cy + 5.5 * u], radius=max(2, int(round(2 * u))), outline=color, width=lw)
        draw.ellipse([cx + 1.8 * u, cy - 3.6 * u, cx + 4.4 * u, cy - 1.0 * u], fill=color)
        draw.line([(cx - 5.5 * u, cy + 4 * u), (cx - 1.5 * u, cy - 0.5 * u), (cx + 1.5 * u, cy + 2.2 * u), (cx + 5.5 * u, cy + 3.8 * u)], fill=color, width=lw)
    elif kind == "pet":
        pts = [
            (cx - 5.8 * u, cy - 1.5 * u), (cx - 5.4 * u, cy - 6.6 * u), (cx - 1.8 * u, cy - 3.4 * u),
            (cx + 1.8 * u, cy - 3.4 * u), (cx + 5.4 * u, cy - 6.6 * u), (cx + 5.8 * u, cy - 1.5 * u),
            (cx + 6.4 * u, cy + 2.6 * u), (cx + 3.6 * u, cy + 5.6 * u), (cx - 3.6 * u, cy + 5.6 * u),
            (cx - 6.4 * u, cy + 2.6 * u), (cx - 5.8 * u, cy - 1.5 * u),
        ]
        draw.line(pts, fill=color, width=lw, joint="curve")
        er = max(1.2, 1.1 * u)
        draw.ellipse([cx - 2.6 * u - er, cy + 0.2 * u - er, cx - 2.6 * u + er, cy + 0.2 * u + er], fill=color)
        draw.ellipse([cx + 2.6 * u - er, cy + 0.2 * u - er, cx + 2.6 * u + er, cy + 0.2 * u + er], fill=color)
    elif kind == "audio":
        draw.polygon([(cx - 6 * u, cy - 2.5 * u), (cx - 2.5 * u, cy - 2.5 * u), (cx + 1.8 * u, cy - 6 * u), (cx + 1.8 * u, cy + 6 * u), (cx - 2.5 * u, cy + 2.5 * u), (cx - 6 * u, cy + 2.5 * u)], outline=color, width=lw)
        draw.arc([cx + 1.5 * u, cy - 4.2 * u, cx + 6.2 * u, cy + 4.2 * u], start=-55, end=55, fill=color, width=lw)
    elif kind == "audio_bar":
        for bx, bh in ((-5.4, 3.2), (-1.8, 6.2), (1.8, 4.4), (5.4, 5.5)):
            draw.line([(cx + bx * u, cy + 5.5 * u), (cx + bx * u, cy + 5.5 * u - bh * 1.7 * u)], fill=color, width=max(lw, int(round(2.1 * u))))
    elif kind == "interaction":
        draw.polygon([(cx - 4.5 * u, cy - 6 * u), (cx - 4.5 * u, cy + 5.5 * u), (cx - 1.2 * u, cy + 2.8 * u), (cx + 1.8 * u, cy + 6.6 * u), (cx + 3.6 * u, cy + 5.4 * u), (cx + 0.8 * u, cy + 1.6 * u), (cx + 5 * u, cy + 1.2 * u)], outline=color, width=lw)
    elif kind == "ai":
        pts = [(cx, cy - 7 * u), (cx + 2 * u, cy - 2 * u), (cx + 7 * u, cy), (cx + 2 * u, cy + 2 * u), (cx, cy + 7 * u), (cx - 2 * u, cy + 2 * u), (cx - 7 * u, cy), (cx - 2 * u, cy - 2 * u), (cx, cy - 7 * u)]
        draw.line(pts, fill=color, width=lw, joint="curve")
    elif kind == "popup":
        draw.rounded_rectangle([cx - 6.8 * u, cy - 5.2 * u, cx + 6.8 * u, cy + 5.2 * u], radius=max(2, int(round(2 * u))), outline=color, width=lw)
        draw.line([(cx - 6.4 * u, cy - 1.8 * u), (cx + 6.4 * u, cy - 1.8 * u)], fill=color, width=lw)
    elif kind == "clipboard":
        draw.rounded_rectangle([cx - 5.2 * u, cy - 4.8 * u, cx + 5.2 * u, cy + 6.6 * u], radius=max(2, int(round(1.8 * u))), outline=color, width=lw)
        draw.rounded_rectangle([cx - 2.8 * u, cy - 6.8 * u, cx + 2.8 * u, cy - 3.6 * u], radius=max(1, int(round(1.2 * u))), outline=color, width=lw)
        draw.line([(cx - 2.8 * u, cy + 0.2 * u), (cx + 2.8 * u, cy + 0.2 * u)], fill=color, width=lw)
        draw.line([(cx - 2.8 * u, cy + 3.2 * u), (cx + 1.6 * u, cy + 3.2 * u)], fill=color, width=lw)
    else:
        draw.ellipse([cx - 2.8 * u, cy - 2.8 * u, cx + 2.8 * u, cy + 2.8 * u], outline=color, width=lw)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            draw.line([(cx + 4.4 * u * math.cos(rad), cy + 4.4 * u * math.sin(rad)), (cx + 6.8 * u * math.cos(rad), cy + 6.8 * u * math.sin(rad))], fill=color, width=lw)


def _draw_star_glyph(draw: ImageDraw.ImageDraw, cx: float, cy: float, r_out: float, fill: tuple[int, int, int, int], outline: tuple[int, int, int, int] | None = None, filled: bool = True) -> None:
    r_in = r_out * 0.44
    pts = []
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        rad = r_out if i % 2 == 0 else r_in
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    if filled:
        draw.polygon(pts, fill=fill, outline=outline)
    else:
        pts.append(pts[0])
        draw.line(pts, fill=outline or fill, width=max(1, int(round(r_out * 0.22))), joint="curve")


def _draw_header_icon(draw: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, s: float, color: tuple[int, int, int, int], lw: int, rot_deg: float = 0.0) -> None:
    if kind == "theme_to_day":
        r = 4.3 * s
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=lw)
        for deg in range(0, 360, 45):
            rad = math.radians(deg + rot_deg)
            draw.line([(cx + 6.2 * s * math.cos(rad), cy + 6.2 * s * math.sin(rad)), (cx + 8.4 * s * math.cos(rad), cy + 8.4 * s * math.sin(rad))], fill=color, width=lw)
    elif kind == "theme_to_night":
        draw.arc([cx - 6.5 * s, cy - 6.5 * s, cx + 6.5 * s, cy + 6.5 * s], start=int(35 + rot_deg), end=int(275 + rot_deg), fill=color, width=lw)
        draw.arc([cx - 2.0 * s, cy - 6.8 * s, cx + 7.2 * s, cy + 3.2 * s], start=int(80 + rot_deg), end=int(250 + rot_deg), fill=color, width=lw)
    elif kind == "reset":
        draw.arc([cx - 6.2 * s, cy - 6.2 * s, cx + 6.2 * s, cy + 6.2 * s], start=45, end=315, fill=color, width=lw)
        draw.polygon([(cx + 4.5 * s, cy - 5.5 * s), (cx + 7.8 * s, cy - 2.0 * s), (cx + 2.4 * s, cy - 1.4 * s)], fill=color)
    elif kind == "minimize":
        draw.line([(cx - 6.5 * s, cy + 2.0 * s), (cx + 6.5 * s, cy + 2.0 * s)], fill=color, width=max(lw, int(round(2.0 * s))))
    elif kind == "close":
        d = 5.4 * s
        draw.line([(cx - d, cy - d), (cx + d, cy + d)], fill=color, width=lw)
        draw.line([(cx + d, cy - d), (cx - d, cy + d)], fill=color, width=lw)


# ---------------- 昼夜双主题配色 ----------------

PALETTES: dict[str, dict[str, Any]] = {
    "night": {
        "name": "夜间星月夜",
        "backdrop_veil": (11, 18, 42, 168),
        "crescent_tint": (12, 22, 52, 84),
        "gold_line": (244, 200, 108, 178),
        "gold_line_soft": (195, 168, 120, 92),
        "brush_edge": (132, 164, 214, 152),
        "text_main": (252, 254, 255, 255),
        "text_sub": (206, 220, 245, 242),
        "text_shadow": (2, 5, 16, 225),
        "star_on": (248, 204, 96, 255),
        "star_off": (166, 184, 216, 175),
        "toggle_on_bg": (196, 134, 48, 225),
        "toggle_on_glow": (255, 208, 104, 145),
        "toggle_on_knob": (255, 246, 214, 255),
        "toggle_off_bg": (38, 66, 104, 205),
        "toggle_off_edge": (116, 156, 204, 170),
        "toggle_off_knob": (164, 192, 224, 235),
        "nav_icon": (186, 205, 235, 225),
        "nav_active_ring": (246, 194, 86, 245),
        "nav_active_glow": (244, 178, 62, 125),
        "subarc_bg": (18, 31, 66, 208),
        "subarc_edge": (236, 188, 96, 165),
        "pill_bg": (34, 52, 92, 210),
        "pill_active": (212, 146, 52, 235),
        "btn_primary": (214, 150, 56, 240),
        "btn_secondary": (40, 58, 96, 210),
        "tooltip_bg": (14, 22, 48, 235),
        "accent_text": (252, 214, 124, 255),
    },
    "day": {
        "name": "白天星月辉",
        "backdrop_veil": (46, 50, 98, 192),
        "crescent_tint": (185, 192, 236, 38),
        "gold_line": (246, 204, 104, 195),
        "gold_line_soft": (228, 214, 246, 130),
        "brush_edge": (232, 236, 255, 200),
        "text_main": (254, 255, 255, 255),
        "text_sub": (236, 240, 255, 248),
        "text_shadow": (14, 18, 52, 220),
        "star_on": (255, 214, 96, 255),
        "star_off": (226, 232, 252, 205),
        "toggle_on_bg": (214, 150, 52, 235),
        "toggle_on_glow": (255, 222, 120, 175),
        "toggle_on_knob": (255, 252, 232, 255),
        "toggle_off_bg": (78, 104, 154, 205),
        "toggle_off_edge": (196, 212, 246, 195),
        "toggle_off_knob": (228, 238, 255, 245),
        "nav_icon": (240, 244, 255, 240),
        "nav_active_ring": (255, 208, 92, 255),
        "nav_active_glow": (255, 196, 74, 155),
        "subarc_bg": (68, 72, 128, 205),
        "subarc_edge": (248, 208, 112, 195),
        "pill_bg": (74, 84, 140, 215),
        "pill_active": (220, 158, 58, 245),
        "btn_primary": (224, 162, 62, 245),
        "btn_secondary": (82, 90, 148, 215),
        "tooltip_bg": (46, 50, 96, 236),
        "accent_text": (255, 224, 132, 255),
    },
}

# 控件配色增艳：只提高彩色项的饱和度与亮度，文字与阴影保持原样以免影响可读性
VIVID_SATURATION = 1.25
VIVID_VALUE = 1.06


def _vivid(rgba: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    h, s, v = colorsys.rgb_to_hsv(*(c / 255.0 for c in rgba[:3]))
    rgb = colorsys.hsv_to_rgb(h, min(1.0, s * VIVID_SATURATION), min(1.0, v * VIVID_VALUE))
    return (*(round(c * 255) for c in rgb), *rgba[3:])


for _pal in PALETTES.values():
    for _key, _val in _pal.items():
        if not _key.startswith("text_") and isinstance(_val, tuple) and len(_val) == 4:
            _pal[_key] = _vivid(_val)


# ---------------- 预烘焙分离双层艺术底板 + 挥毫展开高度场 ----------------

_SHARED_BACKDROP_LAYERS: dict[tuple[int, int, str], tuple[Image.Image, Image.Image]] = {}
_SHARED_REVEAL_FIELDS: dict[tuple[int, int], Image.Image] = {}


class StarryArtBackdropBuilder:
    """预烘焙 2x 超采样并降采样缓存 (crescent_layer, panel_layer, reveal_fields)。"""

    def __init__(self, width: int, height: int):
        self.w = int(width)
        self.h = int(height)
        self._textures: dict[str, Image.Image] = {}
        self._layer_cache: dict[str, tuple[Image.Image, Image.Image]] = {}
        self._masks: tuple[Image.Image, Image.Image, Image.Image] | None = None
        self._reveal_field_1x: Image.Image | None = None

    def _load_texture(self, mode: str) -> Image.Image:
        if mode in self._textures:
            return self._textures[mode]
        path = _resolve_asset_path("starry_day.jpg" if mode == "day" else "starry_night.jpg")
        ss_w, ss_h = self.w * 2, self.h * 2
        art_ss_w = min(self.w, ART_W) * 2
        if path.is_file():
            src = Image.open(path).convert("RGBA")
            crop_x = int(src.width * 0.015)
            src = src.crop((crop_x, 0, src.width, src.height))
            fit_box = ImageOps.fit(src, (art_ss_w, ss_h), method=Image.Resampling.LANCZOS)
            if ss_w > art_ss_w:
                img = Image.new("RGBA", (ss_w, ss_h), (0, 0, 0, 0))
                img.paste(fit_box, (0, 0))
                # 延展右侧边缘像素至透明羽浪区避免半像素插值产生暗边，原 0..1080 零拉伸零偏移
                edge_strip = fit_box.crop((art_ss_w - 4, 0, art_ss_w, ss_h)).resize((ss_w - art_ss_w, ss_h), Image.Resampling.NEAREST)
                img.paste(edge_strip, (art_ss_w, 0))
            else:
                img = fit_box
        else:
            img = Image.new("RGBA", (ss_w, ss_h), (132, 138, 198, 255) if mode == "day" else (14, 24, 58, 255))
        self._textures[mode] = img
        return img

    def _build_masks(self) -> tuple[Image.Image, Image.Image, Image.Image]:
        if self._masks is not None:
            return self._masks
        ss = 2
        W, H = self.w * ss, self.h * ss

        # 1. 新月导航 Alpha 蒙版
        m_cresc = Image.new("L", (W, H), 0)
        dc = ImageDraw.Draw(m_cresc)
        outer_pts = _cubic_bezier((208 * ss, 46 * ss), (16 * ss, 118 * ss), (16 * ss, 462 * ss), (212 * ss, 534 * ss), 48)
        inner_pts = _cubic_bezier((212 * ss, 534 * ss), (112 * ss, 412 * ss), (112 * ss, 168 * ss), (208 * ss, 46 * ss), 48)
        dc.polygon(outer_pts + inner_pts, fill=244)
        rng = random.Random(2026)
        for tip_y, sign in ((52 * ss, -1), (528 * ss, 1)):
            for idx in range(7):
                dx = (idx * 10 + 18) * ss
                dy = sign * (idx * 2 - 4) * ss
                dc.line([(178 * ss, tip_y), (178 * ss + dx, tip_y + dy)], fill=150 - idx * 14, width=max(2, int((5 - idx * 0.5) * ss)))
        m_cresc = m_cresc.filter(ImageFilter.GaussianBlur(radius=3.5 * ss))
        dc2 = ImageDraw.Draw(m_cresc)
        core_outer = _cubic_bezier((198 * ss, 62 * ss), (28 * ss, 130 * ss), (28 * ss, 450 * ss), (200 * ss, 518 * ss), 40)
        core_inner = _cubic_bezier((200 * ss, 518 * ss), (118 * ss, 404 * ss), (118 * ss, 176 * ss), (198 * ss, 62 * ss), 40)
        dc2.polygon(core_outer + core_inner, fill=246)
        m_cresc = m_cresc.filter(ImageFilter.GaussianBlur(radius=1.8 * ss))

        # 2. 右侧 S 波浪流云主面板 Alpha 蒙版
        m_panel = Image.new("L", (W, H), 0)
        dp = ImageDraw.Draw(m_panel)
        left_edge = _cubic_bezier((202 * ss, 106 * ss), (138 * ss, 206 * ss), (138 * ss, 376 * ss), (206 * ss, 478 * ss), 32)
        bot_edge = (
            _cubic_bezier((206 * ss, 478 * ss), (360 * ss, 514 * ss), (540 * ss, 462 * ss), (720 * ss, 486 * ss), 28)
            + _cubic_bezier((720 * ss, 486 * ss), (860 * ss, 504 * ss), (945 * ss, 450 * ss), (1002 * ss, 374 * ss), 24)
        )
        right_edge = _cubic_bezier((1002 * ss, 374 * ss), (972 * ss, 276 * ss), (976 * ss, 184 * ss), (1026 * ss, 80 * ss), 28)
        top_edge = (
            _cubic_bezier((1026 * ss, 80 * ss), (892 * ss, 118 * ss), (765 * ss, 52 * ss), (600 * ss, 72 * ss), 28)
            + _cubic_bezier((600 * ss, 72 * ss), (445 * ss, 92 * ss), (320 * ss, 46 * ss), (202 * ss, 106 * ss), 28)
        )
        dp.polygon(left_edge + bot_edge + right_edge + top_edge, fill=244)

        for i in range(48):
            t_i = i / 47.0
            by = (78 + t_i * 335) * ss
            bx = (946 + math.sin(t_i * math.pi * 1.4) * 28 + (1.0 - t_i) * 32) * ss
            length = (46 + rng.randint(18, 84) * (1.0 - 0.35 * t_i)) * ss
            mid_y = by - (8 + math.sin(i * 0.45) * 14) * ss
            end_y = by - (14 + math.cos(i * 0.35) * 20) * ss
            dp.line([(bx - 22 * ss, by), (bx + length * 0.48, mid_y), (bx + length, end_y)], fill=rng.randint(75, 175), width=max(2, int(rng.uniform(1.8, 4.4) * ss)))
        for i in range(28):
            tx = (220 + i * 29) * ss
            ty = (74 + math.sin(i * 0.55) * 15) * ss
            dp.line([(tx, ty + 14 * ss), (tx + rng.randint(28, 66) * ss, ty - rng.randint(4, 18) * ss)], fill=rng.randint(80, 155), width=max(2, int(rng.uniform(1.8, 4.2) * ss)))
        for i in range(18):
            ly = (140 + i * 19) * ss
            lx = (165 - math.sin(i * 0.25) * 22) * ss
            dp.line([(lx, ly), (lx - rng.randint(14, 38) * ss, ly + rng.randint(-10, 14) * ss)], fill=rng.randint(70, 138), width=max(2, int(2.8 * ss)))

        m_panel = m_panel.filter(ImageFilter.GaussianBlur(radius=4.8 * ss))
        dp_core = ImageDraw.Draw(m_panel)
        inner_left = _cubic_bezier((216 * ss, 118 * ss), (168 * ss, 206 * ss), (168 * ss, 374 * ss), (218 * ss, 466 * ss), 24)
        inner_bot = _cubic_bezier((218 * ss, 466 * ss), (460 * ss, 488 * ss), (760 * ss, 474 * ss), (948 * ss, 404 * ss), 24)
        inner_right = _cubic_bezier((948 * ss, 404 * ss), (958 * ss, 290 * ss), (958 * ss, 198 * ss), (976 * ss, 106 * ss), 24)
        inner_top = _cubic_bezier((976 * ss, 106 * ss), (770 * ss, 94 * ss), (470 * ss, 86 * ss), (216 * ss, 118 * ss), 24)
        dp_core.polygon(inner_left + inner_bot + inner_right + inner_top, fill=244)
        m_panel = m_panel.filter(ImageFilter.GaussianBlur(radius=2.2 * ss))

        m_veil = Image.new("L", (W, H), 0)
        dv = ImageDraw.Draw(m_veil)
        dv.rounded_rectangle([296 * ss, 96 * ss, 966 * ss, 468 * ss], radius=72 * ss, fill=236)
        m_veil = m_veil.filter(ImageFilter.GaussianBlur(radius=26 * ss))
        m_veil = ImageChops.darker(m_veil, m_panel)

        self._masks = (m_cresc, m_panel, m_veil)
        return self._masks

    def get_layers(self, mode: str) -> tuple[Image.Image, Image.Image]:
        """返回缓存的 (新月层 1x RGBA, 主面板层 1x RGBA)。"""
        if mode in self._layer_cache:
            return self._layer_cache[mode]
        shared_key = (self.w, self.h, str(mode))
        shared_hit = _SHARED_BACKDROP_LAYERS.get(shared_key)
        if shared_hit is not None:
            self._layer_cache[mode] = shared_hit
            return shared_hit

        ss = 2
        W, H = self.w * ss, self.h * ss
        pal = PALETTES[mode]
        tex = self._load_texture(mode)
        m_cresc, m_panel, m_veil = self._build_masks()

        # 1. 新月层
        cresc_canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        c_sh = Image.new("RGBA", (W, H), (6, 10, 24, 115) if mode == "night" else (48, 56, 102, 85))
        c_sh.putalpha(m_cresc.filter(ImageFilter.GaussianBlur(radius=12 * ss)).point(lambda a: int(a * 0.48)))
        cresc_canvas.alpha_composite(c_sh, dest=(0, 4 * ss))

        cresc_tex = tex.copy()
        cresc_tex.alpha_composite(Image.new("RGBA", (W, H), pal["crescent_tint"]))
        cresc_tex.putalpha(m_cresc)
        cresc_canvas.alpha_composite(cresc_tex)

        ol_c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dc = ImageDraw.Draw(ol_c)
        c_out = _cubic_bezier((202 * ss, 56 * ss), (26 * ss, 126 * ss), (26 * ss, 454 * ss), (206 * ss, 524 * ss), 42)
        c_in = _cubic_bezier((202 * ss, 58 * ss), (112 * ss, 174 * ss), (112 * ss, 406 * ss), (206 * ss, 522 * ss), 42)
        dc.line(c_out, fill=pal["gold_line"], width=int(2.2 * ss), joint="curve")
        dc.line(c_in, fill=pal["brush_edge"], width=int(1.8 * ss), joint="curve")
        cresc_canvas.alpha_composite(ol_c.filter(ImageFilter.GaussianBlur(radius=0.8 * ss)))

        # 2. 流云主面板层
        panel_canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        p_sh = Image.new("RGBA", (W, H), (6, 10, 24, 115) if mode == "night" else (48, 56, 102, 85))
        p_sh.putalpha(m_panel.filter(ImageFilter.GaussianBlur(radius=14 * ss)).point(lambda a: int(a * 0.46)))
        panel_canvas.alpha_composite(p_sh, dest=(0, 5 * ss))

        panel_img = ImageEnhance.Brightness(ImageEnhance.Color(tex).enhance(1.65)).enhance(1.22)
        panel_img.putalpha(m_panel)
        panel_canvas.alpha_composite(panel_img)

        # 局部光学浅景深：四周流云与左上星云保持锐利油画笔触，仅文字区正后方画板轻微虚化退后半个焦段
        panel_dof = panel_img.filter(ImageFilter.GaussianBlur(radius=2.2 * ss))
        panel_dof.putalpha(ImageChops.darker(m_panel, m_veil.point(lambda a: int(a * 0.58))))
        panel_canvas.alpha_composite(panel_dof)

        vc = pal["backdrop_veil"]
        veil_mul = 0.88 if mode == "day" else 0.80
        veil_layer = Image.new("RGBA", (W, H), (vc[0], vc[1], vc[2], 255))
        veil_layer.putalpha(m_veil.point(lambda a: int(a * (vc[3] / 255.0) * veil_mul)))
        panel_canvas.alpha_composite(veil_layer)

        rnd = random.Random(1889)
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        strokes = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dg, df = ImageDraw.Draw(glow), ImageDraw.Draw(strokes, "RGBA")
        for _ in range(170):
            x0, y0 = rnd.uniform(190, 950), rnd.uniform(64, 505)
            pts = [((x0 + t) * ss, (y0 + 13 * math.sin((x0 + t) / 95 + y0 / 60)) * ss) for t in range(0, rnd.randint(40, 130), 6)]
            col = rnd.choice(((150, 195, 255), (96, 150, 236), (222, 236, 255), (244, 198, 96)))
            alpha = rnd.randint(70, 135) if (y0 < 150 or y0 > 430 or x0 < 330) else rnd.randint(14, 34)
            df.line(pts, fill=(*col, alpha), width=rnd.randint(1, 3) * ss, joint="curve")
        for sx, sy, r in ((240, 158, 13), (268, 322, 18), (318, 100, 9), (236, 408, 8), (618, 92, 7), (905, 106, 10)):
            def _box(rad):
                return [(sx - rad) * ss, (sy - rad) * ss, (sx + rad) * ss, (sy + rad) * ss]
            for mul, alpha in ((3.0, 34), (2.1, 66), (1.4, 130), (0.9, 245)):
                dg.ellipse(_box(r * mul), fill=(255, 208, 96, alpha))
            for mul in (1.6, 2.3):
                start = rnd.randint(0, 359)
                df.arc(_box(r * mul), start, start + 230, fill=(255, 224, 140, 150), width=2 * ss)
            df.ellipse(_box(r * 0.55), fill=(255, 244, 190, 240))
        for fx in (glow.filter(ImageFilter.GaussianBlur(radius=2.6 * ss)), strokes.filter(ImageFilter.GaussianBlur(radius=0.7 * ss))):
            fx.putalpha(ImageChops.multiply(fx.getchannel("A"), m_panel))
            panel_canvas.alpha_composite(fx)

        ol_p = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dp = ImageDraw.Draw(ol_p)
        wave1 = _cubic_bezier((210 * ss, 110 * ss), (440 * ss, 62 * ss), (720 * ss, 122 * ss), (985 * ss, 86 * ss), 44)
        wave2 = _cubic_bezier((340 * ss, 134 * ss), (520 * ss, 98 * ss), (740 * ss, 152 * ss), (960 * ss, 122 * ss), 40)
        wave3 = _cubic_bezier((216 * ss, 474 * ss), (450 * ss, 502 * ss), (740 * ss, 466 * ss), (982 * ss, 412 * ss), 44)
        dp.line(wave1, fill=pal["brush_edge"], width=int(2.0 * ss), joint="curve")
        dp.line(wave2, fill=pal["gold_line_soft"], width=int(1.5 * ss), joint="curve")
        dp.line(wave3, fill=pal["gold_line"], width=int(2.0 * ss), joint="curve")
        panel_canvas.alpha_composite(ol_p.filter(ImageFilter.GaussianBlur(radius=0.8 * ss)))

        # 两层底板统一增饱和并锁定原始 Alpha 通道（CPU 与 GPU 路径共用此缓存）
        c_alpha, p_alpha = cresc_canvas.getchannel("A"), panel_canvas.getchannel("A")
        cresc_canvas = ImageEnhance.Color(cresc_canvas).enhance(1.18)
        panel_canvas = ImageEnhance.Color(panel_canvas).enhance(1.18)
        cresc_canvas.putalpha(c_alpha)
        panel_canvas.putalpha(p_alpha)

        c_1x = cresc_canvas.resize((self.w, self.h), resample=Image.Resampling.LANCZOS)
        p_1x = panel_canvas.resize((self.w, self.h), resample=Image.Resampling.LANCZOS)
        pair = (c_1x, p_1x)
        self._layer_cache[mode] = pair
        _SHARED_BACKDROP_LAYERS[shared_key] = pair
        return c_1x, p_1x

    def get_reveal_field(self) -> Image.Image:
        """预烘焙星云绽放 + 向右挥毫舒展高度场（L 模式 0..255，值越低越先显现）。"""
        if self._reveal_field_1x is not None:
            return self._reveal_field_1x
        shared_key = (self.w, self.h)
        shared_field = _SHARED_REVEAL_FIELDS.get(shared_key)
        if shared_field is not None:
            self._reveal_field_1x = shared_field
            return shared_field
        qw, qh = self.w // 4, self.h // 4
        data = bytearray(qw * qh)
        sx = SWIRL_CENTER_X / 4.0
        sy = SWIRL_CENTER_Y / 4.0
        max_dx = (CANVAS_W - SWIRL_CENTER_X) / 4.0
        for y in range(qh):
            row_off = y * qw
            dy = y - sy
            for x in range(qw):
                dx = x - sx
                dist = math.hypot(dx * 0.92, dy * 1.12)
                radial = min(1.0, dist / 64.0) * 0.34
                wave_dx = max(0.0, dx) / max(1.0, max_dx)
                ny_norm = (y - qh * 0.5) / max(1.0, qh * 0.5)
                swirl_wave = 0.08 * math.sin(ny_norm * 2.6 + wave_dx * 1.8) + 0.045 * (ny_norm ** 2)
                if dx < 0:
                    val = radial + min(0.55, abs(dx) / 70.0) * 0.45 + swirl_wave * 0.35
                else:
                    val = max(radial, 0.16 + wave_dx * 0.74 + swirl_wave)
                data[row_off + x] = max(0, min(255, int(round(_clamp01(val) * 255.0))))
        qimg = Image.frombytes("L", (qw, qh), bytes(data))
        field = qimg.resize((self.w, self.h), resample=Image.Resampling.BICUBIC)
        self._reveal_field_1x = field
        _SHARED_REVEAL_FIELDS[shared_key] = field
        return self._reveal_field_1x


# ---------------- 金星珠 & 星尘粒子渲染器 ----------------

def render_golden_orb(size: int | tuple[int, int], center: tuple[float, float], radius: float, time_sec: float, intensity: float = 1.0) -> Image.Image:
    """绘制持续旋转微呼吸的发光金星珠图层（供最小化待机与展开起点复用）。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0)) if isinstance(size, int) else Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    cx, cy = center
    pulse = 1.0 + 0.07 * math.sin(time_sec * 3.8)
    r = max(4.0, radius * pulse)
    inten = _clamp01(intensity)

    for mult, base_a, col in (
        (2.4, 24, (255, 200, 74)),
        (1.75, 58, (255, 214, 96)),
        (1.32, 118, (255, 230, 138)),
    ):
        rr = r * mult
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(*col, int(base_a * inten)))

    ang0 = (time_sec * 42.0) % 360.0
    r_ring = r * 1.42
    d.arc([cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring], start=int(ang0), end=int(ang0 + 230), fill=(255, 236, 168, int(205 * inten)), width=2)
    r_ring2 = r * 1.18
    d.arc([cx - r_ring2, cy - r_ring2, cx + r_ring2, cy + r_ring2], start=int(-ang0 * 1.4), end=int(-ang0 * 1.4 + 190), fill=(255, 250, 210, int(185 * inten)), width=2)

    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(238, 174, 52, int(248 * inten)), outline=(255, 238, 172, int(245 * inten)), width=2)
    r_in = r * 0.66
    d.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=(255, 230, 132, int(250 * inten)))
    r_core = r * 0.34
    d.ellipse([cx - r_core - r * 0.12, cy - r_core - r * 0.12, cx + r_core - r * 0.12, cy + r_core - r * 0.12], fill=(255, 252, 236, int(255 * inten)))

    ray_len = r * 1.85
    for k in range(4):
        rad = math.radians(ang0 * 0.6 + k * 90.0)
        x2 = cx + ray_len * math.cos(rad)
        y2 = cy + ray_len * math.sin(rad)
        d.line([(cx, cy), (x2, y2)], fill=(255, 245, 198, int(135 * inten)), width=2)
    return img


class AmbientStarfield:
    """18 颗轻量呼吸星尘，约束在流云核心区内直接叠加。"""

    def __init__(self, count: int = 18):
        rng = random.Random(1889)
        self.stars = [
            {
                "x": rng.uniform(220.0, 920.0),
                "y": rng.uniform(116.0, 438.0),
                "vx": rng.uniform(4.0, 14.0),
                "vy": rng.uniform(-2.5, 2.5),
                "r": rng.uniform(1.1, 2.3),
                "phase": rng.uniform(0.0, math.tau),
                "speed": rng.uniform(1.5, 3.4),
                "gold": rng.random() < 0.65,
            }
            for _ in range(count)
        ]

    def draw_on(self, img: Image.Image, time_sec: float, _alpha_mask: Any, mode: str, opacity: float = 1.0) -> None:
        if opacity <= 0.02:
            return
        star_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(star_layer, "RGBA")
        for st in self.stars:
            px = 216.0 + ((st["x"] - 216.0 + st["vx"] * time_sec) % 704.0)
            py = 114.0 + ((st["y"] - 114.0 + st["vy"] * time_sec) % 324.0)
            b = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(time_sec * st["speed"] + st["phase"]))
            a = int(205 * b * _clamp01(opacity))
            col = (255, 224, 134, a) if st["gold"] else (210, 228, 255, a)
            r = st["r"] * (0.85 + 0.35 * b)
            d.ellipse([px - r * 2.1, py - r * 2.1, px + r * 2.1, py + r * 2.1], fill=(col[0], col[1], col[2], int(a * 0.25)))
            d.ellipse([px - r, py - r, px + r, py + r], fill=col)
        img.alpha_composite(star_layer)


# ---------------- 状态模型与双层 UI 渲染器 ----------------

class StarrySettingsModel:
    def __init__(self, app: Any = None, initial_settings: dict[str, Any] | None = None) -> None:
        self.app = app
        if initial_settings is not None:
            raw = initial_settings
        elif app is not None and getattr(app, "settings", None) is not None:
            raw = app.settings
        else:
            raw = None
        self.data = normalize_settings(raw) if raw else default_settings()
        theme_mode = str(self.data.get("general", {}).get("settings_ui_theme", "night"))
        self.mode: str = theme_mode if theme_mode in ("night", "day") else "night"
        self.active_section: str = "appearance"
        self.nav_scroll: int = 0
        self.subbar_open: bool = False
        self.active_sub_key: str = self.data["pet"]["style"]
        self.hover_id: str | None = None
        self.status_text: str = "移动指尖感受 3D 倾斜；右上角可切换昼夜或最小化成金星珠"

        self.nav_ring_slot: float = 0.0
        self.nav_ring_from: float = 0.0
        self.nav_ring_to: float = 0.0
        self.nav_ring_anim_start: float = -10.0

        self.page_fade_start: float = -10.0
        self.toggle_anim: dict[str, tuple[float, float, float]] = {}
        self._revision: int = 0

    def bump_revision(self) -> None:
        self._revision += 1

    def clipboard_count(self) -> int:
        if self.app is not None and hasattr(self.app, "clipboard_history_count"):
            try:
                return int(self.app.clipboard_history_count())
            except Exception:
                return 0
        return 0

    def _slot_of_section(self, key: str) -> float:
        idx = next((i for i, s in enumerate(SETTINGS_SECTIONS) if s["key"] == key), 0)
        return float(max(-0.6, min(5.6, idx - self.nav_scroll)))

    def toggle_theme(self) -> None:
        self.mode = "day" if self.mode == "night" else "night"
        self.data.setdefault("general", {})["settings_ui_theme"] = self.mode
        self.status_text = f"已切换为{PALETTES[self.mode]['name']}（已记住主题偏好）"

    def scroll_nav(self, delta_steps: int, now: float) -> None:
        max_scroll = max(0, len(SETTINGS_SECTIONS) - 6)
        self.nav_scroll = max(0, min(max_scroll, self.nav_scroll + delta_steps))
        self.nav_ring_from = self.nav_ring_pos(now)
        self.nav_ring_to = self._slot_of_section(self.active_section)
        self.nav_ring_anim_start = now

    def nav_ring_pos(self, now: float) -> float:
        dt = (now - self.nav_ring_anim_start) / 0.24
        if dt >= 1.0:
            return self.nav_ring_to
        if dt <= 0.0:
            return self.nav_ring_from
        e = _ease_out_back(dt)
        return self.nav_ring_from + (self.nav_ring_to - self.nav_ring_from) * e

    def is_toggle_animating(self, now: float) -> bool:
        for _, (_, _, t0) in self.toggle_anim.items():
            if (now - t0) < 0.20:
                return True
        return False

    def is_ui_animating(self, now: float) -> bool:
        if (now - self.nav_ring_anim_start) < 0.26:
            return True
        if (now - self.page_fade_start) < 0.22:
            return True
        return self.is_toggle_animating(now)

    def select_section(self, key: str, now: float | None = None, *, toggle_same_subbar: bool = True) -> None:
        if key not in {s["key"] for s in SETTINGS_SECTIONS}:
            return
        t_now = time.monotonic() if now is None else now
        if key == self.active_section:
            if toggle_same_subbar and key == "pet":
                self.subbar_open = not self.subbar_open
            return
        prev_pos = self.nav_ring_pos(t_now)
        self.active_section = key
        if key == "pet":
            self.subbar_open = True
            self.active_sub_key = self.data["pet"]["style"]
        else:
            self.subbar_open = False
        idx = next((i for i, s in enumerate(SETTINGS_SECTIONS) if s["key"] == key), 0)
        if idx < self.nav_scroll:
            self.nav_scroll = idx
        elif idx >= self.nav_scroll + 6:
            self.nav_scroll = idx - 5

        self.nav_ring_from = prev_pos
        self.nav_ring_to = self._slot_of_section(key)
        self.nav_ring_anim_start = t_now
        self.page_fade_start = t_now

    def toggle_bool_item(self, item: dict[str, Any], now: float) -> bool:
        if "sub" in item:
            cur = bool(self.data["appearance"][item["sub"]][item["field"]])
            nxt = not cur
            self.data["appearance"][item["sub"]][item["field"]] = nxt
        else:
            cur = bool(self.data[item["sec"]][item["field"]])
            nxt = not cur
            self.data[item["sec"]][item["field"]] = nxt
        self.toggle_anim[item["id"]] = (1.0 if cur else 0.0, 1.0 if nxt else 0.0, now)
        self.status_text = f"{item['label']}：{'已开启' if nxt else '已关闭'}（点击保存设置后生效）"
        return nxt

    def toggle_progress(self, tid: str, val: bool, now: float) -> float:
        entry = self.toggle_anim.get(tid)
        if entry is None:
            return 1.0 if val else 0.0
        f0, f1, t0 = entry
        dt = (now - t0) / 0.18
        if dt >= 1.0:
            return f1
        if dt <= 0.0:
            return f0
        return f0 + (f1 - f0) * _ease_out_cubic(dt)

    def select_sub_item(self, sub_key: str) -> None:
        self.active_sub_key = sub_key
        if self.active_section == "pet" and sub_key in PET_STYLE_ORDER:
            self.data["pet"]["style"] = sub_key
            self.status_text = f"伴侣形象已切换为：{get_pet_style_meta(sub_key)['label']}"


class StarrySettingsRenderer:
    """将 UI 拆为纯透明前景控件层与新月导航控件层，实现双层 3D 微视差、浮空投影与流光合成。"""

    def __init__(self, model: StarrySettingsModel):
        self.model = model
        self.backdrop_builder = StarryArtBackdropBuilder(CANVAS_W, CANVAS_H)
        self.starfield = AmbientStarfield(18)
        self.hitboxes: list[tuple[str, tuple[float, float, float, float], dict[str, Any]]] = []
        self._pet_icons: dict[str, Image.Image] = {}
        self._cresc_cache_key: Any = None
        self._cresc_cache_img: Image.Image | None = None
        self._cresc_hitboxes: list[tuple[str, tuple[float, float, float, float], dict[str, Any]]] = []
        self._panel_cache_key: Any = None
        self._panel_cache_img: Image.Image | None = None
        self._panel_hitboxes: list[tuple[str, tuple[float, float, float, float], dict[str, Any]]] = []
        self._toggle_sprite_cache: dict[tuple[str, float, bool], Image.Image] = {}
        self._tooltip_cache: dict[tuple[str, str], Image.Image] = {}
        self._flow_paths = build_starry_flow_paths()
        self._main_flow_paths = [p for p in self._flow_paths if not str(p.get("name", "")).startswith("crescent_")]
        self._crescent_flow_paths = [p for p in self._flow_paths if str(p.get("name", "")).startswith("crescent_")]
        self.last_parallax: tuple[int, int] = (0, 0)
        self.fonts = {
            "title": _load_font(28, serif=True),
            "sub": _load_font(13, serif=True),
            "item": _load_font(15, serif=True),
            "item_bold": _load_font(15, serif=True),
            "small": _load_font(13, serif=True),
            "tiny": _load_font(14, italic=True),
        }
        self._shadow_cache: dict[str, tuple[Any, Image.Image]] = {}

    def _get_pet_icon(self, style: str, target_px: int) -> Image.Image:
        key = f"{style}:{target_px}"
        if key not in self._pet_icons:
            raw = render_pet_frame_rgba(style=style, face="open", squash=0, look=0, pixel_scale=2)
            self._pet_icons[key] = raw.resize((target_px, target_px), Image.Resampling.NEAREST)
        return self._pet_icons[key]

    def _draw_text(self, draw: ImageDraw.ImageDraw, pos: tuple[float, float], text: str, font, fill, shadow, anchor: str = "lt") -> None:
        x, y = pos
        if shadow:
            draw.text((x + 0.5, y + 0.8), text, font=font, fill=(*shadow[:3], int(shadow[3] * 0.35)), anchor=anchor)
        draw.text((x, y), text, font=font, fill=fill, anchor=anchor)

    def _draw_toggle_anim(self, layer: Image.Image, x: float, y: float, prog: float, pal: dict[str, Any], hovered: bool) -> None:
        p = _clamp01(prog)
        p_q = round(p, 2)
        pad = 9
        cache_key = (self.model.mode, p_q, bool(hovered))
        small = self._toggle_sprite_cache.get(cache_key)
        if small is None:
            k, w, cy = 3, 44.0, 20.0

            def _mix(c0, c1):
                return tuple(int(round(a + (b - a) * p_q)) for a, b in zip(c0, c1))

            def _pt(px, py):
                return ((px + pad) * k, (py + pad) * k - pad * k)

            def _oval(d, px, rx, ry, fill):
                d.ellipse([*_pt(px - rx, cy - ry), *_pt(px + rx, cy + ry)], fill=fill)

            tile = Image.new("RGBA", (int(w + pad * 2) * k, int(cy * 2) * k), (0, 0, 0, 0))
            d = ImageDraw.Draw(tile, "RGBA")
            if p_q > 0.05:
                for grow, ga in ((8, 16), (5, 30), (2, 52)):
                    _oval(d, w * 0.55, w * 0.5 + grow, 8 + grow, (255, 190, 80, int(ga * p_q * (1.5 if hovered else 1.0))))
            top = _cubic_bezier(_pt(0, cy), _pt(7, cy - 13), _pt(w - 10, cy - 12), _pt(w, cy - 1), 18)
            low = _cubic_bezier(_pt(w, cy - 1), _pt(w - 8, cy + 12), _pt(10, cy + 11), _pt(0, cy), 18)
            d.polygon(top + low[1:], fill=_mix(pal["toggle_off_bg"], pal["toggle_on_bg"]))
            edge = _mix(pal["toggle_off_edge"], (255, 224, 146, 230))
            d.line(top, fill=edge, width=k + (2 if hovered else 0), joint="curve")
            d.line(low, fill=(*edge[:3], 96), width=k, joint="curve")
            d.line(_cubic_bezier(_pt(8, cy - 4), _pt(15, cy - 8), _pt(27, cy - 8), _pt(36, cy - 5), 12), fill=(255, 255, 255, 80), width=k)
            kx = 11.0 + (w - 21.0) * p_q
            if p_q > 0.2:
                _oval(d, kx, 10, 10, (255, 214, 110, int(80 * p_q)))
                _oval(d, kx, 7.5, 7.5, (255, 236, 168, int(160 * p_q)))
            _oval(d, kx, 5.6, 5.6, _mix(pal["toggle_off_knob"], pal["toggle_on_knob"]))
            if p_q > 0.5:
                _oval(d, kx, 2.8, 2.8, (255, 255, 255, int(510 * (p_q - 0.5))))
            small = tile.resize((tile.width // k, tile.height // k), Image.Resampling.LANCZOS)
            if len(self._toggle_sprite_cache) >= 96:
                self._toggle_sprite_cache.clear()
            self._toggle_sprite_cache[cache_key] = small
        layer.alpha_composite(small, dest=(int(x) - pad, int(y + 11 - 20)))

    def _float_shadow(self, slot: str, ui: Image.Image, geom_key: Any = None) -> Image.Image:
        """1x 非空 bbox 裁剪 numpy 极速双层立体落影（悬停与动画期间 0ms 复用）。"""
        key = (self.model.mode, geom_key) if geom_key is not None else (self.model.mode, id(ui))
        hit = self._shadow_cache.get(slot)
        if hit and hit[0] == key:
            return hit[1]

        alpha = ui.getchannel("A")
        bbox = alpha.getbbox()
        if bbox is None:
            shadow = Image.new("RGBA", ui.size, (0, 0, 0, 0))
            self._shadow_cache[slot] = (key, shadow)
            return shadow

        x0 = max(0, bbox[0] - 12)
        y0 = max(0, bbox[1] - 12)
        x1 = min(ui.width, bbox[2] + 24)
        y1 = min(ui.height, bbox[3] + 28)
        sub = alpha.crop((x0, y0, x1, y1))
        sw, sh = sub.size

        is_night = self.model.mode == "night"
        core_gain = 0.80 if is_night else 0.54
        amb_gain = 0.42 if is_night else 0.26

        if np is not None and sw >= 4 and sh >= 4:
            arr = np.asarray(sub, dtype=np.uint8)
            pad = np.pad(arr, 1)
            dil = np.maximum.reduce([pad[i : i + sh, j : j + sw] for i in range(3) for j in range(3)])
            dil_img = Image.fromarray(dil, mode="L")
        else:
            dil_img = sub.filter(ImageFilter.MaxFilter(3))

        core = dil_img.filter(ImageFilter.GaussianBlur(2.4)).point(lambda v: min(255, int(v * core_gain)))
        half_sub = sub.resize((max(1, sw // 2), max(1, sh // 2)), Image.Resampling.BILINEAR)
        ambient = (
            half_sub.filter(ImageFilter.GaussianBlur(3.0))
            .point(lambda v: min(255, int(v * amb_gain)))
            .resize((sw, sh), Image.Resampling.BILINEAR)
        )

        lw, lh = sw + 6, sh + 10
        c_box = Image.new("L", (lw, lh), 0)
        c_box.paste(core, (2, 4))
        a_box = Image.new("L", (lw, lh), 0)
        a_box.paste(ambient, (4, 7))
        merged = ImageChops.screen(c_box, a_box)

        mask = Image.new("L", ui.size, 0)
        mask.paste(merged, (x0, y0))
        color = PALETTES[self.model.mode]["text_shadow"][:3]
        shadow = Image.new("RGBA", ui.size, (*color, 0))
        shadow.putalpha(mask)
        self._shadow_cache[slot] = (key, shadow)
        return shadow

    def _build_section_controls(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        d = self.model.data
        sec = self.model.active_section
        if sec == "appearance":
            return (
                [
                    {"id": "t:appearance.show_box_index", "label": "显示编号徽章", "val": d["appearance"]["show_box_index"], "sec": "appearance", "field": "show_box_index"},
                    {"id": "t:appearance.toolbar_desktop_only", "label": "仅桌面显芒星", "val": d["appearance"]["toolbar_desktop_only"], "sec": "appearance", "field": "toolbar_desktop_only"},
                    {"id": "t:box_wp.enabled", "label": "开启盒内壁纸", "val": d["appearance"]["box_wallpaper"]["enabled"], "sub": "box_wallpaper", "field": "enabled"},
                    {"id": "t:box_color.preserve", "label": "保留徽章独立色", "val": d["appearance"]["box_color"]["preserve_box_badges"], "sub": "box_color", "field": "preserve_box_badges"},
                    {"id": "t:box_motion.enabled", "label": "开启盒子动效", "val": d["appearance"]["box_motion"]["enabled"], "sub": "box_motion", "field": "enabled"},
                    {"id": "t:box_motion.fold", "label": "折叠舒缓展开", "val": d["appearance"]["box_motion"]["fold_animation"], "sub": "box_motion", "field": "fold_animation"},
                    {"id": "t:box_motion.hover", "label": "悬停微光反馈", "val": d["appearance"]["box_motion"]["hover_feedback"], "sub": "box_motion", "field": "hover_feedback"},
                    {"id": "t:box_motion.snap", "label": "角落磁吸动画", "val": d["appearance"]["box_motion"]["snap_animation"], "sub": "box_motion", "field": "snap_animation"},
                    {"id": "t:box_border.flow_glow", "label": "边框流光特效", "val": d["appearance"]["box_border"]["flow_glow"], "sub": "box_border", "field": "flow_glow"},
                ],
                [
                    {"type": "seg", "id": "s:appearance.theme", "label": "盒体主题色调", "options": [("xuanzhi", "暖宣纸"), ("celadon", "雅青瓷"), ("frost", "素霜白"), ("liquid_glass", "液体玻璃")], "val": d["appearance"]["theme"], "sec": "appearance", "field": "theme"},
                    {"type": "slider", "id": "sl:box_color.opacity", "label": "液态玻璃透光度", "val": d["appearance"]["box_color"]["opacity_percent"], "min": 10, "max": 100, "unit": "%", "sub": "box_color", "field": "opacity_percent"},
                ],
            )
        if sec == "pet":
            return (
                [
                    {"id": "t:pet.enabled", "label": "启用桌面宠物", "val": d["pet"]["enabled"], "sec": "pet", "field": "enabled"},
                    {"id": "t:pet.music", "label": "随音乐律动蹦跳", "val": d["pet"]["music_reactive"], "sec": "pet", "field": "music_reactive"},
                    {"id": "t:pet.fs", "label": "全屏应用自动隐", "val": d["pet"]["hide_on_fullscreen"], "sec": "pet", "field": "hide_on_fullscreen"},
                    {"id": "t:pet.inter", "label": "允许拖拽与互动", "val": d["pet"]["interactive"], "sec": "pet", "field": "interactive"},
                    {"id": "t:pet.top", "label": "置顶于应用上方", "val": d["pet"]["always_on_top"], "sec": "pet", "field": "always_on_top"},
                    {"id": "t:pet.poke", "label": "伴侣当前好感星", "val": True, "action": "poke"},
                ],
                [
                    {"type": "seg", "id": "s:pet.dock", "label": "默认停靠区域", "options": [("bottom_right", "右下角"), ("bottom_left", "左下角"), ("free", "自由漫游")], "val": d["pet"]["dock_position"], "sec": "pet", "field": "dock_position"},
                    {"type": "slider", "id": "sl:pet.scale", "label": "桌宠缩放比例", "val": d["pet"]["scale_percent"], "min": 80, "max": 150, "unit": "%", "sec": "pet", "field": "scale_percent"},
                ],
            )
        if sec == "clipboard":
            cnt = self.model.clipboard_count()
            return (
                [
                    {"id": "t:cb.enabled", "label": "启用剪切板历史", "val": d["clipboard"]["enabled"], "sec": "clipboard", "field": "enabled"},
                    {"id": "t:cb.box", "label": "桌面剪切板盒", "val": d["clipboard"].get("desktop_box_enabled", True), "sec": "clipboard", "field": "desktop_box_enabled"},
                    {"id": "t:cb.sens", "label": "忽略密码隐私", "val": d["clipboard"]["ignore_sensitive"], "sec": "clipboard", "field": "ignore_sensitive"},
                    {"id": "t:cb.img", "label": "缓存复制图片", "val": d["clipboard"]["cache_images"], "sec": "clipboard", "field": "cache_images"},
                ],
                [
                    {"type": "seg", "id": "s:cb.hotkey", "label": "呼出快捷键", "options": [("Ctrl+Shift+V", "Ctrl+Shift+V"), ("Alt+V", "Alt+V"), ("Ctrl+Alt+C", "Ctrl+Alt+C")], "val": d["clipboard"]["hotkey"], "sec": "clipboard", "field": "hotkey"},
                    {"type": "slider", "id": "sl:cb.max", "label": "最大历史保存条数", "val": d["clipboard"]["max_history"], "min": 20, "max": 200, "unit": "条", "sec": "clipboard", "field": "max_history"},
                    {"type": "actions", "id": "act:clipboard", "label": "历史记录", "hint": f"当前已收录 {cnt} 条", "buttons": [("act:cb_clear", "清空历史")]},
                ],
            )
        sec_data = d.get(sec, {})
        bool_labels = {
            "enabled": "开启本项功能", "sound_ripple_enabled": "桌面声音音波",
            "pause_on_battery": "电池供电节能暂停", "muted": "静音动态壁纸",
            "auto_apply_on_start": "启动时自动应用", "box_action_sound": "收纳盒交互音效", "popup_sound": "提示弹窗音效",
            "dnd_mute": "勿扰时段静音", "corner_snap": "拖动四角磁吸", "double_click_settings": "双击归印进设置",
            "auto_hide_desktop_icons": "自动接管桌面图标", "toast_enabled": "启用底部提示条", "confirm_delete_box": "删盒前二次确认",
            "desktop_only_popup": "仅桌面显示弹窗", "launch_at_startup": "开机极速自启动", "minimize_to_tray": "最小化驻留托盘",
            "check_updates": "检查版本更新", "telemetry_opt_in": "匿名诊断日志",
        }
        bool_items = [(k, v) for k, v in sec_data.items() if isinstance(v, bool)]
        if sec == "audio_bar":
            order = {"enabled": 0, "sound_ripple_enabled": 1}
            bool_items.sort(key=lambda kv: order.get(kv[0], 99))
        toggles = [{"id": f"t:{sec}.{k}", "label": bool_labels.get(k, k), "val": v, "sec": sec, "field": k} for k, v in bool_items]
        extras: list[dict[str, Any]] = []
        if sec == "audio":
            extras.append({"type": "slider", "id": "sl:audio.vol", "label": "全局提示音量", "val": d["audio"]["master_volume"], "min": 0, "max": 100, "unit": "%", "sec": "audio", "field": "master_volume"})
        elif sec == "audio_bar":
            extras.append({"type": "seg", "id": "s:ab.style", "label": "频谱样式", "options": [("bars", "柱状"), ("wave", "波纹"), ("dots", "星点")], "val": d["audio_bar"]["style"], "sec": "audio_bar", "field": "style"})
            extras.append({"type": "slider", "id": "sl:ab.count", "label": "频谱柱数量", "val": d["audio_bar"]["bar_count"], "min": 12, "max": 64, "unit": "根", "sec": "audio_bar", "field": "bar_count"})
        elif sec == "interaction":
            extras.append({
                "type": "seg",
                "id": "s:int.box_style",
                "label": "收纳盒样式",
                "options": list(BOX_STYLE_OPTIONS),
                "val": d["interaction"].get("box_style", "normal"),
                "sec": "interaction",
                "field": "box_style",
            })
            extras.append({"type": "slider", "id": "sl:int.snap", "label": "四角磁吸距离", "val": d["interaction"]["snap_threshold"], "min": 24, "max": 80, "unit": "px", "sec": "interaction", "field": "snap_threshold"})
        elif sec == "wallpaper":
            wp_path = str(d["wallpaper"].get("image_path") or "").strip()
            wp_name = Path(wp_path).name if wp_path else "未选择图片"
            if len(wp_name) > 16:
                wp_name = wp_name[:14] + "..."
            extras.append({"type": "seg", "id": "s:wp.mode", "label": "壁纸来源", "options": [("image", "静态图片"), ("wallpaper_engine", "Wallpaper Engine")], "val": d["wallpaper"]["source_mode"], "sec": "wallpaper", "field": "source_mode"})
            extras.append({"type": "slider", "id": "sl:wp.dim", "label": "暗化护眼遮罩", "val": d["wallpaper"]["dim_percent"], "min": 0, "max": 80, "unit": "%", "sec": "wallpaper", "field": "dim_percent"})
            extras.append({"type": "actions", "id": "act:wallpaper", "label": "壁纸资源", "hint": wp_name, "buttons": [("act:wp_pick", "选择本地图片")]})
        elif sec == "ai":
            ai_prov = str(d["ai"].get("provider") or "local")
            extras.append({"type": "seg", "id": "s:ai.provider", "label": "服务提供方", "options": [("local", "本地规则"), ("openai", "OpenAI"), ("deepseek", "DeepSeek"), ("custom", "自定义")], "val": ai_prov, "sec": "ai", "field": "provider"})
        elif sec == "general":
            extras.append({"type": "seg", "id": "s:gen.lang", "label": "界面语言", "options": [("zh_CN", "简体中文"), ("en_US", "English")], "val": d["general"]["language"], "sec": "general", "field": "language"})
            extras.append({"type": "slider", "id": "sl:gen.bak", "label": "自动备份周期", "val": d["general"]["backup_interval_days"], "min": 1, "max": 30, "unit": "天", "sec": "general", "field": "backup_interval_days"})
        return toggles, extras

    def _interp_arc_point(self, slot_f: float) -> tuple[float, float]:
        sf = max(0.0, min(5.0, float(slot_f)))
        i0 = int(math.floor(sf))
        i1 = min(5, i0 + 1)
        frac = sf - i0
        x0, y0 = ARC_SLOTS[i0]
        x1, y1 = ARC_SLOTS[i1]
        return x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac

    def get_tooltip_sprite(self, text: str) -> Image.Image:
        key = (self.model.mode, text)
        cached = self._tooltip_cache.get(key)
        if cached is not None:
            return cached
        pal = PALETTES[self.model.mode]
        tw = max(72, int(round(len(text) * 13.0 + 22.0)))
        th = 26
        img = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
        d = ImageDraw.Draw(img, "RGBA")
        d.rounded_rectangle([0, 0, tw - 1, th - 1], radius=12, fill=pal["tooltip_bg"], outline=pal["gold_line"], width=1)
        self._draw_text(d, (tw * 0.5, th * 0.5), text, self.fonts["small"], pal["text_main"], None, anchor="mm")
        if len(self._tooltip_cache) >= 48:
            self._tooltip_cache.clear()
        self._tooltip_cache[key] = img
        return img

    def render_ui_overlays(
        self,
        now: float,
        *,
        content_alpha: float = 1.0,
        theme_rot_deg: float = 0.0,
        draw_nav_ring: bool = True,
        apply_page_fade: bool = True,
        include_hover: bool = True,
    ) -> tuple[Image.Image, Image.Image]:
        """分别绘制纯透明 (新月前景图标层, 右侧主内容前景控件层) 并拆分独立缓存。"""
        m = self.model
        pal = PALETTES[m.mode]
        eff_hover = m.hover_id if include_hover else None
        nav_hover = eff_hover if (eff_hover or "").startswith("nav:") else None
        panel_hover = eff_hover if not (eff_hover or "").startswith("nav:") else None
        ring_slot = m.nav_ring_pos(now) if draw_nav_ring else 0.0

        cresc_key = (
            m.mode,
            m.active_section,
            m.nav_scroll,
            nav_hover,
            bool(draw_nav_ring),
            round(ring_slot, 3) if draw_nav_ring else 0.0,
        )
        if self._cresc_cache_key == cresc_key and self._cresc_cache_img is not None:
            cresc_ui = self._cresc_cache_img
        else:
            cresc_ui = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            dc = ImageDraw.Draw(cresc_ui, "RGBA")
            cresc_hits: list[tuple[str, tuple[float, float, float, float], dict[str, Any]]] = [
                ("nav_wheel_zone", (30.0, 60.0, 185.0, 520.0), {}),
            ]
            start_idx = m.nav_scroll
            if start_idx > 0:
                dc.line([(132, 86), (138, 79), (144, 86)], fill=pal["gold_line"], width=2)
            if start_idx + 6 < len(SETTINGS_SECTIONS):
                dc.line([(132, 482), (138, 489), (144, 482)], fill=pal["gold_line"], width=2)

            if draw_nav_ring and -0.4 <= ring_slot <= 5.4:
                rx_c, ry_c = self._interp_arc_point(ring_slot)
                dc.ellipse([rx_c - 26, ry_c - 26, rx_c + 26, ry_c + 26], fill=pal["nav_active_glow"])
                dc.arc([rx_c - 21, ry_c - 21, rx_c + 21, ry_c + 21], start=-30, end=270, fill=pal["nav_active_ring"], width=3)
                dc.arc([rx_c - 17, ry_c - 17, rx_c + 17, ry_c + 17], start=110, end=360, fill=(255, 240, 180, 210), width=2)

            nav_tooltip: tuple[float, float, str] | None = None
            for slot_i in range(6):
                sec_idx = start_idx + slot_i
                if sec_idx >= len(SETTINGS_SECTIONS):
                    break
                sec = SETTINGS_SECTIONS[sec_idx]
                skey = sec["key"]
                cx, cy = ARC_SLOTS[slot_i]
                hit_id = f"nav:{skey}"
                is_active = skey == m.active_section
                is_hover = hit_id == nav_hover
                if is_hover and not is_active:
                    dc.ellipse([cx - 19, cy - 19, cx + 19, cy + 19], fill=(255, 232, 160, 56), outline=pal["gold_line"], width=1)
                icon_col = (255, 246, 206, 255) if (is_active or is_hover) else pal["nav_icon"]
                _draw_nav_vector_icon(dc, skey, cx + 1, cy + 1, 10.5, pal["text_shadow"], 2)
                _draw_nav_vector_icon(dc, skey, cx, cy, 10.5, icon_col, 2)
                cresc_hits.append((hit_id, (cx - 28, cy - 28, cx + 28, cy + 28), {"key": skey, "label": sec["label"]}))
                if is_hover:
                    nav_tooltip = (cx + 28, cy, sec["label"])

            if nav_tooltip is not None:
                tx, ty, txt = nav_tooltip
                tw = max(72.0, len(txt) * 13.0 + 20.0)
                th = 24.0
                rx1 = min(CANVAS_W - tw - 12, max(12.0, tx))
                ry1 = min(CANVAS_H - th - 12, max(12.0, ty - th * 0.5))
                dc.rounded_rectangle([rx1, ry1, rx1 + tw, ry1 + th], radius=12, fill=pal["tooltip_bg"], outline=pal["gold_line"], width=1)
                self._draw_text(dc, (rx1 + tw * 0.5, ry1 + th * 0.5), txt, self.fonts["small"], pal["text_main"], None, anchor="mm")

            self._cresc_cache_key = cresc_key
            self._cresc_cache_img = cresc_ui
            self._cresc_hitboxes = cresc_hits

        fade_k = (_clamp01((now - m.page_fade_start) / 0.20) if m.page_fade_start > 0 else 1.0) if apply_page_fade else 1.0
        eff_alpha = _clamp01(content_alpha * _ease_out_cubic(fade_k))
        toggle_animating = m.is_toggle_animating(now)
        panel_key = (
            m.mode,
            m.active_section,
            m.subbar_open,
            m.active_sub_key,
            panel_hover,
            m.status_text,
            m.clipboard_count() if m.active_section == "clipboard" else None,
            round(eff_alpha, 2),
            round(theme_rot_deg, 1),
            m._revision,
            json.dumps(m.data.get(m.active_section), sort_keys=True, ensure_ascii=False)
            if m.active_section in m.data
            else "",
        )
        if (not toggle_animating) and self._panel_cache_key == panel_key and self._panel_cache_img is not None:
            panel_ui = self._panel_cache_img
        else:
            panel_ui = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            dp = ImageDraw.Draw(panel_ui, "RGBA")
            panel_hits: list[tuple[str, tuple[float, float, float, float], dict[str, Any]]] = [
                ("drag_area", (200.0, 62.0, 740.0, 118.0), {}),
            ]
            hover_tooltip: tuple[float, float, str] | None = None

            if m.active_section == "pet" and m.subbar_open:
                sub_pts = [(176.0, 154.0), (160.0, 232.0), (160.0, 314.0), (176.0, 392.0)]
                dp.line(_cubic_bezier((186.0, 126.0), (138.0, 212.0), (138.0, 334.0), (186.0, 420.0), 24), fill=pal["subarc_edge"], width=2, joint="curve")
                sub_items = [(k, get_pet_style_meta(k)["label"]) for k in PET_STYLE_ORDER]
                sub_title = "伴侣形象"
                dp.rounded_rectangle([176.0, 100.0, 252.0, 124.0], radius=12, fill=pal["tooltip_bg"], outline=pal["gold_line_soft"], width=1)
                self._draw_text(dp, (214.0, 112.0), sub_title, self.fonts["small"], pal["accent_text"], pal["text_shadow"], anchor="mm")

                for idx, (sub_k, sub_lbl) in enumerate(sub_items[:4]):
                    sx, sy = sub_pts[idx]
                    sid = f"sub:{sub_k}"
                    s_act = sub_k == m.active_sub_key
                    s_hov = sid == panel_hover
                    pill_w, pill_h = 84.0, 34.0
                    px1 = sx - 16.0
                    py1 = sy - pill_h * 0.5
                    px2 = px1 + pill_w + 16.0
                    py2 = py1 + pill_h
                    bg = pal["pill_active"] if s_act else (pal["subarc_bg"] if not s_hov else (pal["subarc_bg"][0] + 18, pal["subarc_bg"][1] + 20, pal["subarc_bg"][2] + 28, 232))
                    edge = pal["nav_active_ring"] if s_act else pal["subarc_edge"]
                    dp.rounded_rectangle([px1, py1, px2, py2], radius=17, fill=bg, outline=edge, width=2 if (s_act or s_hov) else 1)
                    panel_ui.alpha_composite(self._get_pet_icon(sub_k, 26), dest=(int(px1 + 5), int(sy - 13)))
                    text_x = px1 + 35
                    self._draw_text(dp, (text_x, sy), sub_lbl, self.fonts["small"], pal["text_main"], pal["text_shadow"], anchor="lm")
                    panel_hits.append((sid, (px1, py1, px2, py2), {"sub_key": sub_k, "label": sub_lbl}))

            hdr_btns = [
                ("hdr:theme", "theme_to_day" if m.mode == "night" else "theme_to_night", 764.0, 96.0, "切至白天模式" if m.mode == "night" else "切至夜间模式"),
                ("hdr:reset", "reset", 812.0, 96.0, "恢复默认"),
                ("hdr:min", "minimize", 860.0, 96.0, "最小化为金星珠"),
                ("hdr:close", "close", 908.0, 96.0, "关闭设置"),
            ]
            for bid, icon_k, bx, by, tip_txt in hdr_btns:
                hov = bid == panel_hover
                if hov:
                    dp.ellipse([bx - 15, by - 15, bx + 15, by + 15], fill=(255, 224, 140, 62), outline=pal["gold_line"], width=1)
                col = pal["accent_text"] if (bid == "hdr:theme" or hov) else pal["text_main"]
                _draw_header_icon(dp, icon_k, bx, by, 1.05, col, 2, rot_deg=(theme_rot_deg if bid == "hdr:theme" else 0.0))
                panel_hits.append((bid, (bx - 16, by - 16, bx + 16, by + 16), {"tip": tip_txt}))
                if hov:
                    hover_tooltip = (bx, by + 26, tip_txt)

            if eff_alpha >= 0.999:
                content_layer = panel_ui
                dcon = dp
            else:
                content_layer = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
                dcon = ImageDraw.Draw(content_layer, "RGBA")

            content_left = 342.0 if not (m.active_section == "pet" and m.subbar_open) else 356.0
            sec_meta = next(s for s in SETTINGS_SECTIONS if s["key"] == m.active_section)
            self._draw_text(dcon, (content_left, 134.0), sec_meta["label"], self.fonts["title"], pal["text_main"], pal["text_shadow"], anchor="lm")
            self._draw_text(dcon, (content_left + dcon.textlength(sec_meta["label"], font=self.fonts["title"]) + 14, 138.0), sec_meta["kicker"].title(), self.fonts["tiny"], pal["accent_text"], pal["text_shadow"], anchor="lm")
            self._draw_text(dcon, (content_left, 160.0), sec_meta["subtitle"], self.fonts["small"], pal["text_sub"], pal["text_shadow"], anchor="lm")

            if m.active_section == "pet":
                pet_card_x, pet_card_y = 292.0, 286.0
                dcon.ellipse([pet_card_x - 38, pet_card_y - 38, pet_card_x + 38, pet_card_y + 38], fill=(20, 32, 68, 195) if m.mode == "night" else (64, 68, 124, 195), outline=pal["gold_line"], width=2)
                dcon.ellipse([pet_card_x - 42, pet_card_y - 42, pet_card_x + 42, pet_card_y + 42], outline=pal["gold_line_soft"], width=1)
                content_layer.alpha_composite(self._get_pet_icon(m.data["pet"]["style"], 52), dest=(int(pet_card_x - 26), int(pet_card_y - 26)))
                pet_lbl = get_pet_style_meta(m.data["pet"]["style"])["label"]
                dcon.rounded_rectangle([pet_card_x - 42, pet_card_y + 42, pet_card_x + 42, pet_card_y + 64], radius=11, fill=pal["tooltip_bg"], outline=pal["gold_line_soft"], width=1)
                self._draw_text(dcon, (pet_card_x, pet_card_y + 53), pet_lbl, self.fonts["small"], pal["accent_text"], pal["text_shadow"], anchor="mm")

            toggles, extras = self._build_section_controls()
            cols = 2 if len(toggles) <= 6 else 3
            col_gap = 20.0
            total_w = 944.0 - content_left
            col_w = (total_w - col_gap * (cols - 1)) / cols
            row_h = 38.0
            start_y = 192.0
            for idx, item in enumerate(toggles[:9]):
                c_idx = idx // 3 if cols == 3 else idx % 2
                r_idx = idx % 3 if cols == 3 else idx // 2
                ix = content_left + c_idx * (col_w + col_gap)
                iy = start_y + r_idx * row_h
                on = bool(item["val"])
                prog = m.toggle_progress(item["id"], on, now)
                _draw_star_glyph(dcon, ix + 6, iy + 11, 5.2, pal["star_on"] if on else pal["star_off"], outline=pal["star_off"], filled=on)
                lbl_col = pal["text_main"] if (on or item["id"] == panel_hover) else pal["text_sub"]
                self._draw_text(dcon, (ix + 18, iy + 11), item["label"], self.fonts["item_bold"] if on else self.fonts["item"], lbl_col, pal["text_shadow"], anchor="lm")
                tx = ix + col_w - 46.0
                self._draw_toggle_anim(content_layer, tx, iy, prog, pal, hovered=(item["id"] == panel_hover))
                panel_hits.append((item["id"], (ix, iy - 2, tx + 48, iy + 24), {"item": item}))
                dcon.line([(ix, iy + 29), (ix + col_w, iy + 29)], fill=(176, 204, 248, 60), width=1)

            ey = 316.0
            for ext in extras[:3]:
                if ext["type"] == "seg":
                    self._draw_text(dcon, (content_left, ey + 13), ext["label"], self.fonts["small"], pal["text_sub"], pal["text_shadow"], anchor="lm")
                    ox = content_left + 104.0
                    for opt_k, opt_lbl in ext["options"]:
                        ow = max(62.0, len(opt_lbl) * 14.0 + 22.0)
                        act = opt_k == ext["val"]
                        sid = f"{ext['id']}:{opt_k}"
                        bg = pal["pill_active"] if act else pal["pill_bg"]
                        edge = pal["nav_active_ring"] if act else pal["gold_line_soft"]
                        dcon.rounded_rectangle([ox, ey, ox + ow, ey + 26], radius=13, fill=bg, outline=edge, width=2 if (act or sid == panel_hover) else 1)
                        self._draw_text(dcon, (ox + ow * 0.5, ey + 13), opt_lbl, self.fonts["small"], pal["text_main"], pal["text_shadow"], anchor="mm")
                        panel_hits.append((sid, (ox, ey, ox + ow, ey + 26), {"ext": ext, "opt": opt_k}))
                        ox += ow + 8.0
                    ey += 38.0
                elif ext["type"] == "slider":
                    self._draw_text(dcon, (content_left, ey + 10), ext["label"], self.fonts["small"], pal["text_sub"], pal["text_shadow"], anchor="lm")
                    sx1 = content_left + 126.0
                    sx2 = 868.0
                    sy = ey + 11.0
                    ratio = _clamp01((ext["val"] - ext["min"]) / max(1, ext["max"] - ext["min"]))
                    fill_x = sx1 + (sx2 - sx1) * ratio
                    dcon.rounded_rectangle([sx1, sy - 3, sx2, sy + 3], radius=3, fill=pal["toggle_off_bg"], outline=pal["gold_line_soft"], width=1)
                    if fill_x > sx1 + 2:
                        dcon.rounded_rectangle([sx1, sy - 3, fill_x, sy + 3], radius=3, fill=pal["toggle_on_bg"])
                    dcon.ellipse([fill_x - 8, sy - 8, fill_x + 8, sy + 8], fill=pal["toggle_on_knob"], outline=pal["nav_active_ring"], width=2)
                    self._draw_text(dcon, (sx2 + 16, sy), f"{ext['val']}{ext['unit']}", self.fonts["small"], pal["accent_text"], pal["text_shadow"], anchor="lm")
                    panel_hits.append((ext["id"], (sx1 - 10, ey - 2, sx2 + 10, ey + 24), {"ext": ext, "sx1": sx1, "sx2": sx2}))
                    ey += 36.0
                elif ext["type"] == "actions":
                    self._draw_text(dcon, (content_left, ey + 13), ext["label"], self.fonts["small"], pal["text_sub"], pal["text_shadow"], anchor="lm")
                    hint = str(ext.get("hint") or "")
                    bx = content_left + 104.0
                    if hint:
                        self._draw_text(dcon, (bx, ey + 13), hint, self.fonts["small"], pal["accent_text"], pal["text_shadow"], anchor="lm")
                        bx += dcon.textlength(hint, font=self.fonts["small"]) + 16.0
                    for bid, blbl in ext.get("buttons", []):
                        bw = max(78.0, dcon.textlength(blbl, font=self.fonts["small"]) + 24.0)
                        hov = bid == panel_hover
                        dcon.rounded_rectangle(
                            [bx, ey, bx + bw, ey + 26],
                            radius=13,
                            fill=pal["pill_bg"],
                            outline=pal["nav_active_ring"] if hov else pal["gold_line"],
                            width=2 if hov else 1,
                        )
                        self._draw_text(dcon, (bx + bw * 0.5, ey + 13), blbl, self.fonts["small"], pal["text_main"], pal["text_shadow"], anchor="mm")
                        panel_hits.append((bid, (bx, ey, bx + bw, ey + 26), {}))
                        bx += bw + 10.0
                    ey += 36.0

            self._draw_text(dcon, (content_left, 444.0), m.status_text, self.fonts["small"], pal["text_sub"], pal["text_shadow"], anchor="lm")
            for b_id, b_lbl, bx1, primary in (("btn:save", "保存设置", 764.0, True), ("btn:cancel", "取消", 862.0, False)):
                bw = 86.0 if primary else 68.0
                by1, by2 = 428.0, 458.0
                hov = b_id == panel_hover
                fill = pal["btn_primary"] if primary else pal["btn_secondary"]
                outline = pal["nav_active_ring"] if (primary or hov) else pal["gold_line_soft"]
                dcon.rounded_rectangle([bx1, by1, bx1 + bw, by2], radius=15, fill=fill, outline=outline, width=2 if hov else 1)
                self._draw_text(dcon, (bx1 + bw * 0.5, (by1 + by2) * 0.5), b_lbl, self.fonts["small"], pal["text_main"], pal["text_shadow"], anchor="mm")
                panel_hits.append((b_id, (bx1, by1, bx1 + bw, by2), {}))

            if content_layer is not panel_ui:
                if eff_alpha < 0.999:
                    a_ch = content_layer.getchannel("A").point(lambda a: int(a * eff_alpha))
                    content_layer.putalpha(a_ch)
                panel_ui.alpha_composite(content_layer)

            if hover_tooltip is not None and eff_alpha > 0.4:
                tx, ty, txt = hover_tooltip
                tw = max(72.0, len(txt) * 13.0 + 20.0)
                th = 24.0
                rx1 = min(CANVAS_W - tw - 12, max(12.0, tx))
                ry1 = min(CANVAS_H - th - 12, max(12.0, ty - th * 0.5))
                dp.rounded_rectangle([rx1, ry1, rx1 + tw, ry1 + th], radius=12, fill=pal["tooltip_bg"], outline=pal["gold_line"], width=1)
                self._draw_text(dp, (rx1 + tw * 0.5, ry1 + th * 0.5), txt, self.fonts["small"], pal["text_main"], None, anchor="mm")

            if not toggle_animating:
                self._panel_cache_key = panel_key
                self._panel_cache_img = panel_ui
            self._panel_hitboxes = panel_hits

        self.hitboxes = [*self._panel_hitboxes, *self._cresc_hitboxes]
        return cresc_ui, panel_ui

    def compose_stage(
        self,
        now: float,
        *,
        expand_p: float = 1.0,
        collapse_p: float = 0.0,
        orb_pos: tuple[float, float] = (ORB_DEFAULT_X, ORB_DEFAULT_Y),
        rx_deg: float = 0.0,
        ry_deg: float = 0.0,
        pointer_xy: tuple[float, float] | None = None,
        theme_blend_from: tuple[Image.Image, float] | None = None,
        target_size: tuple[int, int] = (CANVAS_W, CANVAS_H),
    ) -> tuple[Image.Image, tuple[float, ...]]:
        """合成完整动效帧并应用 3D 透视，返回 (target_size RGBA, inv_homography)。"""
        m = self.model
        ox, oy = orb_pos

        if collapse_p >= 0.999:
            self.last_parallax = (0, 0)
            orb_img = render_golden_orb((CANVAS_W, CANVAS_H), (ox, oy), 22.0, now, intensity=1.0)
            if target_size != (CANVAS_W, CANVAS_H):
                orb_img = orb_img.resize(target_size, resample=Image.Resampling.BILINEAR)
            return orb_img, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)

        cresc_art, panel_art = self.backdrop_builder.get_layers(m.mode)

        if pointer_xy is not None and expand_p >= 0.98 and collapse_p <= 0.001:
            nx = max(-1.0, min(1.0, (pointer_xy[0] - PIVOT_X) / (CANVAS_W * 0.44)))
            ny = max(-1.0, min(1.0, (pointer_xy[1] - PIVOT_Y) / (CANVAS_H * 0.42)))
            par_x, par_y = int(round(nx * PARALLAX_X)), int(round(ny * PARALLAX_Y))
        else:
            par_x, par_y = 0, 0
        self.last_parallax = (par_x, par_y)

        theme_t = 1.0
        theme_rot = 0.0
        if theme_blend_from is not None:
            _prev_img, t0_theme = theme_blend_from
            theme_t = _ease_in_out_cubic((now - t0_theme) / 0.42)
            theme_rot = (1.0 - theme_t) * 180.0

        content_alpha = _clamp01((expand_p - 0.58) / 0.36) if expand_p < 1.0 else 1.0
        cresc_ui, panel_ui = self.render_ui_overlays(now, content_alpha=content_alpha, theme_rot_deg=theme_rot)
        shadow_at = (int(round(-par_x * 0.45)), int(round(-par_y * 0.45)))

        # 常态与倾斜态：真 3D 双平面分开透视（底板+流体羽浪+落影+星尘在 z=0；纯文字控件在 z=UI_FLOAT_Z）
        if expand_p >= 0.999 and collapse_p <= 0.001 and theme_blend_from is None:
            bg_frame = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            draw_flow_paths_cpu(bg_frame, self._flow_paths, now, m.mode, 1.0, sparks=False, layer_filter=("deep",))
            bg_frame.alpha_composite(panel_art)
            bg_frame.alpha_composite(cresc_art)
            draw_flow_paths_cpu(bg_frame, self._flow_paths, now, m.mode, 1.0, sparks=True, layer_filter=("body", "crest"))
            self.starfield.draw_on(bg_frame, now, panel_art.getchannel("A"), m.mode, opacity=1.0)
            bg_frame.alpha_composite(self._float_shadow("panel", panel_ui), dest=shadow_at)
            bg_frame.alpha_composite(self._float_shadow("cresc", cresc_ui), dest=shadow_at)

            ui_frame = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            ui_frame.alpha_composite(panel_ui, dest=(par_x, par_y))
            ui_frame.alpha_composite(cresc_ui, dest=(par_x, par_y))

            tw, th = target_size
            sx = float(CANVAS_W) / float(tw)
            sy = float(CANVAS_H) / float(th)
            if abs(rx_deg) < 0.04 and abs(ry_deg) < 0.04:
                bg_tilted = bg_frame if target_size == (CANVAS_W, CANVAS_H) else bg_frame.resize(target_size, resample=Image.Resampling.BILINEAR)
            else:
                inv_bg_base, _ = compute_tilt_coeffs(CANVAS_W, CANVAS_H, rx_deg, ry_deg, z_offset=0.0)
                a, b, c, d, e, f, g, h = inv_bg_base
                bg_tilted = bg_frame.transform(
                    (tw, th),
                    Image.Transform.PERSPECTIVE,
                    (a * sx, b * sy, c, d * sx, e * sy, f, g * sx, h * sy),
                    resample=Image.Resampling.BILINEAR,
                )

            inv_ui_base, _ = compute_tilt_coeffs(CANVAS_W, CANVAS_H, rx_deg, ry_deg, z_offset=UI_FLOAT_Z)
            ua, ub, uc, ud, ue, uf, ug, uh = inv_ui_base
            ui_tilted = ui_frame.transform(
                (tw, th),
                Image.Transform.PERSPECTIVE,
                (ua * sx, ub * sy, uc, ud * sx, ue * sy, uf, ug * sx, uh * sy),
                resample=Image.Resampling.BILINEAR,
            )
            tilted = bg_tilted.copy()
            tilted.alpha_composite(ui_tilted)
            inv_c_phys = compute_tilt_coeffs(tw, th, rx_deg, ry_deg, z_offset=UI_FLOAT_Z * (tw / float(CANVAS_W)))[0]
            if pointer_xy is not None:
                sc_x = tw / float(CANVAS_W)
                px, py = pointer_xy[0] * sc_x, pointer_xy[1] * sc_x
                if 40 <= px <= tw - 40 and 40 <= py <= th - 40:
                    box_r = int(round(88 * sc_x))
                    x1, y1 = max(0, int(px - box_r)), max(0, int(py - box_r))
                    x2, y2 = min(tw, int(px + box_r)), min(th, int(py + box_r))
                    bw, bh = x2 - x1, y2 - y1
                    if bw > 4 and bh > 4:
                        crop = tilted.crop((x1, y1, x2, y2))
                        glow = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
                        gd = ImageDraw.Draw(glow)
                        lcx, lcy = px - x1, py - y1
                        for rad, al in ((box_r, 12), (box_r * 0.54, 16), (box_r * 0.20, 22)):
                            gd.ellipse([lcx - rad, lcy - rad, lcx + rad, lcy + rad], fill=(255, 226, 150, al))
                        glow.putalpha(ImageChops.darker(glow.getchannel("A"), crop.getchannel("A")))
                        crop.alpha_composite(glow)
                        tilted.paste(crop, (x1, y1))
            return tilted, inv_c_phys

        flow_vis = _clamp01((expand_p - 0.88) / 0.12) if (expand_p >= 0.88 and collapse_p <= 0.001) else 0.0

        panel_comp = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
        if flow_vis > 0.01:
            draw_flow_paths_cpu(panel_comp, self._main_flow_paths, now, m.mode, flow_vis, sparks=False, layer_filter=("deep",))
        panel_comp.alpha_composite(panel_art)
        if flow_vis > 0.01:
            draw_flow_paths_cpu(panel_comp, self._main_flow_paths, now, m.mode, flow_vis, sparks=True, layer_filter=("body", "crest"))
        self.starfield.draw_on(panel_comp, now, panel_art.getchannel("A"), m.mode, opacity=min(1.0, expand_p * 1.3))
        panel_comp.alpha_composite(self._float_shadow("panel", panel_ui), dest=shadow_at)
        panel_comp.alpha_composite(panel_ui, dest=(par_x, par_y))

        cresc_comp = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
        if flow_vis > 0.01:
            draw_flow_paths_cpu(cresc_comp, self._crescent_flow_paths, now, m.mode, flow_vis, sparks=False, layer_filter=("deep",))
        cresc_comp.alpha_composite(cresc_art)
        if flow_vis > 0.01:
            draw_flow_paths_cpu(cresc_comp, self._crescent_flow_paths, now, m.mode, flow_vis, sparks=False, layer_filter=("body", "crest"))
        cresc_comp.alpha_composite(self._float_shadow("cresc", cresc_ui), dest=shadow_at)
        cresc_comp.alpha_composite(cresc_ui, dest=(par_x, par_y))

        if expand_p < 0.999:
            ep = _clamp01(expand_p)
            field = self.backdrop_builder.get_reveal_field()
            thresh = ep * 268.0
            soft = 64.0
            lut = [int(255.0 * _clamp01((thresh - i + soft) / soft)) for i in range(256)]
            dyn_mask = field.point(lut)
            panel_comp.putalpha(ImageChops.darker(panel_comp.getchannel("A"), dyn_mask))

            cp = _ease_out_cubic((ep - 0.24) / 0.62)
            frame = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            if cp > 0.02:
                slide_dx = int(round((1.0 - cp) * 95.0))
                if cp < 0.99:
                    cresc_comp.putalpha(cresc_comp.getchannel("A").point(lambda a: int(a * cp)))
                frame.alpha_composite(panel_comp)
                frame.alpha_composite(cresc_comp, dest=(slide_dx, 0))
            else:
                frame.alpha_composite(panel_comp)

            orb_fade = 1.0 - _ease_in_out_cubic((ep - 0.12) / 0.36)
            if orb_fade > 0.01:
                orb_r = 22.0 + ep * 32.0
                orb_cx = ox + (SWIRL_CENTER_X - ox) * _ease_out_cubic(min(1.0, ep / 0.28))
                orb_cy = oy + (SWIRL_CENTER_Y - oy) * _ease_out_cubic(min(1.0, ep / 0.28))
                frame.alpha_composite(render_golden_orb((CANVAS_W, CANVAS_H), (orb_cx, orb_cy), orb_r, now, intensity=orb_fade))
        else:
            frame = panel_comp
            frame.alpha_composite(cresc_comp)

        if theme_blend_from is not None and theme_t < 0.999:
            prev_img, _ = theme_blend_from
            frame = Image.blend(prev_img, frame, theme_t)
            ring_r = 24.0 + theme_t * 920.0
            ring_a = int(170 * math.sin(theme_t * math.pi))
            if ring_a > 4:
                rip = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
                rd = ImageDraw.Draw(rip, "RGBA")
                rd.ellipse([764.0 - ring_r, 96.0 - ring_r, 764.0 + ring_r, 96.0 + ring_r], outline=(255, 224, 134, ring_a), width=18)
                rip = rip.filter(ImageFilter.GaussianBlur(radius=8))
                rip.putalpha(ImageChops.darker(rip.getchannel("A"), frame.getchannel("A")))
                frame.alpha_composite(rip)

        if collapse_p > 0.001:
            cp = _clamp01(collapse_p)
            head_t = _ease_in_out_cubic(min(1.0, cp / 0.65))
            tail_t = _ease_in_out_cubic(max(0.0, (cp - 0.16) / 0.66))
            src = [(0.0, 0.0), (float(CANVAS_W), 0.0), (float(CANVAS_W), float(CANVAS_H)), (0.0, float(CANVAS_H))]
            dst = [
                (0.0 + (ox - 240.0) * tail_t, 0.0 + (oy + 115.0) * tail_t),
                (CANVAS_W + (ox + 16.0 - CANVAS_W) * head_t, 0.0 + (oy - 22.0) * head_t),
                (CANVAS_W + (ox + 34.0 - CANVAS_W) * head_t, CANVAS_H + (oy + 16.0 - CANVAS_H) * head_t),
                (0.0 + (ox - 190.0) * tail_t, CANVAS_H + (oy + 165.0) * tail_t),
            ]
            coeffs = _solve_homography(src, dst)
            warped = frame.transform((CANVAS_W, CANVAS_H), Image.Transform.PERSPECTIVE, coeffs, resample=Image.Resampling.BILINEAR)
            panel_fade = 1.0 - _clamp01((cp - 0.56) / 0.30)
            if panel_fade < 0.999:
                warped.putalpha(warped.getchannel("A").point(lambda a: int(a * panel_fade)))
            if cp > 0.08:
                comet_a = int(190 * math.sin(min(1.0, cp / 0.88) * math.pi))
                comet = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
                cd = ImageDraw.Draw(comet, "RGBA")
                tail_x = ox - 230.0 * (1.0 - tail_t * 0.72)
                tail_y = oy + 125.0 * (1.0 - tail_t * 0.72)
                cd.line([(tail_x, tail_y), (ox, oy)], fill=(255, 224, 134, comet_a), width=20)
                comet = comet.filter(ImageFilter.GaussianBlur(radius=7))
                warped.alpha_composite(comet)
            orb_in = _ease_out_cubic((cp - 0.30) / 0.46)
            if orb_in > 0.01:
                warped.alpha_composite(render_golden_orb((CANVAS_W, CANVAS_H), (ox, oy), 28.0 - 6.0 * orb_in, now, intensity=orb_in))
            frame = warped

        tw, th = target_size
        if abs(rx_deg) < 0.04 and abs(ry_deg) < 0.04:
            if target_size != (CANVAS_W, CANVAS_H):
                frame = frame.resize(target_size, resample=Image.Resampling.BILINEAR)
            return frame, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)

        inv_c_base, _ = compute_tilt_coeffs(CANVAS_W, CANVAS_H, rx_deg, ry_deg)
        sx = float(CANVAS_W) / float(tw)
        sy = float(CANVAS_H) / float(th)
        a, b, c, d, e, f, g, h = inv_c_base
        inv_scaled = (a * sx, b * sy, c, d * sx, e * sy, f, g * sx, h * sy)
        tilted = frame.transform((tw, th), Image.Transform.PERSPECTIVE, inv_scaled, resample=Image.Resampling.BILINEAR)
        inv_c_phys, _ = compute_tilt_coeffs(tw, th, rx_deg, ry_deg)
        if pointer_xy is not None:
            sc_x = tw / float(CANVAS_W)
            px, py = pointer_xy[0] * sc_x, pointer_xy[1] * sc_x
            if 40 <= px <= tw - 40 and 40 <= py <= th - 40:
                box_r = int(round(88 * sc_x))
                x1, y1 = max(0, int(px - box_r)), max(0, int(py - box_r))
                x2, y2 = min(tw, int(px + box_r)), min(th, int(py + box_r))
                bw, bh = x2 - x1, y2 - y1
                if bw > 4 and bh > 4:
                    crop = tilted.crop((x1, y1, x2, y2))
                    glow = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
                    gd = ImageDraw.Draw(glow)
                    lcx, lcy = px - x1, py - y1
                    for rad, al in ((box_r, 12), (box_r * 0.54, 16), (box_r * 0.20, 22)):
                        gd.ellipse([lcx - rad, lcy - rad, lcx + rad, lcy + rad], fill=(255, 226, 150, al))
                    glow.putalpha(ImageChops.darker(glow.getchannel("A"), crop.getchannel("A")))
                    crop.alpha_composite(glow)
                    tilted.paste(crop, (x1, y1))
        return tilted, inv_c_phys


# ---------------- Win32 分层窗口（非阻塞融入 Tk 主循环） ----------------

_P = ctypes.c_void_p
_I = ctypes.c_int
_U32 = ctypes.c_uint32
_LRESULT = ctypes.c_ssize_t
_WPARAM = ctypes.c_size_t
_LPARAM = ctypes.c_ssize_t
_HWND = wt.HWND

WS_POPUP = 0x80000000
WS_MINIMIZEBOX = 0x00020000
WS_SYSMENU = 0x00080000
WS_EX_LAYERED = 0x00080000

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_NCDESTROY = 0x0082
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_MOUSELEAVE = 0x02A3
WM_CAPTURECHANGED = 0x0215
TME_LEAVE = 0x00000002
SW_SHOW = 5
ULW_ALPHA = 2

_WNDPROC_TYPE = ctypes.WINFUNCTYPE(_LRESULT, _HWND, wt.UINT, _WPARAM, _LPARAM)
_USER32_MOD = ctypes.WinDLL("user32", use_last_error=True)
_DEF_WNDPROC = _USER32_MOD.DefWindowProcW
_DEF_WNDPROC.argtypes = [_HWND, wt.UINT, _WPARAM, _LPARAM]
_DEF_WNDPROC.restype = _LRESULT

_CLASS_REGISTERED = False
_INSTANCES: dict[int, weakref.ref["StarrySettingsDialog"]] = {}


def _global_starry_wndproc(hwnd, msg, wp, lp):
    key = int(hwnd or 0)
    ref = _INSTANCES.get(key)
    inst = ref() if ref is not None else None
    if msg == WM_NCDESTROY:
        _INSTANCES.pop(key, None)
    if inst is not None:
        handled, res = inst._handle_win32_message(hwnd, msg, wp, lp)
        if handled:
            return res
    return _DEF_WNDPROC(hwnd, msg, wp, lp)


# 模块级永驻回调引用，防止实例销毁/GC 后全局 WNDCLASS 持有的函数指针变成悬空野指针
_GLOBAL_WNDPROC_REF = _WNDPROC_TYPE(_global_starry_wndproc)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", _WNDPROC_TYPE),
        ("cbClsExtra", _I),
        ("cbWndExtra", _I),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class _TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("hwndTrack", wt.HWND),
        ("dwHoverTime", wt.DWORD),
    ]


class _BitmapHeader(ctypes.Structure):
    _fields_ = [
        ("size", _U32),
        ("width", wt.LONG),
        ("height", wt.LONG),
        ("planes", wt.WORD),
        ("bits", wt.WORD),
        ("compression", _U32),
        ("image_size", _U32),
        ("xppm", wt.LONG),
        ("yppm", wt.LONG),
        ("used", _U32),
        ("important", _U32),
        ("colors", _U32 * 3),
    ]


class _Blend(ctypes.Structure):
    _fields_ = [
        ("op", ctypes.c_ubyte),
        ("flags", ctypes.c_ubyte),
        ("alpha", ctypes.c_ubyte),
        ("format", ctypes.c_ubyte),
    ]


def _unpack_xy(lp: int) -> tuple[int, int]:
    return int(ctypes.c_short(lp & 0xFFFF).value), int(ctypes.c_short((lp >> 16) & 0xFFFF).value)


def _rgba_to_premul_bgra(img: Image.Image) -> bytes:
    pre = img.convert("RGBa")
    r, g, b, a = pre.split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


class StarrySettingsDialog:
    """《星月夜》昼夜双模式 3D 设置面板（与 Tk 主循环共享事件泵，非阻塞）。"""

    WINDOW_CLASS = "GuiweiStarrySettingsWnd"

    def __init__(
        self,
        app,
        initial_section: str = "appearance",
        *,
        headless: bool = False,
        prefer_gpu: bool = True,
        file_picker=None,
        orb_screen_center: tuple[float, float] | None = None,
        on_collapsed_to_orb: Callable[[tuple[float, float]], None] | None = None,
        collapse_on_close: bool = False,
        on_ready_to_show: Callable[[], None] | None = None,
    ) -> None:
        self.app = app
        self.headless = bool(headless)
        self._file_picker = file_picker
        self._closed = False
        self._closing = False
        self.hwnd: int = 0
        self._tick_after_id: str | None = None
        self._last_tick_time = time.perf_counter()

        self.model = StarrySettingsModel(app)
        self.model.select_section(initial_section or "appearance", now=time.monotonic(), toggle_same_subbar=False)
        self.model.nav_ring_anim_start = -10.0
        self.model.page_fade_start = -10.0
        self.renderer = StarrySettingsRenderer(self.model)

        self.state_mode = "expanding"
        self.anim_start = time.monotonic()
        self.orb_pos = (ORB_DEFAULT_X, ORB_DEFAULT_Y)
        self._origin_orb_screen_center = (
            (float(orb_screen_center[0]), float(orb_screen_center[1]))
            if orb_screen_center is not None
            else None
        )
        self._on_collapsed_to_orb = on_collapsed_to_orb
        self.collapse_on_close = bool(collapse_on_close)
        self._on_ready_to_show = on_ready_to_show
        self._handoff_done = False
        self.theme_blend_from: tuple[Image.Image, float] | None = None
        self._theme_blend_gl: tuple[str, float] | None = None

        self.cur_rx = 0.0
        self.cur_ry = 0.0
        self.tgt_rx = 0.0
        self.tgt_ry = 0.0
        self.inv_coeffs = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
        self.pointer_xy: tuple[float, float] | None = None
        self._tracking_leave = False
        self._dragging_win: tuple[int, int, int, int, bool] | None = None
        self._dragging_slider: dict[str, Any] | None = None
        self._win_events: deque[tuple[Any, ...]] = deque(maxlen=256)
        self._need_present = True

        self.gl = None
        self._uploaded_cresc_id: int = 0
        self._uploaded_panel_id: int = 0
        self._uploaded_cresc_sh_id: int = 0
        self._uploaded_panel_sh_id: int = 0
        self._uploaded_tooltip_id: int = 0
        self._last_ui_imgs: tuple[Image.Image, Image.Image] | None = None
        self._last_ui_shadows: tuple[Image.Image, Image.Image] | None = None
        self._last_tooltip_img: Image.Image | None = None
        self.dc = None
        self.dib = None
        self.old = None
        self.bits = _P()
        self._buf_bytes = 0
        self.scale = max(1.0, float(getattr(app, "scale", 1.0) or 1.0))
        self.win_w = int(round(CANVAS_W * self.scale))
        self.win_h = int(round(CANVAS_H * self.scale))
        self.win_x = 40
        self.win_y = 40
        self._initial_win_xy = (self.win_x, self.win_y)

        if not self.headless:
            self._init_win32(prefer_gpu=prefer_gpu)
        else:
            wx = int(getattr(app, "wx", 0) or 0)
            wy = int(getattr(app, "wy", 0) or 0)
            wp = int(getattr(app, "Wp", 0) or 0)
            hp = int(getattr(app, "Hp", 0) or 0)
            if wp > 0 and hp > 0:
                self.scale = max(1.0, min(1.42, (wp * 0.56) / float(ART_W), (wp - 80) / float(CANVAS_W)))
                self.win_w = int(round(CANVAS_W * self.scale))
                self.win_h = int(round(CANVAS_H * self.scale))
                self.win_x = wx + max(16, (wp - self.win_w) // 2)
                self.win_y = wy + max(16, (hp - self.win_h) // 2)
            self._initial_win_xy = (self.win_x, self.win_y)
            self._apply_origin_orb_pos()
            # 预先刷新一次 hitbox，便于无界面单测直接验算
            self.renderer.render_ui_overlays(time.monotonic(), content_alpha=1.0)

        if hasattr(self.app, "_begin_modal"):
            self.app._begin_modal(self)

        # 初始化纹理与 OpenGL 资源耗时不可计入展开动画时长，紧贴首帧渲染前重新打表
        self.state_mode = "expanding"
        self.anim_start = time.monotonic()

        if not self.headless:
            self._render_present()
            self.user32.ShowWindow(self.hwnd, SW_SHOW)
            self.user32.BringWindowToTop(self.hwnd)
            self.user32.SetForegroundWindow(self.hwnd)
            if self._on_ready_to_show is not None:
                try:
                    self._on_ready_to_show()
                except Exception:
                    pass
            self._schedule_next_tick(12)
        elif self._on_ready_to_show is not None:
            try:
                self._on_ready_to_show()
            except Exception:
                pass

    # ---------- Tk 兼容宿主接口 ----------

    @property
    def native_hwnd(self) -> int:
        return int(self.hwnd)

    def winfo_exists(self) -> int:
        return 0 if self._closed else 1

    def winfo_id(self) -> int:
        return int(self.hwnd)

    def state(self) -> str:
        if self._closed:
            return "withdrawn"
        if self.state_mode == "orb":
            return "iconic"
        return "normal"

    def deiconify(self) -> None:
        if self._closed:
            return
        if self.state_mode in ("orb", "collapsing"):
            self._start_expand_from_orb()
        if not self.headless and self.hwnd:
            try:
                self.user32.ShowWindow(self.hwnd, SW_SHOW)
            except Exception:
                pass

    def lift(self) -> None:
        if not self.headless and self.hwnd and not self._closed:
            try:
                self.user32.BringWindowToTop(self.hwnd)
            except Exception:
                pass

    def focus_force(self) -> None:
        if not self.headless and self.hwnd and not self._closed:
            try:
                self.user32.SetForegroundWindow(self.hwnd)
            except Exception:
                pass

    def select_section(self, key: str) -> None:
        if self._closed:
            return
        self.model.select_section(key, now=time.monotonic(), toggle_same_subbar=False)
        self._need_present = True
        if not self.headless:
            self._render_present()

    def sync_external_startup_state(self, enabled: bool) -> None:
        if self._closed:
            return
        self.model.data.setdefault("general", {})["launch_at_startup"] = bool(enabled)
        self.model.bump_revision()
        self._need_present = True

    def sync_external_pet_field(self, field: str, value: Any) -> None:
        if self._closed:
            return
        self.model.data.setdefault("pet", {})[field] = value
        if field == "style" and self.model.active_section == "pet":
            self.model.active_sub_key = str(value)
        self.model.bump_revision()
        self._need_present = True

    # ---------- Win32 / OpenGL 初始化 ----------

    def _init_win32(self, *, prefer_gpu: bool) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._bind_api()

        sw = int(self.user32.GetSystemMetrics(0)) or 1920
        sh = int(self.user32.GetSystemMetrics(1)) or 1080
        wx = int(getattr(self.app, "wx", 0) or 0)
        wy = int(getattr(self.app, "wy", 0) or 0)
        wp = int(getattr(self.app, "Wp", sw) or sw)
        hp = int(getattr(self.app, "Hp", sh) or sh)
        self.scale = max(1.0, min(1.42, (wp * 0.56) / float(ART_W), (wp - 80) / float(CANVAS_W)))
        self.win_w = int(round(CANVAS_W * self.scale))
        self.win_h = int(round(CANVAS_H * self.scale))
        self.win_x = wx + max(16, (wp - self.win_w) // 2)
        self.win_y = wy + max(16, (hp - self.win_h) // 2)
        self._initial_win_xy = (self.win_x, self.win_y)
        self._apply_origin_orb_pos()

        c_n, p_n = self.renderer.backdrop_builder.get_layers("night")
        c_d, p_d = self.renderer.backdrop_builder.get_layers("day")
        self.renderer.backdrop_builder.get_reveal_field()

        if prefer_gpu and OpenGLHardwareCompositor is not None:
            try:
                gl_comp = OpenGLHardwareCompositor(self.win_w, self.win_h, CANVAS_W, CANVAS_H, PERSP_FOCAL_RATIO)
                if gl_comp.available:
                    gl_comp.upload_static_art("night", c_n, p_n)
                    gl_comp.upload_static_art("day", c_d, p_d)
                    for m_k in ("night", "day"):
                        for l_k in ("deep", "body", "crest"):
                            gl_comp.upload_flow_strip(m_k, l_k, build_flow_strip(m_k, l_k))
                    gl_comp.set_flow_paths(build_starry_flow_paths())
                    self.gl = gl_comp
            except Exception:
                self.gl = None

        self._create_window()
        self._create_dib()

    def _bind_api(self) -> None:
        u, g, k = self.user32, self.gdi32, self.kernel32
        u.DefWindowProcW.argtypes = [_HWND, wt.UINT, _WPARAM, _LPARAM]
        u.DefWindowProcW.restype = _LRESULT
        u.GetSystemMetrics.argtypes = [_I]
        u.GetSystemMetrics.restype = _I
        u.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u.RegisterClassExW.restype = wt.ATOM
        u.CreateWindowExW.argtypes = [_U32, wt.LPCWSTR, wt.LPCWSTR, _U32, _I, _I, _I, _I, _HWND, _P, _P, _P]
        u.CreateWindowExW.restype = _HWND
        u.ShowWindow.argtypes = [_HWND, _I]
        u.ShowWindow.restype = wt.BOOL
        u.BringWindowToTop.argtypes = [_HWND]
        u.BringWindowToTop.restype = wt.BOOL
        u.SetForegroundWindow.argtypes = [_HWND]
        u.SetForegroundWindow.restype = wt.BOOL
        u.DestroyWindow.argtypes = [_HWND]
        u.DestroyWindow.restype = wt.BOOL
        u.SetWindowPos.argtypes = [_HWND, _HWND, _I, _I, _I, _I, _U32]
        u.SetWindowPos.restype = wt.BOOL
        u.UpdateLayeredWindow.argtypes = [_HWND, _P, _P, _P, _P, _P, _U32, _P, _U32]
        u.UpdateLayeredWindow.restype = wt.BOOL
        u.TrackMouseEvent.argtypes = [ctypes.POINTER(_TRACKMOUSEEVENT)]
        u.TrackMouseEvent.restype = wt.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
        u.GetCursorPos.restype = wt.BOOL
        u.SetCapture.argtypes = [_HWND]
        u.SetCapture.restype = _HWND
        u.ReleaseCapture.argtypes = []
        u.ReleaseCapture.restype = wt.BOOL
        u.LoadCursorW.argtypes = [_P, _P]
        u.LoadCursorW.restype = _P

        g.CreateCompatibleDC.argtypes = [_P]
        g.CreateCompatibleDC.restype = _P
        g.CreateDIBSection.argtypes = [_P, ctypes.POINTER(_BitmapHeader), _U32, ctypes.POINTER(_P), _P, _U32]
        g.CreateDIBSection.restype = _P
        g.SelectObject.argtypes = [_P, _P]
        g.SelectObject.restype = _P
        g.DeleteObject.argtypes = [_P]
        g.DeleteObject.restype = wt.BOOL
        g.DeleteDC.argtypes = [_P]
        g.DeleteDC.restype = wt.BOOL
        k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
        k.GetModuleHandleW.restype = _P

    def _create_window(self) -> None:
        global _CLASS_REGISTERED
        self._hinst = self.kernel32.GetModuleHandleW(None)
        if not _CLASS_REGISTERED:
            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = _GLOBAL_WNDPROC_REF
            wc.hInstance = self._hinst
            wc.hCursor = self.user32.LoadCursorW(None, ctypes.c_void_p(32512))
            wc.lpszClassName = self.WINDOW_CLASS
            atom = self.user32.RegisterClassExW(ctypes.byref(wc))
            if not atom and ctypes.get_last_error() != 1410:
                raise ctypes.WinError(ctypes.get_last_error())
            _CLASS_REGISTERED = True

        self.hwnd = int(
            self.user32.CreateWindowExW(
                WS_EX_LAYERED,
                self.WINDOW_CLASS,
                "归位 · 设置",
                WS_POPUP | WS_MINIMIZEBOX | WS_SYSMENU,
                self.win_x,
                self.win_y,
                self.win_w,
                self.win_h,
                None,
                None,
                self._hinst,
                None,
            )
        )
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        _INSTANCES[self.hwnd] = weakref.ref(self)

    def _create_dib(self) -> None:
        h_val = self.win_h if (self.gl is not None and self.gl.available) else -self.win_h
        info = _BitmapHeader(size=40, width=self.win_w, height=h_val, planes=1, bits=32)
        self.dc = self.gdi32.CreateCompatibleDC(None)
        self.bits = _P()
        self.dib = self.gdi32.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(self.bits), None, 0)
        self.old = self.gdi32.SelectObject(self.dc, self.dib)
        self._buf_bytes = self.win_w * self.win_h * 4

    # ---------- 帧循环与渲染 ----------

    def _schedule_next_tick(self, delay_ms: int) -> None:
        if self._closed or self.headless:
            return
        root = getattr(self.app, "root", None)
        if root is None:
            return
        if self._tick_after_id is not None:
            try:
                root.after_cancel(self._tick_after_id)
            except Exception:
                pass
            self._tick_after_id = None
        try:
            self._tick_after_id = root.after(max(8, int(delay_ms)), self._tick_frame)
        except Exception:
            self._tick_after_id = None

    def _tick_frame(self) -> None:
        self._tick_after_id = None
        if self._closed or self.headless or getattr(self.app, "_quitting", False):
            return

        had_events = self._drain_win_events()
        if self._closed:
            return

        now = time.monotonic()
        t_cur = time.perf_counter()
        elapsed = max(0.001, t_cur - self._last_tick_time)
        self._last_tick_time = t_cur

        dx = self.tgt_rx - self.cur_rx
        dy = self.tgt_ry - self.cur_ry
        tilting = abs(dx) >= 0.03 or abs(dy) >= 0.03
        if tilting:
            alpha = 1.0 - math.exp(-18.0 * min(0.05, elapsed))
            self.cur_rx += dx * alpha
            self.cur_ry += dy * alpha
        else:
            self.cur_rx = self.tgt_rx
            self.cur_ry = self.tgt_ry

        active = (
            had_events
            or tilting
            or self._need_present
            or self.state_mode in ("expanding", "collapsing")
            or self.theme_blend_from is not None
            or self._theme_blend_gl is not None
            or self.model.is_ui_animating(now)
        )
        self._render_present()
        if self.step_collapse_handoff_if_ready(now):
            return
        # 交互/动画 12ms (~83fps)；常态开窗流光 20ms (~50fps)；金星珠待机 33ms
        if active:
            next_ms = 12
        elif self.state_mode == "open":
            next_ms = 20
        else:
            next_ms = 33
        self._schedule_next_tick(next_ms)

    def _compute_progress(self, now: float) -> tuple[float, float]:
        if self.state_mode == "expanding":
            p = (now - self.anim_start) / 0.78
            if p >= 1.0:
                self.state_mode = "open"
                return 1.0, 0.0
            return _clamp01(p), 0.0
        if self.state_mode == "collapsing":
            p = (now - self.anim_start) / 0.54
            if p >= 1.0:
                self.state_mode = "orb"
                return 1.0, 1.0
            return 1.0, _clamp01(p)
        if self.state_mode == "orb":
            return 1.0, 1.0
        return 1.0, 0.0

    def _render_present(self) -> None:
        if self._closed or self.headless or not self.hwnd:
            return
        now = time.monotonic()
        ep, cp = self._compute_progress(now)
        if self.theme_blend_from is not None and (now - self.theme_blend_from[1]) >= 0.42:
            self.theme_blend_from = None
        if self._theme_blend_gl is not None and (now - self._theme_blend_gl[1]) >= 0.42:
            self._theme_blend_gl = None

        if self.gl is not None and self.gl.available:
            if self.pointer_xy is not None and ep >= 0.98 and cp <= 0.001:
                nx = max(-1.0, min(1.0, (self.pointer_xy[0] - PIVOT_X) / (CANVAS_W * 0.44)))
                ny = max(-1.0, min(1.0, (self.pointer_xy[1] - PIVOT_Y) / (CANVAS_H * 0.42)))
                par = (int(round(nx * PARALLAX_X)), int(round(ny * PARALLAX_Y)))
            else:
                par = (0, 0)
            self.renderer.last_parallax = par

            if cp < 0.999:
                cresc_ui, panel_ui = self.renderer.render_ui_overlays(
                    now,
                    content_alpha=1.0,
                    theme_rot_deg=0.0,
                    draw_nav_ring=False,
                    apply_page_fade=False,
                    include_hover=False,
                )
                c_sh = self.renderer._float_shadow(
                    "cresc",
                    cresc_ui,
                    geom_key=("cresc", self.model.mode, self.model.nav_scroll),
                )
                p_sh = self.renderer._float_shadow(
                    "panel",
                    panel_ui,
                    geom_key=(
                        "panel",
                        self.model.mode,
                        self.model.active_section,
                        self.model.subbar_open,
                        self.model.active_sub_key,
                        self.model._revision,
                    ),
                )
                up_c = cresc_ui if id(cresc_ui) != self._uploaded_cresc_id else None
                up_p = panel_ui if id(panel_ui) != self._uploaded_panel_id else None
                up_cs = c_sh if id(c_sh) != self._uploaded_cresc_sh_id else None
                up_ps = p_sh if id(p_sh) != self._uploaded_panel_sh_id else None
                if up_c is not None or up_p is not None or up_cs is not None or up_ps is not None:
                    self.gl.upload_ui_layers(up_c, up_p, up_cs, up_ps)
                    if up_c is not None:
                        self._uploaded_cresc_id = id(cresc_ui)
                    if up_p is not None:
                        self._uploaded_panel_id = id(panel_ui)
                    if up_cs is not None:
                        self._uploaded_cresc_sh_id = id(c_sh)
                    if up_ps is not None:
                        self._uploaded_panel_sh_id = id(p_sh)
                self._last_ui_imgs = (cresc_ui, panel_ui)
                self._last_ui_shadows = (c_sh, p_sh)

            ring_slot = self.model.nav_ring_pos(now)
            nav_ring_xy = self.renderer._interp_arc_point(ring_slot) if (-0.4 <= ring_slot <= 5.4) else None

            hover_rect = None
            tooltip_box = None
            hid = self.model.hover_id
            if hid and ep >= 0.98 and cp <= 0.001:
                for h_key, (bx1, by1, bx2, by2), h_meta in self.renderer.hitboxes:
                    if h_key == hid:
                        kind = "nav" if hid.startswith("nav:") else ("hdr" if hid.startswith("hdr:") else "ctrl")
                        hover_rect = (bx1, by1, bx2, by2, kind)
                        tip_txt = ""
                        if kind == "nav":
                            tip_txt = str(h_meta.get("label", ""))
                        elif kind == "hdr":
                            tip_txt = str(h_meta.get("tip", ""))
                        if tip_txt:
                            tip_img = self.renderer.get_tooltip_sprite(tip_txt)
                            if id(tip_img) != self._uploaded_tooltip_id:
                                self.gl.upload_tooltip(tip_img)
                                self._uploaded_tooltip_id = id(tip_img)
                                self._last_tooltip_img = tip_img
                            tw, th = float(tip_img.width), float(tip_img.height)
                            if kind == "nav":
                                rx1 = min(CANVAS_W - tw - 12.0, max(12.0, bx2))
                                ry1 = min(CANVAS_H - th - 12.0, max(12.0, (by1 + by2) * 0.5 - th * 0.5))
                            else:
                                rx1 = min(CANVAS_W - tw - 12.0, max(12.0, (bx1 + bx2) * 0.5))
                                ry1 = min(CANVAS_H - th - 12.0, max(12.0, by2 + 10.0 - th * 0.5))
                            tooltip_box = (rx1, ry1, tw, th)
                        break

            prev_m = None
            theme_t = 1.0
            if self._theme_blend_gl is not None:
                prev_m, t0_g = self._theme_blend_gl
                theme_t = _ease_in_out_cubic((now - t0_g) / 0.42)

            fade_k = _clamp01((now - self.model.page_fade_start) / 0.20) if self.model.page_fade_start > 0 else 1.0
            page_fade = _ease_out_cubic(fade_k)

            if cp > 0.001:
                self.inv_coeffs = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
            else:
                self.inv_coeffs = compute_tilt_coeffs(
                    self.win_w,
                    self.win_h,
                    self.cur_rx,
                    self.cur_ry,
                    z_offset=UI_FLOAT_Z * self.scale,
                )[0]

            self.gl.render_frame_to_ptr(
                int(self.bits.value),
                now,
                mode=self.model.mode,
                prev_mode=prev_m,
                theme_t=theme_t,
                expand_p=ep,
                collapse_p=cp,
                orb_pos=self.orb_pos,
                rx_deg=self.cur_rx,
                ry_deg=self.cur_ry,
                parallax=par,
                pointer_xy=self.pointer_xy,
                nav_ring_xy=nav_ring_xy,
                stars=self.renderer.starfield.stars,
                panel_fade=page_fade,
                hover_rect=hover_rect,
                tooltip_box=tooltip_box,
            )
        else:
            comp, inv_c = self.renderer.compose_stage(
                now,
                expand_p=ep,
                collapse_p=cp,
                orb_pos=self.orb_pos,
                rx_deg=self.cur_rx,
                ry_deg=self.cur_ry,
                pointer_xy=self.pointer_xy,
                theme_blend_from=self.theme_blend_from,
                target_size=(self.win_w, self.win_h),
            )
            self.inv_coeffs = inv_c
            raw = _rgba_to_premul_bgra(comp)
            ctypes.memmove(int(self.bits.value), raw, min(len(raw), self._buf_bytes))

        pos = wt.POINT(self.win_x, self.win_y)
        size = wt.SIZE(self.win_w, self.win_h)
        src = wt.POINT(0, 0)
        blend = _Blend(0, 0, 255, 1)
        self.user32.UpdateLayeredWindow(
            self.hwnd, None, ctypes.byref(pos), ctypes.byref(size),
            self.dc, ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA,
        )
        self._need_present = False

    def _win_to_logical(self, wx: float, wy: float) -> tuple[float, float]:
        ux, uy = apply_homography(self.inv_coeffs, wx, wy)
        px, py = self.renderer.last_parallax
        return (ux / self.scale) - px, (uy / self.scale) - py

    def _hit_at(self, lx: float, ly: float) -> tuple[str, dict[str, Any]] | None:
        for hid, (x1, y1, x2, y2), meta in reversed(self.renderer.hitboxes):
            if x1 <= lx <= x2 and y1 <= ly <= y2:
                return hid, meta
        return None

    def _is_in_orb(self, lx: float, ly: float) -> bool:
        return math.hypot(lx - self.orb_pos[0], ly - self.orb_pos[1]) <= 38.0

    def _apply_slider_at(self, lx: float, meta: dict[str, Any], *, render: bool = True) -> None:
        ext = meta["ext"]
        sx1, sx2 = meta["sx1"], meta["sx2"]
        ratio = _clamp01((lx - sx1) / max(1.0, sx2 - sx1))
        val = int(round(ext["min"] + ratio * (ext["max"] - ext["min"])))
        if "sub" in ext:
            self.model.data[self.model.active_section][ext["sub"]][ext["field"]] = val
        else:
            self.model.data[ext["sec"]][ext["field"]] = val
        self.model.status_text = f"已调整 {ext['label']}：{val}{ext['unit']}（保存后生效）"
        self.model.bump_revision()
        self._need_present = True
        if render and not self.headless:
            self._render_present()

    def _apply_origin_orb_pos(self) -> None:
        if self._origin_orb_screen_center is None:
            return
        scx, scy = self._origin_orb_screen_center
        ox = max(52.0, min(CANVAS_W - 52.0, (scx - self.win_x) / max(0.5, self.scale)))
        oy = max(52.0, min(CANVAS_H - 52.0, (scy - self.win_y) / max(0.5, self.scale)))
        self.orb_pos = (ox, oy)

    def _final_orb_screen_center(self) -> tuple[float, float]:
        if self._origin_orb_screen_center is not None and (self.win_x, self.win_y) == self._initial_win_xy:
            return self._origin_orb_screen_center
        return (self.win_x + self.orb_pos[0] * self.scale, self.win_y + self.orb_pos[1] * self.scale)

    def _handoff_to_floating_orb(self) -> None:
        if self._handoff_done or self._closed or self._on_collapsed_to_orb is None:
            return
        self._handoff_done = True
        center = self._final_orb_screen_center()
        try:
            self._on_collapsed_to_orb(center)
        finally:
            self._close()

    def step_collapse_handoff_if_ready(self, now: float | None = None) -> bool:
        """若已完成收拢动画且配置了桌面芒星交棒回调，则完成交棒并销毁设置窗。"""
        if self._closed or self._on_collapsed_to_orb is None:
            return False
        t = time.monotonic() if now is None else float(now)
        self._compute_progress(t)
        if self.state_mode == "orb":
            self._handoff_to_floating_orb()
            return True
        return False

    def _request_user_close(self) -> None:
        if self._closed or self._closing:
            return
        if self.collapse_on_close:
            if self.state_mode == "collapsing":
                return
            if self.state_mode == "orb":
                if self._on_collapsed_to_orb is not None:
                    self._handoff_to_floating_orb()
                else:
                    self._close()
                return
            self._start_collapse_to_orb()
            return
        self._close()

    def _start_collapse_to_orb(self) -> None:
        self.state_mode = "collapsing"
        self.anim_start = time.monotonic()
        self.tgt_rx = 0.0
        self.tgt_ry = 0.0
        self.model.hover_id = None
        self._need_present = True
        self._schedule_next_tick(12)

    def _start_expand_from_orb(self) -> None:
        self.state_mode = "expanding"
        self.anim_start = time.monotonic()
        self.tgt_rx = 0.0
        self.tgt_ry = 0.0
        self._need_present = True
        self._schedule_next_tick(12)

    # ---------- 正式项目业务交互 ----------

    def _persist_theme_preference(self) -> None:
        if self.app is None or not hasattr(self.app, "apply_settings") or not hasattr(self.app, "settings"):
            return
        try:
            updated = copy.deepcopy(self.app.settings)
            updated.setdefault("general", {})["settings_ui_theme"] = self.model.mode
            self.app.apply_settings(updated, persist=True, notify=False)
        except Exception as exc:
            self.model.status_text = f"保存昼夜偏好失败：{exc}"

    def _sync_startup_toggle_immediately(self, want_startup: bool) -> None:
        mgr = getattr(self.app, "startup_manager", None) if self.app is not None else None
        if mgr is None:
            return
        try:
            res = mgr.set_enabled(bool(want_startup))
        except Exception as exc:
            res = {"ok": False, "error": str(exc)}
        if res.get("ok"):
            if hasattr(self.app, "settings") and isinstance(self.app.settings, dict):
                updated = copy.deepcopy(self.app.settings)
                updated.setdefault("general", {})["launch_at_startup"] = bool(want_startup)
                store = getattr(self.app, "settings_store", None)
                if store is not None:
                    updated = store.save(updated)
                self.app.settings = updated
            self.model.status_text = (
                "已开启开机自启动（已写入注册表）"
                if want_startup
                else "已关闭开机自启动（已删除注册表项）"
            )
        else:
            actual = bool(mgr.is_enabled())
            self.model.data.setdefault("general", {})["launch_at_startup"] = actual
            self.model.toggle_anim.pop("t:general.launch_at_startup", None)
            self.model.status_text = f"开机自启动写入失败已回滚：{res.get('error') or '权限不足'}"
        self.model.bump_revision()

    def _save_all_settings(self) -> bool:
        ok, errs = validate_settings(self.model.data)
        if not ok:
            first_msg = next(iter(errs.values()), "配置校验未通过，请检查输入。")
            self.model.status_text = f"校验未通过：{first_msg}"
            self.model.bump_revision()
            self._need_present = True
            return False
        if self.app is not None and hasattr(self.app, "apply_settings"):
            payload = copy.deepcopy(self.model.data)
            payload.setdefault("general", {})["settings_ui_theme"] = self.model.mode
            self.app.apply_settings(payload, persist=True, notify=True)
            self.model.data = normalize_settings(getattr(self.app, "settings", payload))
        self.model.status_text = "设置已保存并生效。"
        self.model.bump_revision()
        self._need_present = True
        return True

    def _pick_wallpaper_file(self) -> None:
        path = ""
        if self._file_picker is not None:
            path = str(self._file_picker() or "").strip()
        else:
            path = filedialog.askopenfilename(
                title="选择壁纸图片",
                filetypes=[("图片文件", "*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.gif"), ("全部文件", "*.*")],
            )
        if path:
            self.model.data["wallpaper"]["image_path"] = path
            self.model.data["wallpaper"]["source_mode"] = "image"
            self.model.data["wallpaper"]["enabled"] = True
            self.model.status_text = f"已选壁纸：{Path(path).name}（点击保存设置后生效）"
            self.model.bump_revision()

    def _on_click(self, hid: str, meta: dict[str, Any], lx: float) -> None:
        now = time.monotonic()
        if hid == "hdr:theme":
            if not self.headless and self.gl is not None and self.gl.available:
                if self._last_ui_imgs is not None:
                    c_sh, p_sh = self._last_ui_shadows or (None, None)
                    self.gl.snapshot_prev_ui(self._last_ui_imgs[0], self._last_ui_imgs[1], c_sh, p_sh)
                self._theme_blend_gl = (self.model.mode, now)
            elif not self.headless:
                snap, _ = self.renderer.compose_stage(now, expand_p=1.0, collapse_p=0.0)
                self.theme_blend_from = (snap, now)
            self.model.toggle_theme()
            self._persist_theme_preference()
            self._need_present = True
        elif hid == "hdr:reset":
            keep_theme = self.model.mode
            self.model.data = default_settings()
            self.model.data["general"]["settings_ui_theme"] = keep_theme
            self.model.status_text = "已恢复默认草稿（点击保存设置后生效）"
            self.model.bump_revision()
        elif hid == "hdr:min":
            self._start_collapse_to_orb()
            return
        elif hid in ("hdr:close", "btn:cancel"):
            self._request_user_close()
            return
        elif hid == "btn:save":
            self._save_all_settings()
        elif hid.startswith("nav:"):
            self.model.select_section(meta["key"], now=now)
            self._schedule_next_tick(12)
        elif hid.startswith("sub:"):
            sub_k = meta["sub_key"]
            self.model.select_sub_item(sub_k)
            if self.model.active_section == "pet" and sub_k in PET_STYLE_ORDER:
                if bool(self.model.data.get("pet", {}).get("enabled", False)) and self.app is not None and hasattr(self.app, "set_desktop_pet_field"):
                    self.app.set_desktop_pet_field("style", sub_k)
        elif hid.startswith("t:"):
            item = meta["item"]
            if item.get("action") == "poke":
                self.model.status_text = "你逗了一下桌面伴侣！伴侣对你眨了眨眼"
            else:
                nxt = self.model.toggle_bool_item(item, now)
                if hid == "t:general.launch_at_startup":
                    self._sync_startup_toggle_immediately(bool(nxt))
                self._schedule_next_tick(12)
        elif hid.startswith("s:"):
            ext = meta["ext"]
            val = meta["opt"]
            self.model.data[ext["sec"]][ext["field"]] = val
            if ext["sec"] == "appearance" and ext["field"] == "theme":
                self.model.data["appearance"]["box_color"]["preset"] = val
                if val in THEME_PRESETS:
                    p = THEME_PRESETS[val]
                    self.model.data["appearance"]["box_color"]["card_bg"] = p["card"]
                    self.model.data["appearance"]["box_color"]["inbox_bg"] = p["inbox"]
                    self.model.data["appearance"]["box_color"]["accent_color"] = p["accent"]
                if val == "liquid_glass":
                    self.model.data["appearance"]["box_color"]["opacity_percent"] = 32
            opt_label = next((lbl for k, lbl in ext.get("options", ()) if k == val), str(val))
            self.model.status_text = f"已选择 {ext['label']}：{opt_label}（点击保存设置后生效）"
            self.model.bump_revision()
        elif hid.startswith("sl:"):
            self._apply_slider_at(lx, meta)
            return
        elif hid == "act:cb_clear":
            if self.app is not None and hasattr(self.app, "clear_clipboard_history"):
                self.app.clear_clipboard_history()
            self.model.status_text = "已清空全部剪切板历史记录。"
            self.model.bump_revision()
        elif hid == "act:wp_pick":
            self._pick_wallpaper_file()

        if not self.headless:
            self._render_present()

    # ---------- 窗口消息与关闭生命周期 ----------

    def _cleanup_resources(self) -> None:
        root = getattr(self.app, "root", None)
        if self._tick_after_id is not None and root is not None:
            try:
                root.after_cancel(self._tick_after_id)
            except Exception:
                pass
            self._tick_after_id = None
        if self.gl is not None:
            try:
                self.gl.close()
            except Exception:
                pass
            self.gl = None
        if self.dc is not None:
            try:
                self.gdi32.SelectObject(self.dc, self.old)
                self.gdi32.DeleteObject(self.dib)
                self.gdi32.DeleteDC(self.dc)
            except Exception:
                pass
            self.dc = None
            self.dib = None
            self.old = None

    def _finalize_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        old_hwnd = self.hwnd
        self.hwnd = 0
        if old_hwnd:
            _INSTANCES.pop(old_hwnd, None)
        self._win_events.clear()
        self._cleanup_resources()
        if hasattr(self.app, "_clear_modal"):
            try:
                self.app._clear_modal(self)
            except Exception:
                pass

    def _close(self, trigger_morph: bool = False) -> None:  # noqa: ARG002
        if self._closed or self._closing:
            return
        self._closing = True
        hwnd = self.hwnd
        if hwnd:
            _INSTANCES.pop(hwnd, None)
        if not self.headless and hwnd:
            try:
                self.user32.DestroyWindow(hwnd)
            except Exception:
                pass
        self._finalize_close()

    close = _close

    def _queue_move_event(self, mx: int, my: int) -> None:
        if self._win_events and self._win_events[-1][0] == "move":
            self._win_events.pop()
        self._win_events.append(("move", mx, my))

    def _handle_win32_message(self, hwnd, msg, wp, lp) -> tuple[bool, int]:
        """Win32 WndProc 安全入口：仅做纯 Win32 追踪与向 deque 入队，绝不重入 Tk/Tcl 或 OpenGL。"""
        u32 = getattr(self, "user32", None)
        if msg == WM_MOUSEMOVE:
            if not self._tracking_leave:
                if u32 is not None and not self.headless:
                    tme = _TRACKMOUSEEVENT(ctypes.sizeof(_TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
                    u32.TrackMouseEvent(ctypes.byref(tme))
                self._tracking_leave = True

            if self._dragging_win is not None:
                if u32 is not None:
                    sx0, sy0, wx0, wy0, _is_orb = self._dragging_win
                    pt = wt.POINT()
                    u32.GetCursorPos(ctypes.byref(pt))
                    self.win_x = wx0 + (pt.x - sx0)
                    self.win_y = wy0 + (pt.y - sy0)
                    u32.SetWindowPos(hwnd, 0, self.win_x, self.win_y, 0, 0, 0x0001 | 0x0004 | 0x0010)
                return True, 0

            if self.state_mode == "orb":
                return True, 0

            mx, my = _unpack_xy(lp)
            self._queue_move_event(mx, my)
            return True, 0

        if msg == WM_MOUSELEAVE:
            self._tracking_leave = False
            self._win_events.append(("leave",))
            return True, 0

        if msg == WM_LBUTTONDOWN:
            mx, my = _unpack_xy(lp)
            lx, ly = self._win_to_logical(mx, my)
            if self.state_mode == "orb":
                if self._is_in_orb(lx, ly) and u32 is not None:
                    pt = wt.POINT()
                    u32.GetCursorPos(ctypes.byref(pt))
                    self._dragging_win = (pt.x, pt.y, self.win_x, self.win_y, True)
                    u32.SetCapture(hwnd)
                return True, 0

            if self.state_mode != "open":
                return True, 0
            hit = self._hit_at(lx, ly)
            if hit:
                hid, meta = hit
                if hid == "drag_area":
                    if u32 is not None:
                        pt = wt.POINT()
                        u32.GetCursorPos(ctypes.byref(pt))
                        self._dragging_win = (pt.x, pt.y, self.win_x, self.win_y, False)
                        u32.SetCapture(hwnd)
                    self.tgt_rx = 0.0
                    self.tgt_ry = 0.0
                    return True, 0
                if hid.startswith("sl:"):
                    self._dragging_slider = meta
                    self.tgt_rx = 0.0
                    self.tgt_ry = 0.0
                    if u32 is not None:
                        u32.SetCapture(hwnd)
                    self._win_events.append(("slider", mx, my, meta))
                    return True, 0
                if hid not in ("nav_wheel_zone",):
                    self._win_events.append(("click", hid, meta, lx))
                    return True, 0
            return True, 0

        if msg in (WM_LBUTTONUP, WM_CAPTURECHANGED):
            if self._dragging_win is not None:
                sx0, sy0, _wx0, _wy0, is_orb = self._dragging_win
                self._dragging_win = None
                if u32 is not None:
                    try:
                        u32.ReleaseCapture()
                    except Exception:
                        pass
                    if is_orb and msg == WM_LBUTTONUP:
                        pt = wt.POINT()
                        u32.GetCursorPos(ctypes.byref(pt))
                        if abs(pt.x - sx0) + abs(pt.y - sy0) <= 6:
                            self._win_events.append(("orb_click",))
            if self._dragging_slider is not None:
                self._dragging_slider = None
                if u32 is not None:
                    try:
                        u32.ReleaseCapture()
                    except Exception:
                        pass
            return True, 0

        if msg == WM_RBUTTONUP:
            if self.state_mode == "orb":
                self._win_events.append(("close_req",))
                return True, 0
            return True, 0

        if msg == WM_MOUSEWHEEL:
            if self.state_mode == "open":
                delta = int(ctypes.c_short((wp >> 16) & 0xFFFF).value)
                self._win_events.append(("wheel", delta))
            return True, 0

        if msg == WM_CLOSE:
            self._win_events.append(("close_req",))
            return True, 0

        if msg == WM_DESTROY:
            self._win_events.append(("destroyed",))
            return True, 0

        return False, 0

    def _drain_win_events(self) -> bool:
        """在主线程 root.after 上下文安全消费所有排队的鼠标/窗口事件。"""
        processed = False
        while self._win_events:
            if self._closed:
                break
            ev = self._win_events.popleft()
            processed = True
            kind = ev[0]
            if kind == "move":
                _, mx, my = ev
                lx, ly = self._win_to_logical(mx, my)
                self.pointer_xy = (lx, ly)
                if self._dragging_slider is not None:
                    self.tgt_rx = 0.0
                    self.tgt_ry = 0.0
                    self._apply_slider_at(lx, self._dragging_slider, render=False)
                else:
                    nx = max(-1.0, min(1.0, (lx - PIVOT_X) / (CANVAS_W * 0.44)))
                    ny = max(-1.0, min(1.0, (ly - PIVOT_Y) / (CANVAS_H * 0.42)))
                    self.tgt_ry = -nx * MAX_TILT_DEG
                    self.tgt_rx = -ny * MAX_TILT_DEG
                    hit = self._hit_at(lx, ly)
                    hid = hit[0] if (hit and hit[0] not in ("drag_area", "nav_wheel_zone")) else None
                    if hid != self.model.hover_id:
                        self.model.hover_id = hid
                self._need_present = True
            elif kind == "slider":
                _, mx, my, meta = ev
                lx, _ = self._win_to_logical(mx, my)
                self._apply_slider_at(lx, meta, render=False)
            elif kind == "leave":
                self.pointer_xy = None
                self.tgt_rx = 0.0
                self.tgt_ry = 0.0
                self.model.hover_id = None
                self._need_present = True
            elif kind == "click":
                _, hid, meta, lx = ev
                self._on_click(hid, meta, lx)
            elif kind == "orb_click":
                self._start_expand_from_orb()
            elif kind == "wheel":
                _, delta = ev
                self.model.scroll_nav(-1 if delta > 0 else 1, time.monotonic())
                self._need_present = True
            elif kind == "close_req":
                self._request_user_close()
                if self._closed:
                    break
            elif kind == "destroyed":
                self._finalize_close()
                break
        return processed


__all__ = [
    "ART_W",
    "CANVAS_W",
    "CANVAS_H",
    "PIVOT_X",
    "PIVOT_Y",
    "UI_FLOAT_Z",
    "PARALLAX_X",
    "PARALLAX_Y",
    "ARC_SLOTS",
    "PALETTES",
    "StarryArtBackdropBuilder",
    "StarrySettingsModel",
    "StarrySettingsRenderer",
    "StarrySettingsDialog",
    "compute_tilt_coeffs",
    "project_corners_3d",
    "apply_homography",
]
