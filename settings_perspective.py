# -*- coding: utf-8 -*-
"""归位 · 设置页 3D 折页透视渲染与逆映射引擎（纯 Python + Pillow，零新增依赖，零 Emoji）。"""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
from typing import Any, Sequence

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # pragma: no cover - 运行环境内置 Pillow
    Image = None
    ImageDraw = None
    ImageFont = None


# 暖宣纸与纸盒景深设计令牌（保证深墨文本在斜壁/顶棚/地面上对比度 >= 4.5:1）
INK = "#27261f"
INK2 = "#575247"
INK3 = "#665f52"
ACCENT = "#c6502f"
ACCENT_DARK = "#a44022"
WHITE_WARM = "#fff8ea"

BG_CONTENT = "#fffdf8"
BG_SUBBAR = "#f1e8d9"
BG_SUBBAR_HOVER = "#e6dac6"
BG_SUBBAR_ACTIVE = "#f2dfd6"
LINE_CREASE = "#c8baa3"
LINE_SUB = "#d7cbb7"

FLOOR_TOP = "#f0e9db"
FLOOR_BOTTOM = "#fbf7ee"
CEILING_TOP = "#cfc2ac"
CEILING_BOTTOM = "#e4d9c6"
CEILING_EDGE = "#b9ab94"

_FONT_CACHE: dict[tuple[str, int], Any] = {}


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    s = str(hx or "").strip().lstrip("#")
    if len(s) != 6:
        return (39, 38, 31)
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _hex_to_rgba(hx: str, alpha: int = 255) -> tuple[int, int, int, int]:
    r, g, b = _hex_to_rgb(hx)
    return (r, g, b, max(0, min(255, int(alpha))))


def _lerp_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    k = max(0.0, min(1.0, float(t)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * k)),
        int(round(c1[1] + (c2[1] - c1[1]) * k)),
        int(round(c1[2] + (c2[2] - c1[2]) * k)),
    )


def _load_font(style: str, px: int) -> Any:
    """加载 Windows 系统中文字体/等宽字体，失败时平滑降级为 Pillow 默认字体。"""
    if ImageFont is None:
        return None
    size = max(8, int(round(px)))
    key = (style, size)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached

    fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    candidates_map = {
        "bold": ("msyhbd.ttc", "seguisb.ttf", "simhei.ttf", "msyh.ttc"),
        "serif": ("simsun.ttc", "msyhbd.ttc", "msyh.ttc"),
        "mono": ("consola.ttf", "msyh.ttc"),
        "regular": ("msyh.ttc", "segoeui.ttf", "simsun.ttc"),
    }
    candidates = candidates_map.get(style, candidates_map["regular"])
    loaded = None
    for fname in candidates:
        fpath = os.path.join(fonts_dir, fname)
        if os.path.exists(fpath):
            try:
                loaded = ImageFont.truetype(fpath, size=size)
                break
            except Exception:
                continue
    if loaded is None:
        for fname in candidates:
            try:
                loaded = ImageFont.truetype(fname, size=size)
                break
            except Exception:
                continue
    if loaded is None:
        loaded = ImageFont.load_default()
    _FONT_CACHE[key] = loaded
    return loaded


