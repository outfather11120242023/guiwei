# -*- coding: utf-8 -*-
"""归位 · 5 块 3D 内凹设置窗口 ↔ 桌面收纳盒无缝几何变形与散落/归位动效引擎。

严格遵循 3d.md 规范：
1. 5 块独立无缝拼接面板（2 个矩形 + 3 个梯形）直接点对点 lerp 变形；
2. 彻底禁止淡入淡出（Zero Opacity Fading），全程 100% 实心不透明，中点 eased >= 0.5 干脆切换内容；
3. 顶部 36px 标题栏仅在 eased in [0.78, 1.0] 内以底边为锚点做 scaleY 展开/收起；
4. 逐帧按瞬时像素面积 area = w * h 从小到大排序层级（大方块永远叠在小方块上方）。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Callable, Sequence


# 5 块面板标识与固定几何比例（完全对齐 3d.md）
BLOCK_KEYS: tuple[str, ...] = ("block_1", "block_2", "block_3", "block_4", "block_5")

SIDE_RATIO = 0.24
LEFT_WALL_RATIO = 0.145
TOP_WALL_RATIO = 0.11
BOT_WALL_RATIO = 0.115
DEFAULT_TITLEBAR_H = 36.0
DEFAULT_DESKTOP_RADIUS = 14.0
DEFAULT_DURATION_MS = 900.0

RECT_POLY: tuple[tuple[float, float], ...] = (
    (0.0, 0.0),
    (100.0, 0.0),
    (100.0, 100.0),
    (0.0, 100.0),
)

SETTINGS_POLYS: dict[str, tuple[tuple[float, float], ...]] = {
    "block_1": ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)),
    "block_2": ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)),
    "block_3": ((0.0, 0.0), (100.0, 11.0), (100.0, 88.5), (0.0, 100.0)),
    "block_4": ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (14.5, 100.0)),
    "block_5": ((14.5, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)),
}

# 视觉色板（与 3d.md 及主界面暖宣纸 + 朱砂体系严格一致）
CHROMA_KEY = "#010203"
INK = "#27261f"
INK2 = "#575247"
INK3 = "#665f52"
ACCENT = "#c6502f"
ACCENT_DARK = "#a44022"
WHITE_WARM = "#fff8ea"
LINE = "#e4dccb"
LINE2 = "#d2c6b0"

COLOR_BLOCK_1 = "#f7f3ea"
COLOR_BLOCK_2 = "#fdfbf7"
COLOR_BLOCK_3_START = "#d8ccb8"
COLOR_BLOCK_3_END = "#beb09b"
COLOR_BLOCK_4_START = "#ddd2c0"
COLOR_BLOCK_4_END = "#c7b9a4"
COLOR_BLOCK_5_START = "#fbf9f5"
COLOR_BLOCK_5_END = "#f3efe7"
COLOR_TITLEBAR = "#faf6ee"


def clamp01(val: float) -> float:
    v = float(val)
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return v


def lerp(a: float, b: float, t: float) -> float:
    return float(a) + (float(b) - float(a)) * float(t)


def ease_in_out_cubic(p: float) -> float:
    t = clamp01(p)
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def lerp_poly(
    poly_a: Sequence[tuple[float, float]],
    poly_b: Sequence[tuple[float, float]],
    t: float,
) -> tuple[tuple[float, float], ...]:
    return tuple(
        (lerp(pa[0], pb[0], t), lerp(pa[1], pb[1], t))
        for pa, pb in zip(poly_a, poly_b)
    )


def titlebar_scale_y(eased: float) -> float:
    """标题栏仅在 eased in [0.78, 1.0] 内以底边为锚点从 0 展开到 1（零 opacity）。"""
    e = float(eased)
    if e <= 0.78:
        return 0.0
    if e >= 1.0:
        return 1.0
    return clamp01((e - 0.78) / 0.22)


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    s = str(hx or "").strip().lstrip("#")
    if len(s) != 6:
        return (39, 38, 31)
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _blend_hex(c1: str, c2: str, t: float) -> str:
    k = clamp01(t)
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(round(r1 + (r2 - r1) * k))
    g = int(round(g1 + (g2 - g1) * k))
    b = int(round(b1 + (b2 - b1) * k))
    return f"#{r:02x}{g:02x}{b:02x}"


def compute_settings_block_rects(
    win_x: float,
    content_y: float,
    win_w: float,
    content_h: float,
) -> dict[str, tuple[float, float, float, float]]:
    """按 3d.md 几何比例精确计算设置态 5 块面板边界框 (x, y, w, h)。"""
    wx = float(win_x)
    cy = float(content_y)
    ww = max(160.0, float(win_w))
    ch = max(120.0, float(content_h))

    side_w = ww * SIDE_RATIO
    cav_x = wx + side_w
    cav_w = ww - side_w
    left_wall_w = cav_w * LEFT_WALL_RATIO
    top_wall_h = ch * TOP_WALL_RATIO
    bot_wall_h = ch * BOT_WALL_RATIO

    return {
        "block_1": (wx, cy, side_w, ch),
        "block_2": (cav_x + left_wall_w, cy + top_wall_h, cav_w - left_wall_w, ch - top_wall_h - bot_wall_h),
        "block_3": (cav_x, cy, left_wall_w, ch),
        "block_4": (cav_x, cy, cav_w, top_wall_h),
        "block_5": (cav_x, cy + ch - bot_wall_h, cav_w, bot_wall_h),
    }


def compute_fallback_desktop_rects(
    wx: float,
    wy: float,
    wp: float,
    hp: float,
    scale: float = 1.0,
) -> dict[str, tuple[float, float, float, float]]:
    """桌面收纳盒或自由图标不足时的工作区对称兜底坐标（像素坐标系）。"""
    sc = max(1.0, float(scale))
    pad = 24.0 * sc
    box_w = min(340.0 * sc, wp * 0.28)
    box_h = min(220.0 * sc, hp * 0.28)
    tile_w = 88.0 * sc
    tile_h = 94.0 * sc

    return {
        # 块 1 ↔ 左下角大收纳盒（待归位）
        "block_1": (wx + pad, wy + hp - box_h - pad, box_w, box_h),
        # 块 2 ↔ 左上角收纳盒（01）
        "block_2": (wx + pad, wy + pad, box_w, box_h),
        # 块 3 ↔ 右下角收纳盒（02）
        "block_3": (wx + wp - box_w - pad, wy + hp - box_h - pad, box_w, box_h),
        # 块 4 ↔ 中上独立图标块
        "block_4": (wx + wp * 0.56, wy + pad + 12.0 * sc, tile_w, tile_h),
        # 块 5 ↔ 右上独立图标块（「归」印附近）
        "block_5": (wx + wp - tile_w - pad, wy + pad + 12.0 * sc, tile_w, tile_h),
    }


def collect_desktop_block_specs(app: Any) -> tuple[dict[str, tuple[float, float, float, float]], dict[str, dict[str, Any]]]:
    """从 DesktopApp 实时采集 5 块桌面态物理像素矩形与展示元数据（不足时自动兜底）。"""
    wx = float(getattr(app, "wx", 0))
    wy = float(getattr(app, "wy", 0))
    wp = float(getattr(app, "Wp", 1280))
    hp = float(getattr(app, "Hp", 720))
    sc = max(1.0, float(getattr(app, "scale", 1.0)))

    rects = compute_fallback_desktop_rects(wx, wy, wp, hp, scale=sc)
    meta: dict[str, dict[str, Any]] = {
        "block_1": {"title": "待归位", "badge": "", "badge_color": ACCENT, "bg": "#f8f2e7", "kind": "box"},
        "block_2": {"title": "01 收纳盒", "badge": "01", "badge_color": "#4f6488", "bg": "#fffdf8", "kind": "box"},
        "block_3": {"title": "02 收纳盒", "badge": "02", "badge_color": "#4c7356", "bg": "#fffdf8", "kind": "box"},
        "block_4": {"title": "桌面图标", "badge": "", "badge_color": ACCENT, "bg": "#fffdf8", "kind": "tile"},
        "block_5": {"title": "归", "badge": "归", "badge_color": ACCENT_DARK, "bg": "#fffdf8", "kind": "seal"},
    }

    panel_rects = getattr(app, "panel_rects", None) or {}
    tile_rects = getattr(app, "tile_rects", None) or {}
    core = getattr(app, "core", None)
    state = getattr(core, "state", {}) if core is not None else {}
    boxes = list(state.get("boxes", [])) if isinstance(state, dict) else []

    def _to_phys(rect: Sequence[float]) -> tuple[float, float, float, float]:
        rx, ry, rw, rh = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
        return (wx + rx * sc, wy + ry * sc, max(36.0, rw * sc), max(36.0, rh * sc))

    # 块 1：优先「待归位」
    if "inbox" in panel_rects:
        rects["block_1"] = _to_phys(panel_rects["inbox"])
        inbox_cnt = len(state.get("inbox", [])) if isinstance(state, dict) else 0
        meta["block_1"]["title"] = f"待归位 · {inbox_cnt}项"

    # 块 2、块 3：依次取前两个收纳盒
    for slot_idx, bkey in enumerate(("block_2", "block_3")):
        if slot_idx < len(boxes):
            box = boxes[slot_idx]
            bid = box.get("id")
            if bid in panel_rects:
                rects[bkey] = _to_phys(panel_rects[bid])
            meta[bkey]["title"] = str(box.get("name") or f"收纳盒 {slot_idx + 1}")
            meta[bkey]["badge"] = f"{slot_idx + 1:02d}"
            if box.get("color"):
                meta[bkey]["badge_color"] = str(box["color"])

    def _item_name(it: Any) -> str:
        if it is None:
            return ""
        if isinstance(it, dict):
            return str(it.get("name") or "")
        return str(getattr(it, "name", "") or "")

    # 块 4、块 5：优先取桌面自由图标，块 5 若有「归」印坐标则直接贴合右上「归」印
    tile_list = list(tile_rects.items())
    if tile_list:
        iid0, r0 = tile_list[0]
        rects["block_4"] = _to_phys(r0)
        item0 = getattr(core, "by_id", {}).get(iid0) if core is not None else None
        name0 = _item_name(item0)
        if name0:
            meta["block_4"]["title"] = name0[:8]

    toolbar_win = getattr(app, "toolbar_win", None)
    if toolbar_win is not None:
        try:
            if toolbar_win.winfo_exists() and toolbar_win.winfo_width() > 8:
                tx = float(toolbar_win.winfo_rootx())
                ty = float(toolbar_win.winfo_rooty())
                tw = float(toolbar_win.winfo_width())
                th = float(toolbar_win.winfo_height())
                rects["block_5"] = (tx, ty, max(44.0, tw), max(44.0, th))
        except Exception:
            pass
    elif len(tile_list) >= 2:
        iid1, r1 = tile_list[1]
        rects["block_5"] = _to_phys(r1)
        item1 = getattr(core, "by_id", {}).get(iid1) if core is not None else None
        name1 = _item_name(item1)
        if name1:
            meta["block_5"]["title"] = name1[:8]

    return rects, meta


@dataclass(frozen=True)
class BlockFrameState:
    key: str
    x: float
    y: float
    w: float
    h: float
    area: float
    radius: float
    poly_pct: tuple[tuple[float, float], ...]
    screen_poly: tuple[tuple[float, float], ...]
    z_index: int


@dataclass(frozen=True)
class MorphFrame:
    p: float
    eased: float
    show_settings: bool
    titlebar_scale: float
    titlebar_rect: tuple[float, float, float, float]
    blocks: tuple[BlockFrameState, ...]


def evaluate_morph_frame(
    p: float,
    desktop_rects: dict[str, tuple[float, float, float, float]],
    settings_rects: dict[str, tuple[float, float, float, float]],
    *,
    titlebar_h: float = DEFAULT_TITLEBAR_H,
    desktop_radius: float = DEFAULT_DESKTOP_RADIUS,
) -> MorphFrame:
    """计算任意进度 p in [0, 1] 下 5 块面板的几何状态，并按瞬时面积从小到大排序 z_index。"""
    p_clamped = clamp01(p)
    eased = ease_in_out_cubic(p_clamped)
    show_settings = eased >= 0.5
    radius = lerp(desktop_radius, 0.0, eased)

    raw_blocks: list[BlockFrameState] = []
    for key in BLOCK_KEYS:
        dx, dy, dw, dh = desktop_rects[key]
        sx, sy, sw, sh = settings_rects[key]
        x = lerp(dx, sx, eased)
        y = lerp(dy, sy, eased)
        w = max(1.0, lerp(dw, sw, eased))
        h = max(1.0, lerp(dh, sh, eased))
        poly_pct = lerp_poly(RECT_POLY, SETTINGS_POLYS[key], eased)
        screen_poly = tuple(
            (x + w * (px / 100.0), y + h * (py / 100.0))
            for px, py in poly_pct
        )
        raw_blocks.append(
            BlockFrameState(
                key=key,
                x=x,
                y=y,
                w=w,
                h=h,
                area=w * h,
                radius=radius,
                poly_pct=poly_pct,
                screen_poly=screen_poly,
                z_index=0,
            )
        )

    # 逐帧实时按瞬时面积从小到大排序（大方块永远叠在小方块上方）
    raw_blocks.sort(key=lambda b: (b.area, BLOCK_KEYS.index(b.key)))
    sorted_blocks = tuple(
        BlockFrameState(
            key=b.key,
            x=b.x,
            y=b.y,
            w=b.w,
            h=b.h,
            area=b.area,
            radius=b.radius,
            poly_pct=b.poly_pct,
            screen_poly=b.screen_poly,
            z_index=(idx + 1) * 10,
        )
        for idx, b in enumerate(raw_blocks)
    )

    # 标题栏：基于设置窗块 1/4 顶边，以底边中心为锚点做 scaleY 展开
    b1 = settings_rects["block_1"]
    b4 = settings_rects["block_4"]
    win_x = b1[0]
    content_y = b1[1]
    win_w = (b4[0] + b4[2]) - win_x
    bar_scale = titlebar_scale_y(eased)
    bar_h = float(titlebar_h) * bar_scale
    titlebar_rect = (win_x, content_y - bar_h, win_w, bar_h)

    return MorphFrame(
        p=p_clamped,
        eased=eased,
        show_settings=show_settings,
        titlebar_scale=bar_scale,
        titlebar_rect=titlebar_rect,
        blocks=sorted_blocks,
    )


def _rounded_quad_points(
    quad: Sequence[tuple[float, float]],
    radius: float,
    steps: int = 4,
) -> list[float]:
    """对任意 4 顶点多边形（矩形或梯形）生成平滑圆角顶点序列；radius<=0.4 时退化为精确 4 点。"""
    pts = [(float(px), float(py)) for px, py in quad]
    if radius <= 0.4:
        out: list[float] = []
        for px, py in pts:
            out.extend((px, py))
        return out

    n = len(pts)
    out = []
    for i in range(n):
        p_prev = pts[(i - 1) % n]
        p_cur = pts[i]
        p_next = pts[(i + 1) % n]
        v1x, v1y = p_prev[0] - p_cur[0], p_prev[1] - p_cur[1]
        v2x, v2y = p_next[0] - p_cur[0], p_next[1] - p_cur[1]
        l1 = math.hypot(v1x, v1y)
        l2 = math.hypot(v2x, v2y)
        if l1 < 1e-4 or l2 < 1e-4:
            out.extend((p_cur[0], p_cur[1]))
            continue
        d = min(float(radius), l1 * 0.42, l2 * 0.42)
        p_start = (p_cur[0] + v1x / l1 * d, p_cur[1] + v1y / l1 * d)
        p_end = (p_cur[0] + v2x / l2 * d, p_cur[1] + v2y / l2 * d)
        for s in range(steps + 1):
            t = s / steps
            mt = 1.0 - t
            bx = mt * mt * p_start[0] + 2.0 * mt * t * p_cur[0] + t * t * p_end[0]
            by = mt * mt * p_start[1] + 2.0 * mt * t * p_cur[1] + t * t * p_end[1]
            out.extend((bx, by))
    return out


class MorphOverlay(tk.Toplevel):
    """全屏透明高速 5 块几何变形过渡舞台（Zero Opacity Fading，支持慢放倍率与同步单帧渲染）。"""

    def __init__(
        self,
        app: Any,
        *,
        desktop_rects: dict[str, tuple[float, float, float, float]],
        desktop_meta: dict[str, dict[str, Any]],
        settings_win_rect: tuple[float, float, float, float],
        direction: str = "to_settings",
        duration_ms: float = DEFAULT_DURATION_MS,
        speed_scale: float = 1.0,
        on_complete: Callable[[], None] | None = None,
    ):
        super().__init__(app.root)
        self.app = app
        self.scale = max(1.0, float(getattr(app, "scale", 1.0)))
        self.wx = int(getattr(app, "wx", 0))
        self.wy = int(getattr(app, "wy", 0))
        self.wp = max(320, int(getattr(app, "Wp", 1280)))
        self.hp = max(240, int(getattr(app, "Hp", 720)))

        self.desktop_rects = dict(desktop_rects)
        self.desktop_meta = dict(desktop_meta)
        win_x, win_y, win_w, win_h = settings_win_rect
        self.titlebar_h = DEFAULT_TITLEBAR_H * self.scale
        content_y = float(win_y) + self.titlebar_h
        content_h = max(160.0, float(win_h) - self.titlebar_h)
        self.settings_rects = compute_settings_block_rects(win_x, content_y, win_w, content_h)

        self.direction = direction
        spd = max(0.1, min(4.0, float(speed_scale)))
        self.duration_s = max(0.08, (float(duration_ms) / 1000.0) / spd)
        self.on_complete = on_complete
        self._after_id: str | None = None
        self._closed = False
        self._start_ts = 0.0
        self.last_frame: MorphFrame | None = None

        self.overrideredirect(True)
        self.configure(bg=CHROMA_KEY)
        try:
            self.attributes("-transparentcolor", CHROMA_KEY)
            self.attributes("-topmost", True)
        except Exception:
            pass
        self.geometry(f"{self.wp}x{self.hp}+{self.wx}+{self.wy}")

        self.canvas = tk.Canvas(
            self,
            width=self.wp,
            height=self.hp,
            bg=CHROMA_KEY,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        fam = getattr(app, "family", None) or {}
        serif = fam.get("serif", "SimSun")
        sans = fam.get("sans", "Segoe UI")
        self._fonts = {
            "title": tkfont.Font(root=self, family=serif, size=-max(11, int(round(15 * self.scale))), weight="bold"),
            "sub": tkfont.Font(root=self, family=sans, size=-max(9, int(round(10.5 * self.scale)))),
            "bold": tkfont.Font(root=self, family=sans, size=-max(9, int(round(11 * self.scale))), weight="bold"),
            "small": tkfont.Font(root=self, family=sans, size=-max(8, int(round(9.5 * self.scale)))),
        }

    def _to_local(self, quad: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
        return [(px - self.wx, py - self.wy) for px, py in quad]

    def _draw_gradient_quad(
        self,
        local_quad: Sequence[tuple[float, float]],
        radius: float,
        c_start: str,
        c_end: str,
        *,
        vertical: bool = True,
        bands: int = 8,
    ) -> None:
        """在 4 顶点四边形内部用分带实心多边形绘制平滑渐变（零透明度、零锯齿）。"""
        c = self.canvas
        if radius > 1.0 or bands <= 1:
            pts = _rounded_quad_points(local_quad, radius)
            c.create_polygon(*pts, fill=_blend_hex(c_start, c_end, 0.5), outline=LINE2, width=1)
            return

        p0, p1, p2, p3 = local_quad
        for i in range(bands):
            t0 = i / bands
            t1 = (i + 1) / bands
            col = _blend_hex(c_start, c_end, (t0 + t1) * 0.5)
            if vertical:
                q0 = (lerp(p0[0], p3[0], t0), lerp(p0[1], p3[1], t0))
                q1 = (lerp(p1[0], p2[0], t0), lerp(p1[1], p2[1], t0))
                q2 = (lerp(p1[0], p2[0], t1), lerp(p1[1], p2[1], t1))
                q3 = (lerp(p0[0], p3[0], t1), lerp(p0[1], p3[1], t1))
            else:
                q0 = (lerp(p0[0], p1[0], t0), lerp(p0[1], p1[1], t0))
                q1 = (lerp(p0[0], p1[0], t1), lerp(p0[1], p1[1], t1))
                q2 = (lerp(p3[0], p2[0], t1), lerp(p3[1], p2[1], t1))
                q3 = (lerp(p3[0], p2[0], t0), lerp(p3[1], p2[1], t0))
            c.create_polygon(q0[0], q0[1], q1[0], q1[1], q2[0], q2[1], q3[0], q3[1], fill=col, outline="")

        pts = _rounded_quad_points(local_quad, 0.0)
        c.create_polygon(*pts, fill="", outline=LINE2, width=1)

    def _draw_desktop_block(self, b: BlockFrameState) -> None:
        c = self.canvas
        meta = self.desktop_meta.get(b.key, {})
        local_quad = self._to_local(b.screen_poly)
        pts = _rounded_quad_points(local_quad, b.radius * self.scale)
        bg = meta.get("bg", "#fffdf8")
        c.create_polygon(*pts, fill=bg, outline=LINE2, width=max(1, int(round(1.2 * self.scale))))

        lx = b.x - self.wx
        ly = b.y - self.wy
        sc = self.scale
        kind = meta.get("kind", "box")
        if kind == "seal":
            pad = min(b.w, b.h) * 0.14
            sq = [
                (lx + pad, ly + pad),
                (lx + b.w - pad, ly + pad),
                (lx + b.w - pad, ly + b.h - pad),
                (lx + pad, ly + b.h - pad),
            ]
            c.create_polygon(*_rounded_quad_points(sq, min(10.0 * sc, b.w * 0.25)), fill=ACCENT_DARK, outline="")
            c.create_text(lx + b.w * 0.5, ly + b.h * 0.5, text="归", font=self._fonts["title"], fill=WHITE_WARM)
        elif kind == "tile":
            sq_sz = min(b.w * 0.52, b.h * 0.45, 42.0 * sc)
            sx = lx + (b.w - sq_sz) * 0.5
            sy = ly + max(8.0 * sc, b.h * 0.16)
            sq = [(sx, sy), (sx + sq_sz, sy), (sx + sq_sz, sy + sq_sz), (sx, sy + sq_sz)]
            c.create_polygon(*_rounded_quad_points(sq, 6.0 * sc), fill="#ece3d2", outline=LINE2, width=1)
            if b.h > 56.0 * sc:
                c.create_text(lx + b.w * 0.5, sy + sq_sz + 12.0 * sc, text=meta.get("title", ""), font=self._fonts["small"], fill=INK)
        else:
            # 收纳盒：顶部徽章 + 标题 + 底部极简占位图标格
            pad_x = 12.0 * sc
            pad_y = 10.0 * sc
            tx = lx + pad_x
            badge = meta.get("badge", "")
            if badge and b.w > 90.0 * sc:
                bw = 26.0 * sc
                bh = 20.0 * sc
                bq = [(tx, ly + pad_y), (tx + bw, ly + pad_y), (tx + bw, ly + pad_y + bh), (tx, ly + pad_y + bh)]
                c.create_polygon(*_rounded_quad_points(bq, 5.0 * sc), fill=meta.get("badge_color", ACCENT), outline="")
                c.create_text(tx + bw * 0.5, ly + pad_y + bh * 0.5, text=badge, font=self._fonts["small"], fill=WHITE_WARM)
                tx += bw + 7.0 * sc
            if b.w > 70.0 * sc and b.h > 42.0 * sc:
                c.create_text(tx, ly + pad_y + 10.0 * sc, text=meta.get("title", ""), font=self._fonts["bold"], fill=INK, anchor="w")
            if b.h > 96.0 * sc and b.w > 130.0 * sc:
                gy = ly + 44.0 * sc
                gw = min(46.0 * sc, (b.w - 36.0 * sc) / 3.0)
                gh = min(42.0 * sc, b.h - 60.0 * sc)
                for col_i in range(3):
                    gx = lx + pad_x + col_i * (gw + 8.0 * sc)
                    if gx + gw <= lx + b.w - pad_x and gh >= 14.0:
                        gq = [(gx, gy), (gx + gw, gy), (gx + gw, gy + gh), (gx, gy + gh)]
                        c.create_polygon(*_rounded_quad_points(gq, 6.0 * sc), fill="#f0e8d9", outline="")

    def _draw_settings_block(self, b: BlockFrameState) -> None:
        c = self.canvas
        local_quad = self._to_local(b.screen_poly)
        sc = self.scale
        lx = b.x - self.wx
        ly = b.y - self.wy

        if b.key == "block_1":
            # 块 1：左侧主导航栏（纯平面暖宣纸 #F7F3EA）
            pts = _rounded_quad_points(local_quad, b.radius * sc)
            c.create_polygon(*pts, fill=COLOR_BLOCK_1, outline=LINE2, width=1)
            if b.w > 84.0 * sc and b.h > 110.0 * sc:
                pad = 14.0 * sc
                sq = [(lx + pad, ly + pad), (lx + pad + 28 * sc, ly + pad), (lx + pad + 28 * sc, ly + pad + 28 * sc), (lx + pad, ly + pad + 28 * sc)]
                c.create_polygon(*_rounded_quad_points(sq, 7.0 * sc), fill=ACCENT_DARK, outline="")
                c.create_text(lx + pad + 14 * sc, ly + pad + 14 * sc, text="归", font=self._fonts["bold"], fill=WHITE_WARM)
                c.create_text(lx + pad + 36 * sc, ly + pad + 14 * sc, text="归位设置", font=self._fonts["title"], fill=INK, anchor="w")
                # 高亮「外观」与导航条目
                row_y = ly + 62.0 * sc
                for idx, label in enumerate(("外观", "壁纸", "桌宠", "音频", "音频条", "操作")):
                    if row_y + 24 * sc > ly + b.h - 24 * sc:
                        break
                    if idx == 0:
                        c.create_rectangle(lx + 8 * sc, row_y, lx + b.w - 8 * sc, row_y + 26 * sc, fill="#f4e3db", outline="")
                        c.create_rectangle(lx + 8 * sc, row_y + 4 * sc, lx + 11 * sc, row_y + 22 * sc, fill=ACCENT, outline="")
                    c.create_text(lx + 24 * sc, row_y + 13 * sc, text=label, font=(self._fonts["bold"] if idx == 0 else self._fonts["sub"]), fill=(INK if idx == 0 else INK2), anchor="w")
                    row_y += 32.0 * sc

        elif b.key == "block_2":
            # 块 2：中间内凹主设置页（纯平面 #FDFBF7 + 左上内阴影线）
            pts = _rounded_quad_points(local_quad, b.radius * sc)
            c.create_polygon(*pts, fill=COLOR_BLOCK_2, outline=LINE2, width=1)
            if b.w > 140.0 * sc and b.h > 120.0 * sc:
                pad = 20.0 * sc
                c.create_text(lx + pad, ly + pad, text="APPEARANCE", font=self._fonts["small"], fill=ACCENT_DARK, anchor="nw")
                c.create_text(lx + pad, ly + pad + 14 * sc, text="外观", font=self._fonts["title"], fill=INK, anchor="nw")
                # 2x2 外观卡片骨架
                card_top = ly + pad + 48 * sc
                card_w = max(40.0, (b.w - pad * 2 - 12 * sc) * 0.5)
                card_h = min(68.0 * sc, max(24.0, (b.h - (card_top - ly) - 24 * sc) * 0.45))
                for idx, label in enumerate(("收纳盒壁纸", "收纳盒边框", "收纳盒颜色", "收纳盒动效")):
                    r_i, c_i = divmod(idx, 2)
                    cx1 = lx + pad + c_i * (card_w + 12 * sc)
                    cy1 = card_top + r_i * (card_h + 10 * sc)
                    if cy1 + card_h <= ly + b.h - 10 * sc:
                        c.create_rectangle(cx1, cy1, cx1 + card_w, cy1 + card_h, fill="#faf5eb", outline=LINE, width=1)
                        c.create_text(cx1 + 10 * sc, cy1 + 16 * sc, text=label, font=self._fonts["bold"], fill=INK, anchor="w")

        elif b.key == "block_3":
            # 块 3：左侧斜墙（米灰渐变 #D8CCB8 -> #BEB09B）
            self._draw_gradient_quad(local_quad, b.radius * sc, COLOR_BLOCK_3_START, COLOR_BLOCK_3_END, vertical=False, bands=8)
            if b.w > 46.0 * sc and b.h > 120.0 * sc:
                p0, p1, p2, p3 = local_quad
                # 沿斜墙方向排布 4 条精调指示条，贴合透视倾角
                for idx in range(4):
                    t = 0.22 + idx * 0.16
                    x_l = lerp(p0[0], p3[0], t) + 10.0 * sc
                    y_l = lerp(p0[1], p3[1], t)
                    x_r = lerp(p1[0], p2[0], t) - 10.0 * sc
                    y_r = lerp(p1[1], p2[1], t)
                    if x_r > x_l + 6.0:
                        c.create_line(x_l, y_l, x_r, y_r, fill="#6e6354", width=max(2, int(round(3.0 * sc))), capstyle="round")

        elif b.key == "block_4":
            # 块 4：顶部过渡斜顶（#DDD2C0 -> #C7B9A4）
            self._draw_gradient_quad(local_quad, b.radius * sc, COLOR_BLOCK_4_START, COLOR_BLOCK_4_END, vertical=True, bands=6)

        elif b.key == "block_5":
            # 块 5：底部操作栏梯形（#FBF9F5 -> #F3EFE7）+ 上窄下宽梯形保存/取消按钮
            self._draw_gradient_quad(local_quad, b.radius * sc, COLOR_BLOCK_5_START, COLOR_BLOCK_5_END, vertical=True, bands=6)
            if b.w > 180.0 * sc and b.h > 28.0 * sc:
                p0, p1, p2, p3 = local_quad
                by1 = p0[1] + (p3[1] - p0[1]) * 0.22
                by2 = p0[1] + (p3[1] - p0[1]) * 0.80
                skew = min(14.0 * sc, b.h * 0.24)
                pad_r = 22.0 * sc
                cancel_w = min(78.0 * sc, b.w * 0.16)
                save_w = min(104.0 * sc, b.w * 0.22)
                cx2 = p1[0] - pad_r - skew * 0.5
                cx1 = cx2 - cancel_w
                sx2 = cx1 - 12.0 * sc
                sx1 = sx2 - save_w
                if sx1 > p0[0] + 10.0 * sc:
                    s_poly = [sx1 - skew * 0.5, by1, sx2 - skew * 0.5, by1, sx2 + skew * 0.5, by2, sx1 + skew * 0.5, by2]
                    c_poly = [cx1 - skew * 0.5, by1, cx2 - skew * 0.5, by1, cx2 + skew * 0.5, by2, cx1 + skew * 0.5, by2]
                    c.create_polygon(*s_poly, fill=INK, outline=INK, width=1)
                    c.create_text((sx1 + sx2) * 0.5, (by1 + by2) * 0.5, text="保存设置", font=self._fonts["bold"], fill=WHITE_WARM)
                    c.create_polygon(*c_poly, fill="#ece4d4", outline=LINE2, width=1)
                    c.create_text((cx1 + cx2) * 0.5, (by1 + by2) * 0.5, text="取消", font=self._fonts["bold"], fill=INK2)

    def _draw_titlebar(self, frame: MorphFrame) -> None:
        if frame.titlebar_scale <= 0.005:
            return
        tx, ty, tw, th = frame.titlebar_rect
        lx = tx - self.wx
        ly = ty - self.wy
        c = self.canvas
        c.create_rectangle(lx, ly, lx + tw, ly + th, fill=COLOR_TITLEBAR, outline=LINE2, width=1)
        if th >= 18.0 * self.scale:
            c.create_text(lx + 14.0 * self.scale, ly + th * 0.5, text="归位 · 设置", font=self._fonts["bold"], fill=INK, anchor="w")

    def render_frame(self, p: float) -> MorphFrame:
        """同步渲染指定进度 p in [0, 1] 的一帧画面，返回该帧的几何状态对象。"""
        frame = evaluate_morph_frame(
            p,
            self.desktop_rects,
            self.settings_rects,
            titlebar_h=self.titlebar_h,
            desktop_radius=DEFAULT_DESKTOP_RADIUS,
        )
        self.last_frame = frame
        if self._closed:
            return frame

        self.canvas.delete("all")
        # 严格按瞬时面积从小到大依次绘制（大方块永远压在小方块上面）
        for block in frame.blocks:
            if frame.show_settings:
                self._draw_settings_block(block)
            else:
                self._draw_desktop_block(block)
        self._draw_titlebar(frame)
        return frame

    def start(self) -> None:
        if self._closed:
            return
        self._start_ts = time.perf_counter()
        p0 = 0.0 if self.direction == "to_settings" else 1.0
        self.render_frame(p0)
        self.deiconify()
        self.lift()
        self._tick()

    def _tick(self) -> None:
        if self._closed:
            return
        elapsed = time.perf_counter() - self._start_ts
        raw = clamp01(elapsed / self.duration_s)
        p = raw if self.direction == "to_settings" else (1.0 - raw)
        self.render_frame(p)
        if raw < 1.0:
            self._after_id = self.after(16, self._tick)
        else:
            cb = self.on_complete
            self.close()
            if cb is not None:
                cb()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        try:
            self.destroy()
        except Exception:
            pass
