# -*- coding: utf-8 -*-
"""归位 · 桌面收纳盒 3D 鼠标下沉效果（透视数学、离屏快照、穿透浮层与状态机）。"""

from __future__ import annotations

from collections import OrderedDict, deque
import ctypes
from ctypes import wintypes as wt
from datetime import datetime
import hashlib
import math
from pathlib import Path
from typing import Any
import weakref

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

from box_appearance import _build_rounded_mask, blend, hex_to_rgb, resolve_box_style
from box_styles import (
    FanBoxState,
    WheelBoxState,
    normalize_box_style,
    render_fan_box_pil,
    render_wheel_body_pil,
)
from core import COLORS
from win32_desktop import resolve_desktop_layer_insert_after

try:
    from liquid_glass import build_transparent_glass_shell_pil
except Exception:
    build_transparent_glass_shell_pil = None  # type: ignore[assignment]

_WE_MOD_UNSET = object()
_we_mod: Any = _WE_MOD_UNSET


def _get_we_mod() -> Any:
    """延迟加载 wallpaper_engine，避免主桌面冷启动提前导入重型模块。"""
    global _we_mod
    if _we_mod is _WE_MOD_UNSET:
        try:
            import wallpaper_engine as we_mod
            _we_mod = we_mod
        except Exception:
            _we_mod = None
    return _we_mod


MAX_BOX_TILT_DEG = 7.5
BOX_PERSP_FOCAL_RATIO = 2.25
BOX_TILT_DAMPING = 18.0
BOX_TILT_EPS = 0.05
BOX_TILT_PAD_PX = 28

_IDENTITY_COEFFS: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
_HIT_ALPHA_LUT: tuple[int, ...] = (0,) + (1,) * 255


def build_tilt_hit_alpha(
    warped_rgba: Image.Image,
    base_rect_local: tuple[int, int, int, int] | None = None,
) -> Image.Image:
    """构建 3D 倾斜命中垫 Alpha 掩膜（倾斜形变区并集原始静态盒范围，防边缘收缩丢鼠标）。"""
    rgba = warped_rgba.convert("RGBA") if warped_rgba.mode != "RGBA" else warped_rgba
    hit_alpha = rgba.getchannel("A").point(_HIT_ALPHA_LUT)
    if base_rect_local is not None:
        w, h = rgba.size
        x0 = max(0, int(round(base_rect_local[0])))
        y0 = max(0, int(round(base_rect_local[1])))
        x1 = min(w, int(round(base_rect_local[2])))
        y1 = min(h, int(round(base_rect_local[3])))
        if x1 > x0 and y1 > y0:
            ImageDraw.Draw(hit_alpha).rectangle([x0, y0, x1 - 1, y1 - 1], fill=1)
    return hit_alpha

_HEADER_H = 46.0
_TILE_H = 86.0
_ICON_PX = 40.0
_CLIPBOARD_ROW_H = 40.0
_FALLBACK_TILE = {
    "doc": ("#e7eaf4", "#53628f", "文"),
    "image": ("#f5ead2", "#a0782e", "图"),
    "folder": ("#f6e7c9", "#a57a2c", "夹"),
    "shortcut": ("#f6e3da", "#b95636", "链"),
    "app": ("#f6e3da", "#b95636", "程"),
    "archive": ("#efe3f0", "#8b5c86", "包"),
    "file": ("#e8e8e0", "#74736a", "档"),
}

_FONT_CACHE: dict[tuple[str, int, bool], ImageFont.FreeTypeFont] = {}
_ICON_PIL_CACHE: OrderedDict[tuple[str, int, int], Image.Image] = OrderedDict()

# Win32 常量与窗口类缓存
_P = ctypes.c_void_p
_I = ctypes.c_int
_U32 = ctypes.c_uint32
_LRESULT = ctypes.c_ssize_t
_WPARAM = ctypes.c_size_t
_LPARAM = ctypes.c_ssize_t
_HWND = wt.HWND

GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
GW_HWNDPREV = 3
SW_HIDE = 0
SW_SHOWNA = 8
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_NOOWNERZORDER = 0x0200

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_CAPTURECHANGED = 0x0215
WM_MOUSELEAVE = 0x02A3
MA_NOACTIVATE = 3
MK_LBUTTON = 0x0001
TME_LEAVE = 0x00000002
IDC_ARROW = 32512
IDC_HAND = 32649
IDC_SIZEALL = 32646

_OVERLAY_CLASS = "GuiweiBoxTiltOverlayWnd"
_HIT_CLASS = "GuiweiBoxTiltHitWnd"
_WNDPROCTYPE = ctypes.WINFUNCTYPE(_LRESULT, _HWND, wt.UINT, _WPARAM, _LPARAM)

_OVERLAY_REGISTERED = False
_HIT_REGISTERED = False
_OVERLAY_WNDPROC_REF = None
_HIT_WNDPROC_REF = None
_OVERLAY_INSTANCES: dict[int, weakref.ref[BoxTiltOverlaySurface]] = {}
_HIT_INSTANCES: dict[int, weakref.ref[BoxTiltOverlaySurface]] = {}


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else float(v))


def _hex_rgba(hx: str | None, alpha: int = 255, fallback: str = "#27261f") -> tuple[int, int, int, int]:
    r, g, b = hex_to_rgb(hx or fallback, fallback)
    return (r, g, b, max(0, min(255, int(alpha))))


def _solve_homography(
    src: list[tuple[float, float]],
    dst: list[tuple[float, float]],
) -> tuple[float, ...]:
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
            return _IDENTITY_COEFFS
        for j in range(col, n + 1):
            aug[col][j] /= div
        for r in range(n):
            if r != col and abs(aug[r][col]) > 1e-12:
                factor = aug[r][col]
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]
    return tuple(aug[i][n] for i in range(n))


def compute_box_tilt_target(
    rect: tuple[float, float, float, float],
    mx: float,
    my: float,
    max_deg: float = MAX_BOX_TILT_DEG,
) -> tuple[float, float]:
    """计算鼠标落在 rect=(bx, by, bw, bh) 上时的目标 3D 俯仰/偏航角 (rx_deg, ry_deg)。"""
    bx, by, bw, bh = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
    cx = bx + bw * 0.5
    cy = by + bh * 0.5
    nx = _clamp((float(mx) - cx) / max(1.0, bw * 0.5), -1.0, 1.0)
    ny = _clamp((float(my) - cy) / max(1.0, bh * 0.5), -1.0, 1.0)
    return (-ny * float(max_deg), -nx * float(max_deg))


def project_box_corners_3d(
    w: float,
    h: float,
    rx_deg: float,
    ry_deg: float,
    cx: float | None = None,
    cy: float | None = None,
    z_offset: float = 0.0,
    focal_ratio: float = BOX_PERSP_FOCAL_RATIO,
) -> list[tuple[float, float]]:
    """按与 starry_settings 一致的透视投影计算矩形 4 角 [TL, TR, BR, BL] 的投影坐标。"""
    wf, hf = max(1.0, float(w)), max(1.0, float(h))
    if cx is None:
        cx = wf * 0.5
    if cy is None:
        cy = hf * 0.5
    focal = wf * float(focal_ratio)
    rx = math.radians(float(rx_deg))
    ry = math.radians(float(ry_deg))
    cos_x, sin_x = math.cos(rx), math.sin(rx)
    cos_y, sin_y = math.cos(ry), math.sin(ry)

    out: list[tuple[float, float]] = []
    for px, py in ((0.0, 0.0), (wf, 0.0), (wf, hf), (0.0, hf)):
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


def compute_box_tilt_coeffs(
    w: float,
    h: float,
    rx_deg: float,
    ry_deg: float,
    z_offset: float = 0.0,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """返回 (inv_coeffs, fwd_coeffs)：分别用于 变形->原框 与 原框->变形 的单应映射。"""
    wf, hf = max(1.0, float(w)), max(1.0, float(h))
    src = [(0.0, 0.0), (wf, 0.0), (wf, hf), (0.0, hf)]
    dst = project_box_corners_3d(wf, hf, rx_deg, ry_deg, z_offset=z_offset)
    return _solve_homography(src, dst), _solve_homography(dst, src)


def apply_homography(coeffs: tuple[float, ...], x: float, y: float) -> tuple[float, float]:
    """应用 8 参数单应矩阵将 (x, y) 映射到目标平面坐标。"""
    a, b, c, d, e, f, g, h = coeffs
    den = g * x + h * y + 1.0
    if abs(den) < 1e-8:
        return float(x), float(y)
    return (a * x + b * y + c) / den, (d * x + e * y + f) / den


def _apply_pointer_glow(
    img: Image.Image,
    px: float,
    py: float,
    scale: float,
) -> None:
    """在盒体非透明区域内部叠加轻柔暖金指尖星辉，边界自然裁切不溢出。"""
    w, h = img.size
    rad = max(24, int(round(min(82.0, max(50.0, min(w, h) * 0.28)) * max(0.75, scale * 0.85))))
    x1 = max(0, int(round(px - rad)))
    y1 = max(0, int(round(py - rad)))
    x2 = min(w, int(round(px + rad)))
    y2 = min(h, int(round(py + rad)))
    bw, bh = x2 - x1, y2 - y1
    if bw <= 4 or bh <= 4:
        return
    crop = img.crop((x1, y1, x2, y2))
    alpha_ch = crop.getchannel("A")
    if alpha_ch.getbbox() is None:
        return
    glow = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow, "RGBA")
    lcx, lcy = px - x1, py - y1
    for r_i, al in ((rad, 11), (rad * 0.56, 15), (rad * 0.22, 20)):
        gd.ellipse([lcx - r_i, lcy - r_i, lcx + r_i, lcy + r_i], fill=(255, 226, 150, al))
    glow.putalpha(ImageChops.darker(glow.getchannel("A"), alpha_ch))
    crop.alpha_composite(glow)
    img.paste(crop, (x1, y1))