def _solve_linear_8x8(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """列主元高斯消元求解 8x8 线性方程组（纯 Python，零第三方矩阵库依赖）。"""
    n = 8
    aug = [list(matrix[i]) + [float(rhs[i])] for i in range(n)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot_row][col]) < 1e-12:
            raise ValueError("透视四点共线或退化，无法求解单应矩阵")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        pivot = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= pivot
        for row in range(n):
            if row == col:
                continue
            factor = aug[row][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                aug[row][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def find_perspective_coeffs(
    dst_quad: Sequence[tuple[float, float]],
    src_quad: Sequence[tuple[float, float]],
) -> tuple[float, float, float, float, float, float, float, float]:
    """求解供 PIL.Image.transform(PERSPECTIVE) 使用的 8 参数单应映射系数（dst -> src）。

    dst_quad 与 src_quad 均为按顺时针/对应顺序排列的 4 个二维顶点：
    [(x0, y0), (x1, y1), (x2, y2), (x3, y3)]。
    """
    if len(dst_quad) != 4 or len(src_quad) != 4:
        raise ValueError("dst_quad 和 src_quad 必须各包含 4 个顶点")

    matrix: list[list[float]] = []
    rhs: list[float] = []
    for (x, y), (u, v) in zip(dst_quad, src_quad):
        xf, yf = float(x), float(y)
        uf, vf = float(u), float(v)
        matrix.append([xf, yf, 1.0, 0.0, 0.0, 0.0, -uf * xf, -uf * yf])
        rhs.append(uf)
        matrix.append([0.0, 0.0, 0.0, xf, yf, 1.0, -vf * xf, -vf * yf])
        rhs.append(vf)

    sol = _solve_linear_8x8(matrix, rhs)
    return tuple(float(val) for val in sol)  # type: ignore[return-value]


def point_in_polygon(x: float, y: float, poly: Sequence[tuple[float, float]]) -> bool:
    """射线法判定点 (x, y) 是否位于多边形内部（含边界容差）。"""
    n = len(poly)
    if n < 3:
        return False
    # 先判断极近边界（1e-6）避免角点或边沿误判
    px, py = float(x), float(y)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = float(poly[i][0]), float(poly[i][1])
        xj, yj = float(poly[j][0]), float(poly[j][1])
        # 检查是否恰好落在顶点或线段上
        min_x, max_x = (xi, xj) if xi <= xj else (xj, xi)
        min_y, max_y = (yi, yj) if yi <= yj else (yj, yi)
        if min_x - 1e-6 <= px <= max_x + 1e-6 and min_y - 1e-6 <= py <= max_y + 1e-6:
            dx = xj - xi
            dy = yj - yi
            cross = (px - xi) * dy - (py - yi) * dx
            if abs(cross) <= 1e-5 * max(1.0, math.hypot(dx, dy)):
                return True
        intersect = ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi) + xi)
        if intersect:
            inside = not inside
        j = i
    return inside


def map_point_to_source(
    x: float,
    y: float,
    dst_quad: Sequence[tuple[float, float]],
    src_quad: Sequence[tuple[float, float]],
) -> tuple[float, float] | None:
    """将目标透视斜壁上的坐标 (x, y) 精确逆映射回平铺源图坐标系，不在斜壁内则返回 None。"""
    if not point_in_polygon(x, y, dst_quad):
        return None
    try:
        a, b, c, d, e, f, g, h = find_perspective_coeffs(dst_quad, src_quad)
    except ValueError:
        return None
    denom = g * float(x) + h * float(y) + 1.0
    if abs(denom) < 1e-9:
        return None
    u = (a * float(x) + b * float(y) + c) / denom
    v = (d * float(x) + e * float(y) + f) / denom
    return (u, v)


def map_source_to_stage(
    u: float,
    v: float,
    dst_quad: Sequence[tuple[float, float]],
    src_quad: Sequence[tuple[float, float]],
) -> tuple[float, float] | None:
    """将平铺源图坐标系中的 (u, v) 正向透视投影到舞台斜壁坐标 (x, y)。"""
    try:
        a, b, c, d, e, f, g, h = find_perspective_coeffs(src_quad, dst_quad)
    except ValueError:
        return None
    denom = g * float(u) + h * float(v) + 1.0
    if abs(denom) < 1e-9:
        return None
    x = (a * float(u) + b * float(v) + c) / denom
    y = (d * float(u) + e * float(v) + f) / denom
    return (x, y)


@dataclass(frozen=True)
class StageGeometry:
    """设置页右侧 3D 舞台在进度 progress in [0, 1] 下的全部几何参数（舞台局部坐标）。"""

    stage_w: int
    stage_h: int
    progress: float
    cur_wall_w: int
    cur_top_depth: int
    bottom_h: int
    content_rect: tuple[int, int, int, int]
    wall_quad: tuple[tuple[float, float], ...]
    ceiling_quad: tuple[tuple[float, float], ...]
    floor_quad: tuple[tuple[float, float], ...]
    button_skew: int
    shadow_w: int


