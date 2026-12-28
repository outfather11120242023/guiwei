# -*- coding: utf-8 -*-
"""归位 · 桌面收纳盒扩展样式引擎（滚轮收纳盒 + 连体 3D 扇形收纳盒）。

独立于 Tkinter，仅使用标准库与 Pillow 离屏合成高质量 RGBA/PARGB 图层：
1. 滚轮收纳盒（wheel）：修长单列 3D 圆柱大图标滚轮、双层液态玻璃选取透镜与右侧微缩刻度轨；
2. 扇形收纳盒（fan）：136° 纯弧面折扇（无底圆、无底栏、弧外全透明穿透），
   采用 7 条共享扇骨高度驱动的无割裂连体 3D 曲面几何模型，主叶抬起带动左右邻叶靠拢上扬。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from box_appearance import hex_to_rgb, relative_luminance
from core import blend
from settings_store import normalize_hex_color

BOX_STYLES = ("normal", "wheel", "fan")

_RESAMPLE_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)
_RESAMPLE_BICUBIC = getattr(getattr(Image, "Resampling", Image), "BICUBIC", Image.BICUBIC)

# 滚轮收纳盒逻辑几何常量
WHEEL_BOX_W = 248
WHEEL_HEADER_H = 46
WHEEL_VIEWPORT_H = 268
WHEEL_BOX_H = 324
WHEEL_EMPTY_H = 128
WHEEL_PAD_X = 12
WHEEL_RAIL_W = 22
WHEEL_VIEW_X = 12
WHEEL_VIEW_Y = 48
WHEEL_VIEW_W = WHEEL_BOX_W - WHEEL_PAD_X * 2 - WHEEL_RAIL_W
WHEEL_LENS_H = 104

# 扇形收纳盒逻辑几何常量（136° 折扇，无底部圆形与底栏）
FAN_BOX_W = 420
FAN_BOX_H = 236
FAN_COLLAPSED_W = 220
FAN_COLLAPSED_H = 52
FAN_CX = 210.0
FAN_CY = 246.0
FAN_CAM_X = 210.0
FAN_CAM_Y = 160.0
FAN_FOCAL = 520.0
FAN_START_DEG = -158.0
FAN_TOTAL_SPAN = 136.0
FAN_LEAF_COUNT = 6
FAN_STEP_DEG = FAN_TOTAL_SPAN / float(FAN_LEAF_COUNT)
FAN_R_IN = 70.0
FAN_R_OUT = 208.0
FAN_R_ICON = 146.0
FAN_R_LABEL = 190.0
FAN_EDGE_DEGS = tuple(FAN_START_DEG + m * FAN_STEP_DEG for m in range(FAN_LEAF_COUNT + 1))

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
_FAN_BASE_CACHE: OrderedDict[tuple[Any, ...], Image.Image] = OrderedDict()


def normalize_box_style(value: Any) -> str:
    """将收纳盒样式枚举清洗为 normal / wheel / fan 之一。"""
    if isinstance(value, str):
        v = value.strip().lower()
        if v in BOX_STYLES:
            return v
    return "normal"


def _hex_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    r, g, b = hex_to_rgb(color, "#fffdf8")
    return (r, g, b, max(0, min(255, int(alpha))))


def _rgba_tup(rgb: tuple[int, int, int], alpha: int) -> tuple[int, int, int, int]:
    return (int(rgb[0]), int(rgb[1]), int(rgb[2]), max(0, min(255, int(alpha))))


def _mix_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    k = max(0.0, min(1.0, float(t)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * k)),
        int(round(c1[1] + (c2[1] - c1[1]) * k)),
        int(round(c1[2] + (c2[2] - c1[2]) * k)),
    )


def rgba_to_premul_bgra(img: Image.Image) -> bytes:
    """将 Pillow RGBA 图像高速转为 Win32 UpdateLayeredWindow 所需的预乘 PARGB BGRA 字节流。"""
    rgba = img if img.mode == "RGBA" else img.convert("RGBA")
    r, g, b, a = rgba.split()
    rp = ImageChops.multiply(r, a)
    gp = ImageChops.multiply(g, a)
    bp = ImageChops.multiply(b, a)
    # Pillow merge("RGBA", (bp, gp, rp, a)) 在内存字节序即为 B, G, R, A
    return Image.merge("RGBA", (bp, gp, rp, a)).tobytes()


def load_pil_font(kind: str, size_px: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    """加载适配中文的离屏字体（带缓存）。"""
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


def ellipsize_pil(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: float) -> str:
    if _text_width(draw, font, text) <= max_w:
        return text
    out = text
    while out and _text_width(draw, font, out + "...") > max_w:
        out = out[:-1]
    return (out.rstrip() + "...") if out else "..."


def _draw_pil_text(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: str | tuple[int, int, int, int],
    *,
    shadow: str | tuple[int, int, int, int] | None = None,
    anchor: str = "mm",
    shadow_dy: float = 1.0,
    alpha: int = 255,
) -> None:
    if isinstance(fill, str):
        fill_col = _hex_rgba(fill, alpha)
    else:
        fill_col = (fill[0], fill[1], fill[2], max(0, min(255, int(fill[3] * alpha / 255))))
    if shadow:
        if isinstance(shadow, str):
            sh_col = _hex_rgba(shadow, max(0, min(255, int(alpha * 0.72))))
        else:
            sh_col = (shadow[0], shadow[1], shadow[2], max(0, min(255, int(shadow[3] * alpha / 255))))
        draw.text((x, y + shadow_dy), text, font=font, fill=sh_col, anchor=anchor)
    draw.text((x, y), text, font=font, fill=fill_col, anchor=anchor)


def _scale_rgba_alpha(img: Image.Image, factor: float) -> Image.Image:
    f = max(0.0, min(1.0, float(factor)))
    if f >= 0.999:
        return img
    out = img.copy()
    a = out.getchannel("A").point(lambda v: int(round(v * f)))
    out.putalpha(a)
    return out


def _load_item_icon_pil(app: Any, item: Any, px: int) -> Image.Image | None:
    """加载盒内条目对应的高清 RGBA 图标并缩放到目标像素尺寸。"""
    sz = max(8, int(px))
    if app is not None and hasattr(app, "core"):
        try:
            path = app.core.icon_path_for(item)
            if path and path.is_file():
                st = path.stat()
                key = (str(path), int(st.st_mtime_ns), sz)
                cached = _ICON_PIL_CACHE.get(key)
                if cached is not None:
                    _ICON_PIL_CACHE.move_to_end(key)
                    return cached
                with Image.open(path) as raw:
                    icon = raw.convert("RGBA").resize((sz, sz), _RESAMPLE_LANCZOS)
                _ICON_PIL_CACHE[key] = icon
                while len(_ICON_PIL_CACHE) > 256:
                    _ICON_PIL_CACHE.popitem(last=False)
                return icon
        except Exception:
            pass
    return None


def make_item_icon_pil(app: Any, item: Any, px: int) -> Image.Image:
    """获取条目图标；若无真实图标文件则按文件类型生成高清兜底图标（零 Emoji）。"""
    sz = max(8, int(px))
    loaded = _load_item_icon_pil(app, item, sz)
    if loaded is not None:
        return loaded

    kind = str(getattr(item, "kind", "file") or "file")
    bg_hex, fg_hex, char = _FALLBACK_TILE.get(kind, _FALLBACK_TILE["file"])
    img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    rad = max(4.0, sz * 0.25)
    d.rounded_rectangle([1, 1, sz - 2, sz - 2], radius=rad, fill=_hex_rgba(bg_hex, 245), outline=_hex_rgba(fg_hex, 88), width=max(1, int(round(sz / 32))))
    font = load_pil_font("sans", max(10, int(round(sz * 0.44))), bold=True)
    d.text((sz * 0.5, sz * 0.5), char, font=font, fill=_hex_rgba(fg_hex, 255), anchor="mm")
    return img


def _is_dark_surface(spec: Any) -> bool:
    if getattr(spec, "is_liquid_glass", False):
        return True
    try:
        if relative_luminance(getattr(spec, "fill_bg", "#fffdf8")) < 0.42:
            return True
    except Exception:
        pass
    text_col = str(getattr(spec, "text_color", "")).lower()
    return text_col in ("#f6f2e9", "#f6f9ff", "#ffffff")


def _apply_vertical_gradient(
    width: int,
    height: int,
    stops: Sequence[tuple[float, tuple[int, int, int, int]]],
) -> Image.Image:
    """按纵向停靠点构建平滑 RGBA 渐变矩形。"""
    w = max(1, int(width))
    h = max(1, int(height))
    strip = Image.new("RGBA", (1, h), (0, 0, 0, 0))
    px = strip.load()
    pts = sorted(stops, key=lambda s: s[0])
    for y in range(h):
        t = y / max(1, h - 1)
        c0 = pts[0][1]
        c1 = pts[-1][1]
        local_t = 0.0
        for idx in range(len(pts) - 1):
            p0, col0 = pts[idx]
            p1, col1 = pts[idx + 1]
            if p0 <= t <= p1:
                c0, c1 = col0, col1
                local_t = (t - p0) / max(1e-5, p1 - p0)
                break
        col = tuple(int(round(c0[ch] + (c1[ch] - c0[ch]) * local_t)) for ch in range(4))
        px[0, y] = col  # type: ignore[index]
    return strip.resize((w, h), _RESAMPLE_LANCZOS)


def _rounded_mask(w: int, h: int, rad: float) -> Image.Image:
    """2x 超采样抗锯齿圆角遮罩。"""
    mw, mh = max(1, int(w)), max(1, int(h))
    big = Image.new("L", (mw * 2, mh * 2), 0)
    d = ImageDraw.Draw(big)
    r2 = max(0.0, min(float(rad) * 2.0, mw, mh))
    d.rounded_rectangle([0, 0, mw * 2 - 1, mh * 2 - 1], radius=r2, fill=255)
    return big.resize((mw, mh), _RESAMPLE_LANCZOS)


# ===========================================================================
# 1. 滚轮收纳盒（wheel）：3D 圆柱大图标投影 + 双层液态玻璃透镜 + 状态机
# ===========================================================================


@dataclass
class WheelBoxState:
    """单个滚轮收纳盒的平滑滚动阻尼状态机。"""

    cur_pos: float = 0.0
    tgt_pos: float = 0.0
    animating: bool = False

    def clamp_count(self, count: int) -> None:
        n = max(0, int(count))
        if n <= 1:
            self.cur_pos = 0.0
            self.tgt_pos = 0.0
            self.animating = False
            return
        self.cur_pos = self.cur_pos % n
        self.tgt_pos = self.tgt_pos % n

    def focused_index(self, count: int) -> int:
        n = max(0, int(count))
        if n <= 1:
            return 0
        return int(round(self.cur_pos)) % n

    def step_delta(self, delta_steps: int, count: int) -> None:
        n = max(0, int(count))
        if n <= 1:
            self.cur_pos = 0.0
            self.tgt_pos = 0.0
            self.animating = False
            return
        base = round(self.tgt_pos) if self.animating else round(self.cur_pos)
        self.tgt_pos = float((base + int(delta_steps)) % n)
        self.animating = True

    def animate_to(self, target_idx: int, count: int) -> None:
        n = max(0, int(count))
        if n <= 1:
            self.cur_pos = 0.0
            self.tgt_pos = 0.0
            self.animating = False
            return
        self.tgt_pos = float(int(target_idx) % n)
        diff = ((self.tgt_pos - self.cur_pos) % n)
        if diff > n * 0.5:
            diff -= n
        if abs(diff) <= 0.004:
            self.cur_pos = self.tgt_pos
            self.animating = False
        else:
            self.animating = True

    def tick(self, dt: float, count: int) -> bool:
        """推进一步阻尼转动动画；返回 True 表示仍需下一帧，False 表示已精准对齐收敛。"""
        n = max(0, int(count))
        if n <= 1:
            self.cur_pos = 0.0
            self.tgt_pos = 0.0
            self.animating = False
            return False
        diff = (self.tgt_pos - self.cur_pos) % n
        if diff > n * 0.5:
            diff -= n
        if abs(diff) <= 0.004:
            self.cur_pos = float(int(round(self.tgt_pos)) % n)
            self.tgt_pos = self.cur_pos
            self.animating = False
            return False
        step_dt = min(0.05, max(0.004, float(dt)))
        alpha = 1.0 - math.exp(-15.0 * step_dt)
        self.cur_pos = (self.cur_pos + diff * alpha) % n
        self.animating = True
        return True


def _shortest_ring_offset(idx: int, pos: float, count: int) -> float:
    if count <= 1:
        return 0.0
    d = (float(idx) - float(pos)) % float(count)
    if d > count * 0.5:
        d -= float(count)
    return d


def compute_wheel_slots(
    pos: float,
    count: int,
    *,
    viewport_w: float = WHEEL_VIEW_W,
    viewport_h: float = WHEEL_VIEWPORT_H,
) -> list[dict[str, Any]]:
    """计算当前滚轮视图中所有可见应用槽位的 3D 柱面投影坐标与视觉权重。"""
    n = max(0, int(count))
    if n == 0:
        return []
    center_y = float(viewport_h) * 0.5
    slots: list[dict[str, Any]] = []
    for idx in range(n):
        rel = _shortest_ring_offset(idx, pos, n)
        ad = abs(rel)
        if ad > 2.38:
            continue
        # 使用平滑柱面曲线，居中 62px 大图标向两侧柔滑收缩至 44px*scale
        y_off = rel * 68.0
        cy = center_y + y_off
        scale_f = max(0.62, 1.06 - ad * 0.22)
        opacity = max(0.14, min(1.0, 1.0 - ad * 0.36))
        is_center = ad < 0.42
        center_blend = max(0.0, 1.0 - ad / 0.52)
        base_icon = 44.0 * scale_f
        icon_size = base_icon + (62.0 - base_icon) * center_blend
        title_alpha = max(0.0, min(1.0, (0.45 - ad) / 0.25))
        slot_h = 96.0 if is_center else max(56.0, 82.0 * scale_f)
        hit_rect = (
            10.0,
            max(0.0, cy - slot_h * 0.5),
            max(40.0, float(viewport_w) - 20.0),
            slot_h,
        )
        slots.append({
            "index": idx,
            "rel": rel,
            "abs_rel": ad,
            "cy": cy,
            "scale": scale_f,
            "icon_size": icon_size,
            "opacity": opacity,
            "title_alpha": title_alpha,
            "is_center": is_center,
            "z_order": 50.0 - ad * 10.0,
            "hit_rect": hit_rect,
        })
    slots.sort(key=lambda s: s["z_order"])
    return slots


def compute_wheel_ticks(
    pos: float,
    count: int,
    *,
    box_w: float = WHEEL_BOX_W,
    viewport_h: float = WHEEL_VIEWPORT_H,
) -> list[dict[str, Any]]:
    """计算滚轮右侧微缩刻度轨（最多展示 12 格，点击直达对应应用）。"""
    n = max(0, int(count))
    if n == 0:
        return []
    tick_cnt = min(12, n)
    focused = int(round(pos)) % n if n > 1 else 0
    active_tick = int(round(focused * tick_cnt / max(1, n))) % tick_cnt if n > 12 else focused
    gap = 10.0
    total_h = (tick_cnt - 1) * gap
    start_y = float(viewport_h) * 0.5 - total_h * 0.5
    right_x = float(box_w) - WHEEL_PAD_X - 2.0
    ticks: list[dict[str, Any]] = []
    for t in range(tick_cnt):
        target_idx = int(round(t * (n - 1) / max(1, tick_cnt - 1))) if n > 12 and tick_cnt > 1 else t
        is_act = t == active_tick
        bar_w = 16.0 if is_act else 7.0
        ty = start_y + t * gap
        ticks.append({
            "tick_index": t,
            "target_index": target_idx,
            "active": is_act,
            "bar_rect": (right_x - bar_w, ty - 1.5, right_x, ty + 1.5),
            "hit_rect": (right_x - 22.0, ty - 6.0, 24.0, 12.0),
        })
    return ticks


def wheel_hit_test(
    local_x: float,
    local_y: float,
    pos: float,
    count: int,
    *,
    w: float = WHEEL_BOX_W,
    h: float = WHEEL_BOX_H,
    header_h: float = WHEEL_HEADER_H,
) -> dict[str, Any] | None:
    """将盒内局部坐标精确命中到滚轮槽位或右侧刻度轨。"""
    if local_y < header_h or local_x < 0 or local_x > w or local_y > h:
        return None
    if count <= 0:
        return {"zone": "empty", "index": -1, "is_center": False}

    body_x = float(local_x) - WHEEL_VIEW_X
    body_y = float(local_y) - float(header_h)
    body_h = max(60.0, float(h) - float(header_h))
    view_w = max(80.0, float(w) - WHEEL_PAD_X * 2 - WHEEL_RAIL_W)

    for tk in compute_wheel_ticks(pos, count, box_w=w, viewport_h=body_h):
        hx, hy, hw, hh = tk["hit_rect"]
        # 刻度轨 local_x 使用整盒坐标系
        if hx <= local_x <= hx + hw and hy <= body_y <= hy + hh:
            return {"zone": "tick", "index": tk["target_index"], "is_center": False}

    if 0.0 <= body_x <= view_w:
        slots = compute_wheel_slots(pos, count, viewport_w=view_w, viewport_h=body_h)
        # 按 z_order 逆序（居中优先）检查命中
        best_slot = None
        best_dist = float("inf")
        for sl in reversed(slots):
            sx, sy, sw, sh = sl["hit_rect"]
            if sx <= body_x <= sx + sw and sy <= body_y <= sy + sh:
                dist = abs(body_y - sl["cy"])
                if dist < best_dist:
                    best_dist = dist
                    best_slot = sl
        if best_slot is not None:
            return {
                "zone": "slot",
                "index": best_slot["index"],
                "is_center": bool(best_slot["is_center"]),
            }
    return {"zone": "viewport", "index": -1, "is_center": False}


def render_wheel_body_pil(
    app: Any,
    items: Sequence[Any],
    pos: float,
    w: float,
    body_h: float,
    spec: Any,
    *,
    scale: float = 1.0,
) -> Image.Image:
    """离屏渲染滚轮收纳盒主体层（双层液态玻璃取景透镜 + 3D 柱面大图标流 + 刻度轨）。"""
    sc = max(0.25, min(6.0, float(scale)))
    pw = max(16, int(round(float(w) * sc)))
    ph = max(16, int(round(float(body_h) * sc)))
    img = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    dark_mode = _is_dark_surface(spec)

    if not items:
        draw = ImageDraw.Draw(img, "RGBA")
        f_title = load_pil_font("sans", int(round(13 * sc)), bold=True)
        f_sub = load_pil_font("sans", int(round(11 * sc)))
        pad = 12.0 * sc
        draw.rounded_rectangle(
            [pad, 6.0 * sc, pw - pad, ph - 10.0 * sc],
            radius=13.0 * sc,
            fill=None if (getattr(spec, "is_liquid_glass", False) or getattr(spec, "use_real_transparency", False)) else _hex_rgba(spec.empty_fill, 230),
            outline=_hex_rgba(spec.empty_outline, 200),
            width=max(1, int(round(sc))),
        )
        _draw_pil_text(draw, pw * 0.5, ph * 0.42, "空滚轮盒", f_title, spec.subtext_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=sc)
        _draw_pil_text(draw, pw * 0.5, ph * 0.62, "拖入图标即可滚轮挑选", f_sub, spec.muted_color, shadow=spec.text_shadow_color, anchor="mm", shadow_dy=sc)
        return img

    view_w = max(80.0, float(w) - WHEEL_PAD_X * 2 - WHEEL_RAIL_W)
    view_cx = (WHEEL_VIEW_X + view_w * 0.5) * sc
    cy_mid = float(body_h) * 0.5 * sc

    # 1. 双层液态玻璃取景透镜（底层柔和投影 + 冰透渐变 + 两侧水滴高光柱）
    lens_x1 = (WHEEL_VIEW_X + 8.0) * sc
    lens_x2 = (WHEEL_VIEW_X + view_w - 8.0) * sc
    lens_w = max(16, int(round(lens_x2 - lens_x1)))
    lens_h = max(16, int(round(WHEEL_LENS_H * sc)))
    lens_y1 = cy_mid - lens_h * 0.5
    lens_rad = 22.0 * sc

    shadow_pad = max(8, int(round(14 * sc)))
    sh_layer = Image.new("RGBA", (lens_w + shadow_pad * 2, lens_h + shadow_pad * 2), (0, 0, 0, 0))
    sh_draw = ImageDraw.Draw(sh_layer, "RGBA")
    sh_col = (2, 10, 28, 128) if dark_mode else (32, 46, 68, 40)
    sh_draw.rounded_rectangle(
        [shadow_pad, shadow_pad + 4 * sc, shadow_pad + lens_w, shadow_pad + lens_h + 4 * sc],
        radius=lens_rad,
        fill=sh_col,
    )
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(radius=max(2.0, 6.5 * sc)))
    img.alpha_composite(sh_layer, dest=(int(round(lens_x1 - shadow_pad)), int(round(lens_y1 - shadow_pad))))

    lens_mask = _rounded_mask(lens_w, lens_h, lens_rad)
    if dark_mode:
        back_grad = _apply_vertical_gradient(
            lens_w,
            lens_h,
            [
                (0.0, (214, 238, 255, 76)),
                (0.48, (124, 188, 255, 38)),
                (1.0, (86, 152, 242, 64)),
            ],
        )
    else:
        back_grad = _apply_vertical_gradient(
            lens_w,
            lens_h,
            [
                (0.0, (255, 255, 255, 204)),
                (0.48, (235, 245, 255, 118)),
                (1.0, (214, 232, 248, 148)),
            ],
        )
    back_grad.putalpha(ImageChops.darker(back_grad.getchannel("A"), lens_mask))
    img.alpha_composite(back_grad, dest=(int(round(lens_x1)), int(round(lens_y1))))

    # 透镜外亮白描边 + 左右水滴高光柱
    ld = ImageDraw.Draw(img, "RGBA")
    edge_col = (202, 232, 255, 165) if dark_mode else (255, 255, 255, 224)
    ld.rounded_rectangle(
        [lens_x1, lens_y1, lens_x1 + lens_w - 1, lens_y1 + lens_h - 1],
        radius=lens_rad,
        outline=edge_col,
        width=max(1, int(round(1.3 * sc))),
    )
    bar_w = max(2.0, 3.0 * sc)
    bar_h = 28.0 * sc
    bar_y1 = cy_mid - bar_h * 0.5
    bar_col = (180, 230, 255, 225) if dark_mode else (172, 212, 248, 220)
    bar_core = (255, 255, 255, 240)
    for bx in (lens_x1 + 9.0 * sc, lens_x1 + lens_w - 9.0 * sc - bar_w):
        ld.rounded_rectangle([bx - sc, bar_y1 - sc, bx + bar_w + sc, bar_y1 + bar_h + sc], radius=bar_w, fill=bar_col)
        ld.rounded_rectangle([bx, bar_y1, bx + bar_w, bar_y1 + bar_h], radius=bar_w * 0.5, fill=bar_core)

    # 2. 3D 柱面大图标流（远离渐缩淡出，正中 62px 清晰主图标 + 淡入应用名）
    slots = compute_wheel_slots(pos, len(items), viewport_w=view_w, viewport_h=body_h)
    f_title = load_pil_font("sans", int(round(12 * sc)), bold=True)
    title_max_w = max(40.0, view_w - 42.0) * sc

    for sl in slots:
        it = items[sl["index"]]
        ic_px = max(12, int(round(sl["icon_size"] * sc)))
        icon_raw = make_item_icon_pil(app, it, ic_px)
        icon_im = _scale_rgba_alpha(icon_raw, sl["opacity"])

        ic_cy = sl["cy"] * sc - (9.0 * sc if sl["title_alpha"] > 0.2 else 0.0)
        ix = int(round(view_cx - ic_px * 0.5))
        iy = int(round(ic_cy - ic_px * 0.5))

        if sl["is_center"]:
            # 居中大图标下方轻微空间阴影
            ish = Image.new("RGBA", (ic_px + 12, ic_px + 12), (0, 0, 0, 0))
            idraw = ImageDraw.Draw(ish, "RGBA")
            sh_a = int(round((85 if dark_mode else 46) * sl["opacity"]))
            idraw.rounded_rectangle([6, 10, 6 + ic_px, 10 + ic_px], radius=max(4, ic_px * 0.24), fill=(4, 10, 24, sh_a))
            ish = ish.filter(ImageFilter.GaussianBlur(radius=max(1.5, 3.8 * sc)))
            img.alpha_composite(ish, dest=(ix - 6, iy - 6))

        if -ic_px < iy < ph:
            img.alpha_composite(icon_im, dest=(ix, iy))

        t_alpha = sl["title_alpha"] * sl["opacity"]
        if t_alpha > 0.05:
            tx_draw = ImageDraw.Draw(img, "RGBA")
            short_title = ellipsize_pil(tx_draw, str(getattr(it, "title", "") or ""), f_title, title_max_w)
            label_y = iy + ic_px + 9.0 * sc
            _draw_pil_text(
                tx_draw,
                view_cx,
                label_y,
                short_title,
                f_title,
                spec.text_color,
                shadow=spec.text_shadow_color,
                anchor="mm",
                shadow_dy=sc,
                alpha=int(round(255 * t_alpha)),
            )

    # 3. 顶层弧面玻璃高光折射膜（叠于居中大图标之上营造水滴透镜裹覆质感）
    if dark_mode:
        sheen_grad = _apply_vertical_gradient(
            lens_w,
            lens_h,
            [
                (0.0, (232, 246, 255, 60)),
                (0.42, (190, 226, 255, 14)),
                (0.54, (255, 255, 255, 0)),
                (1.0, (130, 198, 255, 22)),
            ],
        )
    else:
        sheen_grad = _apply_vertical_gradient(
            lens_w,
            lens_h,
            [
                (0.0, (255, 255, 255, 108)),
                (0.44, (255, 255, 255, 18)),
                (0.56, (255, 255, 255, 0)),
                (1.0, (180, 218, 250, 28)),
            ],
        )
    sheen_grad.putalpha(ImageChops.darker(sheen_grad.getchannel("A"), lens_mask))
    img.alpha_composite(sheen_grad, dest=(int(round(lens_x1)), int(round(lens_y1))))

    # 4. 右侧微缩刻度轨
    ticks = compute_wheel_ticks(pos, len(items), box_w=w, viewport_h=body_h)
    td = ImageDraw.Draw(img, "RGBA")
    acc_rgb = hex_to_rgb(spec.accent_color, "#c6502f")
    mut_rgb = hex_to_rgb(spec.muted_color, "#8b8373")
    for tk in ticks:
        x1, y1, x2, y2 = (v * sc for v in tk["bar_rect"])
        col = _rgba_tup(acc_rgb, 248) if tk["active"] else _rgba_tup(mut_rgb, 112)
        td.rounded_rectangle([x1, y1, x2, y2], radius=max(1.0, 1.5 * sc), fill=col)

    return img


# ===========================================================================
# 2. 扇形收纳盒（fan）：7 条共享扇骨无缝连体 3D 折扇模型 + 状态机
# ===========================================================================


@dataclass
class FanBoxState:
    """单个扇形收纳盒的滚轮翻页与 7 扇骨连体阻尼抬升状态机。"""

    offset: int = 0
    hover_leaf: int = -1
    edges_cur: list[float] = field(default_factory=lambda: [0.0] * (FAN_LEAF_COUNT + 1))
    edges_tgt: list[float] = field(default_factory=lambda: [0.0] * (FAN_LEAF_COUNT + 1))
    leaf_active_cur: list[float] = field(default_factory=lambda: [0.0] * FAN_LEAF_COUNT)
    leaf_active_tgt: list[float] = field(default_factory=lambda: [0.0] * FAN_LEAF_COUNT)

    def set_hover_leaf(self, leaf_idx: int) -> bool:
        """设置悬停主扇叶：k 与 k+1 扇骨同步抬升，左右邻叶自然靠拢上扬。"""
        idx = int(leaf_idx) if (0 <= int(leaf_idx) < FAN_LEAF_COUNT) else -1
        changed = idx != self.hover_leaf
        self.hover_leaf = idx
        for m in range(FAN_LEAF_COUNT + 1):
            self.edges_tgt[m] = 1.0 if (idx >= 0 and m in (idx, idx + 1)) else 0.0
        for k in range(FAN_LEAF_COUNT):
            self.leaf_active_tgt[k] = 1.0 if k == idx else 0.0
        return changed

    def is_animating(self) -> bool:
        for c, t in zip(self.edges_cur, self.edges_tgt):
            if abs(c - t) > 0.004:
                return True
        for c, t in zip(self.leaf_active_cur, self.leaf_active_tgt):
            if abs(c - t) > 0.004:
                return True
        return False

    def is_elevated(self) -> bool:
        return self.hover_leaf >= 0 or any(v > 0.004 for v in self.edges_cur)

    def tick(self, dt: float) -> bool:
        step_dt = min(0.05, max(0.004, float(dt)))
        alpha = 1.0 - math.exp(-15.0 * step_dt)
        moving = False
        for m in range(FAN_LEAF_COUNT + 1):
            diff = self.edges_tgt[m] - self.edges_cur[m]
            if abs(diff) > 0.004:
                self.edges_cur[m] += diff * alpha
                moving = True
            else:
                self.edges_cur[m] = self.edges_tgt[m]
        for k in range(FAN_LEAF_COUNT):
            diff = self.leaf_active_tgt[k] - self.leaf_active_cur[k]
            if abs(diff) > 0.004:
                self.leaf_active_cur[k] += diff * alpha
                moving = True
            else:
                self.leaf_active_cur[k] = self.leaf_active_tgt[k]
        return moving

    def step_page(self, delta_steps: int, count: int) -> None:
        if count <= FAN_LEAF_COUNT:
            self.offset = 0
            return
        self.offset = (self.offset + int(delta_steps)) % int(count)

    def visible_indices(self, count: int) -> list[int | None]:
        """返回 6 片扇叶各自映射到的应用列表索引（不足 6 项时对应叶为 None）。"""
        n = max(0, int(count))
        if n == 0:
            return [None] * FAN_LEAF_COUNT
        base = self.offset % n if n > FAN_LEAF_COUNT else 0
        out: list[int | None] = []
        for k in range(FAN_LEAF_COUNT):
            if n <= FAN_LEAF_COUNT:
                out.append(k if k < n else None)
            else:
                out.append((base + k) % n)
        return out


def fan_polar(r: float, deg: float, *, cx: float = FAN_CX, cy: float = FAN_CY) -> tuple[float, float]:
    rad = math.radians(deg)
    return (cx + float(r) * math.cos(rad), cy + float(r) * math.sin(rad))


def project_fan_point(r: float, deg: float, h: float) -> tuple[float, float, float]:
    """折扇共享曲面 3D 透视投影：任意公共扇骨角上相邻扇叶取相同高度 h 即保证 0px 接缝。"""
    rad = math.radians(deg)
    px = FAN_CX + float(r) * math.cos(rad)
    py = FAN_CY + float(r) * math.sin(rad)
    hh = max(0.0, float(h))
    x3 = px + math.cos(rad) * 11.5 * hh
    y3 = py + math.sin(rad) * 11.5 * hh - 6.5 * hh
    z3 = 36.0 * hh
    sc = FAN_FOCAL / max(180.0, FAN_FOCAL - z3)
    return (
        FAN_CAM_X + (x3 - FAN_CAM_X) * sc,
        FAN_CAM_Y + (y3 - FAN_CAM_Y) * sc,
        sc,
    )


def build_seamless_sector_polygon(
    a0: float,
    a1: float,
    h0: float,
    h1: float,
    *,
    r_in: float = FAN_R_IN + 1.5,
    r_out: float = FAN_R_OUT - 1.5,
    segs: int = 12,
    scale: float = 1.0,
) -> list[tuple[float, float]]:
    """按两端扇骨实时高度 h0/h1 生成闭合的无缝扇叶多边形顶点（已乘 scale）。"""
    sc = float(scale)
    pts: list[tuple[float, float]] = []
    for i in range(segs + 1):
        s = i / float(segs)
        deg = a0 + (a1 - a0) * s
        h = h0 * (1.0 - s) + h1 * s
        px, py, _ = project_fan_point(r_out, deg, h)
        pts.append((px * sc, py * sc))
    for i in range(segs, -1, -1):
        s = i / float(segs)
        deg = a0 + (a1 - a0) * s
        h = h0 * (1.0 - s) + h1 * s
        px, py, _ = project_fan_point(r_in, deg, h)
        pts.append((px * sc, py * sc))
    return pts


def build_seamless_arc_polyline(
    r: float,
    a_start: float,
    a_end: float,
    a0: float,
    a1: float,
    h0: float,
    h1: float,
    *,
    segs: int = 10,
    scale: float = 1.0,
) -> list[tuple[float, float]]:
    sc = float(scale)
    span = max(0.001, float(a1) - float(a0))
    pts: list[tuple[float, float]] = []
    for i in range(segs + 1):
        deg = a_start + (a_end - a_start) * i / float(segs)
        s = (deg - a0) / span
        h = h0 * (1.0 - s) + h1 * s
        px, py, _ = project_fan_point(r, deg, h)
        pts.append((px * sc, py * sc))
    return pts


def build_seamless_edge_segment(
    deg: float,
    h: float,
    *,
    r_in: float = FAN_R_IN + 1.5,
    r_out: float = FAN_R_OUT - 1.5,
    scale: float = 1.0,
) -> tuple[tuple[float, float], tuple[float, float]]:
    sc = float(scale)
    p0x, p0y, _ = project_fan_point(r_in, deg, h)
    p1x, p1y, _ = project_fan_point(r_out, deg, h)
    return ((p0x * sc, p0y * sc), (p1x * sc, p1y * sc))


def fan_hit_test(
    local_x: float,
    local_y: float,
    *,
    collapsed: bool = False,
    pad: float = 0.0,
) -> dict[str, Any] | None:
    """折扇静止透明热区命中测试：弧外返回 None 以支持 Win32 桌面穿透。"""
    p = max(0.0, float(pad))
    if collapsed:
        if -p <= local_x <= FAN_COLLAPSED_W + p and -p <= local_y <= FAN_COLLAPSED_H + p:
            return {"zone": "collapsed", "leaf_idx": -1}
        return None

    dx = float(local_x) - FAN_CX
    dy = float(local_y) - FAN_CY
    r = math.hypot(dx, dy)
    if r < (FAN_R_IN - 4.0 - p) or r > (FAN_R_OUT + 4.0 + p):
        return None
    deg = math.degrees(math.atan2(dy, dx))
    if deg < (FAN_START_DEG - 1.5 - p * 0.35) or deg > (FAN_START_DEG + FAN_TOTAL_SPAN + 1.5 + p * 0.35):
        return None

    k = max(0, min(FAN_LEAF_COUNT - 1, int((deg - FAN_START_DEG) / FAN_STEP_DEG)))
    a_mid = FAN_EDGE_DEGS[k] + FAN_STEP_DEG * 0.5
    ic_x, ic_y = fan_polar(FAN_R_ICON, a_mid)
    zone = "leaf_icon" if math.hypot(float(local_x) - ic_x, float(local_y) - ic_y) <= 28.0 else "leaf_edge"
    return {"zone": zone, "leaf_idx": k}


def sample_fan_perimeter(
    bx: float,
    by: float,
    *,
    scale: float = 1.0,
    outset: float = 1.0,
    step_px: float = 10.0,
    collapsed: bool = False,
) -> list[tuple[float, float]]:
    """采样折扇闭合周界点集（供收纳盒径向流光边框贴合折扇外弧流动）。"""
    sc = float(scale)
    if collapsed:
        from box_flow_glow import sample_rounded_rect_perimeter
        return sample_rounded_rect_perimeter(
            bx,
            by,
            FAN_COLLAPSED_W * sc,
            FAN_COLLAPSED_H * sc,
            (FAN_COLLAPSED_H * 0.5) * sc,
            step_px=step_px,
            outset=outset,
        )

    cx = float(bx) + FAN_CX * sc
    cy = float(by) + FAN_CY * sc
    r_in = max(12.0, (FAN_R_IN - 2.0) * sc - float(outset))
    r_out = (FAN_R_OUT + 2.0) * sc + float(outset)
    a0 = FAN_START_DEG - 0.6
    a1 = FAN_START_DEG + FAN_TOTAL_SPAN + 0.6
    step = max(3.0, float(step_px))
    pts: list[tuple[float, float]] = []

    arc_out_len = max(10.0, r_out * math.radians(a1 - a0))
    n_out = max(12, int(round(arc_out_len / step)))
    for i in range(n_out + 1):
        ang = math.radians(a0 + (a1 - a0) * i / float(n_out))
        pts.append((cx + r_out * math.cos(ang), cy + r_out * math.sin(ang)))

    side_n = max(4, int(round((r_out - r_in) / step)))
    ang_end = math.radians(a1)
    for i in range(1, side_n + 1):
        rr = r_out + (r_in - r_out) * i / float(side_n)
        pts.append((cx + rr * math.cos(ang_end), cy + rr * math.sin(ang_end)))

    arc_in_len = max(8.0, r_in * math.radians(a1 - a0))
    n_in = max(8, int(round(arc_in_len / step)))
    for i in range(1, n_in + 1):
        ang = math.radians(a1 + (a0 - a1) * i / float(n_in))
        pts.append((cx + r_in * math.cos(ang), cy + r_in * math.sin(ang)))

    ang_start = math.radians(a0)
    for i in range(1, side_n):
        rr = r_in + (r_out - r_in) * i / float(side_n)
        pts.append((cx + rr * math.cos(ang_start), cy + rr * math.sin(ang_start)))

    return pts


def _resolve_fan_palette(spec: Any) -> dict[str, Any]:
    """根据当前收纳盒样式（暖宣纸/雅青瓷/素霜白/墨青雾/液体玻璃）生成折扇配色。"""
    is_glass = bool(getattr(spec, "is_liquid_glass", False))
    dark_mode = _is_dark_surface(spec)
    op_pct = max(10, min(100, int(getattr(spec, "opacity_percent", 100))))
    op_ratio = op_pct / 100.0
    accent_rgb = hex_to_rgb(getattr(spec, "accent_color", "#c6502f"), "#c6502f")
    fill_rgb = hex_to_rgb(getattr(spec, "fill_bg", "#fffdf8"), "#fffdf8")
    border_rgb = hex_to_rgb(getattr(spec, "border_color", "#d7ccb8"), "#d7ccb8")

    if is_glass:
        base_a = max(110, min(228, int(round(196 * max(0.55, op_ratio)))))
        return {
            "is_glass": True,
            "dark_mode": True,
            "tray_fill": (12, 24, 54, max(120, int(round(190 * max(0.55, op_ratio))))),
            "tray_border": _rgba_tup(_mix_rgb(border_rgb, (174, 216, 255), 0.45), 148),
            "base_shadow": (2, 8, 24, 128),
            "leaf_rest": _rgba_tup(_mix_rgb(fill_rgb, (38, 68, 122), 0.72), base_a),
            "leaf_rest_stroke": (176, 218, 255, 108),
            "leaf_lift_start": _rgba_tup(_mix_rgb(accent_rgb, (150, 210, 255), 0.55), min(245, base_a + 32)),
            "leaf_lift_end": _rgba_tup(_mix_rgb(fill_rgb, (42, 78, 146), 0.75), min(248, base_a + 38)),
            "leaf_slope_far": _rgba_tup(_mix_rgb(fill_rgb, (42, 72, 130), 0.72), base_a),
            "leaf_slope_near": _rgba_tup(_mix_rgb(accent_rgb, (124, 192, 255), 0.52), min(242, base_a + 24)),
            "accent_rgb": accent_rgb,
            "rib_rest": (188, 224, 255, 118),
            "ridge_glow": (216, 242, 255, 228),
            "shadow_deep": (1, 6, 22, 168),
            "shadow_soft": (4, 17, 46, 112),
            "text_color": getattr(spec, "text_color", "#f6f9ff"),
            "text_shadow": getattr(spec, "text_shadow_color", None),
        }

    if dark_mode:
        tray_rgb = _mix_rgb(fill_rgb, (18, 24, 34), 0.35)
        leaf_a = max(140, min(252, int(round(244 * max(0.55, op_ratio)))))
        return {
            "is_glass": False,
            "dark_mode": True,
            "tray_fill": _rgba_tup(tray_rgb, leaf_a),
            "tray_border": _rgba_tup(border_rgb, 210),
            "base_shadow": (10, 14, 22, 105),
            "leaf_rest": _rgba_tup(fill_rgb, leaf_a),
            "leaf_rest_stroke": _rgba_tup(border_rgb, 215),
            "leaf_lift_start": _rgba_tup(_mix_rgb(fill_rgb, (255, 255, 255), 0.24), 252),
            "leaf_lift_end": _rgba_tup(_mix_rgb(fill_rgb, accent_rgb, 0.14), 250),
            "leaf_slope_far": _rgba_tup(fill_rgb, leaf_a),
            "leaf_slope_near": _rgba_tup(_mix_rgb(fill_rgb, (255, 255, 255), 0.18), 248),
            "accent_rgb": accent_rgb,
            "rib_rest": _rgba_tup(border_rgb, 185),
            "ridge_glow": (240, 246, 255, 220),
            "shadow_deep": (8, 12, 20, 130),
            "shadow_soft": (14, 20, 32, 80),
            "text_color": getattr(spec, "text_color", "#f6f2e9"),
            "text_shadow": getattr(spec, "text_shadow_color", None),
        }

    leaf_a = max(145, min(255, int(round(252 * max(0.58, op_ratio)))))
    tray_rgb = _mix_rgb(fill_rgb, border_rgb, 0.42)
    lift_end_rgb = _mix_rgb(fill_rgb, accent_rgb, 0.08)
    slope_near_rgb = _mix_rgb(fill_rgb, (255, 255, 255), 0.85)
    return {
        "is_glass": False,
        "dark_mode": False,
        "tray_fill": _rgba_tup(tray_rgb, leaf_a),
        "tray_border": _rgba_tup(border_rgb, 225),
        "base_shadow": (46, 36, 22, 54),
        "leaf_rest": _rgba_tup(fill_rgb, leaf_a),
        "leaf_rest_stroke": _rgba_tup(border_rgb, 215),
        "leaf_lift_start": (255, 255, 255, min(255, leaf_a + 6)),
        "leaf_lift_end": _rgba_tup(lift_end_rgb, min(255, leaf_a + 4)),
        "leaf_slope_far": _rgba_tup(fill_rgb, leaf_a),
        "leaf_slope_near": _rgba_tup(slope_near_rgb, min(255, leaf_a + 4)),
        "accent_rgb": accent_rgb,
        "rib_rest": _rgba_tup(_mix_rgb(border_rgb, fill_rgb, 0.25), 192),
        "ridge_glow": (255, 255, 255, 240),
        "shadow_deep": (34, 25, 14, 92),
        "shadow_soft": (43, 32, 18, 56),
        "text_color": getattr(spec, "text_color", "#27261f"),
        "text_shadow": getattr(spec, "text_shadow_color", None),
    }


def _get_fan_base_tray_pil(pw: int, ph: int, scale: float, fpal: dict[str, Any], hot: bool) -> Image.Image:
    """生成或命中缓存折扇弧形底座托盘（含凹槽柔和底投影与内外弧边线，绝无方形外框）。"""
    key = (
        pw,
        ph,
        round(scale, 2),
        fpal["tray_fill"],
        fpal["tray_border"],
        fpal["accent_rgb"],
        bool(hot),
    )
    cached = _FAN_BASE_CACHE.get(key)
    if cached is not None:
        _FAN_BASE_CACHE.move_to_end(key)
        return cached

    sc = float(scale)
    a0 = FAN_START_DEG - 0.6
    a1 = FAN_START_DEG + FAN_TOTAL_SPAN + 0.6
    segs = 28
    tray_poly: list[tuple[float, float]] = []
    for i in range(segs + 1):
        px, py = fan_polar(FAN_R_OUT + 2.0, a0 + (a1 - a0) * i / float(segs))
        tray_poly.append((px * sc, py * sc))
    for i in range(segs, -1, -1):
        px, py = fan_polar(FAN_R_IN - 2.0, a0 + (a1 - a0) * i / float(segs))
        tray_poly.append((px * sc, py * sc))

    # 2x 超采样绘制底座阴影与光滑弧形底座
    ss = 2
    big = Image.new("RGBA", (pw * ss, ph * ss), (0, 0, 0, 0))
    sh = Image.new("RGBA", (pw * ss, ph * ss), (0, 0, 0, 0))
    sh_d = ImageDraw.Draw(sh, "RGBA")
    sh_d.polygon([(x * ss, (y + 6.5 * sc) * ss) for x, y in tray_poly], fill=fpal["base_shadow"])
    sh = sh.filter(ImageFilter.GaussianBlur(radius=max(2.0, 6.5 * sc * ss)))
    big.alpha_composite(sh)

    td = ImageDraw.Draw(big, "RGBA")
    pts2 = [(x * ss, y * ss) for x, y in tray_poly]
    td.polygon(pts2, fill=fpal["tray_fill"])
    border_col = _rgba_tup(fpal["accent_rgb"], 235) if hot else fpal["tray_border"]
    td.line([*pts2, pts2[0]], fill=border_col, width=max(2, int(round(1.6 * sc * ss))), joint="curve")

    # 内弧凹槽强调细线
    in_pts: list[tuple[float, float]] = []
    for i in range(segs + 1):
        px, py = fan_polar(FAN_R_IN - 1.0, (FAN_START_DEG + 1.0) + (FAN_TOTAL_SPAN - 2.0) * i / float(segs))
        in_pts.append((px * sc * ss, py * sc * ss))
    td.line(in_pts, fill=_rgba_tup(fpal["accent_rgb"], 96), width=max(2, int(round(1.4 * sc * ss))), joint="curve")

    base_img = big.resize((pw, ph), _RESAMPLE_LANCZOS)
    _FAN_BASE_CACHE[key] = base_img
    while len(_FAN_BASE_CACHE) > 24:
        _FAN_BASE_CACHE.popitem(last=False)
    return base_img


def _composite_sector_gradient(
    canvas: Image.Image,
    poly: Sequence[tuple[float, float]],
    col_start: tuple[int, int, int, int],
    col_end: tuple[int, int, int, int],
    *,
    vertical: bool = False,
    p_start: tuple[float, float] = (0.0, 0.0),
    p_end: tuple[float, float] = (1.0, 1.0),
) -> None:
    """在多边形区域内快速填充线性受光渐变（用于主叶顶面提亮与邻叶斜坡受光）。"""
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    x1 = max(0, int(math.floor(min(xs))) - 1)
    y1 = max(0, int(math.floor(min(ys))) - 1)
    x2 = min(canvas.width, int(math.ceil(max(xs))) + 2)
    y2 = min(canvas.height, int(math.ceil(max(ys))) + 2)
    bw, bh = x2 - x1, y2 - y1
    if bw <= 1 or bh <= 1:
        return

    # 2x 超采样多边形掩模消除斜边锯齿
    mask_big = Image.new("L", (bw * 2, bh * 2), 0)
    md = ImageDraw.Draw(mask_big)
    md.polygon([((px - x1) * 2.0, (py - y1) * 2.0) for px, py in poly], fill=255)
    mask = mask_big.resize((bw, bh), _RESAMPLE_LANCZOS)

    if vertical:
        grad = _apply_vertical_gradient(bw, bh, [(0.0, col_start), (1.0, col_end)])
    else:
        # 水平/斜向坡度受光近似：沿局部方向在 16x16 低频带生成平滑渐变并双线性放大
        dx = p_end[0] - p_start[0]
        dy = p_end[1] - p_start[1]
        len2 = max(1.0, dx * dx + dy * dy)
        g_small = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        gpx = g_small.load()
        for gy in range(16):
            wy = y1 + (gy + 0.5) * bh / 16.0
            for gx in range(16):
                wx = x1 + (gx + 0.5) * bw / 16.0
                t = ((wx - p_start[0]) * dx + (wy - p_start[1]) * dy) / len2
                t = max(0.0, min(1.0, t))
                col = tuple(int(round(col_start[c] + (col_end[c] - col_start[c]) * t)) for c in range(4))
                gpx[gx, gy] = col  # type: ignore[index]
        grad = g_small.resize((bw, bh), _RESAMPLE_LANCZOS)

    grad.putalpha(ImageChops.darker(grad.getchannel("A"), mask))
    canvas.alpha_composite(grad, dest=(x1, y1))


def _draw_fan_leaf_shadow(
    canvas: Image.Image,
    poly: Sequence[tuple[float, float]],
    specs: Sequence[tuple[float, float, float, tuple[int, int, int, int]]],
    scale: float,
) -> None:
    """仅围绕当前活跃扇叶局部包围盒生成双层/斜向高斯阴影，兼顾立体纵深与 60fps 速度。"""
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    sc = float(scale)
    pad = max(16, int(round(30 * sc)))
    x1 = max(0, int(math.floor(min(xs))) - pad)
    y1 = max(0, int(math.floor(min(ys))) - pad)
    x2 = min(canvas.width, int(math.ceil(max(xs))) + pad)
    y2 = min(canvas.height, int(math.ceil(max(ys))) + pad)
    bw, bh = x2 - x1, y2 - y1
    if bw <= 4 or bh <= 4:
        return
    for dx, dy, blur, col in specs:
        layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer, "RGBA")
        ld.polygon([(px - x1 + dx * sc, py - y1 + dy * sc) for px, py in poly], fill=col)
        layer = layer.filter(ImageFilter.GaussianBlur(radius=max(1.0, blur * sc)))
        canvas.alpha_composite(layer, dest=(x1, y1))


def _draw_leaf_content(
    canvas: Image.Image,
    app: Any,
    item: Any | None,
    k: int,
    h0: float,
    h1: float,
    cur_active: float,
    fpal: dict[str, Any],
    scale: float,
    *,
    is_dimmed: bool = False,
) -> None:
    """绘制扇叶内的 44x44 大图标（顺邻叶斜坡微倾斜）与主叶外弧渐显应用名。"""
    if item is None:
        return
    sc = float(scale)
    a0 = FAN_EDGE_DEGS[k]
    a1 = FAN_EDGE_DEGS[k + 1]
    a_mid = (a0 + a1) * 0.5
    h_mid = (h0 + h1) * 0.5
    diff = h1 - h0

    ix, iy, isc = project_fan_point(FAN_R_ICON, a_mid, h_mid)
    icon_sz = max(16, int(round(44.0 * isc * sc)))
    icon_img = make_item_icon_pil(app, item, icon_sz)
    if is_dimmed:
        icon_img = _scale_rgba_alpha(icon_img, 0.72)

    slope_deg = -diff * 6.0
    if abs(slope_deg) > 0.2:
        # Pillow rotate 为逆时针正角，与 SVG 顺时针正角相反，故取负号保证顺坡方向一致
        icon_img = icon_img.rotate(-slope_deg, resample=_RESAMPLE_BICUBIC, expand=True)

    iw, ih = icon_img.size
    dx = int(round(ix * sc - iw * 0.5))
    dy = int(round(iy * sc - ih * 0.5))
    if 0 <= dx + iw and dx < canvas.width and 0 <= dy + ih and dy < canvas.height:
        canvas.alpha_composite(icon_img, dest=(dx, dy))

    label_alpha = max(0.0, min(1.0, (cur_active - 0.18) / 0.82))
    if label_alpha > 0.04:
        lx, ly, _ = project_fan_point(FAN_R_LABEL, a_mid, h_mid)
        d = ImageDraw.Draw(canvas, "RGBA")
        font = load_pil_font("sans", int(round(12 * sc)), bold=True)
        txt = ellipsize_pil(d, str(getattr(item, "title", "") or ""), font, 72.0 * sc)
        _draw_pil_text(
            d,
            lx * sc,
            ly * sc,
            txt,
            font,
            fpal["text_color"],
            shadow=fpal["text_shadow"],
            anchor="mm",
            shadow_dy=sc,
            alpha=int(round(255 * label_alpha)),
        )


def render_fan_box_pil(
    app: Any,
    box: dict[str, Any],
    items: Sequence[Any],
    fan_state: FanBoxState,
    spec: Any,
    *,
    scale: float = 1.0,
    hot: bool = False,
) -> Image.Image:
    """离屏合成 32-bit 折扇收纳盒（折叠圆胶囊 / 展开 6 叶无割裂连体 3D 折扇）。"""
    sc = max(0.25, min(6.0, float(scale)))
    fpal = _resolve_fan_palette(spec)

    if box.get("collapsed"):
        cw = max(80, int(round(FAN_COLLAPSED_W * sc)))
        ch = max(28, int(round(FAN_COLLAPSED_H * sc)))
        img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        d = ImageDraw.Draw(img, "RGBA")
        rad = (ch - 6 * sc) * 0.5
        pill_edge = _rgba_tup(fpal["accent_rgb"], 230) if hot else fpal["tray_border"]
        d.rounded_rectangle(
            [2 * sc, 2 * sc, cw - 2 * sc, ch - 3 * sc],
            radius=rad,
            fill=fpal["leaf_rest"],
            outline=pill_edge,
            width=max(1, int(round(1.5 * sc))),
        )
        badge_rgb = hex_to_rgb(getattr(spec, "badge_tone", "#c6502f"), "#c6502f")
        d.ellipse([9 * sc, 9 * sc, 37 * sc, 37 * sc], fill=_rgba_tup(badge_rgb, 248))
        b_txt = f"{box.get('index_num', 1):02d}"
        f_idx = load_pil_font("num", int(round(11 * sc)), bold=True)
        _draw_pil_text(d, 23 * sc, 23 * sc, b_txt, f_idx, getattr(spec, "badge_fg", "#fff8eb"), anchor="mm")

        f_name = load_pil_font("serif", int(round(15 * sc)), bold=False)
        title = ellipsize_pil(d, str(box.get("name", "收纳盒")), f_name, cw - 110 * sc)
        _draw_pil_text(d, 46 * sc, 24 * sc, title, f_name, fpal["text_color"], shadow=fpal["text_shadow"], anchor="lm", shadow_dy=sc)

        cnt = f"{len(items)} 项"
        f_cnt = load_pil_font("sans", int(round(10 * sc)))
        _draw_pil_text(d, cw - 26 * sc, 24 * sc, cnt, f_cnt, getattr(spec, "subtext_color", fpal["text_color"]), anchor="rm")
        # 展开小箭头
        ax, ay = cw - 14 * sc, 24 * sc
        d.line(
            [(ax - 2.5 * sc, ay - 4 * sc), (ax + 2.5 * sc, ay), (ax - 2.5 * sc, ay + 4 * sc)],
            fill=_hex_rgba(getattr(spec, "muted_color", "#8b8373"), 225),
            width=max(1, int(round(1.6 * sc))),
            joint="curve",
        )
        return img

    pw = max(64, int(round(FAN_BOX_W * sc)))
    ph = max(40, int(round(FAN_BOX_H * sc)))
    img = _get_fan_base_tray_pil(pw, ph, sc, fpal, hot).copy()

    active_idx = fan_state.hover_leaf
    has_active = active_idx >= 0 or fan_state.is_elevated()
    vis_indices = fan_state.visible_indices(len(items))

    # 分类收集叠序层：底座静息扇叶 -> 5 条动态折痕 -> 邻近斜坡扇叶 -> 主抬起扇叶
    rest_indices: list[int] = []
    neighbor_indices: list[int] = []
    lifted_indices: list[int] = []
    for k in range(FAN_LEAF_COUNT):
        if active_idx >= 0 and k == active_idx:
            lifted_indices.append(k)
        elif active_idx >= 0 and k in (active_idx - 1, active_idx + 1):
            neighbor_indices.append(k)
        else:
            rest_indices.append(k)

    # 层 1：底层静息扇叶
    ld_rest = ImageDraw.Draw(img, "RGBA")
    for k in rest_indices:
        a0, a1 = FAN_EDGE_DEGS[k], FAN_EDGE_DEGS[k + 1]
        h0, h1 = fan_state.edges_cur[k], fan_state.edges_cur[k + 1]
        poly = build_seamless_sector_polygon(a0, a1, h0, h1, scale=sc)
        fill_col = fpal["leaf_rest"]
        if has_active:
            fill_col = (fill_col[0], fill_col[1], fill_col[2], int(round(fill_col[3] * 0.84)))
        ld_rest.polygon(poly, fill=fill_col)
        ld_rest.line([*poly, poly[0]], fill=fpal["leaf_rest_stroke"], width=max(1, int(round(sc))), joint="curve")
        it_idx = vis_indices[k]
        it_obj = items[it_idx] if it_idx is not None else None
        _draw_leaf_content(img, app, it_obj, k, h0, h1, fan_state.leaf_active_cur[k], fpal, sc, is_dimmed=has_active)

    # 层 2：5 条共享扇骨动态折痕线
    rd = ImageDraw.Draw(img, "RGBA")
    for m in range(1, FAN_LEAF_COUNT):
        h = fan_state.edges_cur[m]
        p0, p1 = build_seamless_edge_segment(FAN_EDGE_DEGS[m], h, scale=sc)
        rib_col = _rgba_tup(fpal["accent_rgb"], 156) if h > 0.1 else fpal["rib_rest"]
        rd.line([p0, p1], fill=rib_col, width=max(1, int(round(1.1 * sc))))

    # 层 3：左右相邻斜坡扇叶（斜向投影 + 沿坡受光渐变 + 折痕高光亮线 + 顺坡倾斜图标）
    r_mid = (FAN_R_IN + FAN_R_OUT) * 0.5
    for k in neighbor_indices:
        a0, a1 = FAN_EDGE_DEGS[k], FAN_EDGE_DEGS[k + 1]
        h0, h1 = fan_state.edges_cur[k], fan_state.edges_cur[k + 1]
        poly = build_seamless_sector_polygon(a0, a1, h0, h1, scale=sc)
        tilt_right = (k < active_idx)
        dx_dir = 4.0 if tilt_right else -4.0
        _draw_fan_leaf_shadow(
            img,
            poly,
            [
                (dx_dir, 9.0, 5.5, fpal["shadow_deep"]),
                (dx_dir * 0.5, 3.0, 2.2, fpal["shadow_soft"]),
            ],
            sc,
        )
        p0x, p0y = fan_polar(r_mid, a0 if tilt_right else a1)
        p1x, p1y = fan_polar(r_mid, a1 if tilt_right else a0)
        _composite_sector_gradient(
            img,
            poly,
            fpal["leaf_slope_far"],
            fpal["leaf_slope_near"],
            vertical=False,
            p_start=(p0x * sc, p0y * sc),
            p_end=(p1x * sc, p1y * sc),
        )
        nd = ImageDraw.Draw(img, "RGBA")
        nd.line([*poly, poly[0]], fill=_rgba_tup(fpal["accent_rgb"], 190), width=max(1, int(round(1.2 * sc))), joint="curve")
        diff = h1 - h0
        if abs(diff) > 0.02:
            ridge_deg = a1 if diff > 0 else a0
            ridge_h = h1 if diff > 0 else h0
            rp0, rp1 = build_seamless_edge_segment(ridge_deg, ridge_h, scale=sc)
            op = min(1.0, abs(diff))
            rcol = fpal["ridge_glow"]
            nd.line([rp0, rp1], fill=(rcol[0], rcol[1], rcol[2], int(round(rcol[3] * op))), width=max(1, int(round(2.0 * sc))))
        it_idx = vis_indices[k]
        it_obj = items[it_idx] if it_idx is not None else None
        _draw_leaf_content(img, app, it_obj, k, h0, h1, fan_state.leaf_active_cur[k], fpal, sc)

    # 层 4：顶层主抬起扇叶（双层立体大投影 + 顶面提亮渐变 + 强调外框 + 顶弧高光棱线 + 渐显外弧短名）
    for k in lifted_indices:
        a0, a1 = FAN_EDGE_DEGS[k], FAN_EDGE_DEGS[k + 1]
        h0, h1 = fan_state.edges_cur[k], fan_state.edges_cur[k + 1]
        poly = build_seamless_sector_polygon(a0, a1, h0, h1, scale=sc)
        _draw_fan_leaf_shadow(
            img,
            poly,
            [
                (0.0, 15.0, 9.5, fpal["shadow_deep"]),
                (0.0, 5.0, 3.5, fpal["shadow_soft"]),
            ],
            sc,
        )
        _composite_sector_gradient(
            img,
            poly,
            fpal["leaf_lift_start"],
            fpal["leaf_lift_end"],
            vertical=True,
        )
        ld = ImageDraw.Draw(img, "RGBA")
        ld.line([*poly, poly[0]], fill=_rgba_tup(fpal["accent_rgb"], 242), width=max(1, int(round(1.8 * sc))), joint="curve")
        cur_act = fan_state.leaf_active_cur[k]
        if cur_act > 0.02:
            arc_pts = build_seamless_arc_polyline(FAN_R_OUT - 3.0, a0 + 0.6, a1 - 0.6, a0, a1, h0, h1, scale=sc)
            rcol = fpal["ridge_glow"]
            ld.line(arc_pts, fill=(rcol[0], rcol[1], rcol[2], int(round(rcol[3] * cur_act))), width=max(1, int(round(2.0 * sc))), joint="curve")
        it_idx = vis_indices[k]
        it_obj = items[it_idx] if it_idx is not None else None
        _draw_leaf_content(img, app, it_obj, k, h0, h1, cur_act, fpal, sc)

    if not items:
        ed = ImageDraw.Draw(img, "RGBA")
        f_tip = load_pil_font("sans", int(round(12 * sc)))
        _draw_pil_text(
            ed,
            FAN_CX * sc,
            (FAN_CY - 122.0) * sc,
            "把桌面图标拖到这里",
            f_tip,
            getattr(spec, "subtext_color", fpal["text_color"]),
            shadow=fpal["text_shadow"],
            anchor="mm",
            shadow_dy=sc,
        )

    return img


__all__ = [
    "BOX_STYLES",
    "FAN_BOX_H",
    "FAN_BOX_W",
    "FAN_CAM_X",
    "FAN_CAM_Y",
    "FAN_COLLAPSED_H",
    "FAN_COLLAPSED_W",
    "FAN_CX",
    "FAN_CY",
    "FAN_EDGE_DEGS",
    "FAN_FOCAL",
    "FAN_LEAF_COUNT",
    "FAN_R_ICON",
    "FAN_R_IN",
    "FAN_R_LABEL",
    "FAN_R_OUT",
    "FAN_START_DEG",
    "FAN_STEP_DEG",
    "FAN_TOTAL_SPAN",
    "WHEEL_BOX_H",
    "WHEEL_BOX_W",
    "WHEEL_EMPTY_H",
    "WHEEL_HEADER_H",
    "WHEEL_LENS_H",
    "WHEEL_PAD_X",
    "WHEEL_RAIL_W",
    "WHEEL_VIEWPORT_H",
    "WHEEL_VIEW_W",
    "WHEEL_VIEW_X",
    "WHEEL_VIEW_Y",
    "FanBoxState",
    "WheelBoxState",
    "build_seamless_arc_polyline",
    "build_seamless_edge_segment",
    "build_seamless_sector_polygon",
    "compute_wheel_slots",
    "compute_wheel_ticks",
    "ellipsize_pil",
    "fan_hit_test",
    "fan_polar",
    "load_pil_font",
    "make_item_icon_pil",
    "normalize_box_style",
    "project_fan_point",
    "render_fan_box_pil",
    "render_wheel_body_pil",
    "rgba_to_premul_bgra",
    "sample_fan_perimeter",
    "wheel_hit_test",
]
