# -*- coding: utf-8 -*-
"""归位 · 桌面收纳盒外观渲染与动效引擎（纯 Python + Pillow + Tkinter Canvas 辅助）。

提供三大解耦组件供 desktop.pyw 与设置预览复用：
1. BoxWallpaperRenderer：本地壁纸加载、cover/contain/tile 适配、透明度与防遮字遮罩合成、
   抗锯齿圆角蒙版与 LRU PhotoImage 缓存（坏图/无权限优雅降级返回 None）。
2. resolve_box_style & draw_box_border：收纳盒全局色调、圆角、留白与 4 种圆角边框绘制
   （solid/dashed/double/none），严格保留每个收纳盒原有的独立编号徽章色。
3. BoxMotionAnimator：展开/折叠、角落吸附/避让平滑滑动插值计划与 Tk after 调度器，
   以及轻量悬停反馈状态管理。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math
import os
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageOps, ImageTk

from core import COLORS, blend
from settings_store import (
    BOX_MOTION_SPEED_MAP,
    BOX_WALLPAPER_SCRIMS,
    CORNER_RADIUS_MAP,
    SPACING_MAP,
    default_settings,
    is_valid_hex_color,
    normalize_hex_color,
    normalize_settings,
    resolve_appearance_palette,
)

DEFAULT_INK = "#27261f"
DEFAULT_INK2 = "#5d594d"
DEFAULT_INK3 = "#857f70"
DEFAULT_MUTED = "#908978"
LIGHT_INK = "#f6f2e9"
LIGHT_INK2 = "#ddd6c8"
LIGHT_INK3 = "#c2b9a8"
LIGHT_MUTED = "#b3aa99"
BADGE_TEXT_LIGHT = "#fff8eb"

_RESAMPLE_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)
_VALID_FIT_MODES = ("cover", "contain", "tile")
_VALID_BORDER_STYLES = ("solid", "dashed", "double", "none")


# ---------------------------------------------------------------------------
# 颜色与几何辅助
# ---------------------------------------------------------------------------


def hex_to_rgb(color: str, fallback: str = "#fffdf8") -> tuple[int, int, int]:
    """将 #rrggbb 转为 (r, g, b) 三元组。"""
    hx = normalize_hex_color(color, fallback)
    return (int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16))