def compute_stage_geometry(
    stage_w: int,
    stage_h: int,
    progress: float,
    scale: float = 1.0,
    *,
    wall_w_override: int | None = None,
) -> StageGeometry:
    """根据右侧舞台尺寸与展开进度 t 计算斜壁、顶棚、地面和主内容区几何布局。"""
    sw = max(220, int(round(stage_w)))
    sh = max(220, int(round(stage_h)))
    sc = max(1.0, float(scale))
    p = max(0.0, min(1.0, float(progress)))

    if wall_w_override is not None and int(wall_w_override) > 0:
        max_wall_w = int(wall_w_override)
    else:
        max_wall_w = min(int(round(132 * sc)), max(int(round(92 * sc)), int(sw * 0.168)))
    max_top_depth = min(int(round(54 * sc)), max(int(round(34 * sc)), int(sh * 0.088)))
    bottom_h = min(int(round(62 * sc)), max(int(round(48 * sc)), int(sh * 0.098)))

    # 小屏极端保护：保证主内容区始终保留足够的可用宽高
    max_wall_w = min(max_wall_w, max(0, sw - 200))
    max_top_depth = min(max_top_depth, max(0, sh - bottom_h - 180))

    cur_wall_w = int(round(max_wall_w * p))
    cur_top_depth = int(round(max_top_depth * p))
    if p <= 0.001:
        cur_wall_w = 0
        cur_top_depth = 0
    elif p >= 0.999:
        cur_wall_w = max_wall_w
        cur_top_depth = max_top_depth

    cx = cur_wall_w
    cy = cur_top_depth
    cw = max(160, sw - cx)
    ch = max(140, sh - cy - bottom_h)
    floor_top_y = cy + ch  # 等价于 sh - bottom_h（当空间充足时）

    wall_quad = (
        (0.0, 0.0),
        (float(cur_wall_w), float(cur_top_depth)),
        (float(cur_wall_w), float(floor_top_y)),
        (0.0, float(sh)),
    )
    ceiling_quad = (
        (0.0, 0.0),
        (float(sw), 0.0),
        (float(sw), float(cur_top_depth)),
        (float(cur_wall_w), float(cur_top_depth)),
    )
    floor_quad = (
        (0.0, float(sh)),
        (float(cur_wall_w), float(floor_top_y)),
        (float(sw), float(floor_top_y)),
        (float(sw), float(sh)),
    )

    button_skew = int(round(12.0 * sc * p))
    shadow_w = max(8, int(round(11.0 * sc)))
    return StageGeometry(
        stage_w=sw,
        stage_h=sh,
        progress=p,
        cur_wall_w=cur_wall_w,
        cur_top_depth=cur_top_depth,
        bottom_h=sh - floor_top_y,
        content_rect=(cx, cy, cw, ch),
        wall_quad=wall_quad,
        ceiling_quad=ceiling_quad,
        floor_quad=floor_quad,
        button_skew=button_skew,
        shadow_w=shadow_w,
    )


def build_skewed_button_poly(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    skew: float,
) -> list[tuple[float, float]]:
    """生成支持 p1 地面微斜切透视的平行四边形按钮 4 顶点（skew=0 时为平直矩形）。"""
    sk = float(skew)
    half = sk * 0.5
    # 顶边向左侧略收，底边向右略伸，呼应自右前方向左内收的地面透视线
    return [
        (float(x1) - half, float(y1)),
        (float(x2) - half, float(y1)),
        (float(x2) + half, float(y2)),
        (float(x1) + half, float(y2)),
    ]


