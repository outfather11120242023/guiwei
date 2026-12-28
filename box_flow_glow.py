# -*- coding: utf-8 -*-
"""归位 · 收纳盒径向流光边框引擎（自桌面中心向桌面四周流动，并联动 3D 鼠标下沉）。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import math
import os
import random
import time
from typing import Any, Sequence
import weakref

from PIL import Image, ImageDraw, ImageFilter

from box_tilt import apply_homography
from win32_desktop import resolve_desktop_layer_insert_after

FLOW_PULSE_HZ = 0.42
FLOW_FPS = 28

_P = ctypes.c_void_p
_I = ctypes.c_int
_U32 = ctypes.c_uint32
_LRESULT = ctypes.c_ssize_t
_WPARAM = ctypes.c_size_t
_LPARAM = ctypes.c_ssize_t
_HWND = wt.HWND

GWL_EXSTYLE = -20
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

WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3

_FLOW_CLASS = "GuiweiBoxFlowGlowWnd"
_WNDPROCTYPE = ctypes.WINFUNCTYPE(_LRESULT, _HWND, wt.UINT, _WPARAM, _LPARAM)
_FLOW_REGISTERED = False
_FLOW_WNDPROC_REF = None
_FLOW_INSTANCES: dict[int, weakref.ref[BoxFlowGlowSurface]] = {}


def _composite_clipped(dst: Image.Image, src: Image.Image, px: int, py: int) -> None:
    """安全裁剪边缘越界区域后执行 Alpha 合成，避免靠近屏幕边界负坐标抛出 ValueError。"""
    dx1 = max(0, int(px))
    dy1 = max(0, int(py))
    dx2 = min(dst.width, int(px) + src.width)
    dy2 = min(dst.height, int(py) + src.height)
    if dx2 <= dx1 or dy2 <= dy1:
        return
    sx1, sy1 = dx1 - int(px), dy1 - int(py)
    sx2, sy2 = sx1 + (dx2 - dx1), sy1 + (dy2 - dy1)
    patch = src if (sx1 == 0 and sy1 == 0 and sx2 == src.width and sy2 == src.height) else src.crop((sx1, sy1, sx2, sy2))
    dst.alpha_composite(patch, dest=(dx1, dy1))


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def _flow_wndproc(hwnd, msg, wp, lp):
    if msg == WM_MOUSEACTIVATE:
        return MA_NOACTIVATE
    return _DEF_WNDPROC(hwnd, msg, wp, lp)


try:
    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
    _DEF_WNDPROC = _USER32.DefWindowProcW
    _DEF_WNDPROC.argtypes = [_HWND, wt.UINT, _WPARAM, _LPARAM]
    _DEF_WNDPROC.restype = _LRESULT
except Exception:
    _USER32 = None  # type: ignore[assignment]
    _DEF_WNDPROC = None  # type: ignore[assignment]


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


# ---------------- 径向圆角周界采样与分流算法 ----------------

def _append_line_pts(out: list[tuple[float, float]], x0: float, y0: float, x1: float, y1: float, step: float) -> None:
    dist = math.hypot(x1 - x0, y1 - y0)
    if dist < 1e-4:
        return
    n = max(1, int(math.ceil(dist / max(2.0, step))))
    for k in range(n):
        t = k / n
        out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))


def _append_arc_pts(
    out: list[tuple[float, float]],
    cx: float,
    cy: float,
    r: float,
    ang0_deg: float,
    ang1_deg: float,
    step: float,
) -> None:
    if r <= 0.5:
        return
    arc_len = abs(math.radians(ang1_deg - ang0_deg)) * r
    n = max(4, int(math.ceil(arc_len / max(2.0, step))))
    for k in range(n):
        a = math.radians(ang0_deg + (ang1_deg - ang0_deg) * (k / n))
        out.append((cx + r * math.cos(a), cy + r * math.sin(a)))


def sample_rounded_rect_perimeter(
    bx: float,
    by: float,
    bw: float,
    bh: float,
    radius: float,
    *,
    step_px: float = 10.0,
    outset: float = 0.0,
) -> list[tuple[float, float]]:
    """沿圆角矩形外轮廓顺时针均匀重采样周界点列 P[0..N-1]（不含重复闭合点）。"""
    x1 = float(bx) - float(outset)
    y1 = float(by) - float(outset)
    w = max(4.0, float(bw) + 2.0 * float(outset))
    h = max(4.0, float(bh) + 2.0 * float(outset))
    x2 = x1 + w
    y2 = y1 + h
    r = max(0.0, min(float(radius) + float(outset), w * 0.5, h * 0.5))
    step = max(3.0, float(step_px))

    pts: list[tuple[float, float]] = []
    # 顶边 -> 右上角 -> 右边 -> 右下角 -> 底边 -> 左下角 -> 左边 -> 左上角
    _append_line_pts(pts, x1 + r, y1, x2 - r, y1, step)
    _append_arc_pts(pts, x2 - r, y1 + r, r, -90.0, 0.0, step)
    _append_line_pts(pts, x2, y1 + r, x2, y2 - r, step)
    _append_arc_pts(pts, x2 - r, y2 - r, r, 0.0, 90.0, step)
    _append_line_pts(pts, x2 - r, y2, x1 + r, y2, step)
    _append_arc_pts(pts, x1 + r, y2 - r, r, 90.0, 180.0, step)
    _append_line_pts(pts, x1, y2 - r, x1, y1 + r, step)
    _append_arc_pts(pts, x1 + r, y1 + r, r, 180.0, 270.0, step)
    if not pts:
        pts = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    return pts


def _project_branch_points(
    pts: Sequence[tuple[float, float]],
    tilt_transform: dict[str, Any] | None,
) -> list[tuple[float, float]]:
    if not tilt_transform:
        return [(float(x), float(y)) for x, y in pts]
    rect = tilt_transform.get("rect")
    fwd = tilt_transform.get("fwd_coeffs")
    if not rect or not fwd:
        return [(float(x), float(y)) for x, y in pts]
    tbx, tby = float(rect[0]), float(rect[1])
    out: list[tuple[float, float]] = []
    for px, py in pts:
        wx, wy = apply_homography(fwd, float(px) - tbx, float(py) - tby)
        out.append((tbx + wx, tby + wy))
    return out


def _build_center_box_branches(
    bx: float,
    by: float,
    bw: float,
    bh: float,
    radius: float,
    step_px: float,
    outset: float,
) -> list[dict[str, Any]]:
    """当盒子中心覆盖桌面中心时，从四边中点向四个角外扩分成 8 条对称包流分支。"""
    x1 = float(bx) - float(outset)
    y1 = float(by) - float(outset)
    w = max(4.0, float(bw) + 2.0 * float(outset))
    h = max(4.0, float(bh) + 2.0 * float(outset))
    x2 = x1 + w
    y2 = y1 + h
    cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
    r = max(0.0, min(float(radius) + float(outset), w * 0.5, h * 0.5))
    step = max(3.0, float(step_px))
    cr_off = r * (1.0 - math.cos(math.radians(45.0)))

    # 四个圆角物理最外角中点（与边中点相比距中心最远）
    tl_mid = (x1 + cr_off, y1 + cr_off)
    tr_mid = (x2 - cr_off, y1 + cr_off)
    br_mid = (x2 - cr_off, y2 - cr_off)
    bl_mid = (x1 + cr_off, y2 - cr_off)

    raw_specs: list[tuple[str, list[tuple[float, float]]]] = []

    def _seg_line_arc(sx: float, sy: float, ex: float, ey: float, acx: float, acy: float, a0: float, a1: float, end_pt: tuple[float, float]):
        p: list[tuple[float, float]] = []
        _append_line_pts(p, sx, sy, ex, ey, step)
        _append_arc_pts(p, acx, acy, r, a0, a1, step)
        p.append(end_pt)
        return p

    # 顶边中点 -> 右上角 / 左上角
    raw_specs.append(("top_to_tr", _seg_line_arc(cx, y1, x2 - r, y1, x2 - r, y1 + r, -90.0, -45.0, tr_mid)))
    raw_specs.append(("top_to_tl", _seg_line_arc(cx, y1, x1 + r, y1, x1 + r, y1 + r, -90.0, -135.0, tl_mid)))
    # 右边中点 -> 右上角 / 右下角
    raw_specs.append(("right_to_tr", _seg_line_arc(x2, cy, x2, y1 + r, x2 - r, y1 + r, 0.0, -45.0, tr_mid)))
    raw_specs.append(("right_to_br", _seg_line_arc(x2, cy, x2, y2 - r, x2 - r, y2 - r, 0.0, 45.0, br_mid)))
    # 底边中点 -> 右下角 / 左下角
    raw_specs.append(("bot_to_br", _seg_line_pts_rev := _seg_line_arc(cx, y2, x2 - r, y2, x2 - r, y2 - r, 90.0, 45.0, br_mid)))
    _ = _seg_line_pts_rev
    raw_specs.append(("bot_to_bl", _seg_line_arc(cx, y2, x1 + r, y2, x1 + r, y2 - r, 90.0, 135.0, bl_mid)))
    # 左边中点 -> 左下角 / 左上角
    raw_specs.append(("left_to_bl", _seg_line_arc(x1, cy, x1, y2 - r, x1 + r, y2 - r, 180.0, 135.0, bl_mid)))
    raw_specs.append(("left_to_tl", _seg_line_arc(x1, cy, x1, y1 + r, x1 + r, y1 + r, 180.0, 225.0, tl_mid)))

    return [{"name": nm, "pts": pts, "is_center_mode": True} for nm, pts in raw_specs if len(pts) >= 2]


def build_radial_perimeter_branches(
    perim: Sequence[tuple[float, float]],
    desktop_center: tuple[float, float],
    *,
    tilt_transform: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """从任意闭合周界点集构建自近桌面中心点流向远端的对称流光分支。"""
    n = len(perim)
    if n < 4:
        return []
    dx, dy = float(desktop_center[0]), float(desktop_center[1])
    dists = [math.hypot(px - dx, py - dy) for px, py in perim]
    i_near = min(range(n), key=lambda i: dists[i])
    i_far = max(range(n), key=lambda i: dists[i])
    if i_near == i_far:
        i_far = (i_near + n // 2) % n

    cw_steps = (i_far - i_near) % n
    ccw_steps = (i_near - i_far) % n
    pts_a = [perim[(i_near + k) % n] for k in range(cw_steps + 1)]
    pts_b = [perim[(i_near - k) % n] for k in range(ccw_steps + 1)]

    return [
        {
            "name": "branch_A",
            "pts": _project_branch_points(pts_a, tilt_transform),
            "is_center_mode": False,
        },
        {
            "name": "branch_B",
            "pts": _project_branch_points(pts_b, tilt_transform),
            "is_center_mode": False,
        },
    ]


def build_radial_box_branches(
    rect: tuple[float, float, float, float],
    desktop_center: tuple[float, float],
    *,
    radius: float = 18.0,
    step_px: float = 10.0,
    outset: float = 0.0,
    tilt_transform: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """将圆角收纳盒周界拆分为自近桌面中心点 P_near 流向远端 P_far 的对称流光分支。"""
    bx, by, bw, bh = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
    dx, dy = float(desktop_center[0]), float(desktop_center[1])
    cx, cy = bx + bw * 0.5, by + bh * 0.5

    if abs(dx - cx) <= bw * 0.18 and abs(dy - cy) <= bh * 0.18:
        branches = _build_center_box_branches(bx, by, bw, bh, radius, step_px, outset)
        for br in branches:
            br["pts"] = _project_branch_points(br["pts"], tilt_transform)
        return branches

    perim = sample_rounded_rect_perimeter(bx, by, bw, bh, radius, step_px=step_px, outset=outset)
    return build_radial_perimeter_branches(perim, (dx, dy), tilt_transform=tilt_transform)


# ---------------- 单盒局部分支流光渲染与能量质心校验 ----------------

def _prepare_branch_geom(pts: Sequence[tuple[float, float]]) -> tuple[list[tuple[float, float]], list[tuple[float, float]], list[float], float]:
    n = len(pts)
    arc_s = [0.0]
    for i in range(1, n):
        arc_s.append(arc_s[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total_s = max(1.0, arc_s[-1])
    normals: list[tuple[float, float]] = []
    for i in range(n):
        i0 = max(0, i - 1)
        i1 = min(n - 1, i + 1)
        tx = pts[i1][0] - pts[i0][0]
        ty = pts[i1][1] - pts[i0][1]
        ln = math.hypot(tx, ty)
        normals.append((-ty / ln, tx / ln) if ln > 1e-6 else (0.0, 1.0))
    return list(pts), normals, arc_s, total_s


def _draw_box_glow_local(
    branches: Sequence[dict[str, Any]],
    now: float,
    scale: float,
    *,
    mode: str = "night",
) -> tuple[Image.Image, int, int] | None:
    """在紧贴盒周界的小尺寸局部画布上绘制蓝调冰蓝暖金流光，并经 RGBa 预乘模糊消除锯齿。"""
    all_pts = [pt for br in branches for pt in br.get("pts", ())]
    if len(all_pts) < 4:
        return None
    pad = max(16, int(round(20.0 * scale)))
    min_x = int(math.floor(min(x for x, _ in all_pts))) - pad
    min_y = int(math.floor(min(y for _, y in all_pts))) - pad
    max_x = int(math.ceil(max(x for x, _ in all_pts))) + pad
    max_y = int(math.ceil(max(y for _, y in all_pts))) + pad
    lw = max(8, max_x - min_x)
    lh = max(8, max_y - min_y)

    canvas = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    od = ImageDraw.Draw(canvas, "RGBA")

    if mode == "day":
        c_deep = (48, 78, 192)
        c_body_a, c_body_b = (86, 138, 244), (170, 212, 255)
        c_crest, c_gold = (224, 242, 255), (255, 228, 138)
    else:
        c_deep = (14, 42, 138)
        c_body_a, c_body_b = (36, 98, 228), (118, 194, 255)
        c_crest, c_gold = (210, 240, 255), (255, 224, 128)

    # 统一径向流光波包：在周期 cyc in [0, 1) 内，波峰中心 u_peak 从 -0.10 单调推进至 +1.10
    cyc = (float(now) * FLOW_PULSE_HZ) % 1.0
    u_peak = -0.10 + 1.20 * cyc
    shift_px = float(now) * 44.0 * scale

    layer_specs = (
        ("deep", 11.5 * scale, 1.2 * scale, 0.0, c_deep, 0.44, 0.58),
        ("body_a", 7.4 * scale, 1.7 * scale, -0.18, c_body_a, 0.64, 0.90),
        ("body_b", 5.8 * scale, 1.9 * scale, 0.20, c_body_b, 0.68, 0.96),
        ("crest", 3.3 * scale, 1.3 * scale, -0.04, c_crest, 0.80, 1.00),
        ("gold", 2.1 * scale, 1.4 * scale, 0.11, c_gold, 0.58, 0.82),
    )

    for br_idx, br in enumerate(branches):
        raw_pts = br.get("pts") or ()
        if len(raw_pts) < 2:
            continue
        pts, normals, arc_s, total_s = _prepare_branch_geom(raw_pts)
        n = len(pts)
        is_center = bool(br.get("is_center_mode", False))
        w_scale = 0.85 if is_center else 1.0

        for s_idx, (lname, base_w, amp, lane_r, rgb, base_gain, packet_gain) in enumerate(layer_specs):
            ph = br_idx * 0.9 + s_idx * 1.4
            displaced: list[tuple[float, float, float, float, float]] = []
            for i in range(n):
                nx, ny = normals[i]
                s_i = arc_s[i]
                u_i = s_i / total_s
                wob = amp * math.sin(s_i * (0.036 / max(0.5, scale)) - float(now) * 2.8 + ph)
                off = lane_r * base_w * 0.45 * w_scale + wob
                displaced.append((
                    pts[i][0] - min_x + nx * off,
                    pts[i][1] - min_y + ny * off,
                    nx,
                    ny,
                    u_i,
                ))

            for i in range(n - 1):
                x0, y0, nx0, ny0, u0 = displaced[i]
                x1, y1, nx1, ny1, u1 = displaced[i + 1]
                u_mid = 0.5 * (u0 + u1)
                if is_center:
                    e_in = 0.55 + 0.45 * min(1.0, u_mid / 0.10)
                    e_out = 0.55 + 0.45 * min(1.0, (1.0 - u_mid) / 0.10)
                else:
                    e_in = 0.40 + 0.60 * min(1.0, u_mid / 0.08)
                    e_out = 0.36 + 0.64 * min(1.0, (1.0 - u_mid) / 0.08)
                edge_env = e_in * e_out

                packet = math.exp(-((u_mid - u_peak) ** 2) / (2.0 * (0.19 ** 2)))
                wave = 0.86 + 0.14 * math.sin((0.5 * (arc_s[i] + arc_s[i + 1]) - shift_px) * 0.022 + ph)
                if lname == "gold":
                    intensity = edge_env * (0.08 + 0.92 * packet) * packet_gain * wave
                else:
                    intensity = edge_env * (0.18 * base_gain + 0.92 * packet * packet_gain) * wave
                alpha = max(0, min(255, int(round(255.0 * intensity))))
                if alpha <= 4:
                    continue

                hw = 0.5 * base_w * w_scale * (0.72 + 0.42 * packet) * (0.65 + 0.35 * edge_env)
                poly = [
                    (x0 - nx0 * hw, y0 - ny0 * hw),
                    (x1 - nx1 * hw, y1 - ny1 * hw),
                    (x1 + nx1 * hw, y1 + ny1 * hw),
                    (x0 + nx0 * hw, y0 + ny0 * hw),
                ]
                od.polygon(poly, fill=(*rgb, alpha))

        # 沿分支单向飞行的星屑微光
        rng = random.Random(3041 + br_idx)
        spark_cnt = 2 if is_center else 5
        for _ in range(spark_cnt):
            u_sp = (cyc + rng.uniform(-0.14, 0.14)) % 1.0
            vis = min(1.0, u_sp / 0.12) * min(1.0, (1.0 - u_sp) / 0.12)
            if vis <= 0.05:
                continue
            pos = u_sp * (n - 1)
            i0 = min(n - 2, int(pos))
            frac = pos - i0
            sx = pts[i0][0] + (pts[i0 + 1][0] - pts[i0][0]) * frac - min_x
            sy = pts[i0][1] + (pts[i0 + 1][1] - pts[i0][1]) * frac - min_y
            off_n = rng.uniform(-4.5, 4.5) * scale
            sx += normals[i0][0] * off_n
            sy += normals[i0][1] * off_n
            is_gold = rng.random() < 0.36
            a_sp = int(round(205.0 * vis * (0.7 + 0.3 * math.sin(float(now) * 5.0 + br_idx))))
            r_sp = max(1.0, rng.uniform(1.4, 2.4) * scale)
            col_sp = (*c_gold, a_sp) if is_gold else (*c_crest, a_sp)
            od.ellipse([sx - r_sp, sy - r_sp, sx + r_sp, sy + r_sp], fill=col_sp)

    blur_r = max(0.8, 1.35 * scale)
    blurred = canvas.convert("RGBa").filter(ImageFilter.GaussianBlur(radius=blur_r)).convert("RGBA")
    return blurred, min_x, min_y


def compute_flow_energy_centroid(
    frame_rgba: Image.Image,
    desktop_center: tuple[float, float],
) -> tuple[tuple[float, float], float]:
    """统计流光帧的能量质心 (cx, cy) 及加权平均径向距（供验证流光从中心向外扩散）。"""
    dx, dy = float(desktop_center[0]), float(desktop_center[1])
    w, h = frame_rgba.size
    alpha_ch = frame_rgba.getchannel("A")
    bbox = alpha_ch.getbbox()
    if bbox is None:
        return (dx, dy), 0.0
    x1, y1, x2, y2 = bbox
    crop = frame_rgba.crop((x1, y1, x2, y2))
    cw, ch = crop.size
    raw = crop.tobytes()
    sum_w = 0.0
    sum_x = 0.0
    sum_y = 0.0
    sum_r = 0.0
    for py in range(ch):
        oy = y1 + py + 0.5
        row_off = py * cw * 4
        for px in range(cw):
            off = row_off + px * 4
            a = raw[off + 3]
            if a <= 8:
                continue
            r, g, b = raw[off], raw[off + 1], raw[off + 2]
            lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
            wt_val = (a / 255.0) * (0.25 + lum / 255.0)
            ox = x1 + px + 0.5
            sum_w += wt_val
            sum_x += wt_val * ox
            sum_y += wt_val * oy
            sum_r += wt_val * math.hypot(ox - dx, oy - dy)
    if sum_w <= 1e-6:
        return (dx, dy), 0.0
    return (sum_x / sum_w, sum_y / sum_w), (sum_r / sum_w)


# ---------------- 鼠标穿透 32-bit PARGB 透明覆盖层 ----------------

class BoxFlowGlowSurface:
    """全工作区鼠标穿透 32-bit PARGB 流光边框覆盖窗口（主画布与倾斜浮层之上，普通软件之下）。"""

    EX_STYLE = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE

    def __init__(self, owner_hwnd: int, x: int, y: int, width: int, height: int, *, headless: bool = False):
        self.owner_hwnd = int(owner_hwnd or 0)
        self.x = int(x)
        self.y = int(y)
        self.w = max(16, int(width))
        self.h = max(16, int(height))
        self.headless = bool(headless or _USER32 is None)
        self.hwnd: int | None = None
        self.visible = False
        self.render_calls = 0
        self.hide_calls = 0
        self.zorder_calls = 0
        self.last_image: Image.Image | None = None
        self._closed = False
        self._dc = None
        self._bits = _P()
        self._dib = None
        self._old = None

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
        self.SetWindowPos = _bind(user, "SetWindowPos", B, _HWND, _HWND, _I, _I, _I, _I, _U32)
        self.UpdateLayeredWindow = _bind(user, "UpdateLayeredWindow", B, _HWND, _P, _P, _P, _P, _P, _U32, _P, _U32)
        self.LoadCursorW = _bind(user, "LoadCursorW", _P, _P, _P)
        self._cur_arrow = self.LoadCursorW(None, ctypes.c_void_p(32512))

        self.CreateCompatibleDC = _bind(gdi, "CreateCompatibleDC", _P, _P)
        self.CreateDIBSection = _bind(gdi, "CreateDIBSection", _P, _P, _P, _U32, _P, _P, _U32)
        self.SelectObject = _bind(gdi, "SelectObject", _P, _P, _P)
        self.DeleteObject = _bind(gdi, "DeleteObject", B, _P)
        self.DeleteDC = _bind(gdi, "DeleteDC", B, _P)

        self._ensure_class()

        hwnd = self.CreateWindowExW(
            self.EX_STYLE,
            _FLOW_CLASS,
            "guiwei-box-flow-glow",
            WS_POPUP,
            self.x,
            self.y,
            self.w,
            self.h,
            self.owner_hwnd or None,
            None,
            self._hinstance,
            None,
        )
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = int(hwnd)
        _FLOW_INSTANCES[self.hwnd] = weakref.ref(self)

        info = _BitmapHeader(size=40, width=self.w, height=-self.h, planes=1, bits=32)
        self._dc = self.CreateCompatibleDC(None)
        self._dib = self.CreateDIBSection(self._dc, ctypes.byref(info), 0, ctypes.byref(self._bits), None, 0)
        if not self._dib:
            self.close()
            raise OSError("无法创建收纳盒流光画布")
        self._old = self.SelectObject(self._dc, self._dib)

    def _ensure_class(self) -> None:
        global _FLOW_REGISTERED, _FLOW_WNDPROC_REF
        if _FLOW_REGISTERED:
            return
        _FLOW_WNDPROC_REF = _WNDPROCTYPE(_flow_wndproc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = _FLOW_WNDPROC_REF
        wc.hInstance = self._hinstance
        wc.hCursor = self._cur_arrow
        wc.lpszClassName = _FLOW_CLASS
        atom = self.RegisterClassExW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:
            raise ctypes.WinError(ctypes.get_last_error())
        _FLOW_REGISTERED = True

    def sync_zorder(
        self,
        overlay_hwnd: int,
        tilt_hwnd: int = 0,
        *,
        ceiling_hwnds: Sequence[int] = (),
        show: bool = False,
    ) -> None:
        """使流光层始终位于主画布和倾斜浮层正上方、所有普通软件窗口及设置面板下方。"""
        self.zorder_calls += 1
        anchor = int(tilt_hwnd or 0) or int(overlay_hwnd or self.owner_hwnd or 0)
        if self.headless or self._closed or not self.hwnd or not anchor:
            return
        insert_after = resolve_desktop_layer_insert_after(
            anchor,
            self.hwnd,
            get_window=lambda h, cmd: int(self.GetWindow(h, cmd) or 0),
            get_exstyle=lambda h: int(self.GetWindowLongW(h, GWL_EXSTYLE) or 0),
            skip_hwnds=(int(overlay_hwnd or 0),) if tilt_hwnd else (),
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

    def render_patches(
        self,
        patches: Sequence[tuple[Image.Image, int, int]],
        *,
        overlay_hwnd: int = 0,
        tilt_hwnd: int = 0,
        ceiling_hwnds: Sequence[int] = (),
    ) -> None:
        """将各收纳盒局部流光图像快速写入全屏 PARGB DIB 并上屏。"""
        if self._closed:
            return
        if not patches:
            self.hide()
            return

        self.render_calls += 1
        self.visible = True

        if self.headless or not self.hwnd:
            full = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
            for patch, px, py in patches:
                _composite_clipped(full, patch, px, py)
            self.last_image = full
            return

        dst_base = int(self._bits.value)
        dst_stride = self.w * 4
        ctypes.memset(dst_base, 0, self.h * dst_stride)

        for patch, px, py in patches:
            rgba = patch.convert("RGBA") if patch.mode != "RGBA" else patch
            pw, ph = rgba.size
            dx1 = max(0, int(px))
            dy1 = max(0, int(py))
            dx2 = min(self.w, int(px) + pw)
            dy2 = min(self.h, int(py) + ph)
            cw, ch = dx2 - dx1, dy2 - dy1
            if cw <= 0 or ch <= 0:
                continue
            bgra = rgba.tobytes("raw", "BGRa")
            sbuf = ctypes.create_string_buffer(bgra, len(bgra))
            saddr = ctypes.addressof(sbuf)
            sx_off = (dx1 - int(px)) * 4
            sy0 = dy1 - int(py)
            src_stride = pw * 4
            row_bytes = cw * 4
            dx_off = dx1 * 4
            for r in range(ch):
                ctypes.memmove(
                    dst_base + (dy1 + r) * dst_stride + dx_off,
                    saddr + (sy0 + r) * src_stride + sx_off,
                    row_bytes,
                )

        pos = wt.POINT(self.x, self.y)
        size = wt.SIZE(self.w, self.h)
        src = wt.POINT(0, 0)
        blend_st = _Blend(0, 0, 255, 1)
        self.UpdateLayeredWindow(
            self.hwnd, None, ctypes.byref(pos), ctypes.byref(size),
            self._dc, ctypes.byref(src), 0, ctypes.byref(blend_st), 2,
        )
        self.sync_zorder(
            overlay_hwnd or self.owner_hwnd,
            tilt_hwnd=tilt_hwnd,
            ceiling_hwnds=ceiling_hwnds,
            show=True,
        )

    def hide(self) -> None:
        self.hide_calls += 1
        if self.visible:
            self.visible = False
            if not self.headless and self.hwnd:
                self.ShowWindow(self.hwnd, SW_HIDE)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.visible = False
        if self.hwnd:
            _FLOW_INSTANCES.pop(self.hwnd, None)
            if not self.headless:
                try:
                    self.DestroyWindow(self.hwnd)
                except Exception:
                    pass
            self.hwnd = None
        if not self.headless:
            try:
                if self._dib is not None and self._dc is not None:
                    self.SelectObject(self._dc, self._old)
                    self.DeleteObject(self._dib)
                if self._dc is not None:
                    self.DeleteDC(self._dc)
            except Exception:
                pass
        self._dc = self._dib = self._old = None


# ---------------- 生命周期与帧调度管理器 ----------------

class BoxFlowGlowManager:
    """管理收纳盒径向流光开关、前台遮挡省电暂停、布局与 3D 倾斜实时跟踪。"""

    def __init__(self, app: Any, *, surface: BoxFlowGlowSurface | None = None, headless: bool | None = None):
        self.app = app
        self._closed = False
        self._after_id: str | None = None
        self._paused = False
        self._next_cover_check = 0.0
        self._last_layout_sig: Any = None
        self._branch_cache: dict[str, list[dict[str, Any]]] = {}

        if surface is not None:
            self.surface = surface
        else:
            use_headless = (
                bool(headless)
                if headless is not None
                else (os.name != "nt" or getattr(app, "_win32_backend", None) is not None)
            )
            self.surface = BoxFlowGlowSurface(
                int(getattr(app, "_overlay_hwnd", 0) or 0),
                int(getattr(app, "wx", 0)),
                int(getattr(app, "wy", 0)),
                int(getattr(app, "Wp", 1280)),
                int(getattr(app, "Hp", 720)),
                headless=use_headless,
            )

        self._user32 = None
        if os.name == "nt" and getattr(app, "_win32_backend", None) is None and _USER32 is not None:
            self._user32 = _USER32
            for name, res, args in (
                ("GetForegroundWindow", wt.HWND, []),
                ("IsZoomed", wt.BOOL, [wt.HWND]),
                ("IsIconic", wt.BOOL, [wt.HWND]),
                ("GetWindowRect", wt.BOOL, [wt.HWND, ctypes.c_void_p]),
                ("GetClassNameW", ctypes.c_int, [wt.HWND, wt.LPWSTR, ctypes.c_int]),
                ("GetWindowThreadProcessId", wt.DWORD, [wt.HWND, ctypes.c_void_p]),
            ):
                fn = getattr(self._user32, name)
                fn.restype, fn.argtypes = res, args

    def is_enabled(self) -> bool:
        settings = getattr(self.app, "settings", None)
        if not isinstance(settings, dict):
            return False
        bb = (settings.get("appearance") or {}).get("box_border") or {}
        return bool(bb.get("flow_glow", False))

    def _desktop_covered(self) -> bool:
        u = self._user32
        if u is None:
            return False
        try:
            hwnd = u.GetForegroundWindow()
            if not hwnd or u.IsIconic(hwnd):
                return False
            pid = wt.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            name = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(hwnd, name, 64)
            if pid.value == os.getpid() or name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "#32769"):
                return False
            if u.IsZoomed(hwnd):
                return True
            r = wt.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            return (
                r.left <= self.app.wx
                and r.top <= self.app.wy
                and r.right >= self.app.wx + self.app.Wp
                and r.bottom >= self.app.wy + self.app.Hp
            )
        except Exception:
            return False

    def _get_scale(self) -> float:
        try:
            return max(0.5, min(4.0, float(self.app.Wp) / max(1.0, float(self.app.W))))
        except Exception:
            return 1.0

    def _collect_patches(self, now: float, scale: float) -> list[tuple[Image.Image, int, int]]:
        panel_rects = getattr(self.app, "panel_rects", None) or {}
        if not panel_rects:
            return []

        dx = float(self.app.Wp) * 0.5
        dy = float(self.app.Hp) * 0.5
        tilt_ctrl = getattr(self.app, "_box_tilt", None)
        tilt_tf = tilt_ctrl.get_active_transform() if tilt_ctrl is not None else None
        tilt_key = tilt_tf.get("key") if tilt_tf else None
        tilt_sig = (
            (tilt_key, round(float(tilt_tf["rx_deg"]), 2), round(float(tilt_tf["ry_deg"]), 2))
            if tilt_tf
            else None
        )

        box_style = str((((getattr(self.app, "settings", {}) or {}).get("interaction") or {}).get("box_style", "normal"))).strip().lower()
        # 只要布局坐标、盒子样式或倾斜角度发生变化，刷新分支缓存
        layout_sig = (
            box_style,
            tuple((k, tuple(round(float(v), 1) for v in rect)) for k, rect in panel_rects.items()),
            round(scale, 2),
            tilt_sig,
        )
        if layout_sig != self._last_layout_sig:
            self._branch_cache.clear()
            self._last_layout_sig = layout_sig

        specs = getattr(self.app, "_panel_specs", None) or {}
        hit_rects = getattr(self.app, "_box_hit_rects", None) or {}
        corner_rad = float(self.app._corner_radius()) if hasattr(self.app, "_corner_radius") else 18.0
        mode = "day" if str(((self.app.settings or {}).get("general") or {}).get("settings_ui_theme", "night")) == "day" else "night"

        patches: list[tuple[Image.Image, int, int]] = []
        for key, rect in panel_rects.items():
            bx, by, bw, bh = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
            if bw <= 4 or bh <= 4:
                continue
            sp_info = specs.get(key)
            h_info = hit_rects.get(key) or {}
            is_fan_user = box_style == "fan" and key not in ("_inbox", "_clipboard") and h_info.get("style") == "fan"
            is_fan_collapsed = bool(h_info.get("collapsed", False))
            rad = (bh * 0.5) if (is_fan_user and is_fan_collapsed) else (float(sp_info[4].corner_radius) if (sp_info and len(sp_info) > 4) else corner_rad)
            branches = self._branch_cache.get(key)
            if branches is None:
                phys_rect = (bx * scale, by * scale, bw * scale, bh * scale)
                phys_tf = None
                if tilt_key == key and tilt_tf is not None:
                    from box_tilt import compute_box_tilt_coeffs
                    _, fwd_phys = compute_box_tilt_coeffs(bw * scale, bh * scale, tilt_tf["rx_deg"], tilt_tf["ry_deg"])
                    phys_tf = {"rect": phys_rect, "fwd_coeffs": fwd_phys}
                if is_fan_user and not is_fan_collapsed:
                    from box_styles import sample_fan_perimeter
                    fan_perim = sample_fan_perimeter(
                        bx * scale,
                        by * scale,
                        scale=scale,
                        outset=1.0 * scale,
                        step_px=12.0 * scale,
                        collapsed=False,
                    )
                    branches = build_radial_perimeter_branches(fan_perim, (dx, dy), tilt_transform=phys_tf)
                else:
                    branches = build_radial_box_branches(
                        phys_rect,
                        (dx, dy),
                        radius=rad * scale,
                        step_px=12.0 * scale,
                        outset=1.0 * scale,
                        tilt_transform=phys_tf,
                    )
                self._branch_cache[key] = branches
            if not branches:
                continue
            res = _draw_box_glow_local(branches, now, scale, mode=mode)
            if res is not None:
                patches.append(res)
        return patches

    def render_frame_rgba(self, *, now: float | None = None, scale: float | None = None) -> Image.Image:
        """离屏合成完整工作区尺寸的径向流光 RGBA 帧（供测试及视觉样图导出）。"""
        t = time.monotonic() if now is None else float(now)
        sc = self._get_scale() if scale is None else float(scale)
        w = max(16, int(getattr(self.app, "Wp", 1280)))
        h = max(16, int(getattr(self.app, "Hp", 720)))
        frame = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        for patch, px, py in self._collect_patches(t, sc):
            _composite_clipped(frame, patch, px, py)
        return frame

    def _cancel_timer(self) -> None:
        if self._after_id is not None:
            root = getattr(self.app, "root", None)
            if root is not None:
                try:
                    root.after_cancel(self._after_id)
                except Exception:
                    pass
            self._after_id = None

    def _schedule_next(self, delay_ms: int) -> None:
        if self._closed or self._after_id is not None or not self.is_enabled():
            return
        root = getattr(self.app, "root", None)
        if root is not None and not getattr(self.app, "_quitting", False):
            self._after_id = root.after(max(16, int(delay_ms)), self._tick)

    def _tick(self) -> None:
        self._after_id = None
        if self._closed or getattr(self.app, "_quitting", False) or not self.is_enabled():
            self.surface.hide()
            return
        now = time.monotonic()
        if now >= self._next_cover_check:
            self._next_cover_check = now + 0.4
            self._paused = self._desktop_covered()
        if self._paused:
            self.surface.hide()
            self._schedule_next(400)
            return
        t0 = time.monotonic()
        self.step(now=t0)
        spent = (time.monotonic() - t0) * 1000.0
        target_ms = int(1000.0 / FLOW_FPS)
        self._schedule_next(max(16, int(target_ms - spent)))

    def step(self, *, now: float | None = None) -> bool:
        """渲染并上屏一帧径向流光；未启用时隐藏并返 False。"""
        if self._closed or not self.is_enabled():
            self.surface.hide()
            return False
        t = time.monotonic() if now is None else float(now)
        sc = self._get_scale()
        patches = self._collect_patches(t, sc)
        if not patches:
            self.surface.hide()
            return False
        tilt_surf = getattr(self.app, "_box_tilt_surface", None)
        tilt_hwnd = int(getattr(tilt_surf, "hwnd", 0) or 0) if (tilt_surf and getattr(tilt_surf, "visible", False)) else 0
        ceiling_fn = getattr(self.app, "_non_desktop_ceiling_hwnds", None)
        ceilings = ceiling_fn() if callable(ceiling_fn) else ()
        kwargs: dict[str, Any] = {
            "overlay_hwnd": int(getattr(self.app, "_overlay_hwnd", 0) or 0),
            "tilt_hwnd": tilt_hwnd,
        }
        if ceilings:
            kwargs["ceiling_hwnds"] = ceilings
        self.surface.render_patches(patches, **kwargs)
        return True

    def sync_settings(self) -> None:
        """开关变更后立即启停流光并刷新显示状态。"""
        if self._closed:
            return
        self._branch_cache.clear()
        self._last_layout_sig = None
        if not self.is_enabled():
            self._cancel_timer()
            self.surface.hide()
            return
        self._next_cover_check = 0.0
        self.step()
        self._schedule_next(int(1000.0 / FLOW_FPS))

    def notify_layout_changed(self, *, immediate: bool = False) -> None:
        """布局/拖动/折叠/倾斜改变时通知流光刷新位置与投影。"""
        if self._closed or not self.is_enabled():
            return
        self._last_layout_sig = None
        self._branch_cache.clear()
        if immediate and not self._paused:
            self.step()

    def sync_zorder(self, *, ceiling_hwnds: Sequence[int] = ()) -> None:
        if self._closed or not self.surface.visible:
            return
        tilt_surf = getattr(self.app, "_box_tilt_surface", None)
        tilt_hwnd = int(getattr(tilt_surf, "hwnd", 0) or 0) if (tilt_surf and getattr(tilt_surf, "visible", False)) else 0
        ceilings = ceiling_hwnds
        if not ceilings:
            ceiling_fn = getattr(self.app, "_non_desktop_ceiling_hwnds", None)
            if callable(ceiling_fn):
                ceilings = ceiling_fn()
        ov = int(getattr(self.app, "_overlay_hwnd", 0) or 0)
        try:
            self.surface.sync_zorder(ov, tilt_hwnd=tilt_hwnd, ceiling_hwnds=ceilings)
        except TypeError:
            self.surface.sync_zorder(ov, tilt_hwnd=tilt_hwnd)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_timer()
        self._branch_cache.clear()
        if self.surface is not None:
            self.surface.close()


__all__ = [
    "FLOW_FPS",
    "FLOW_PULSE_HZ",
    "BoxFlowGlowManager",
    "BoxFlowGlowSurface",
    "build_radial_box_branches",
    "compute_flow_energy_centroid",
    "sample_rounded_rect_perimeter",
]