def warp_box_snapshot_3d(
    snapshot_rgba: Image.Image,
    rx_deg: float,
    ry_deg: float,
    *,
    pad: int = BOX_TILT_PAD_PX,
    pointer_local: tuple[float, float] | None = None,
    scale: float = 1.0,
) -> tuple[Image.Image, tuple[float, ...]]:
    """对盒体离屏快照应用 3D 透视变形，返回带安全 padding 的 RGBA 图像与逆单应矩阵。

    返回的 `inv_coeffs` 将输出透视图像素坐标 (ox, oy) 逆映射回原快照像素坐标 (sx, sy)。
    """
    src_img = snapshot_rgba.convert("RGBA") if snapshot_rgba.mode != "RGBA" else snapshot_rgba
    w, h = src_img.size
    pad_px = max(0, int(round(pad)))
    out_w = max(1, w + 2 * pad_px)
    out_h = max(1, h + 2 * pad_px)

    src = [(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))]
    dst = [
        (px + pad_px, py + pad_px)
        for px, py in project_box_corners_3d(float(w), float(h), rx_deg, ry_deg)
    ]
    inv_coeffs = _solve_homography(src, dst)

    if abs(rx_deg) < 1e-3 and abs(ry_deg) < 1e-3:
        warped = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        warped.paste(src_img, (pad_px, pad_px))
    else:
        warped = src_img.transform(
            (out_w, out_h),
            Image.Transform.PERSPECTIVE,
            inv_coeffs,
            resample=Image.Resampling.BILINEAR,
        )

    if pointer_local is not None:
        _apply_pointer_glow(
            warped,
            float(pointer_local[0]) + pad_px,
            float(pointer_local[1]) + pad_px,
            scale=scale,
        )
    return warped, inv_coeffs


# ---------------- 离屏快照合成器 ----------------

def _load_pil_font(kind: str, size_px: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    sz = max(9, int(round(size_px)))
    key = (kind, sz, bool(bold))
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    win_fonts = Path(r"C:\Windows\Fonts")
    if kind == "serif":
        candidates = ["STZHONGS.TTF", "simsun.ttc", "msyh.ttc"]
    elif kind == "num":
        candidates = ["georgiab.ttf" if bold else "georgia.ttf", "msyhbd.ttc" if bold else "msyh.ttc"]
    else:
        candidates = (
            ["msyhbd.ttc", "msyh.ttc", "Dengb.ttf", "Deng.ttf", "simhei.ttf", "segoeuib.ttf"]
            if bold
            else ["msyh.ttc", "Deng.ttf", "simsun.ttc", "segoeui.ttf"]
        )
    font = None
    for name in candidates:
        fp = win_fonts / name
        if fp.is_file():
            try:
                font = ImageFont.truetype(str(fp), sz)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()
    if len(_FONT_CACHE) >= 96:
        _FONT_CACHE.clear()
    _FONT_CACHE[key] = font
    return font


def _text_width(draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont, text: str) -> float:
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        bbox = draw.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0])


def _ellipsize_pil(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: float) -> str:
    if _text_width(draw, font, text) <= max_w:
        return text
    out = text
    while out and _text_width(draw, font, out + "...") > max_w:
        out = out[:-1]
    return (out.rstrip() + "...") if out else "..."