def _draw_pil_subicon(
    draw: Any,
    kind: str,
    x0: float,
    y0: float,
    size: float,
    color: tuple[int, int, int, int],
    bg: tuple[int, int, int, int],
    lw: int,
) -> None:
    """用 Pillow 几何线条绘制 4 个外观精调矢量图标（零 Emoji）。"""
    u = size / 20.0
    if kind == "box_wallpaper":
        draw.rounded_rectangle(
            [x0 + 2.5 * u, y0 + 3.2 * u, x0 + 17.5 * u, y0 + 16.8 * u],
            radius=max(2, int(round(2.4 * u))),
            outline=color,
            width=lw,
        )
        draw.line([x0 + 2.8 * u, y0 + 7.0 * u, x0 + 17.2 * u, y0 + 7.0 * u], fill=color, width=lw)
        r = max(1.5, 1.3 * u)
        draw.ellipse([x0 + 13.5 * u - r, y0 + 9.8 * u - r, x0 + 13.5 * u + r, y0 + 9.8 * u + r], fill=color)
        draw.line(
            [
                (x0 + 4.2 * u, y0 + 15.0 * u),
                (x0 + 8.0 * u, y0 + 11.2 * u),
                (x0 + 11.0 * u, y0 + 13.4 * u),
                (x0 + 15.5 * u, y0 + 15.0 * u),
            ],
            fill=color,
            width=lw,
        )
    elif kind == "box_border":
        draw.rounded_rectangle(
            [x0 + 4.5 * u, y0 + 4.5 * u, x0 + 15.5 * u, y0 + 15.5 * u],
            radius=max(2, int(round(1.8 * u))),
            fill=bg,
            outline=color,
            width=max(1, lw - 1),
        )
        c_lw = max(lw, int(round(lw * 1.25)))
        draw.line([(x0 + 2.2 * u, y0 + 6.2 * u), (x0 + 2.2 * u, y0 + 2.2 * u), (x0 + 6.2 * u, y0 + 2.2 * u)], fill=color, width=c_lw)
        draw.line([(x0 + 13.8 * u, y0 + 2.2 * u), (x0 + 17.8 * u, y0 + 2.2 * u), (x0 + 17.8 * u, y0 + 6.2 * u)], fill=color, width=c_lw)
        draw.line([(x0 + 2.2 * u, y0 + 13.8 * u), (x0 + 2.2 * u, y0 + 17.8 * u), (x0 + 6.2 * u, y0 + 17.8 * u)], fill=color, width=c_lw)
        draw.line([(x0 + 13.8 * u, y0 + 17.8 * u), (x0 + 17.8 * u, y0 + 17.8 * u), (x0 + 17.8 * u, y0 + 13.8 * u)], fill=color, width=c_lw)
    elif kind == "box_color":
        draw.ellipse([x0 + 2.8 * u, y0 + 3.0 * u, x0 + 17.2 * u, y0 + 17.0 * u], outline=color, width=lw)
        r = max(1.5, 1.35 * u)
        for px, py in ((7.2, 7.6), (11.6, 6.8), (13.4, 10.6)):
            draw.ellipse([x0 + px * u - r, y0 + py * u - r, x0 + px * u + r, y0 + py * u + r], fill=color)
        draw.ellipse([x0 + 6.8 * u, y0 + 11.4 * u, x0 + 10.6 * u, y0 + 15.0 * u], fill=bg, outline=color, width=lw)
    elif kind == "box_motion":
        draw.rounded_rectangle(
            [x0 + 7.2 * u, y0 + 3.6 * u, x0 + 17.4 * u, y0 + 13.8 * u],
            radius=max(2, int(round(2.0 * u))),
            outline=color,
            width=max(1, lw - 1),
        )
        draw.rounded_rectangle(
            [x0 + 4.4 * u, y0 + 6.4 * u, x0 + 14.6 * u, y0 + 16.6 * u],
            radius=max(2, int(round(2.0 * u))),
            fill=bg,
            outline=color,
            width=lw,
        )
        draw.line([x0 + 2.0 * u, y0 + 9.2 * u, x0 + 3.5 * u, y0 + 9.2 * u], fill=color, width=lw)
        draw.line([x0 + 1.6 * u, y0 + 12.2 * u, x0 + 3.5 * u, y0 + 12.2 * u], fill=color, width=lw)
        draw.line([x0 + 2.4 * u, y0 + 15.0 * u, x0 + 3.6 * u, y0 + 15.0 * u], fill=color, width=lw)