def relative_luminance(color: str) -> float:
    """按 WCAG 2.x 规范计算 #rrggbb 相对亮度（0.0..1.0）。"""
    r, g, b = hex_to_rgb(color)

    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast_ratio(color_a: str, color_b: str) -> float:
    """计算两种 #rrggbb 颜色的 WCAG 对比度。"""
    la = relative_luminance(color_a)
    lb = relative_luminance(color_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def rounded_rect_points(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    steps: int = 8,
    closed: bool = False,
) -> list[float]:
    """生成圆角矩形轮廓顶点坐标列表；closed=True 时首尾闭合（适合 create_line）。"""
    r = max(0.0, min(float(radius), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0.0:
        pts = [float(x1), float(y1), float(x2), float(y1), float(x2), float(y2), float(x1), float(y2)]
        if closed:
            pts.extend((float(x1), float(y1)))
        return pts
    pts: list[float] = []
    arcs = (
        (x2 - r, y1 + r, -90.0),
        (x2 - r, y2 - r, 0.0),
        (x1 + r, y2 - r, 90.0),
        (x1 + r, y1 + r, 180.0),
    )
    seg = max(2, int(steps))
    for cx, cy, start in arcs:
        for i in range(seg + 1):
            ang = math.radians(start + 90.0 * i / seg)
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    if closed and len(pts) >= 2:
        pts.extend((pts[0], pts[1]))
    return pts


def _clamp_percent(value: Any, lo: int, hi: int, fallback: int) -> int:
    if isinstance(value, bool):
        return fallback
    try:
        fv = float(value)
        if not math.isfinite(fv):
            return fallback
        if 0.0 < fv <= 1.0 and hi > 1 and isinstance(value, float):
            fv *= 100.0
        return max(lo, min(hi, int(round(fv))))
    except (TypeError, ValueError):
        return fallback


def _normalize_tags(tags: Any) -> tuple[str, ...]:
    if not tags:
        return ()
    if isinstance(tags, str):
        return (tags,)
    return tuple(str(t) for t in tags if t)


def _infer_canvas_scale(canvas: Any, explicit_scale: float | None = None) -> float:
    if explicit_scale is not None:
        try:
            s = float(explicit_scale)
            if math.isfinite(s) and s > 0:
                return s
        except (TypeError, ValueError):
            pass
    scaler = getattr(canvas, "_s", None)
    if callable(scaler):
        try:
            s = float(scaler(1.0))
            if math.isfinite(s) and s > 0:
                return s
        except Exception:
            pass
    return 1.0


def _default_rr(
    canvas: Any,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    fill: str,
    outline: str = "",
    width: float = 1,
    tags: tuple[str, ...] = (),
):
    pts = rounded_rect_points(x1, y1, x2, y2, radius, steps=6, closed=False)
    return canvas.create_polygon(
        pts,
        fill=fill,
        outline=outline or "",
        width=width if outline else 0,
        tags=tags,
    )


# ---------------------------------------------------------------------------
# 1. 收纳盒壁纸渲染器（BoxWallpaperRenderer）
# ---------------------------------------------------------------------------


def _build_rounded_mask(pw: int, ph: int, radius_px: int) -> Image.Image:
    """使用 4x 超采样生成边缘抗锯齿的圆角灰度蒙版。"""
    r = max(0, min(int(radius_px), pw // 2, ph // 2))
    if r <= 0:
        return Image.new("L", (pw, ph), 255)
    oversample = 4 if max(pw, ph) <= 1600 else 2
    mw, mh = pw * oversample, ph * oversample
    mr = r * oversample
    hi_mask = Image.new("L", (mw, mh), 0)
    draw = ImageDraw.Draw(hi_mask)
    draw.rounded_rectangle((0, 0, mw - 1, mh - 1), radius=mr, fill=255)
    return hi_mask.resize((pw, ph), _RESAMPLE_LANCZOS)


def _fit_wallpaper_image(
    src_rgba: Image.Image,
    pw: int,
    ph: int,
    fit_mode: str,
    base_rgb: tuple[int, int, int],
) -> Image.Image:
    """按 cover / contain / tile 将源图适配到目标物理像素尺寸，返回 RGB 图像。"""
    sw, sh = src_rgba.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (pw, ph), base_rgb)

    mode = fit_mode if fit_mode in _VALID_FIT_MODES else "cover"
    canvas = Image.new("RGBA", (pw, ph), (*base_rgb, 255))

    if mode == "cover":
        scale = max(pw / sw, ph / sh)
        nw = max(pw, int(round(sw * scale)))
        nh = max(ph, int(round(sh * scale)))
        resized = src_rgba.resize((nw, nh), _RESAMPLE_LANCZOS)
        left = max(0, (nw - pw) // 2)
        top = max(0, (nh - ph) // 2)
        cropped = resized.crop((left, top, left + pw, top + ph))
        canvas.alpha_composite(cropped, (0, 0))
        return canvas.convert("RGB")

    if mode == "contain":
        scale = min(pw / sw, ph / sh)
        nw = max(1, min(pw, int(round(sw * scale))))
        nh = max(1, min(ph, int(round(sh * scale))))
        resized = src_rgba.resize((nw, nh), _RESAMPLE_LANCZOS)
        left = (pw - nw) // 2
        top = (ph - nh) // 2
        canvas.alpha_composite(resized, (left, top))
        return canvas.convert("RGB")

    # tile：无缝平铺
    tile_rgba = src_rgba
    if sw >= pw and sh >= ph:
        canvas.alpha_composite(tile_rgba.crop((0, 0, pw, ph)), (0, 0))
        return canvas.convert("RGB")
    for ty in range(0, ph, sh):
        for tx in range(0, pw, sw):
            if tx + sw <= pw and ty + sh <= ph:
                canvas.alpha_composite(tile_rgba, (tx, ty))
            else:
                cw = min(sw, pw - tx)
                ch = min(sh, ph - ty)
                canvas.alpha_composite(tile_rgba.crop((0, 0, cw, ch)), (tx, ty))
    return canvas.convert("RGB")


class BoxWallpaperRenderer:
    """桌面收纳盒本地壁纸渲染器：支持适配、透明度、遮罩合成、圆角抗锯齿与 LRU 缓存。"""

    def __init__(self, max_entries: int = 64):
        self.max_entries = max(1, int(max_entries))
        self._cache: OrderedDict[tuple[Any, ...], ImageTk.PhotoImage] = OrderedDict()
        self._cache_tks: dict[tuple[Any, ...], Any] = {}
        self._pinned_refs: list[ImageTk.PhotoImage] = []

    @property
    def cache_size(self) -> int:
        return len(self._cache)

    def cache_keys(self) -> list[tuple[Any, ...]]:
        return list(self._cache.keys())

    def clear(self) -> None:
        """清空全部缓存贴图及强引用。"""
        self._cache.clear()
        self._cache_tks.clear()
        self._pinned_refs.clear()

    def _stat_file(self, path: Any) -> tuple[str, int] | None:
        if not path:
            return None
        raw = str(path).strip()
        if not raw:
            return None
        try:
            p = Path(raw)
            if not p.is_file():
                return None
            st = p.stat()
            norm = os.path.normcase(os.path.abspath(str(p)))
            return norm, int(st.st_mtime_ns)
        except OSError:
            return None

    def make_cache_key(
        self,
        path: str | os.PathLike[str],
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float = 22.0,
        fit_mode: str = "cover",
        opacity: int | float = 78,
        scrim_color: str = "warm",
        scrim_opacity: int | float = 45,
        base_bg: str = "#fffdf8",
    ) -> tuple[Any, ...] | None:
        """构造严格规范化的 10 元组缓存键；文件不可用或尺寸非法时返回 None。"""
        stat_info = self._stat_file(path)
        if stat_info is None:
            return None
        norm_path, mtime_ns = stat_info
        try:
            sc = max(0.25, min(6.0, float(scale)))
            pw = int(round(float(width) * sc))
            ph = int(round(float(height) * sc))
            if pw <= 0 or ph <= 0:
                return None
            rad_px = max(0, min(int(round(float(radius) * sc)), pw // 2, ph // 2))
        except (TypeError, ValueError):
            return None
        mode = fit_mode if fit_mode in _VALID_FIT_MODES else "cover"
        op = _clamp_percent(opacity, 0, 100, 78)
        scrim_key = scrim_color if scrim_color in BOX_WALLPAPER_SCRIMS else "warm"
        scrim_op = _clamp_percent(scrim_opacity, 0, 85, 45)
        bg = normalize_hex_color(base_bg, "#fffdf8")
        return (norm_path, mtime_ns, pw, ph, rad_px, mode, op, scrim_key, scrim_op, bg)

    def render_pil(
        self,
        path: str | os.PathLike[str],
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float = 22.0,
        fit_mode: str = "cover",
        opacity: int | float = 78,
        scrim_color: str = "warm",
        scrim_opacity: int | float = 45,
        base_bg: str = "#fffdf8",
    ) -> Image.Image | None:
        """生成带圆角蒙版与遮罩合成的 RGBA PIL 图像；任何文件/解码异常返回 None。"""
        key = self.make_cache_key(
            path,
            width,
            height,
            scale=scale,
            radius=radius,
            fit_mode=fit_mode,
            opacity=opacity,
            scrim_color=scrim_color,
            scrim_opacity=scrim_opacity,
            base_bg=base_bg,
        )
        if key is None:
            return None
        norm_path, _mtime, pw, ph, rad_px, mode, op, scrim_key, scrim_op, bg = key
        try:
            with Image.open(norm_path) as raw_img:
                raw_img.load()
                oriented = ImageOps.exif_transpose(raw_img)
                src_rgba = oriented.convert("RGBA")
        except Exception:
            return None

        try:
            base_rgb = hex_to_rgb(bg)
            base_layer = Image.new("RGB", (pw, ph), base_rgb)
            fitted_rgb = _fit_wallpaper_image(src_rgba, pw, ph, mode, base_rgb)

            alpha_wp = op / 100.0
            if alpha_wp >= 1.0:
                composed = fitted_rgb
            elif alpha_wp <= 0.0:
                composed = base_layer
            else:
                composed = Image.blend(base_layer, fitted_rgb, alpha_wp)

            scrim_hex = BOX_WALLPAPER_SCRIMS.get(scrim_key, {}).get("color")
            if scrim_hex and scrim_op > 0:
                scrim_layer = Image.new("RGB", (pw, ph), hex_to_rgb(scrim_hex))
                composed = Image.blend(composed, scrim_layer, scrim_op / 100.0)

            out_rgba = composed.convert("RGBA")
            mask = _build_rounded_mask(pw, ph, rad_px)
            out_rgba.putalpha(mask)
            return out_rgba
        except Exception:
            return None

    def render(
        self,
        path: str | os.PathLike[str],
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float = 22.0,
        fit_mode: str = "cover",
        opacity: int | float = 78,
        scrim_color: str = "warm",
        scrim_opacity: int | float = 45,
        base_bg: str = "#fffdf8",
        master: Any = None,
    ) -> ImageTk.PhotoImage | None:
        """渲染并按 10 元组键 LRU 缓存 ImageTk.PhotoImage；失败时返回 None。"""
        key = self.make_cache_key(
            path,
            width,
            height,
            scale=scale,
            radius=radius,
            fit_mode=fit_mode,
            opacity=opacity,
            scrim_color=scrim_color,
            scrim_opacity=scrim_opacity,
            base_bg=base_bg,
        )
        if key is None:
            return None

        master_tk = getattr(master, "tk", None) if master is not None else None
        cached = self._cache.get(key)
        if cached is not None:
            cached_tk = self._cache_tks.get(key)
            if master_tk is None or cached_tk is master_tk:
                self._cache.move_to_end(key)
                return cached
            # 切换了不同 Tk 解释器时失效旧对象并重建
            self._cache.pop(key, None)
            self._cache_tks.pop(key, None)

        img = self.render_pil(
            path,
            width,
            height,
            scale=scale,
            radius=radius,
            fit_mode=fit_mode,
            opacity=opacity,
            scrim_color=scrim_color,
            scrim_opacity=scrim_opacity,
            base_bg=base_bg,
        )
        if img is None:
            return None

        try:
            photo = ImageTk.PhotoImage(img, master=master) if master is not None else ImageTk.PhotoImage(img)
        except Exception:
            return None

        self._cache[key] = photo
        self._cache_tks[key] = master_tk if master_tk is not None else getattr(getattr(photo, "_PhotoImage__photo", None), "tk", None)
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_entries:
            old_key, _ = self._cache.popitem(last=False)
            self._cache_tks.pop(old_key, None)
        return photo

    def render_for_box(
        self,
        settings: dict[str, Any] | None,
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float | None = None,
        base_bg: str | None = None,
        master: Any = None,
    ) -> ImageTk.PhotoImage | None:
        """直接按 settings 渲染收纳盒壁纸；未启用或无图片路径时立刻返回 None。"""
        norm = normalize_settings(settings) if isinstance(settings, dict) else default_settings()
        app = norm["appearance"]
        wp = app["box_wallpaper"]
        if not wp.get("enabled") or not wp.get("image_path"):
            return None
        eff_radius = CORNER_RADIUS_MAP.get(app.get("corner_style", "soft"), 22) if radius is None else float(radius)
        palette = resolve_appearance_palette(norm)
        eff_bg = palette["card_bg"] if base_bg is None else normalize_hex_color(base_bg, palette["card_bg"])
        return self.render(
            wp["image_path"],
            width,
            height,
            scale=scale,
            radius=eff_radius,
            fit_mode=wp.get("fit_mode", "cover"),
            opacity=wp.get("opacity_percent", 78),
            scrim_color=wp.get("scrim_color", "warm"),
            scrim_opacity=wp.get("scrim_opacity", 45),
            base_bg=eff_bg,
            master=master,
        )

    def pin(self, photo: ImageTk.PhotoImage | None) -> None:
        """额外保持贴图引用防 GC（适合本帧绘制期间临时锁定）。"""
        if photo is not None:
            self._pinned_refs.append(photo)

    def unpin_all(self) -> None:
        """释放每帧临时锁定的引用（不影响 LRU 缓存本身）。"""
        self._pinned_refs.clear()


# ---------------------------------------------------------------------------
# 2. 收纳盒边框与配色解析器（resolve_box_style & draw_box_border）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BoxStyleSpec:
    """解析后的单个收纳盒（或待归位面板）完整外观令牌。"""

    preset: str
    card_bg: str
    inbox_bg: str
    accent_color: str
    accent_dark: str
    fill_bg: str
    corner_radius: int
    margin: int
    gap: int
    show_box_index: bool
    preserve_box_badges: bool
    badge_color_key: str | None
    badge_tone: str
    badge_tint: str
    badge_fg: str
    border_style: str
    border_width: int
    border_color_mode: str
    border_color: str
    hover_border_color: str
    hot_border_color: str
    text_color: str
    subtext_color: str
    muted_color: str
    pill_bg: str
    pill_outline: str
    empty_fill: str
    empty_outline: str
    scrollbar_color: str
    wallpaper_enabled: bool
    wallpaper_path: str
    wallpaper_fit_mode: str
    wallpaper_opacity: int
    wallpaper_scrim_color: str
    wallpaper_scrim_opacity: int
    motion_enabled: bool
    fold_animation: bool
    hover_feedback: bool
    snap_animation: bool
    motion_speed: str
    is_liquid_glass: bool = False
    text_shadow_color: str | None = None
    opacity_percent: int = 100
    use_real_transparency: bool = False
    border_flow_glow: bool = False


def _effective_surface_luminance(
    base_bg: str,
    *,
    wallpaper_active: bool,
    scrim_color: str,
    scrim_opacity: int,
) -> float:
    """估算盒子内容区域的有效背景亮度，用于确保深底/暗罩下文字仍可读。"""
    lum = relative_luminance(base_bg)
    if wallpaper_active:
        scrim_hex = BOX_WALLPAPER_SCRIMS.get(scrim_color, {}).get("color")
        if scrim_hex and scrim_opacity > 0:
            mixed = blend(scrim_hex, base_bg, scrim_opacity / 100.0)
            lum = relative_luminance(mixed)
            if scrim_color == "dark" and scrim_opacity >= 45:
                return min(lum, 0.25)
    return lum


def resolve_box_style(
    settings: dict[str, Any] | None,
    *,
    box: dict[str, Any] | None = None,
    is_inbox: bool = False,
    hot: bool = False,
    hovered: bool = False,
    wallpaper_active: bool | None = None,
    surface_luminance: float | None = None,
    real_transparency_available: bool = False,
) -> BoxStyleSpec:
    """从 settings 解析收纳盒全局底色、强调色、圆角留白与边框，并保留各盒子独立徽章色。"""
    norm = normalize_settings(settings) if isinstance(settings, dict) else default_settings()
    app = norm["appearance"]
    palette = resolve_appearance_palette(norm)
    border_cfg = app["box_border"]
    wp_cfg = app["box_wallpaper"]
    motion_cfg = app["box_motion"]

    preset = str(palette["preset"])
    is_liquid_glass = preset == "liquid_glass"
    card_bg = palette["card_bg"]
    inbox_bg = palette["inbox_bg"]
    accent_color = palette["accent_color"]
    accent_dark = blend("#1e1b16", accent_color, 0.24)
    theme_border = palette["theme_border"]

    corner_radius = int(CORNER_RADIUS_MAP.get(app.get("corner_style", "soft"), 22))
    margin, gap = SPACING_MAP.get(app.get("spacing_density", "standard"), (20, 18))
    show_box_index = bool(app.get("show_box_index", True))
    preserve_box_badges = bool(palette.get("preserve_box_badges", True))

    # 始终读取并保留盒子自身独立编号徽章色，不修改 box 字段、不被全局颜色覆盖
    badge_key: str | None = None
    if box is not None and isinstance(box, dict):
        raw_key = box.get("color")
        badge_key = raw_key if raw_key in COLORS else "slate"
        info = COLORS[badge_key]
    else:
        info = COLORS["slate"]
    badge_tone = info["tone"]
    badge_tint = info["tint"]

    if is_inbox:
        fill_bg = blend(accent_color, inbox_bg, 0.08) if hot else inbox_bg
    elif box is not None:
        if preset == "custom":
            fill_bg = blend(accent_color, card_bg, 0.14) if hot else card_bg
        elif preset == "xuanzhi":
            fill_bg = blend(badge_tint, card_bg, 0.80 if hot else 0.56)
        else:
            # 雅青瓷/素霜白/墨青雾保留鲜明主题底色，同时融入轻柔盒色差异
            fill_bg = blend(badge_tint, card_bg, 0.44 if hot else 0.24)
    else:
        fill_bg = blend(accent_color, card_bg, 0.14) if hot else card_bg

    border_style = border_cfg.get("style", "solid")
    if border_style not in _VALID_BORDER_STYLES:
        border_style = "solid"
    border_width = max(1, min(4, int(border_cfg.get("width", 1))))
    border_mode = "custom" if border_cfg.get("color_mode") == "custom" else "theme"

    if border_mode == "custom":
        base_border_color = normalize_hex_color(border_cfg.get("custom_color"), theme_border)
    elif is_inbox:
        base_border_color = theme_border
    elif box is not None:
        base_border_color = blend(badge_tone, card_bg, 0.34)
    else:
        base_border_color = theme_border

    hover_border_color = blend(accent_color, base_border_color, 0.65)
    if hover_border_color == base_border_color:
        hover_border_color = accent_color
    border_flow_glow = bool(border_cfg.get("flow_glow", False))

    wp_enabled = bool(wp_cfg.get("enabled", False))
    wp_path = str(wp_cfg.get("image_path") or "").strip()
    wp_fit = wp_cfg.get("fit_mode", "cover")
    wp_opacity = int(wp_cfg.get("opacity_percent", 78))
    wp_scrim = wp_cfg.get("scrim_color", "warm")
    wp_scrim_opacity = int(wp_cfg.get("scrim_opacity", 45))

    if wallpaper_active is None:
        eff_wp_active = bool(wp_enabled and not is_inbox and wp_path and Path(wp_path).is_file())
    else:
        eff_wp_active = bool(wallpaper_active) and not is_inbox

    opacity_percent = max(10, min(100, int(palette.get("opacity_percent", 100))))
    use_real_transparency = bool(real_transparency_available and not eff_wp_active and opacity_percent < 100)

    if use_real_transparency and surface_luminance is None:
        if is_liquid_glass or opacity_percent <= 55:
            text_color = "#f6f9ff"
            subtext_color = "#e1ebf7"
            muted_color = "#cfdceb"
            text_shadow_color = "#182436"
            pill_bg = blend("#ffffff", "#1c2c42", 0.22)
            pill_outline = blend("#ffffff", "#4a6585", 0.45)
            empty_fill = blend("#ffffff", "#182538", 0.14)
            empty_outline = blend("#ffffff", "#637f9e", 0.42)
            scrollbar_color = "#d2e2f2"
        else:
            text_color = "#1b2430"
            subtext_color = "#3d4d60"
            muted_color = "#546478"
            text_shadow_color = "#eef5fc"
            pill_bg = blend("#ffffff", "#dce8f4", 0.68)
            pill_outline = blend("#8fa9c2", "#ffffff", 0.35)
            empty_fill = blend("#ffffff", "#dde9f5", 0.56)
            empty_outline = blend("#8ca8c4", "#ffffff", 0.40)
            scrollbar_color = "#5d7894"
    elif is_liquid_glass:
        eff_lum = float(surface_luminance) if surface_luminance is not None else 0.72
        if eff_lum < 0.48:
            text_color = "#f6f9ff"
            subtext_color = "#e1ebf7"
            muted_color = "#cfdceb"
            text_shadow_color: str | None = "#182436"
            pill_bg = blend("#ffffff", "#1c2c42", 0.22)
            pill_outline = blend("#ffffff", "#4a6585", 0.45)
            empty_fill = blend("#ffffff", "#182538", 0.14)
            empty_outline = blend("#ffffff", "#637f9e", 0.42)
            scrollbar_color = "#d2e2f2"
        else:
            text_color = "#1b2430"
            subtext_color = "#3d4d60"
            muted_color = "#546478"
            text_shadow_color = "#eef5fc"
            pill_bg = blend("#ffffff", "#dce8f4", 0.68)
            pill_outline = blend("#8fa9c2", "#ffffff", 0.35)
            empty_fill = blend("#ffffff", "#dde9f5", 0.56)
            empty_outline = blend("#8ca8c4", "#ffffff", 0.40)
            scrollbar_color = "#5d7894"
    else:
        text_shadow_color = None
        eff_lum = _effective_surface_luminance(
            fill_bg,
            wallpaper_active=eff_wp_active,
            scrim_color=wp_scrim,
            scrim_opacity=wp_scrim_opacity,
        )
        if eff_lum < 0.34:
            text_color = LIGHT_INK
            subtext_color = LIGHT_INK2
            muted_color = LIGHT_MUTED
            pill_bg = blend("#ffffff", fill_bg, 0.16)
            pill_outline = blend("#ffffff", fill_bg, 0.28)
            empty_fill = blend("#ffffff", fill_bg, 0.10)
            empty_outline = blend("#ffffff", fill_bg, 0.26)
            scrollbar_color = blend("#ffffff", fill_bg, 0.38)
        else:
            text_color = DEFAULT_INK
            subtext_color = DEFAULT_INK2
            muted_color = DEFAULT_MUTED
            pill_bg = card_bg if not is_inbox else blend("#e6dfd0", inbox_bg, 0.45)
            pill_outline = blend(badge_tone, card_bg, 0.25)
            empty_fill = blend(card_bg, fill_bg, 0.60)
            empty_outline = blend(badge_tone, card_bg, 0.30)
            scrollbar_color = blend(badge_tone, card_bg, 0.35) if not is_inbox else blend("#a69a86", inbox_bg, 0.45)

    # 仅保留参数 hovered 供未来扩展，不覆盖核心 border_color 语义
    _ = hovered

    return BoxStyleSpec(
        preset=preset,
        card_bg=card_bg,
        inbox_bg=inbox_bg,
        accent_color=accent_color,
        accent_dark=accent_dark,
        fill_bg=fill_bg,
        corner_radius=corner_radius,
        margin=margin,
        gap=gap,
        show_box_index=show_box_index,
        preserve_box_badges=preserve_box_badges,
        badge_color_key=badge_key,
        badge_tone=badge_tone,
        badge_tint=badge_tint,
        badge_fg=BADGE_TEXT_LIGHT,
        border_style=border_style,
        border_width=border_width,
        border_color_mode=border_mode,
        border_color=base_border_color,
        hover_border_color=hover_border_color,
        hot_border_color=accent_color,
        border_flow_glow=border_flow_glow,
        text_color=text_color,
        subtext_color=subtext_color,
        muted_color=muted_color,
        pill_bg=pill_bg,
        pill_outline=pill_outline,
        empty_fill=empty_fill,
        empty_outline=empty_outline,
        scrollbar_color=scrollbar_color,
        wallpaper_enabled=wp_enabled,
        wallpaper_path=wp_path,
        wallpaper_fit_mode=wp_fit,
        wallpaper_opacity=wp_opacity,
        wallpaper_scrim_color=wp_scrim,
        wallpaper_scrim_opacity=wp_scrim_opacity,
        motion_enabled=bool(motion_cfg.get("enabled", True)),
        fold_animation=bool(motion_cfg.get("fold_animation", True)),
        hover_feedback=bool(motion_cfg.get("hover_feedback", True)),
        snap_animation=bool(motion_cfg.get("snap_animation", True)),
        motion_speed=str(motion_cfg.get("speed", "normal")),
        is_liquid_glass=is_liquid_glass,
        text_shadow_color=text_shadow_color,
        opacity_percent=opacity_percent,
        use_real_transparency=use_real_transparency,
    )


def _extract_border_fields(style_spec: BoxStyleSpec | dict[str, Any]) -> dict[str, Any]:
    if isinstance(style_spec, BoxStyleSpec):
        return {
            "style": style_spec.border_style,
            "width": style_spec.border_width,
            "border_color": style_spec.border_color,
            "hover_border_color": style_spec.hover_border_color,
            "hot_border_color": style_spec.hot_border_color,
            "fill_bg": style_spec.fill_bg,
            "hover_feedback": style_spec.hover_feedback and style_spec.motion_enabled,
            "is_liquid_glass": style_spec.is_liquid_glass,
            "border_color_mode": style_spec.border_color_mode,
        }
    if isinstance(style_spec, dict):
        style = style_spec.get("border_style", style_spec.get("style", "solid"))
        if style not in _VALID_BORDER_STYLES:
            style = "solid"
        raw_w = style_spec.get("border_width", style_spec.get("width", 1))
        try:
            width = max(1, min(4, int(round(float(raw_w)))))
        except (TypeError, ValueError):
            width = 1
        border_color = normalize_hex_color(
            style_spec.get("border_color", style_spec.get("color", "#d7ccb8")),
            "#d7ccb8",
        )
        accent = normalize_hex_color(
            style_spec.get("accent_color", style_spec.get("hot_border_color", "#c6502f")),
            "#c6502f",
        )
        hover_color = normalize_hex_color(
            style_spec.get("hover_border_color"),
            blend(accent, border_color, 0.65),
        )
        fill_bg = normalize_hex_color(style_spec.get("fill_bg", style_spec.get("card_bg", "#fffdf8")), "#fffdf8")
        hover_fb = bool(style_spec.get("hover_feedback", True))
        return {
            "style": style,
            "width": width,
            "border_color": border_color,
            "hover_border_color": hover_color,
            "hot_border_color": accent,
            "fill_bg": fill_bg,
            "hover_feedback": hover_fb,
            "is_liquid_glass": bool(style_spec.get("is_liquid_glass", False)),
            "border_color_mode": str(style_spec.get("border_color_mode", style_spec.get("color_mode", "theme"))),
        }
    raise TypeError("style_spec 必须为 BoxStyleSpec 或 dict")


def draw_box_border(
    canvas: Any,
    rr_fn: Callable[..., Any] | None,
    x: float,
    y: float,
    w: float,
    h: float,
    radius: float,
    style_spec: BoxStyleSpec | dict[str, Any],
    *,
    tags: Any = (),
    hovered: bool = False,
    hot: bool = False,
    scale: float | None = None,
) -> list[int]:
    """在 Tkinter Canvas / ScaledCanvas 上绘制收纳盒圆角边框（solid/dashed/double/none）。

    返回创建的 Canvas item id 列表，便于按 tag 局部刷新。
    """
    if w <= 1 or h <= 1:
        return []
    rr = rr_fn if callable(rr_fn) else _default_rr
    norm_tags = _normalize_tags(tags)
    info = _extract_border_fields(style_spec)
    style = info["style"]
    base_width = float(info["width"])
    border_color = info["border_color"]
    hover_color = info["hover_border_color"]
    hot_color = info["hot_border_color"]
    fill_bg = info["fill_bg"]

    eff_hovered = bool(hovered) and bool(info["hover_feedback"])
    if hot:
        color = hot_color
        eff_width = max(2.5, base_width + 0.5)
    elif eff_hovered:
        color = hover_color
        eff_width = min(4.5, base_width + 0.5)
    else:
        color = border_color
        eff_width = base_width

    x1, y1, x2, y2 = float(x), float(y), float(x + w), float(y + h)
    r = max(0.0, min(float(radius), w / 2.0, h / 2.0))

    if style == "none":
        if hot:
            item_id = rr(canvas, x1, y1, x2, y2, r, fill="", outline=hot_color, width=max(2.5, base_width), tags=norm_tags)
            return [item_id]
        if eff_hovered:
            soft = blend(hover_color, fill_bg, 0.55)
            item_id = rr(canvas, x1, y1, x2, y2, r, fill="", outline=soft, width=1.0, tags=norm_tags)
            return [item_id]
        return []

    if style == "solid":
        # 液态玻璃在默认主题实线且非悬停/非拖拽高亮时，交由菲涅尔光学边缘表达轮廓
        if info.get("is_liquid_glass") and info.get("border_color_mode") == "theme" and not hot and not eff_hovered:
            return []
        item_id = rr(canvas, x1, y1, x2, y2, r, fill="", outline=color, width=eff_width, tags=norm_tags)
        return [item_id]

    if style == "dashed":
        eff_scale = _infer_canvas_scale(canvas, explicit_scale=scale)
        dash_on = max(4, int(round((5.0 + eff_width * 1.2) * eff_scale)))
        dash_off = max(3, int(round((3.5 + eff_width * 0.9) * eff_scale)))
        pts = rounded_rect_points(x1, y1, x2, y2, r, steps=8, closed=True)
        item_id = canvas.create_line(
            *pts,
            fill=color,
            width=eff_width,
            dash=(dash_on, dash_off),
            capstyle="round",
            joinstyle="round",
            tags=norm_tags,
        )
        return [item_id]

    if style == "double":
        outer_w = max(1.0, round(eff_width * 0.58, 2))
        inner_w = max(1.0, round(eff_width * 0.45, 2))
        inset = max(3.0, outer_w + 2.5)
        ids = [rr(canvas, x1, y1, x2, y2, r, fill="", outline=color, width=outer_w, tags=norm_tags)]
        if (x2 - x1) >= inset * 2.0 + 6.0 and (y2 - y1) >= inset * 2.0 + 6.0:
            inner_r = max(2.0, r - inset)
            inner_color = blend(color, fill_bg, 0.85 if (hot or eff_hovered) else 0.72)
            ids.append(
                rr(
                    canvas,
                    x1 + inset,
                    y1 + inset,
                    x2 - inset,
                    y2 - inset,
                    inner_r,
                    fill="",
                    outline=inner_color,
                    width=inner_w,
                    tags=norm_tags,
                )
            )
        return ids

    return []


# ---------------------------------------------------------------------------
# 3. 收纳盒动效引擎（BoxMotionAnimator）
# ---------------------------------------------------------------------------


def ease_out_cubic(t: float) -> float:
    """标准三次缓出曲线：t in [0, 1] -> 1 - (1 - t)^3。"""
    clamped = max(0.0, min(1.0, float(t)))
    inv = 1.0 - clamped
    return 1.0 - inv * inv * inv


def motion_speed_spec(speed: str) -> tuple[int, int, int]:
    """返回指定速度档位的 (duration_ms, steps, interval_ms)。"""
    entry = BOX_MOTION_SPEED_MAP.get(speed, BOX_MOTION_SPEED_MAP["normal"])
    duration_ms = int(entry["duration_ms"])
    steps = max(1, int(entry["steps"]))
    interval_ms = max(12, int(round(duration_ms / steps)))
    return duration_ms, steps, interval_ms


def plan_fold_frames(
    start_h: float,
    end_h: float,
    speed: str = "normal",
    *,
    enabled: bool = True,
) -> list[float]:
    """生成展开/折叠高度插值序列（纯数学，末帧严格等于 end_h）。"""
    sh, eh = float(start_h), float(end_h)
    if not enabled or abs(eh - sh) < 0.5:
        return [eh]
    _, steps, _ = motion_speed_spec(speed)
    frames: list[float] = []
    delta = eh - sh
    for i in range(1, steps + 1):
        if i == steps:
            frames.append(eh)
        else:
            frames.append(sh + delta * ease_out_cubic(i / steps))
    return frames


def plan_slide_frames(
    start_pos: tuple[float, float],
    end_pos: tuple[float, float],
    speed: str = "normal",
    *,
    enabled: bool = True,
) -> list[tuple[float, float]]:
    """生成角落吸附/避让坐标滑动序列（纯数学，末帧严格等于 end_pos）。"""
    sx, sy = float(start_pos[0]), float(start_pos[1])
    ex, ey = float(end_pos[0]), float(end_pos[1])
    if not enabled or math.hypot(ex - sx, ey - sy) < 0.5:
        return [(ex, ey)]
    _, steps, _ = motion_speed_spec(speed)
    frames: list[tuple[float, float]] = []
    dx, dy = ex - sx, ey - sy
    for i in range(1, steps + 1):
        if i == steps:
            frames.append((ex, ey))
        else:
            p = ease_out_cubic(i / steps)
            frames.append((sx + dx * p, sy + dy * p))
    return frames


class BoxMotionAnimator:
    """收纳盒动效调度器：管理展开折叠、吸附滑动动画与轻量悬停反馈状态。"""

    def __init__(self, scheduler: Any = None, settings: dict[str, Any] | None = None):
        self._scheduler = scheduler
        self._fold_tasks: dict[str, Any] = {}
        self._slide_tasks: dict[str, Any] = {}
        self._fold_gens: dict[str, int] = {}
        self._slide_gens: dict[str, int] = {}
        self._fold_heights: dict[str, float] = {}
        self._slide_positions: dict[str, tuple[float, float]] = {}
        self._hovered_key: str | None = None
        self._cfg: dict[str, Any] = {}
        self.update_settings(settings)

    def _extract_motion_cfg(self, settings: dict[str, Any] | None) -> dict[str, Any]:
        if isinstance(settings, dict):
            if "appearance" in settings and isinstance(settings["appearance"], dict):
                norm = normalize_settings(settings)
                return dict(norm["appearance"]["box_motion"])
            if any(k in settings for k in ("enabled", "fold_animation", "hover_feedback", "snap_animation", "speed")):
                norm = normalize_settings({"appearance": {"box_motion": settings}})
                return dict(norm["appearance"]["box_motion"])
        return dict(default_settings()["appearance"]["box_motion"])

    def update_settings(self, settings: dict[str, Any] | None) -> dict[str, Any]:
        """更新动效开关与速度档位；若某类动效被关闭，立即清理对应运行中定时器。"""
        self._cfg = self._extract_motion_cfg(settings)
        if not self.fold_enabled:
            for bid in list(self._fold_tasks):
                self.cancel_fold(bid)
        if not self.snap_enabled:
            for bid in list(self._slide_tasks):
                self.cancel_slide(bid)
        if not self.hover_enabled:
            self._hovered_key = None
        return dict(self._cfg)

    @property
    def enabled(self) -> bool:
        return bool(self._cfg.get("enabled", True))

    @property
    def fold_enabled(self) -> bool:
        return self.enabled and bool(self._cfg.get("fold_animation", True))

    @property
    def hover_enabled(self) -> bool:
        return self.enabled and bool(self._cfg.get("hover_feedback", True))

    @property
    def snap_enabled(self) -> bool:
        return self.enabled and bool(self._cfg.get("snap_animation", True))

    @property
    def speed(self) -> str:
        spd = str(self._cfg.get("speed", "normal"))
        return spd if spd in BOX_MOTION_SPEED_MAP else "normal"

    @property
    def hovered_key(self) -> str | None:
        return self._hovered_key

    @property
    def active_count(self) -> int:
        return len(self._fold_tasks) + len(self._slide_tasks)

    def active_height(self, box_id: str) -> float | None:
        return self._fold_heights.get(box_id)

    def active_position(self, box_id: str) -> tuple[float, float] | None:
        return self._slide_positions.get(box_id)

    def is_animating(self, box_id: str | None = None) -> bool:
        if box_id is None:
            return self.active_count > 0
        return box_id in self._fold_tasks or box_id in self._slide_tasks

    def _safe_cancel_token(self, token: Any) -> None:
        if token is None or self._scheduler is None:
            return
        cancel_fn = getattr(self._scheduler, "after_cancel", None)
        if callable(cancel_fn):
            try:
                cancel_fn(token)
            except Exception:
                pass

    def cancel_fold(self, box_id: str) -> bool:
        self._fold_gens[box_id] = self._fold_gens.get(box_id, 0) + 1
        token = self._fold_tasks.pop(box_id, None)
        self._fold_heights.pop(box_id, None)
        if token is not None:
            self._safe_cancel_token(token)
            return True
        return False

    def cancel_slide(self, box_id: str) -> bool:
        self._slide_gens[box_id] = self._slide_gens.get(box_id, 0) + 1
        token = self._slide_tasks.pop(box_id, None)
        self._slide_positions.pop(box_id, None)
        if token is not None:
            self._safe_cancel_token(token)
            return True
        return False

    def cancel(self, box_id: str) -> None:
        """取消指定盒子的折叠与滑动动画。"""
        self.cancel_fold(box_id)
        self.cancel_slide(box_id)

    def cancel_all(self) -> None:
        """安全取消全部动画定时器并清空悬停与过渡状态（退出或销毁前务必调用）。"""
        for bid in list(self._fold_tasks):
            self.cancel_fold(bid)
        for bid in list(self._slide_tasks):
            self.cancel_slide(bid)
        self._fold_heights.clear()
        self._slide_positions.clear()
        self._hovered_key = None

    def animate_fold(
        self,
        box_id: str,
        start_h: float,
        end_h: float,
        on_frame: Callable[[float], Any],
        *,
        on_complete: Callable[[], Any] | None = None,
    ) -> bool:
        """调度展开/折叠平滑动画。

        返回 True 表示已启动异步 after 调度；返回 False 表示已立刻同步落终态（不启动定时器）。
        """
        self.cancel_fold(box_id)
        sh, eh = float(start_h), float(end_h)
        after_fn = getattr(self._scheduler, "after", None) if self._scheduler is not None else None
        if not self.fold_enabled or not callable(after_fn) or abs(eh - sh) < 0.5:
            on_frame(eh)
            if callable(on_complete):
                on_complete()
            return False

        frames = plan_fold_frames(sh, eh, self.speed, enabled=True)
        _, _, interval_ms = motion_speed_spec(self.speed)
        gen = self._fold_gens.get(box_id, 0) + 1
        self._fold_gens[box_id] = gen

        def _run_step(index: int) -> None:
            if self._fold_gens.get(box_id) != gen:
                return
            is_last = index >= len(frames) - 1
            cur_h = frames[-1] if is_last else frames[index]
            if is_last:
                self._fold_tasks.pop(box_id, None)
                self._fold_heights.pop(box_id, None)
            else:
                self._fold_heights[box_id] = cur_h
            try:
                on_frame(cur_h)
            except Exception:
                self.cancel_fold(box_id)
                return
            if is_last:
                if callable(on_complete):
                    try:
                        on_complete()
                    except Exception:
                        pass
                return
            try:
                self._fold_tasks[box_id] = after_fn(interval_ms, lambda nxt=index + 1: _run_step(nxt))
            except Exception:
                self.cancel_fold(box_id)

        self._fold_heights[box_id] = sh
        try:
            self._fold_tasks[box_id] = after_fn(interval_ms, lambda: _run_step(0))
        except Exception:
            self.cancel_fold(box_id)
            on_frame(eh)
            if callable(on_complete):
                on_complete()
            return False
        return True

    def animate_slide(
        self,
        box_id: str,
        start_pos: tuple[float, float],
        end_pos: tuple[float, float],
        on_frame: Callable[[float, float], Any],
        *,
        on_complete: Callable[[], Any] | None = None,
    ) -> bool:
        """调度角落吸附或防重叠避让的平滑滑动动画。

        返回 True 表示已启动异步 after 调度；返回 False 表示已立刻同步落终态（不启动定时器）。
        """
        self.cancel_slide(box_id)
        sx, sy = float(start_pos[0]), float(start_pos[1])
        ex, ey = float(end_pos[0]), float(end_pos[1])
        after_fn = getattr(self._scheduler, "after", None) if self._scheduler is not None else None
        if not self.snap_enabled or not callable(after_fn) or math.hypot(ex - sx, ey - sy) < 0.5:
            on_frame(ex, ey)
            if callable(on_complete):
                on_complete()
            return False

        frames = plan_slide_frames((sx, sy), (ex, ey), self.speed, enabled=True)
        _, _, interval_ms = motion_speed_spec(self.speed)
        gen = self._slide_gens.get(box_id, 0) + 1
        self._slide_gens[box_id] = gen

        def _run_step(index: int) -> None:
            if self._slide_gens.get(box_id) != gen:
                return
            is_last = index >= len(frames) - 1
            cx, cy = frames[-1] if is_last else frames[index]
            if is_last:
                self._slide_tasks.pop(box_id, None)
                self._slide_positions.pop(box_id, None)
            else:
                self._slide_positions[box_id] = (cx, cy)
            try:
                on_frame(cx, cy)
            except Exception:
                self.cancel_slide(box_id)
                return
            if is_last:
                if callable(on_complete):
                    try:
                        on_complete()
                    except Exception:
                        pass
                return
            try:
                self._slide_tasks[box_id] = after_fn(interval_ms, lambda nxt=index + 1: _run_step(nxt))
            except Exception:
                self.cancel_slide(box_id)

        self._slide_positions[box_id] = (sx, sy)
        try:
            self._slide_tasks[box_id] = after_fn(interval_ms, lambda: _run_step(0))
        except Exception:
            self.cancel_slide(box_id)
            on_frame(ex, ey)
            if callable(on_complete):
                on_complete()
            return False
        return True

    def set_hovered(
        self,
        box_key: str | None,
        *,
        on_change: Callable[[str | None, str | None], Any] | None = None,
    ) -> bool:
        """轻量更新当前悬停盒子 key；仅当状态真正改变时调用 on_change(prev, current)。"""
        target = box_key if self.hover_enabled else None
        if target == self._hovered_key:
            return False
        prev = self._hovered_key
        self._hovered_key = target
        if callable(on_change):
            on_change(prev, target)
        return True

    def clear_hover(self, *, on_change: Callable[[str | None, str | None], Any] | None = None) -> bool:
        """清除悬停状态；仅当此前存在悬停盒子时触发回调。"""
        return self.set_hovered(None, on_change=on_change)


__all__ = [
    "BADGE_TEXT_LIGHT",
    "BoxMotionAnimator",
    "BoxStyleSpec",
    "BoxWallpaperRenderer",
    "DEFAULT_INK",
    "DEFAULT_INK2",
    "DEFAULT_INK3",
    "DEFAULT_MUTED",
    "LIGHT_INK",
    "LIGHT_INK2",
    "LIGHT_INK3",
    "LIGHT_MUTED",
    "contrast_ratio",
    "draw_box_border",
    "ease_out_cubic",
    "hex_to_rgb",
    "motion_speed_spec",
    "plan_fold_frames",
    "plan_slide_frames",
    "relative_luminance",
    "resolve_box_style",
    "rounded_rect_points",
]