def _wrap_two_pil(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    lines = [""]
    overflow = False
    for ch in text.strip():
        if _text_width(draw, font, lines[-1] + ch) <= max_w:
            lines[-1] += ch
        else:
            if len(lines) == 2:
                overflow = True
                break
            lines.append(ch)
    if overflow and len(lines) == 2:
        second = lines[1]
        while second and _text_width(draw, font, second + "...") > max_w:
            second = second[:-1]
        lines[1] = second.rstrip() + "..."
    return lines


def _draw_pil_text(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: str,
    *,
    shadow: str | None = None,
    anchor: str = "mm",
    shadow_dy: float = 1.0,
) -> None:
    if shadow:
        draw.text((x, y + shadow_dy), text, font=font, fill=_hex_rgba(shadow), anchor=anchor)
    draw.text((x, y), text, font=font, fill=_hex_rgba(fill), anchor=anchor)


def _draw_pil_multiline(
    draw: ImageDraw.ImageDraw,
    cx: float,
    top_y: float,
    lines: list[str],
    font: ImageFont.FreeTypeFont,
    fill: str,
    *,
    shadow: str | None = None,
    line_h: float = 14.0,
    shadow_dy: float = 1.0,
) -> None:
    for idx, line in enumerate(lines):
        if not line:
            continue
        _draw_pil_text(draw, cx, top_y + idx * line_h, line, font, fill, shadow=shadow, anchor="ma", shadow_dy=shadow_dy)


def _draw_rr_pil(
    img: Image.Image,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    fill: str | tuple[int, int, int, int] | None = None,
    outline: str | tuple[int, int, int, int] | None = None,
    width: float = 1.0,
) -> None:
    if x2 <= x1 or y2 <= y1:
        return
    draw = ImageDraw.Draw(img, "RGBA")
    fill_col = None
    if isinstance(fill, tuple):
        fill_col = fill
    elif isinstance(fill, str) and fill:
        fill_col = _hex_rgba(fill)
    out_col = None
    if isinstance(outline, tuple):
        out_col = outline
    elif isinstance(outline, str) and outline:
        out_col = _hex_rgba(outline)
    r = max(0.0, min(float(radius), (x2 - x1) * 0.5, (y2 - y1) * 0.5))
    draw.rounded_rectangle(
        [x1, y1, x2, y2],
        radius=r,
        fill=fill_col,
        outline=out_col,
        width=max(1, int(round(width))) if out_col else 0,
    )


def _draw_border_pil(
    img: Image.Image,
    pw: int,
    ph: int,
    rad_px: float,
    spec: Any,
    *,
    hovered: bool = False,
    hot: bool = False,
    scale: float = 1.0,
) -> None:
    style = spec.border_style
    base_w = float(spec.border_width) * scale
    eff_hovered = bool(hovered) and bool(spec.hover_feedback and spec.motion_enabled)
    if hot:
        color = spec.hot_border_color
        eff_w = max(2.5 * scale, base_w + 0.5 * scale)
    elif eff_hovered:
        color = spec.hover_border_color
        eff_w = min(4.5 * scale, base_w + 0.5 * scale)
    else:
        color = spec.border_color
        eff_w = base_w

    if style == "none":
        if hot:
            _draw_rr_pil(img, 0, 0, pw - 1, ph - 1, rad_px, outline=spec.hot_border_color, width=max(2.5 * scale, base_w))
        elif eff_hovered:
            soft = blend(spec.hover_border_color, spec.fill_bg, 0.55)
            _draw_rr_pil(img, 0, 0, pw - 1, ph - 1, rad_px, outline=soft, width=max(1.0, scale))
        return

    if style == "solid":
        if spec.is_liquid_glass and spec.border_color_mode == "theme" and not hot and not eff_hovered:
            return
        inset = max(0.0, eff_w * 0.5)
        _draw_rr_pil(
            img,
            inset,
            inset,
            pw - 1 - inset,
            ph - 1 - inset,
            max(0.0, rad_px - inset),
            outline=color,
            width=eff_w,
        )
        return

    if style == "double":
        outer_w = max(1.0, round(base_w * 0.58, 2))
        inner_w = max(1.0, round(base_w * 0.45, 2))
        inset = max(3.0 * scale, outer_w + 2.5 * scale)
        _draw_rr_pil(img, 0, 0, pw - 1, ph - 1, rad_px, outline=color, width=outer_w)
        if pw >= inset * 2.0 + 6.0 * scale and ph >= inset * 2.0 + 6.0 * scale:
            inner_col = blend(color, spec.fill_bg, 0.85 if (hot or eff_hovered) else 0.72)
            _draw_rr_pil(
                img,
                inset,
                inset,
                pw - 1 - inset,
                ph - 1 - inset,
                max(2.0 * scale, rad_px - inset),
                outline=inner_col,
                width=inner_w,
            )
        return

    if style == "dashed":
        draw = ImageDraw.Draw(img, "RGBA")
        col = _hex_rgba(color)
        w_px = max(1, int(round(eff_w)))
        dash_on = max(4.0, (5.0 + float(spec.border_width) * 1.2) * scale)
        dash_off = max(3.0, (3.5 + float(spec.border_width) * 0.9) * scale)
        r = max(0.0, min(rad_px, pw * 0.5 - 1.0, ph * 0.5 - 1.0))
        x1, y1, x2, y2 = 1.0, 1.0, float(pw - 2), float(ph - 2)
        pts: list[tuple[float, float]] = []
        for cx, cy, start in ((x2 - r, y1 + r, -90.0), (x2 - r, y2 - r, 0.0), (x1 + r, y2 - r, 90.0), (x1 + r, y1 + r, 180.0)):
            for i in range(9):
                ang = math.radians(start + 90.0 * i / 8.0)
                pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        pts.append(pts[0])
        acc = 0.0
        drawing = True
        for i in range(len(pts) - 1):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            seg_len = math.hypot(bx - ax, by - ay)
            if seg_len < 1e-4:
                continue
            pos = 0.0
            while pos < seg_len:
                target = dash_on if drawing else dash_off
                step = min(seg_len - pos, target - acc)
                if drawing:
                    t0 = pos / seg_len
                    t1 = (pos + step) / seg_len
                    draw.line(
                        [(ax + (bx - ax) * t0, ay + (by - ay) * t0),
                         (ax + (bx - ax) * t1, ay + (by - ay) * t1)],
                        fill=col,
                        width=w_px,
                    )
                pos += step
                acc += step
                if acc >= target - 1e-4:
                    acc = 0.0
                    drawing = not drawing


def _load_item_icon_pil(app: Any, item: Any, px: int) -> Image.Image | None:
    try:
        path = app.core.icon_path_for(item)
        if not path.is_file():
            return None
        st = path.stat()
        key = (str(path), int(st.st_mtime_ns), px)
    except Exception:
        return None
    cached = _ICON_PIL_CACHE.get(key)
    if cached is not None:
        _ICON_PIL_CACHE.move_to_end(key)
        return cached
    try:
        with Image.open(path) as raw:
            img = raw.convert("RGBA").resize((px, px), Image.Resampling.LANCZOS)
        _ICON_PIL_CACHE[key] = img
        while len(_ICON_PIL_CACHE) > 256:
            _ICON_PIL_CACHE.popitem(last=False)
        return img
    except Exception:
        return None


def _render_we_frame_pil(app: Any, width: float, height: float, scale: float, radius: float, base_bg: str) -> tuple[Image.Image | None, float | None]:
    player = getattr(app, "_box_we_player", None)
    if player is None or not getattr(player, "has_frames", False):
        return None, None
    wp_cfg = (getattr(app, "settings", {}) or {}).get("wallpaper") or {}
    if wp_cfg.get("source_mode") != "wallpaper_engine":
        return None, None
    frames = getattr(player, "_source_frames", None)
    we_mod = _get_we_mod()
    if we_mod is not None and frames:
        sc = max(0.25, min(6.0, float(scale)))
        pw = max(1, int(round(float(width) * sc)))
        ph = max(1, int(round(float(height) * sc)))
        rad_px = max(0, min(int(round(float(radius) * sc)), pw // 2, ph // 2))
        mode = str(wp_cfg.get("fit_mode") or "cover")
        dim = max(0, min(80, int(wp_cfg.get("dim_percent", 15))))
        blur = str(wp_cfg.get("blur_level") or "none")
        bg_rgb = hex_to_rgb(base_bg, "#fffdf8")
        idx = int(getattr(player, "current_index", 0)) % len(frames)
        img = we_mod._fit_rgb(frames[idx], pw, ph, mode, bg_rgb)
        if blur == "soft":
            img = img.filter(ImageFilter.GaussianBlur(radius=1.8))
        elif blur == "medium":
            img = img.filter(ImageFilter.GaussianBlur(radius=4.0))
        if dim > 0:
            img = Image.blend(img, Image.new("RGB", (pw, ph), (22, 21, 18)), dim / 100.0)
        lum = we_mod._mean_relative_luminance(img)
        rgba = img.convert("RGBA")
        rgba.putalpha(_build_rounded_mask(pw, ph, rad_px))
        return rgba, lum
    return None, None


def _render_backdrop_pil(
    app: Any,
    key: str,
    x: float,
    y: float,
    w: float,
    h: float,
    base_spec: Any,
    *,
    scale: float,
    hovered: bool,
    hot: bool,
    box: dict[str, Any] | None,
) -> tuple[Image.Image, Any]:
    """生成盒子背景 RGBA 图像并解析最终样式 BoxStyleSpec。"""
    pw = max(16, int(round(w * scale)))
    ph = max(16, int(round(h * scale)))
    rad_px = max(0, min(int(round(base_spec.corner_radius * scale)), pw // 2, ph // 2))
    is_inbox = key == "_inbox"

    we_rgba, we_lum = (None, None) if is_inbox else _render_we_frame_pil(app, w, h, scale, base_spec.corner_radius, base_spec.fill_bg)
    wp_rgba: Image.Image | None = None
    glass_rgba: Image.Image | None = None
    glass_lum: float | None = None
    use_real_bg = False

    if we_rgba is not None:
        bg_img = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        mask = _build_rounded_mask(pw, ph, rad_px)
        base_fill = Image.new("RGBA", (pw, ph), _hex_rgba(base_spec.fill_bg))
        base_fill.putalpha(mask)
        bg_img.alpha_composite(base_fill)
        bg_img.alpha_composite(we_rgba)
        wp_active = True
    else:
        wp_renderer = getattr(app, "_wallpaper_renderer", None)
        wp_cfg = (app.settings.get("appearance") or {}).get("box_wallpaper") or {}
        if not is_inbox and wp_renderer is not None and wp_cfg.get("enabled") and wp_cfg.get("image_path"):
            wp_rgba = wp_renderer.render_pil(
                wp_cfg["image_path"],
                w,
                h,
                scale=scale,
                radius=base_spec.corner_radius,
                fit_mode=wp_cfg.get("fit_mode", "cover"),
                opacity=wp_cfg.get("opacity_percent", 78),
                scrim_color=wp_cfg.get("scrim_color", "warm"),
                scrim_opacity=wp_cfg.get("scrim_opacity", 45),
                base_bg=base_spec.fill_bg,
            )

        if wp_rgba is not None:
            bg_img = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
            mask = _build_rounded_mask(pw, ph, rad_px)
            base_fill = Image.new("RGBA", (pw, ph), _hex_rgba(base_spec.fill_bg))
            base_fill.putalpha(mask)
            bg_img.alpha_composite(base_fill)
            bg_img.alpha_composite(wp_rgba)
            wp_active = True
        elif base_spec.use_real_transparency and build_transparent_glass_shell_pil is not None:
            use_real_bg = True
            wp_active = False
            badge_rgb = None if is_inbox else hex_to_rgb(base_spec.badge_tone, "#4a6585")
            bg_img = build_transparent_glass_shell_pil(
                pw,
                ph,
                rad_px,
                scale=scale,
                opacity_percent=int(getattr(base_spec, "opacity_percent", 100)),
                is_liquid_glass=bool(base_spec.is_liquid_glass),
                hovered=hovered,
                hot=hot,
                fill_rgb=hex_to_rgb(base_spec.fill_bg, "#eef5fb"),
                accent_rgb=hex_to_rgb(base_spec.accent_color, "#2d6a8e"),
                border_rgb=hex_to_rgb(base_spec.border_color, "#c8dae8"),
                badge_rgb=badge_rgb,
            ).copy()
        elif base_spec.is_liquid_glass and getattr(app, "_glass_renderer", None) is not None:
            wp_active = False
            sx = app.wx + int(round(x * scale))
            sy = app.wy + int(round(y * scale))
            glass_rgba, glass_lum, _dark = app._glass_renderer.render_pil(
                sx,
                sy,
                w,
                h,
                scale=scale,
                radius=base_spec.corner_radius,
                screen_size=app._glass_screen_size(),
                badge_tone=None if is_inbox else base_spec.badge_tone,
                hovered=hovered,
                hot=hot,
                wallpaper_path_override=app._glass_wallpaper_override(),
                is_inbox=is_inbox,
                premultiply_backdrop=False,
            )
            bg_img = glass_rgba.copy()
        else:
            wp_active = False
            mask = _build_rounded_mask(pw, ph, rad_px)
            bg_img = Image.new("RGBA", (pw, ph), _hex_rgba(base_spec.fill_bg))
            bg_img.putalpha(mask)

    eff_spec = resolve_box_style(
        app.settings,
        box=box,
        is_inbox=is_inbox,
        hot=hot,
        hovered=hovered,
        wallpaper_active=wp_active,
        surface_luminance=(we_lum if we_lum is not None else glass_lum),
        real_transparency_available=use_real_bg,
    )
    is_translucent = bool(wp_active or (glass_rgba is not None) or use_real_bg)
    return bg_img, eff_spec, is_translucent


def _draw_tiles_grid_pil(
    app: Any,
    img: Image.Image,
    items: list[Any],
    *,
    w: float,
    h: float,
    cols: int,
    rows: int,
    view: int,
    tile_w: float,
    start: int,
    spec: Any,
    scale: float,
    is_translucent: bool,
) -> None:
    draw = ImageDraw.Draw(img, "RGBA")
    font_tile = _load_pil_font("sans", int(round(11 * scale)))
    font_fb = _load_pil_font("sans", int(round(16 * scale)), bold=True)
    icon_px = max(1, int(round(_ICON_PX * scale)))
    tile_bg = "" if is_translucent else spec.fill_bg
    line_h = max(12.0, 14.0 * scale)

    for r in range(start, min(rows, start + view)):
        ty = _HEADER_H + (r - start) * _TILE_H
        if ty + _TILE_H > h + 2:
            break
        for col in range(cols):
            idx = r * cols + col
            if idx >= len(items):
                break
            it = items[idx]
            tx = 12.0 + col * tile_w
            tw = tile_w - 2.0
            if tile_bg:
                _draw_rr_pil(
                    img,
                    (tx + 1) * scale,
                    (ty + 1) * scale,
                    (tx + tw - 1) * scale,
                    (ty + _TILE_H - 1) * scale,
                    14 * scale,
                    fill=tile_bg,
                )
            cx_px = (tx + tw * 0.5) * scale
            iy_px = (ty + 4.0) * scale
            icon_img = _load_item_icon_pil(app, it, icon_px)
            if icon_img is not None:
                img.alpha_composite(icon_img, dest=(int(round(cx_px - icon_px * 0.5)), int(round(iy_px))))
            else:
                fb = _FALLBACK_TILE.get(getattr(it, "kind", "file"), _FALLBACK_TILE["file"])
                _draw_rr_pil(
                    img,
                    cx_px - icon_px * 0.5,
                    iy_px,
                    cx_px + icon_px * 0.5,
                    iy_px + icon_px,
                    11 * scale,
                    fill=fb[0],
                )
                _draw_pil_text(draw, cx_px, iy_px + icon_px * 0.5, fb[2], font_fb, fb[1], anchor="mm")
            lines = _wrap_two_pil(draw, getattr(it, "title", ""), font_tile, max(20.0, (tw - 8.0) * scale))
            _draw_pil_multiline(
                draw,
                cx_px,
                iy_px + icon_px + 5.0 * scale,
                lines,
                font_tile,
                spec.text_color,
                shadow=spec.text_shadow_color,
                line_h=line_h,
                shadow_dy=scale,
            )


def _draw_scrollbar_pil(img: Image.Image, w: float, h: float, rows: int, view: int, scroll_val: int, color: str, scale: float) -> None:
    if rows <= view or h < _HEADER_H + 40:
        return
    track_x = w - 8.0
    th = max(24.0, (h - _HEADER_H - 14.0) * view / rows)
    top = _HEADER_H + (scroll_val / max(1, rows - view)) * max(1.0, h - _HEADER_H - 14.0 - th)
    _draw_rr_pil(img, track_x * scale, top * scale, (track_x + 4.0) * scale, (top + th) * scale, 2.0 * scale, fill=color)


def _snapshot_revision_key(app: Any, key: str, w: float, h: float, scale: float, hovered: bool, hot: bool) -> tuple[Any, ...]:
    epoch = int(getattr(app, "_box_snapshot_epoch", 0))
    scroll_val = int(app.scroll.get(key, 0))
    box_style = normalize_box_style((((getattr(app, "settings", {}) or {}).get("interaction") or {}).get("box_style", "normal")))
    wheel_pos = None
    if box_style == "wheel" and key not in ("_inbox", "_clipboard"):
        wst = (getattr(app, "_wheel_states", {}) or {}).get(key)
        if wst is not None:
            wheel_pos = round(float(wst.cur_pos), 2)
    scroll_val = (scroll_val, box_style, wheel_pos)
    we_idx = 0
    player = getattr(app, "_box_we_player", None)
    if player is not None and getattr(player, "has_frames", False):
        we_idx = int(getattr(player, "current_index", 0))
    return (key, int(round(w)), int(round(h)), round(scale, 2), bool(hovered), bool(hot), scroll_val, epoch, we_idx)


class BoxSnapshotCache:
    """收纳盒离屏快照 LRU 缓存。"""

    def __init__(self, max_entries: int = 16):
        self.max_entries = max(4, int(max_entries))
        self._items: OrderedDict[tuple[Any, ...], Image.Image] = OrderedDict()

    def get(self, key: tuple[Any, ...]) -> Image.Image | None:
        hit = self._items.get(key)
        if hit is not None:
            self._items.move_to_end(key)
        return hit

    def put(self, key: tuple[Any, ...], img: Image.Image) -> None:
        self._items[key] = img
        self._items.move_to_end(key)
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()


def render_box_snapshot_rgba(
    app: Any,
    key: str,
    *,
    scale: float = 1.0,
    hovered: bool = False,
    hot: bool = False,
    cache: BoxSnapshotCache | None = None,
) -> Image.Image | None:
    """完整合成指定收纳盒（普通盒 / _inbox / _clipboard）的离屏 RGBA 快照。"""
    rect = app.panel_rects.get(key)
    if rect is None:
        return None
    x, y, w, h = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
    if w <= 1 or h <= 1:
        return None

    rev_key = _snapshot_revision_key(app, key, w, h, scale, hovered, hot)
    if cache is not None:
        cached = cache.get(rev_key)
        if cached is not None:
            return cached

    real_avail = bool(app._can_use_real_backdrop()) if hasattr(app, "_can_use_real_backdrop") else False
    box_obj: dict[str, Any] | None = None
    metrics: dict[str, Any] | None = None

    if key == "_inbox":
        metrics = app._inbox_metrics(w)
    elif key == "_clipboard":
        metrics = app._clipboard_metrics()
        box_obj = {
            "id": "_clipboard",
            "name": "剪切板",
            "color": "teal",
            "collapsed": bool(getattr(app, "clipboard_collapsed", False)),
        }
    else:
        box_obj = next((b for b in app.core.state["boxes"] if b["id"] == key), None)
        if box_obj is None:
            return None
        metrics = app._box_metrics(box_obj, w)

    base_spec = resolve_box_style(
        app.settings,
        box=box_obj,
        is_inbox=(key == "_inbox"),
        hot=hot,
        hovered=hovered,
        real_transparency_available=real_avail,
    )
    box_style = normalize_box_style((((getattr(app, "settings", {}) or {}).get("interaction") or {}).get("box_style", "normal")))
    if key not in ("_inbox", "_clipboard") and box_style == "fan":
        assert box_obj is not None
        fan_items = [app.core.by_id[i] for i in box_obj["items"] if i in app.core.by_id]
        fst = (getattr(app, "_fan_states", None) or {}).get(key) or FanBoxState()
        box_meta = dict(box_obj)
        box_meta["index_num"] = app.core.state["boxes"].index(box_obj) + 1
        fan_img = render_fan_box_pil(app, box_meta, fan_items, fst, base_spec, scale=scale, hot=hot)
        if cache is not None:
            cache.put(rev_key, fan_img)
        return fan_img
    is_wheel_box = key not in ("_inbox", "_clipboard") and box_style == "wheel"
    img, spec, is_translucent = _render_backdrop_pil(
        app,
        key,
        x,
        y,
        w,
        h,
        base_spec,
        scale=scale,
        hovered=hovered,
        hot=hot,
        box=box_obj,
    )
    pw, ph = img.size
    rad_px = max(0.0, min(spec.corner_radius * scale, pw * 0.5, ph * 0.5))
    translucent_pill = spec.is_liquid_glass or spec.use_real_transparency

    draw = ImageDraw.Draw(img, "RGBA")
    f_index = _load_pil_font("num", int(round(12 * scale)), bold=True)
    f_badge_zh = _load_pil_font("sans", int(round(12 * scale)), bold=True)
    f_name = _load_pil_font("serif", int(round(18 * scale)))
    f_inbox_h2 = _load_pil_font("serif", int(round(21 * scale)))
    f_bcount = _load_pil_font("sans", int(round(10 * scale)))
    f_count = _load_pil_font("num", int(round(11 * scale)), bold=True)
    f_small = _load_pil_font("sans", int(round(10 * scale)))
    f_tiny = _load_pil_font("sans", int(round(9 * scale)))
    f_ptitle = _load_pil_font("sans", int(round(13 * scale)), bold=True)
    f_pbody = _load_pil_font("sans", int(round(10 * scale)))

    if key == "_inbox":
        _draw_pil_text(draw, 18.0 * scale, 23.0 * scale, "待归位", f_inbox_h2, spec.text_color, shadow=spec.text_shadow_color, anchor="lm", shadow_dy=scale)
        tw = _text_width(draw, f_inbox_h2, "待归位")
        items = app._inbox_items()
        lab = str(len(items))
        pill_w = max(24.0 * scale, _text_width(draw, f_count, lab) + 14.0 * scale)
        px = 18.0 * scale + tw + 9.0 * scale
        _draw_rr_pil(
            img,
            px,
            12.0 * scale,
            px + pill_w,
            34.0 * scale,
            11.0 * scale,
            fill=(None if is_translucent else spec.pill_bg),
            outline=(spec.pill_outline if is_translucent else None),
            width=scale,
        )
        _draw_pil_text(draw, px + pill_w * 0.5, 23.0 * scale, lab, f_count, spec.subtext_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)
        if not items:
            _draw_pil_text(draw, w * 0.5 * scale, (_HEADER_H + 27.0) * scale, "清空了 · 新项目会自动出现在这里", f_small, spec.muted_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)
        else:
            rows, ncols, view = metrics["rows"], metrics["cols"], metrics["view_rows"]
            start = max(0, min(app.scroll.get("_inbox", 0), max(0, rows - view)))
            _draw_tiles_grid_pil(app, img, items, w=w, h=h, cols=ncols, rows=rows, view=view, tile_w=metrics["tile_w"], start=start, spec=spec, scale=scale, is_translucent=is_translucent)
            _draw_scrollbar_pil(img, w, h, rows, view, start, spec.scrollbar_color, scale)

    elif key == "_clipboard":
        _draw_rr_pil(img, 12 * scale, 8 * scale, 42 * scale, 38 * scale, 9 * scale, fill=spec.badge_tone)
        _draw_pil_text(draw, 27 * scale, 23 * scale, "剪", f_badge_zh, spec.badge_fg, anchor="mm")
        _draw_pil_text(draw, 52 * scale, 23 * scale, "剪切板", f_name, spec.text_color, shadow=spec.text_shadow_color, anchor="lm", shadow_dy=scale)
        nw = _text_width(draw, f_name, "剪切板")
        entries = app.clipboard_store.list_entries()
        cnt = f"{len(entries)} 条"
        pill_w = _text_width(draw, f_bcount, cnt) + 14.0 * scale
        cx = 52.0 * scale + nw + 8.0 * scale
        clr_x1, clr_x2 = (w - 86.0) * scale, (w - 40.0) * scale
        if cx + pill_w < clr_x1 - 6.0 * scale:
            _draw_rr_pil(
                img, cx, 14 * scale, cx + pill_w, 34 * scale, 10 * scale,
                fill=(None if translucent_pill else spec.pill_bg),
                outline=spec.pill_outline,
                width=scale,
            )
            _draw_pil_text(draw, cx + pill_w * 0.5, 24 * scale, cnt, f_bcount, spec.subtext_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)
        clr_fill = None if translucent_pill else (spec.pill_bg if entries else spec.fill_bg)
        _draw_rr_pil(
            img, clr_x1, 11 * scale, clr_x2, 35 * scale, 9 * scale,
            fill=clr_fill,
            outline=(spec.pill_outline if entries else None),
            width=scale,
        )
        _draw_pil_text(
            draw, (clr_x1 + clr_x2) * 0.5, 23 * scale, "清空", f_bcount,
            (spec.subtext_color if entries else spec.muted_color), shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale,
        )
        chev_cx, cy = (w - 22.0) * scale, 23.0 * scale
        mcol = _hex_rgba(spec.muted_color)
        if getattr(app, "clipboard_collapsed", False):
            pts = [(chev_cx - 3 * scale, cy - 5 * scale), (chev_cx + 3 * scale, cy), (chev_cx - 3 * scale, cy + 5 * scale)]
        else:
            pts = [(chev_cx - 5 * scale, cy - 3 * scale), (chev_cx, cy + 3 * scale), (chev_cx + 5 * scale, cy - 3 * scale)]
        draw.line(pts, fill=mcol, width=max(1, int(round(1.9 * scale))), joint="curve")

        if not getattr(app, "clipboard_collapsed", False) and h >= _HEADER_H + 36:
            if not entries:
                if h >= _HEADER_H + 56:
                    _draw_rr_pil(
                        img, 12 * scale, 50 * scale, (w - 12) * scale, (h - 10) * scale, 13 * scale,
                        fill=(None if translucent_pill else spec.empty_fill), outline=spec.empty_outline, width=scale,
                    )
                    my = (50.0 + (h - 60.0) * 0.5) * scale
                    _draw_pil_text(draw, w * 0.5 * scale, my - 9 * scale, "暂无剪切板历史", f_ptitle, spec.subtext_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)
                    _draw_pil_text(draw, w * 0.5 * scale, my + 11 * scale, "复制文字或文件后自动收纳于此", f_pbody, spec.muted_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)
            else:
                rows, view = metrics["rows"], metrics["view_rows"]
                row_h = metrics["row_h"]
                start = max(0, min(app.scroll.get("_clipboard", 0), max(0, rows - view)))
                for idx_off, entry in enumerate(entries[start:start + view]):
                    ry = _HEADER_H + idx_off * row_h
                    if ry + row_h > h + 2:
                        break
                    rx1, ry1, rx2, ry2 = 12 * scale, (ry + 2) * scale, (w - 14) * scale, (ry + row_h - 3) * scale
                    if translucent_pill:
                        r_fill = None
                        r_out = blend(spec.accent_color, spec.pill_outline, 0.45) if entry.pinned else spec.pill_outline
                    else:
                        r_fill = blend(spec.badge_tint, spec.fill_bg, 0.55) if entry.pinned else spec.empty_fill
                        r_out = blend(spec.accent_color, spec.pill_outline, 0.40) if entry.pinned else spec.pill_outline
                    _draw_rr_pil(img, rx1, ry1, rx2, ry2, 10 * scale, fill=r_fill, outline=r_out, width=scale)
                    k_char, k_bg, k_fg = app._clip_entry_badge(entry)
                    _draw_rr_pil(img, rx1 + 7 * scale, ry1 + 7 * scale, rx1 + 29 * scale, ry2 - 7 * scale, 6 * scale, fill=k_bg)
                    _draw_pil_text(draw, rx1 + 18 * scale, (ry1 + ry2) * 0.5, k_char, f_tiny, k_fg, anchor="mm")
                    text_left = rx1 + 35 * scale
                    if entry.pinned:
                        _draw_rr_pil(img, rx1 + 33 * scale, ry1 + 7 * scale, rx1 + 52 * scale, ry2 - 7 * scale, 6 * scale, fill=spec.accent_color)
                        _draw_pil_text(draw, rx1 + 42.5 * scale, (ry1 + ry2) * 0.5, "顶", f_tiny, "#fff8ea", anchor="mm")
                        text_left = rx1 + 57 * scale
                    meta_text = app._clip_entry_meta(entry)
                    meta_w = _text_width(draw, f_tiny, meta_text) if meta_text else 0.0
                    if meta_text:
                        _draw_pil_text(draw, rx2 - 8 * scale, (ry1 + ry2) * 0.5, meta_text, f_tiny, spec.muted_color, shadow=spec.text_shadow_color, anchor="rm", shadow_dy=scale)
                    max_sum_w = max(40.0 * scale, (rx2 - 14 * scale - meta_w) - text_left)
                    summary_raw = getattr(entry, "preview", None) or getattr(entry, "text", "") or ""
                    summary = _ellipsize_pil(draw, summary_raw, f_small, max_sum_w)
                    _draw_pil_text(draw, text_left, (ry1 + ry2) * 0.5, summary, f_small, spec.text_color, shadow=spec.text_shadow_color, anchor="lm", shadow_dy=scale)
                _draw_scrollbar_pil(img, w, h, rows, view, start, spec.scrollbar_color, scale)

    else:
        assert box_obj is not None
        edit_cx, chev_cx, cy = (w - 52.0) * scale, (w - 22.0) * scale, 23.0 * scale
        if spec.show_box_index:
            _draw_rr_pil(img, 12 * scale, 8 * scale, 42 * scale, 38 * scale, 9 * scale, fill=spec.badge_tone)
            idx_txt = f"{app.core.state['boxes'].index(box_obj) + 1:02d}"
            _draw_pil_text(draw, 27 * scale, 23 * scale, idx_txt, f_index, spec.badge_fg, anchor="mm")
            name_x = 52.0
            maxw = w - 14.0 - 54.0 - 78.0 - 46.0
        else:
            name_x = 16.0
            maxw = w - 14.0 - 18.0 - 78.0 - 46.0

        name = _ellipsize_pil(draw, box_obj["name"], f_name, max(40.0, maxw) * scale)
        _draw_pil_text(draw, name_x * scale, 23 * scale, name, f_name, spec.text_color, shadow=spec.text_shadow_color, anchor="lm", shadow_dy=scale)
        nw = _text_width(draw, f_name, name)
        cx = name_x * scale + nw + 8.0 * scale
        if is_wheel_box:
            _n_items = sum(1 for i in box_obj["items"] if i in app.core.by_id)
            _wst = (getattr(app, "_wheel_states", {}) or {}).get(key) or WheelBoxState()
            cnt = f"{_wst.focused_index(_n_items) + 1}/{_n_items}" if _n_items else "0项"
        else:
            cnt = f"{len(box_obj['items'])} 项"
        pill_w = _text_width(draw, f_bcount, cnt) + 14.0 * scale
        if cx + pill_w < (w - 72.0) * scale:
            _draw_rr_pil(
                img, cx, 14 * scale, cx + pill_w, 34 * scale, 10 * scale,
                fill=(None if translucent_pill else spec.pill_bg),
                outline=spec.pill_outline,
                width=scale,
            )
            _draw_pil_text(draw, cx + pill_w * 0.5, 24 * scale, cnt, f_bcount, spec.subtext_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)

        mcol = _hex_rgba(spec.muted_color)
        r_dot = max(1.2, 1.6 * scale)
        for dx in (-7.0, 0.0, 7.0):
            dcx = edit_cx + dx * scale
            draw.ellipse([dcx - r_dot, cy - r_dot, dcx + r_dot, cy + r_dot], fill=mcol)
        if box_obj["collapsed"]:
            pts = [(chev_cx - 3 * scale, cy - 5 * scale), (chev_cx + 3 * scale, cy), (chev_cx - 3 * scale, cy + 5 * scale)]
        else:
            pts = [(chev_cx - 5 * scale, cy - 3 * scale), (chev_cx, cy + 3 * scale), (chev_cx + 5 * scale, cy - 3 * scale)]
        draw.line(pts, fill=mcol, width=max(1, int(round(1.9 * scale))), joint="curve")

        if not box_obj["collapsed"] and h >= _HEADER_H + 36 and is_wheel_box:
            w_items = [app.core.by_id[i] for i in box_obj["items"] if i in app.core.by_id]
            wst = (getattr(app, "_wheel_states", {}) or {}).get(key) or WheelBoxState()
            body_img = render_wheel_body_pil(app, w_items, wst.cur_pos, w, max(48.0, h - _HEADER_H), spec, scale=scale)
            img.alpha_composite(body_img, dest=(0, int(round(_HEADER_H * scale))))
        elif not box_obj["collapsed"] and h >= _HEADER_H + 36:
            items = [app.core.by_id[i] for i in box_obj["items"] if i in app.core.by_id]
            if not items:
                if h >= _HEADER_H + 56:
                    _draw_rr_pil(
                        img, 12 * scale, 50 * scale, (w - 12) * scale, (h - 10) * scale, 13 * scale,
                        fill=(None if translucent_pill else spec.empty_fill), outline=spec.empty_outline, width=scale,
                    )
                    my = (50.0 + (h - 60.0) * 0.5) * scale
                    _draw_pil_text(draw, w * 0.5 * scale, my - 9 * scale, "空盒子", f_ptitle, spec.subtext_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)
                    _draw_pil_text(draw, w * 0.5 * scale, my + 11 * scale, "把桌面图标拖到这里", f_pbody, spec.muted_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=scale)
            else:
                rows, ncols, view = metrics["rows"], metrics["cols"], metrics["view_rows"]
                start = max(0, min(app.scroll.get(key, 0), max(0, rows - view)))
                _draw_tiles_grid_pil(app, img, items, w=w, h=h, cols=ncols, rows=rows, view=view, tile_w=metrics["tile_w"], start=start, spec=spec, scale=scale, is_translucent=is_translucent)
                _draw_scrollbar_pil(img, w, h, rows, view, start, spec.scrollbar_color, scale)

    _draw_border_pil(img, pw, ph, rad_px, spec, hovered=hovered, hot=hot, scale=scale)
    if cache is not None:
        cache.put(rev_key, img)
    return img


# ---------------- 鼠标穿透 3D 浮层窗口与隐形命中托底 ----------------

class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", _WNDPROCTYPE),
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
        ("cbSize", _U32),
        ("dwFlags", _U32),
        ("hwndTrack", _HWND),
        ("dwHoverTime", _U32),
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


def _bind(dll: Any, name: str, restype: Any, *argtypes: Any) -> Any:
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


def _unpack_lparam_xy(lp: int) -> tuple[int, int]:
    x = ctypes.c_short(lp & 0xFFFF).value
    y = ctypes.c_short((lp >> 16) & 0xFFFF).value
    return int(x), int(y)


def _unpack_wheel_delta(wp: int) -> int:
    return int(ctypes.c_short((wp >> 16) & 0xFFFF).value)


def _overlay_wndproc(hwnd, msg, wp, lp):
    if msg == WM_MOUSEACTIVATE:
        return MA_NOACTIVATE
    return _DEF_WNDPROC(hwnd, msg, wp, lp)


def _hit_wndproc(hwnd, msg, wp, lp):
    ref = _HIT_INSTANCES.get(int(hwnd or 0))
    inst = ref() if ref is not None else None
    if inst is not None:
        handled, res = inst._handle_hit_message(msg, wp, lp)
        if handled:
            return res
    return _DEF_WNDPROC(hwnd, msg, wp, lp)


try:
    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
    _DEF_WNDPROC = _USER32.DefWindowProcW
    _DEF_WNDPROC.argtypes = [_HWND, wt.UINT, _WPARAM, _LPARAM]
    _DEF_WNDPROC.restype = _LRESULT
except Exception:
    _USER32 = None  # type: ignore[assignment]
    _DEF_WNDPROC = None  # type: ignore[assignment]


class BoxTiltOverlaySurface:
    """局部 32-bit PARGB 3D 透视浮层（视觉窗鼠标穿透 + 隐形命中垫防穿透丢失）。"""

    EX_STYLE = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE

    def __init__(self, owner_hwnd: int = 0, *, headless: bool = False):
        self.owner_hwnd = int(owner_hwnd or 0)
        self.headless = bool(headless or _USER32 is None)
        self.hwnd: int | None = None
        self.hit_hwnd: int | None = None
        self.visible = False
        self.hit_visible = False
        self.rect = (0, 0, 0, 0)
        self.render_calls = 0
        self.hide_calls = 0
        self.zorder_calls = 0
        self.last_image: Image.Image | None = None
        self._cursor_kind = ""
        self._captured = False
        self._tracking_leave = False
        self._closed = False
        self._events: deque[tuple[str, int, int, int]] = deque(maxlen=256)
        self._desktop_host = 0

        self._dc = None
        self._bits = _P()
        self._dib = None
        self._old = None
        self._cap_w = 0
        self._cap_h = 0

        self._hit_dc = None
        self._hit_bits = _P()
        self._hit_dib = None
        self._hit_old = None
        self._hit_cap_w = 0
        self._hit_cap_h = 0
        self._zero_cache: tuple[tuple[int, int], Image.Image] | None = None
        self._prepared: tuple[int, int, int, int, int] | None = None
        self._prepared_image: Image.Image | None = None

        if not self.headless:
            self._init_win32()

    def _init_win32(self) -> None:
        user = _USER32
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        B = wt.BOOL

        self.GetModuleHandleW = _bind(k32, "GetModuleHandleW", _P, wt.LPCWSTR)
        self._hinstance = self.GetModuleHandleW(None)
        self.RegisterClassExW = _bind(user, "RegisterClassExW", wt.ATOM, ctypes.POINTER(_WNDCLASSEXW))
        self.CreateWindowExW = _bind(
            user, "CreateWindowExW", _HWND, _U32, wt.LPCWSTR, wt.LPCWSTR, _U32, _I, _I, _I, _I, _HWND, _P, _P, _P
        )
        self.DestroyWindow = _bind(user, "DestroyWindow", B, _HWND)
        self.ShowWindow = _bind(user, "ShowWindow", B, _HWND, _I)
        self.IsWindow = _bind(user, "IsWindow", B, _HWND)
        self.IsWindowVisible = _bind(user, "IsWindowVisible", B, _HWND)
        self.GetWindow = _bind(user, "GetWindow", _HWND, _HWND, _U32)
        self.GetWindowLongW = _bind(user, "GetWindowLongW", wt.LONG, _HWND, _I)
        self.SetWindowLongPtrW = _bind(user, "SetWindowLongPtrW", ctypes.c_ssize_t, _HWND, _I, ctypes.c_ssize_t)
        self.SetWindowPos = _bind(user, "SetWindowPos", B, _HWND, _HWND, _I, _I, _I, _I, _U32)
        self.UpdateLayeredWindow = _bind(user, "UpdateLayeredWindow", B, _HWND, _P, _P, _P, _P, _P, _U32, _P, _U32)
        self.SetCapture = _bind(user, "SetCapture", _HWND, _HWND)
        self.ReleaseCapture = _bind(user, "ReleaseCapture", B)
        self.TrackMouseEvent = _bind(user, "TrackMouseEvent", B, ctypes.POINTER(_TRACKMOUSEEVENT))
        self.LoadCursorW = _bind(user, "LoadCursorW", _P, _P, _P)
        self.SetCursor = _bind(user, "SetCursor", _P, _P)
        self._cur_arrow = self.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        self._cur_hand = self.LoadCursorW(None, ctypes.c_void_p(IDC_HAND))
        self._cur_sizeall = self.LoadCursorW(None, ctypes.c_void_p(IDC_SIZEALL))

        self.CreateCompatibleDC = _bind(gdi, "CreateCompatibleDC", _P, _P)
        self.CreateDIBSection = _bind(gdi, "CreateDIBSection", _P, _P, _P, _U32, _P, _P, _U32)
        self.SelectObject = _bind(gdi, "SelectObject", _P, _P, _P)
        self.DeleteObject = _bind(gdi, "DeleteObject", B, _P)
        self.DeleteDC = _bind(gdi, "DeleteDC", B, _P)

        self._ensure_classes()

        hwnd = self.CreateWindowExW(
            self.EX_STYLE,
            _OVERLAY_CLASS,
            "guiwei-box-tilt",
            WS_POPUP,
            0, 0, 16, 16,
            self.owner_hwnd or None,
            None,
            self._hinstance,
            None,
        )
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = int(hwnd)
        _OVERLAY_INSTANCES[self.hwnd] = weakref.ref(self)
        self._dc = self.CreateCompatibleDC(None)

        hit_ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hh = self.CreateWindowExW(
            hit_ex,
            _HIT_CLASS,
            "guiwei-box-tilt-hit",
            WS_POPUP,
            0, 0, 16, 16,
            None,
            None,
            self._hinstance,
            None,
        )
        if not hh:
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())
        self.hit_hwnd = int(hh)
        _HIT_INSTANCES[self.hit_hwnd] = weakref.ref(self)
        self._hit_dc = self.CreateCompatibleDC(None)

    def _ensure_classes(self) -> None:
        global _OVERLAY_REGISTERED, _HIT_REGISTERED, _OVERLAY_WNDPROC_REF, _HIT_WNDPROC_REF
        if not _OVERLAY_REGISTERED:
            _OVERLAY_WNDPROC_REF = _WNDPROCTYPE(_overlay_wndproc)
            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = _OVERLAY_WNDPROC_REF
            wc.hInstance = self._hinstance
            wc.hCursor = self._cur_arrow
            wc.lpszClassName = _OVERLAY_CLASS
            atom = self.RegisterClassExW(ctypes.byref(wc))
            if not atom and ctypes.get_last_error() != 1410:
                raise ctypes.WinError(ctypes.get_last_error())
            _OVERLAY_REGISTERED = True
        if not _HIT_REGISTERED:
            _HIT_WNDPROC_REF = _WNDPROCTYPE(_hit_wndproc)
            wc2 = _WNDCLASSEXW()
            wc2.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc2.lpfnWndProc = _HIT_WNDPROC_REF
            wc2.hInstance = self._hinstance
            wc2.hCursor = self._cur_arrow
            wc2.lpszClassName = _HIT_CLASS
            atom2 = self.RegisterClassExW(ctypes.byref(wc2))
            if not atom2 and ctypes.get_last_error() != 1410:
                raise ctypes.WinError(ctypes.get_last_error())
            _HIT_REGISTERED = True

    def _ensure_dib(self, w: int, h: int, *, is_hit: bool) -> None:
        if not is_hit:
            if w <= self._cap_w and h <= self._cap_h and self._dib is not None:
                return
            nw = max(w, self._cap_w, 64)
            nh = max(h, self._cap_h, 64)
            if self._dib is not None:
                self.SelectObject(self._dc, self._old)
                self.DeleteObject(self._dib)
            info = _BitmapHeader(size=40, width=nw, height=-nh, planes=1, bits=32)
            bits = _P()
            dib = self.CreateDIBSection(self._dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
            if not dib:
                raise OSError("无法创建 3D 透视画布")
            self._old = self.SelectObject(self._dc, dib)
            self._dib, self._bits, self._cap_w, self._cap_h = dib, bits, nw, nh
        else:
            if w <= self._hit_cap_w and h <= self._hit_cap_h and self._hit_dib is not None:
                return
            nw = max(w, self._hit_cap_w, 64)
            nh = max(h, self._hit_cap_h, 64)
            if self._hit_dib is not None:
                self.SelectObject(self._hit_dc, self._hit_old)
                self.DeleteObject(self._hit_dib)
            info = _BitmapHeader(size=40, width=nw, height=-nh, planes=1, bits=32)
            bits = _P()
            dib = self.CreateDIBSection(self._hit_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
            if not dib:
                raise OSError("无法创建碰撞垫画布")
            self._hit_old = self.SelectObject(self._hit_dc, dib)
            self._hit_dib, self._hit_bits, self._hit_cap_w, self._hit_cap_h = dib, bits, nw, nh

    def set_cursor_kind(self, kind: str) -> None:
        self._cursor_kind = str(kind or "")

    @property
    def is_captured(self) -> bool:
        return self._captured

    def drain_events(self) -> list[tuple[str, int, int, int]]:
        out: list[tuple[str, int, int, int]] = []
        while self._events:
            ev = self._events.popleft()
            if out and ev[0] in ("motion", "cursor") and out[-1][0] == ev[0]:
                out[-1] = ev
            else:
                out.append(ev)
        return out

    def _handle_hit_message(self, msg: int, wp: int, lp: int) -> tuple[bool, int]:
        if self._closed or not self.hit_hwnd:
            return False, 0
        if msg == WM_MOUSEACTIVATE:
            return True, MA_NOACTIVATE
        if msg == WM_SETCURSOR:
            if self._cursor_kind == "hand2":
                self.SetCursor(self._cur_hand)
            elif self._cursor_kind == "fleur":
                self.SetCursor(self._cur_sizeall)
            else:
                self.SetCursor(self._cur_arrow)
            return True, 1
        if msg == WM_LBUTTONDOWN:
            lx, ly = _unpack_lparam_xy(lp)
            self._captured = True
            self.SetCapture(self.hit_hwnd)
            self._events.append(("press", self.rect[0] + lx, self.rect[1] + ly, 0))
            return True, 0
        if msg == WM_MOUSEMOVE:
            lx, ly = _unpack_lparam_xy(lp)
            if not self._tracking_leave:
                tme = _TRACKMOUSEEVENT(ctypes.sizeof(_TRACKMOUSEEVENT), TME_LEAVE, self.hit_hwnd, 0)
                self.TrackMouseEvent(ctypes.byref(tme))
                self._tracking_leave = True
            kind = "motion" if (self._captured or (wp & MK_LBUTTON)) else "cursor"
            self._events.append((kind, self.rect[0] + lx, self.rect[1] + ly, 0))
            return True, 0
        if msg == WM_MOUSELEAVE:
            self._tracking_leave = False
            self._events.append(("leave", 0, 0, 0))
            return True, 0
        if msg == WM_LBUTTONUP:
            lx, ly = _unpack_lparam_xy(lp)
            if self._captured:
                self._captured = False
                self.ReleaseCapture()
            self._events.append(("release", self.rect[0] + lx, self.rect[1] + ly, 0))
            return True, 0
        if msg == WM_RBUTTONDOWN:
            lx, ly = _unpack_lparam_xy(lp)
            self._events.append(("context", self.rect[0] + lx, self.rect[1] + ly, 0))
            return True, 0
        if msg == WM_RBUTTONUP:
            return True, 0
        if msg == WM_CAPTURECHANGED:
            if self._captured:
                self._captured = False
                self._events.append(("cancel_capture", 0, 0, 0))
            return True, 0
        if msg == WM_MOUSEWHEEL:
            sx, sy = _unpack_lparam_xy(lp)
            delta = _unpack_wheel_delta(wp)
            self._events.append(("wheel", sx, sy, delta))
            return True, 0
        return False, 0

    def sync_zorder(
        self,
        overlay_hwnd: int,
        desktop_host: int = 0,
        *,
        ceiling_hwnds: tuple[int, ...] | list[int] = (),
        show: bool = False,
    ) -> None:
        """视觉窗锚定在 overlay_hwnd 正上方、普通应用与设置面板下方；命中垫锚定在 overlay_hwnd 正下方。"""
        self.zorder_calls += 1
        ov = int(overlay_hwnd or self.owner_hwnd or 0)
        if self.headless or self._closed or not self.hwnd or not ov:
            return
        self.owner_hwnd = ov

        # 1. 视觉透视窗：严格处于普通应用与设置面板下方、overlay_hwnd 上方；显隐与定位原子合并
        skip = (self.hit_hwnd,) if self.hit_hwnd else ()
        insert_after = resolve_desktop_layer_insert_after(
            ov,
            self.hwnd,
            get_window=lambda h, cmd: int(self.GetWindow(h, cmd) or 0),
            get_exstyle=lambda h: int(self.GetWindowLongW(h, GWL_EXSTYLE) or 0),
            skip_hwnds=skip,
            ceiling_hwnds=ceiling_hwnds,
            is_window=lambda h: bool(self.IsWindow(h)),
        )
        above_self = int(self.GetWindow(self.hwnd, GW_HWNDPREV) or 0)
        is_vis = bool(self.IsWindowVisible(self.hwnd))
        need_move = (insert_after is not None and above_self != insert_after) or (
            insert_after is None
            and above_self != 0
            and not (self.GetWindowLongW(above_self, GWL_EXSTYLE) & WS_EX_TOPMOST)
        )
        need_show = bool(show and not is_vis)
        if need_move or need_show:
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
            if need_show:
                flags |= SWP_SHOWWINDOW
            if not need_move and insert_after is None:
                flags |= SWP_NOZORDER
            self.SetWindowPos(
                self.hwnd,
                insert_after,
                0, 0, 0, 0,
                flags,
            )

        # 2. 命中垫窗口：置于 overlay_hwnd 正下方，同样使用原子 SetWindowPos 显示与锚定
        if self.hit_hwnd:
            host = int(desktop_host or 0)
            if host and host != self.hit_hwnd and host != self._desktop_host:
                try:
                    self.SetWindowLongPtrW(self.hit_hwnd, GWLP_HWNDPARENT, host)
                    self._desktop_host = host
                except Exception:
                    pass
            above_hit = int(self.GetWindow(self.hit_hwnd, GW_HWNDPREV) or 0)
            hit_vis = bool(self.IsWindowVisible(self.hit_hwnd))
            hit_need_move = above_hit != ov
            hit_need_show = bool(show and not hit_vis)
            if hit_need_move or hit_need_show:
                hflags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
                if hit_need_show:
                    hflags |= SWP_SHOWWINDOW
                self.SetWindowPos(
                    self.hit_hwnd,
                    ov,
                    0, 0, 0, 0,
                    hflags,
                )

    def prepare_frame(
        self,
        screen_x: int,
        screen_y: int,
        warped_rgba: Image.Image,
        *,
        base_rect_local: tuple[int, int, int, int] | None = None,
    ) -> None:
        """在切换画布显示前离线准备视觉与命中垫 DIB 像素缓冲（零屏幕改动）。"""
        if self._closed:
            return
        w, h = warped_rgba.size
        sx, sy = int(round(screen_x)), int(round(screen_y))
        if not self.headless and self.hwnd:
            self._ensure_dib(w, h, is_hit=False)
            rgba = warped_rgba.convert("RGBA") if warped_rgba.mode != "RGBA" else warped_rgba
            bgra_bytes = rgba.tobytes("raw", "BGRa")
            src_stride = w * 4
            dst_stride = self._cap_w * 4
            dst_base = int(self._bits.value)
            ctypes.memset(dst_base, 0, self._cap_h * dst_stride)
            src_buf = ctypes.create_string_buffer(bgra_bytes, len(bgra_bytes))
            src_addr = ctypes.addressof(src_buf)
            for r in range(h):
                ctypes.memmove(dst_base + r * dst_stride, src_addr + r * src_stride, src_stride)

            if self.hit_hwnd:
                self._ensure_dib(w, h, is_hit=True)
                hit_dst = int(self._hit_bits.value)
                hit_stride = self._hit_cap_w * 4
                ctypes.memset(hit_dst, 0, self._hit_cap_h * hit_stride)
                if self._zero_cache is None or self._zero_cache[0] != (w, h):
                    self._zero_cache = ((w, h), Image.new("L", (w, h), 0))
                zero = self._zero_cache[1]
                hit_alpha = build_tilt_hit_alpha(rgba, base_rect_local=base_rect_local)
                hit_img = Image.merge("RGBA", (zero, zero, zero, hit_alpha))
                hit_bytes = hit_img.tobytes("raw", "BGRa")
                hbuf = ctypes.create_string_buffer(hit_bytes, len(hit_bytes))
                haddr = ctypes.addressof(hbuf)
                for r in range(h):
                    ctypes.memmove(hit_dst + r * hit_stride, haddr + r * src_stride, src_stride)
        self._prepared = (sx, sy, w, h, id(warped_rgba))
        self._prepared_image = warped_rgba

    def present_prepared(
        self,
        *,
        overlay_hwnd: int = 0,
        desktop_host: int = 0,
        ceiling_hwnds: tuple[int, ...] | list[int] = (),
    ) -> None:
        """将 prepare_frame 预置好的双 DIB 原子上屏并同步 Z 序。"""
        prep = self._prepared
        prep_img = self._prepared_image
        self._prepared = None
        self._prepared_image = None
        if self._closed or prep is None:
            return
        sx, sy, w, h, _ = prep
        self.rect = (sx, sy, w, h)
        self.render_calls += 1
        if prep_img is not None:
            self.last_image = prep_img
        self.visible = True
        self.hit_visible = True

        if self.headless or not self.hwnd:
            return

        pos = wt.POINT(sx, sy)
        size = wt.SIZE(w, h)
        src_pt = wt.POINT(0, 0)
        blend_st = _Blend(0, 0, 255, 1)
        self.UpdateLayeredWindow(
            self.hwnd, None, ctypes.byref(pos), ctypes.byref(size),
            self._dc, ctypes.byref(src_pt), 0, ctypes.byref(blend_st), 2,
        )
        if self.hit_hwnd:
            self.UpdateLayeredWindow(
                self.hit_hwnd, None, ctypes.byref(pos), ctypes.byref(size),
                self._hit_dc, ctypes.byref(src_pt), 0, ctypes.byref(blend_st), 2,
            )
        self.sync_zorder(
            overlay_hwnd or self.owner_hwnd,
            desktop_host=desktop_host,
            ceiling_hwnds=ceiling_hwnds,
            show=True,
        )

    def render(
        self,
        screen_x: int,
        screen_y: int,
        warped_rgba: Image.Image,
        *,
        overlay_hwnd: int = 0,
        desktop_host: int = 0,
        ceiling_hwnds: tuple[int, ...] | list[int] = (),
        base_rect_local: tuple[int, int, int, int] | None = None,
    ) -> None:
        """更新局部 32-bit PARGB 透视浮层及命中垫位置与图像（若已预备则直接极速提交）。"""
        if self._closed:
            return
        self.last_image = warped_rgba
        w, h = warped_rgba.size
        sx, sy = int(round(screen_x)), int(round(screen_y))
        sig = (sx, sy, w, h, id(warped_rgba))
        if self._prepared != sig or self._prepared_image is not warped_rgba:
            self.prepare_frame(sx, sy, warped_rgba, base_rect_local=base_rect_local)
        self.present_prepared(
            overlay_hwnd=overlay_hwnd,
            desktop_host=desktop_host,
            ceiling_hwnds=ceiling_hwnds,
        )

    def hide(self, *, keep_hit_if_captured: bool = False) -> None:
        self._prepared = None
        self._prepared_image = None
        self.hide_calls += 1
        if self.visible:
            self.visible = False
            if not self.headless and self.hwnd:
                self.ShowWindow(self.hwnd, SW_HIDE)
        if not (keep_hit_if_captured and self._captured):
            self.hide_hit()

    def hide_hit(self) -> None:
        self._events.clear()
        self._tracking_leave = False
        if self.hit_visible:
            self.hit_visible = False
            if not self.headless and self.hit_hwnd:
                if self._captured:
                    self._captured = False
                    try:
                        self.ReleaseCapture()
                    except Exception:
                        pass
                self.ShowWindow(self.hit_hwnd, SW_HIDE)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._prepared = None
        self._prepared_image = None
        self._events.clear()
        self.visible = False
        self.hit_visible = False
        if self.hwnd:
            _OVERLAY_INSTANCES.pop(self.hwnd, None)
            if not self.headless:
                try:
                    self.DestroyWindow(self.hwnd)
                except Exception:
                    pass
            self.hwnd = None
        if self.hit_hwnd:
            _HIT_INSTANCES.pop(self.hit_hwnd, None)
            if self._captured:
                self._captured = False
                try:
                    self.ReleaseCapture()
                except Exception:
                    pass
            if not self.headless:
                if self._desktop_host:
                    try:
                        self.SetWindowLongPtrW(self.hit_hwnd, GWLP_HWNDPARENT, 0)
                    except Exception:
                        pass
                    self._desktop_host = 0
                try:
                    self.DestroyWindow(self.hit_hwnd)
                except Exception:
                    pass
            self.hit_hwnd = None
        if not self.headless:
            for dc, old, dib in ((self._dc, self._old, self._dib), (self._hit_dc, self._hit_old, self._hit_dib)):
                try:
                    if dib is not None and dc is not None:
                        self.SelectObject(dc, old)
                        self.DeleteObject(dib)
                    if dc is not None:
                        self.DeleteDC(dc)
                except Exception:
                    pass
        self._dc = self._dib = self._old = None
        self._hit_dc = self._hit_dib = self._hit_old = None


# ---------------- 状态机控制器 ----------------

class BoxTiltController:
    """桌面收纳盒 3D 下沉状态机（平滑阻尼、弹性回弹与单应变换缓存）。"""

    def __init__(
        self,
        *,
        max_deg: float = MAX_BOX_TILT_DEG,
        damping: float = BOX_TILT_DAMPING,
        eps: float = BOX_TILT_EPS,
    ):
        self.max_deg = float(max_deg)
        self.damping = float(damping)
        self.eps = float(eps)
        self.active_key: str | None = None
        self.active_rect: tuple[float, float, float, float] | None = None
        self.cur_rx: float = 0.0
        self.cur_ry: float = 0.0
        self.tgt_rx: float = 0.0
        self.tgt_ry: float = 0.0
        self.pointer_local: tuple[float, float] | None = None
        self.fwd_coeffs: tuple[float, ...] = _IDENTITY_COEFFS
        self.inv_coeffs: tuple[float, ...] = _IDENTITY_COEFFS

    def is_tilted(self) -> bool:
        return self.active_key is not None and (
            abs(self.cur_rx) > self.eps or abs(self.cur_ry) > self.eps
        )

    def reset(self) -> None:
        self.active_key = None
        self.active_rect = None
        self.cur_rx = 0.0
        self.cur_ry = 0.0
        self.tgt_rx = 0.0
        self.tgt_ry = 0.0
        self.pointer_local = None
        self.fwd_coeffs = _IDENTITY_COEFFS
        self.inv_coeffs = _IDENTITY_COEFFS

    def set_hover(
        self,
        key: str | None,
        rect: tuple[float, float, float, float] | None,
        mx: float | None = None,
        my: float | None = None,
    ) -> None:
        if key is None or rect is None:
            self.tgt_rx = 0.0
            self.tgt_ry = 0.0
            self.pointer_local = None
            return
        bx, by, bw, bh = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
        if self.active_key is not None and self.active_key != key:
            self.reset()
        self.active_key = key
        self.active_rect = (bx, by, bw, bh)
        if mx is not None and my is not None:
            self.tgt_rx, self.tgt_ry = compute_box_tilt_target((bx, by, bw, bh), mx, my, self.max_deg)
            self.pointer_local = (float(mx) - bx, float(my) - by)

    def step(self, dt: float) -> bool:
        """推进一步阻尼动画；返回 True 表示仍在动画中，False 表示已归零或空闲。"""
        if self.active_key is None or self.active_rect is None:
            return False
        step_dt = min(0.05, max(0.0, float(dt)))
        alpha = 1.0 - math.exp(-self.damping * step_dt) if step_dt > 0.0 else 0.0
        self.cur_rx += (self.tgt_rx - self.cur_rx) * alpha
        self.cur_ry += (self.tgt_ry - self.cur_ry) * alpha

        if (
            abs(self.tgt_rx) <= 1e-6
            and abs(self.tgt_ry) <= 1e-6
            and abs(self.cur_rx) <= self.eps
            and abs(self.cur_ry) <= self.eps
        ):
            self.reset()
            return False

        _, _, bw, bh = self.active_rect
        self.inv_coeffs, self.fwd_coeffs = compute_box_tilt_coeffs(bw, bh, self.cur_rx, self.cur_ry)
        return True

    def get_active_transform(self) -> dict[str, Any] | None:
        """返回当前倾斜盒的完整 3D 变换状态（供阶段 3 流光边框联动）。"""
        if not self.is_tilted() or self.active_rect is None:
            return None
        bx, by, bw, bh = self.active_rect
        return {
            "key": self.active_key,
            "rect": (bx, by, bw, bh),
            "rx_deg": self.cur_rx,
            "ry_deg": self.cur_ry,
            "pointer_local": self.pointer_local,
            "fwd_coeffs": self.fwd_coeffs,
            "inv_coeffs": self.inv_coeffs,
            "corners_local": project_box_corners_3d(bw, bh, self.cur_rx, self.cur_ry),
            "pad_px": BOX_TILT_PAD_PX,
        }


__all__ = [
    "BOX_PERSP_FOCAL_RATIO",
    "BOX_TILT_DAMPING",
    "BOX_TILT_EPS",
    "BOX_TILT_PAD_PX",
    "MAX_BOX_TILT_DEG",
    "BoxSnapshotCache",
    "BoxTiltController",
    "BoxTiltOverlaySurface",
    "apply_homography",
    "build_tilt_hit_alpha",
    "compute_box_tilt_coeffs",
    "compute_box_tilt_target",
    "project_box_corners_3d",
    "render_box_snapshot_rgba",
    "warp_box_snapshot_3d",
]