def render_subbar_flat(
    width: int,
    height: int,
    scale: float,
    items: Sequence[dict[str, Any]],
    summaries: dict[str, str],
    active_key: str | None = None,
    hover_key: str | None = None,
    collapse_hover: bool = False,
) -> tuple[Any, dict[str, tuple[float, float, float, float]]]:
    """在 2x 超采样平铺画布上绘制「外观精调」二级栏，并返回 (RGBA Image, 源图热区 dict)。"""
    if Image is None or ImageDraw is None:
        return None, {}

    ss = 2.0
    sc = max(1.0, float(scale))
    lw_w = max(120, int(round(width)))
    lw_h = max(320, int(round(height)))
    img_w = int(round(lw_w * ss))
    img_h = int(round(lw_h * ss))

    # 水平底色渐变 + 顶部/底部轻微环境光遮蔽（AO），营造内折纸壁立体质感
    base_left = _hex_to_rgb("#efe6d7")
    base_right = _hex_to_rgb("#cfc2ad")
    strip = Image.new("RGBA", (img_w, 1))
    strip_px = strip.load()
    for ix in range(img_w):
        t = ix / max(1, img_w - 1)
        # 温和非线性渐暗：左侧保持明亮可读，靠近折角一侧逐渐沉入阴影
        rgb = _lerp_rgb(base_left, base_right, t ** 1.15)
        strip_px[ix, 0] = (*rgb, 255)
    img = strip.resize((img_w, img_h), resample=Image.Resampling.BILINEAR)
    draw = ImageDraw.Draw(img, "RGBA")

    u = sc * ss
    # 顶部折缝柔和阴影（从顶棚衔接处往下渐隐）
    top_ao_h = max(12, int(round(34 * u)))
    for iy in range(top_ao_h):
        a = int(round(36 * (1.0 - iy / top_ao_h) ** 1.7))
        if a > 0:
            draw.line([(0, iy), (img_w, iy)], fill=(96, 82, 62, a), width=1)
    # 底部折缝柔和阴影
    bot_ao_h = max(10, int(round(28 * u)))
    for dy in range(bot_ao_h):
        y = img_h - 1 - dy
        a = int(round(28 * (1.0 - dy / bot_ao_h) ** 1.6))
        if a > 0:
            draw.line([(0, y), (img_w, y)], fill=(104, 88, 66, a), width=1)

    hotspots: dict[str, tuple[float, float, float, float]] = {}

    font_kicker = _load_font("mono", int(round(9.5 * u)))
    font_title = _load_font("serif", int(round(15 * u)))
    font_item = _load_font("bold", int(round(12.2 * u)))
    font_meta = _load_font("regular", int(round(10.0 * u)))
    font_foot = _load_font("regular", int(round(9.5 * u)))

    pad_x = 13.0 * u
    top_y = 18.0 * u
    draw.text((pad_x, top_y), "APPEARANCE", font=font_kicker, fill=_hex_to_rgba(ACCENT_DARK))
    draw.text((pad_x, top_y + 13.0 * u), "外观精调", font=font_title, fill=_hex_to_rgba(INK))

    # 右上角 << 收起按钮
    btn_sz = 26.0 * u
    bx2 = img_w - pad_x
    bx1 = bx2 - btn_sz
    by1 = top_y + 4.0 * u
    by2 = by1 + btn_sz
    if collapse_hover:
        draw.rounded_rectangle(
            [bx1, by1, bx2, by2],
            radius=max(3, int(round(5 * u))),
            fill=_hex_to_rgba("#e2d4be", 220),
            outline=_hex_to_rgba(LINE_CREASE),
            width=max(1, int(round(1.2 * u))),
        )
    else:
        draw.rounded_rectangle(
            [bx1, by1, bx2, by2],
            radius=max(3, int(round(5 * u))),
            outline=_hex_to_rgba(LINE_SUB, 200),
            width=max(1, int(round(1.0 * u))),
        )
    chev_col = _hex_to_rgba(INK if collapse_hover else INK2)
    cu = btn_sz / 16.0
    clw = max(2, int(round(1.6 * u)))
    draw.line([(bx1 + 8.4 * cu, by1 + 4.2 * cu), (bx1 + 4.4 * cu, by1 + 8.0 * cu), (bx1 + 8.4 * cu, by1 + 11.8 * cu)], fill=chev_col, width=clw)
    draw.line([(bx1 + 12.4 * cu, by1 + 4.2 * cu), (bx1 + 8.4 * cu, by1 + 8.0 * cu), (bx1 + 12.4 * cu, by1 + 11.8 * cu)], fill=chev_col, width=clw)
    hotspots["collapse"] = (bx1 - 4.0 * u, by1 - 4.0 * u, bx2 + 4.0 * u, by2 + 4.0 * u)

    # 顶部分割线
    sep_y = top_y + 42.0 * u
    draw.line([(pad_x, sep_y), (img_w - pad_x, sep_y)], fill=_hex_to_rgba("#bcae98", 180), width=max(1, int(round(1.0 * u))))

    # 4 个外观精调子项
    list_top = sep_y + 12.0 * u
    row_h = min(64.0 * u, max(48.0 * u, (img_h - list_top - 72.0 * u) / max(1, len(items)) - 6.0 * u))
    row_gap = 6.0 * u
    icon_sz = 19.0 * u

    for idx, sub in enumerate(items):
        skey = sub["key"]
        ry1 = list_top + idx * (row_h + row_gap)
        ry2 = ry1 + row_h
        rx1 = 8.0 * u
        rx2 = img_w - 8.0 * u
        is_active = skey == active_key
        is_hover = (not is_active) and (skey == hover_key)

        row_bg_rgba: tuple[int, int, int, int] | None = None
        if is_active:
            row_bg_rgba = _hex_to_rgba(BG_SUBBAR_ACTIVE, 232)
        elif is_hover:
            row_bg_rgba = _hex_to_rgba(BG_SUBBAR_HOVER, 215)

        if row_bg_rgba is not None:
            draw.rounded_rectangle(
                [rx1, ry1, rx2, ry2],
                radius=max(4, int(round(6 * u))),
                fill=row_bg_rgba,
            )
        if is_active:
            draw.rounded_rectangle(
                [rx1 + 2.0 * u, ry1 + 9.0 * u, rx1 + 5.2 * u, ry2 - 9.0 * u],
                radius=max(1, int(round(1.5 * u))),
                fill=_hex_to_rgba(ACCENT),
            )

        icon_col = _hex_to_rgba(ACCENT_DARK if is_active else INK)
        # 用局部近似底色填充图标镂空部分，确保镂空与斜壁底色一致
        cx_ratio = 0.16
        approx_bg_rgb = _lerp_rgb(base_left, base_right, cx_ratio ** 1.15)
        icon_bg = row_bg_rgba if row_bg_rgba is not None else (*approx_bg_rgb, 255)
        ix0 = rx1 + 11.0 * u
        iy0 = (ry1 + ry2 - icon_sz) * 0.5
        _draw_pil_subicon(draw, skey, ix0, iy0, icon_sz, icon_col, icon_bg, max(2, int(round(1.65 * u))))

        tx = ix0 + icon_sz + 8.0 * u
        ty_title = ry1 + max(8.0 * u, (row_h - 34.0 * u) * 0.5)
        draw.text((tx, ty_title), sub["label"], font=font_item, fill=_hex_to_rgba(INK))
        summary_txt = summaries.get(skey, "")
        if len(summary_txt) > 12:
            summary_txt = summary_txt[:11] + "…"
        draw.text((tx, ty_title + 18.0 * u), summary_txt, font=font_meta, fill=_hex_to_rgba(ACCENT_DARK if is_active else INK2))

        # 右侧 > 指示箭头
        ax = rx2 - 12.0 * u
        ay = (ry1 + ry2) * 0.5
        draw.line([(ax - 3.5 * u, ay - 4.0 * u), (ax + 1.5 * u, ay), (ax - 3.5 * u, ay + 4.0 * u)], fill=_hex_to_rgba(ACCENT_DARK if is_active else INK2), width=max(2, int(round(1.4 * u))))

        hotspots[skey] = (rx1, ry1, rx2, ry2)

    # 底部折角提示区
    foot_y = img_h - 54.0 * u
    draw.line([(pad_x, foot_y), (img_w - pad_x, foot_y)], fill=_hex_to_rgba("#bcae98", 160), width=max(1, int(round(1.0 * u))))
    draw.text((pad_x, foot_y + 9.0 * u), "点选子项弹出精调窗", font=font_foot, fill=_hex_to_rgba(INK2))
    draw.text((pad_x, foot_y + 23.0 * u), "确定即保存并刷新桌面", font=font_foot, fill=_hex_to_rgba(INK2))

    return img, hotspots


def render_subbar_wall(
    geom: StageGeometry,
    scale: float,
    items: Sequence[dict[str, Any]],
    summaries: dict[str, str],
    active_key: str | None = None,
    hover_key: str | None = None,
    collapse_hover: bool = False,
    *,
    flat_override: tuple[Any, dict[str, tuple[float, float, float, float]]] | None = None,
    fast: bool = False,
) -> tuple[Any, dict[str, tuple[float, float, float, float]], tuple[int, int]]:
    """把「外观精调」平铺源图做 3D 透视投影生成斜壁 RGBA 图，并返回源热区与源尺寸。"""
    if Image is None or ImageDraw is None or geom.cur_wall_w < 2 or geom.stage_h < 40:
        return None, {}, (0, 0)

    # 以满展开时的自然宽度渲染平铺源图，随 progress 增加/收缩自然呈现 3D 折合感
    sc = max(1.0, float(scale))
    if flat_override is not None and flat_override[0] is not None:
        flat_img, hotspots = flat_override
    else:
        flat_w = max(150, int(round(172 * sc)))
        flat_h = geom.stage_h
        flat_img, hotspots = render_subbar_flat(
            flat_w,
            flat_h,
            sc,
            items,
            summaries,
            active_key=active_key,
            hover_key=hover_key,
            collapse_hover=collapse_hover,
        )
    if flat_img is None:
        return None, {}, (0, 0)

    fw, fh = flat_img.size
    src_quad = ((0.0, 0.0), (float(fw), 0.0), (float(fw), float(fh)), (0.0, float(fh)))
    out_w = max(2, geom.cur_wall_w + 1)
    out_h = geom.stage_h

    coeffs = find_perspective_coeffs(geom.wall_quad, src_quad)
    resample_mode = Image.Resampling.BILINEAR if fast else Image.Resampling.BICUBIC
    warped = flat_img.transform(
        (out_w, out_h),
        Image.Transform.PERSPECTIVE,
        coeffs,
        resample=resample_mode,
    )

    # 绘制折缝高光与暗线，增强与顶棚、地面、内容区的衔接质感
    draw = ImageDraw.Draw(warped, "RGBA")
    p0, p1, p2, p3 = geom.wall_quad
    draw.line([p0, p1], fill=_hex_to_rgba("#b7a790", 220), width=1)
    draw.line([p1, p2], fill=_hex_to_rgba("#ae9e86", 240), width=1)
    draw.line([p2, p3], fill=_hex_to_rgba("#c6b8a2", 220), width=1)
    # 最左缘紧贴一级栏，加一条极细的亮折高光
    draw.line([p0, p3], fill=_hex_to_rgba("#faf4ea", 180), width=1)

    return warped, hotspots, (fw, fh)


def render_ceiling_image(geom: StageGeometry) -> Any:
    """渲染 p1 展开态顶部凹槽顶棚 RGBA 图像（横向铺满 stage_w，带受光渐变与折线）。"""
    if Image is None or ImageDraw is None or geom.cur_top_depth < 2:
        return None

    w = max(4, geom.stage_w)
    h = max(2, geom.cur_top_depth + 1)
    top_rgb = _hex_to_rgb(CEILING_TOP)
    bot_rgb = _hex_to_rgb(CEILING_BOTTOM)
    edge_rgb = _hex_to_rgb(CEILING_EDGE)

    # 先生成透明画布并按垂直受光梯度填充
    col_strip = Image.new("RGBA", (1, h))
    px = col_strip.load()
    for y in range(h):
        t = y / max(1, h - 1)
        if t < 0.80:
            rgb = _lerp_rgb(top_rgb, bot_rgb, t / 0.80)
        else:
            rgb = _lerp_rgb(bot_rgb, edge_rgb, (t - 0.80) / 0.20)
        px[0, y] = (*rgb, 255)
    full = col_strip.resize((w, h), resample=Image.Resampling.BILINEAR)

    # 用多边形 alpha 蒙版裁出精确的 ceiling_quad（保留左斜边透明区域以免盖住斜壁左上角）
    mask = Image.new("L", (w, h), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.polygon(list(geom.ceiling_quad), fill=255)
    full.putalpha(mask)

    draw = ImageDraw.Draw(full, "RGBA")
    c0, c1, c2, c3 = geom.ceiling_quad
    draw.line([c3, c2], fill=_hex_to_rgba("#ae9f88", 230), width=1)
    draw.line([c0, c3], fill=_hex_to_rgba("#b8a992", 210), width=1)
    return full


def render_collapsed_sidebar_shadow(shadow_w: int, height: int) -> Any:
    """渲染 p2 收起态紧贴一级侧边栏右侧的暖褐渐隐浮起阴影（无缝融合 BG_CONTENT）。"""
    if Image is None:
        return None
    w = max(2, int(round(shadow_w)))
    h = max(4, int(round(height)))
    bg_rgb = _hex_to_rgb(BG_CONTENT)
    dark_rgb = _hex_to_rgb("#b9ab94")

    strip = Image.new("RGBA", (w, 1))
    px = strip.load()
    for x in range(w):
        t = x / max(1, w - 1)
        # 越靠近一级栏（x=0）阴影略深，向右侧内容区按指数迅速淡化至 BG_CONTENT
        strength = 0.26 * ((1.0 - t) ** 2.1)
        rgb = _lerp_rgb(bg_rgb, dark_rgb, strength)
        px[x, 0] = (*rgb, 255)
    return strip.resize((w, h), resample=Image.Resampling.BILINEAR)


def compose_anim_stage_frame(
    geom: StageGeometry,
    scale: float,
    *,
    snapshot: Any = None,
    wall_img: Any = None,
    ceiling_img: Any = None,
    status_text: str = "所有更改已保存",
    status_fg: str = "#4c7356",
    save_label: str = "保存设置",
    cancel_label: str = "取消",
    bg_content: str = BG_CONTENT,
) -> Any:
    """在内存中合成单张不透明纯 RGB 双缓冲整帧图（供 Canvas itemconfigure 原子切帧，零白条零闪烁）。"""
    if Image is None or ImageDraw is None:
        return None

    sc = max(1.0, float(scale))
    sw, sh = geom.stage_w, geom.stage_h
    frame = Image.new("RGB", (sw, sh), _hex_to_rgb(bg_content))

    # 1. 主内容区静态快照：精确填满 content_rect 至最右缘，杜绝右侧白条与滚动条悬空
    cx, cy, cw, ch = geom.content_rect
    if snapshot is not None and cw >= 8 and ch >= 8:
        src = snapshot.convert("RGB") if snapshot.mode != "RGB" else snapshot
        resized = src if src.size == (cw, ch) else src.resize((cw, ch), Image.Resampling.BILINEAR)
        frame.paste(resized, (cx, cy))

    # 2. 顶部凹槽顶棚 + 3D 透视斜壁
    if ceiling_img is not None:
        frame.paste(ceiling_img, (0, 0), ceiling_img)
    if wall_img is not None:
        frame.paste(wall_img, (0, 0), wall_img)

    # 3. 底部立体地面与微斜切操作栏（坐标与 settings_dialog._render_floor 像素级一致）
    draw = ImageDraw.Draw(frame)
    fy_top = sh - geom.bottom_h
    c0, c1, c2, c3 = geom.floor_quad
    floor_bg = _hex_to_rgb(FLOOR_BOTTOM if geom.progress > 0.001 else bg_content)
    draw.polygon([c0, c1, c2, c3], fill=floor_bg)

    if geom.progress > 0.001:
        top_rgb = _hex_to_rgb(FLOOR_TOP)
        bot_rgb = _hex_to_rgb(FLOOR_BOTTOM)
        band_h = max(4, int(round(geom.bottom_h * 0.34)))
        for dy in range(band_h):
            t = dy / max(1, band_h - 1)
            ratio = (geom.bottom_h - dy) / max(1.0, float(geom.bottom_h))
            lx = geom.cur_wall_w * ratio
            col = _lerp_rgb(top_rgb, bot_rgb, t)
            draw.line([(lx, fy_top + dy), (sw, fy_top + dy)], fill=col, width=1)
        draw.line([c0, c1], fill=_hex_to_rgb(LINE_CREASE), width=1)
        draw.line([c1, c2], fill=_hex_to_rgb("#d2c6b0"), width=1)
    else:
        draw.line([(0, fy_top), (sw, fy_top)], fill=_hex_to_rgb("#e4dccb"), width=1)

    font_status = _load_font("regular", int(round(10.0 * sc)))
    font_btn = _load_font("bold", int(round(10.5 * sc)))
    status_x = max(int(round(24 * sc)), geom.cur_wall_w + int(round(22 * sc))) if geom.progress > 0.001 else int(round(24 * sc))
    status_y = fy_top + geom.bottom_h * 0.52
    try:
        draw.text((status_x, status_y), status_text, font=font_status, fill=_hex_to_rgb(status_fg), anchor="lm")
    except Exception:
        draw.text((status_x, status_y - 6 * sc), status_text, font=font_status, fill=_hex_to_rgb(status_fg))

    pad_r = max(1, int(round(24 * sc)))
    gap = max(1, int(round(12 * sc)))
    btn_h = max(1, int(round(34 * sc)))
    cancel_w = max(1, int(round(82 * sc)))
    save_w = max(1, int(round(108 * sc)))
    by1 = fy_top + (geom.bottom_h - btn_h) * 0.5
    by2 = by1 + btn_h
    skew = float(geom.button_skew)
    half_sk = skew * 0.5

    cx2 = sw - pad_r - half_sk
    cx1 = cx2 - cancel_w
    sx2 = cx1 - gap
    sx1 = sx2 - save_w

    save_poly = build_skewed_button_poly(sx1, by1, sx2, by2, skew)
    cancel_poly = build_skewed_button_poly(cx1, by1, cx2, by2, skew)

    draw.polygon(save_poly, fill=_hex_to_rgb(INK), outline=_hex_to_rgb(INK))
    draw.polygon(cancel_poly, fill=_hex_to_rgb("#ece4d4"), outline=_hex_to_rgb("#d2c6b0"))

    try:
        draw.text(((sx1 + sx2) * 0.5, (by1 + by2) * 0.5), save_label or "保存设置", font=font_btn, fill=_hex_to_rgb(WHITE_WARM), anchor="mm")
        draw.text(((cx1 + cx2) * 0.5, (by1 + by2) * 0.5), cancel_label or "取消", font=font_btn, fill=_hex_to_rgb(INK2), anchor="mm")
    except Exception:
        draw.text((sx1 + 16 * sc, by1 + 8 * sc), save_label or "保存设置", font=font_btn, fill=_hex_to_rgb(WHITE_WARM))
        draw.text((cx1 + 20 * sc, by1 + 8 * sc), cancel_label or "取消", font=font_btn, fill=_hex_to_rgb(INK2))

    return frame
