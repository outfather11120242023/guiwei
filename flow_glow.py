# -*- coding: utf-8 -*-
"""《星月夜》共享流光引擎（供设置面板与收纳盒流光边框共同复用）。

职责：
1. 生成昼夜双模式 512x96 蓝调梵高油画丝绸平铺纹理（deep / body / crest，支持 numpy 可选回退）；
2. 构建主面板 7 股羽浪 + 左侧新月弧与上下尖端微挑羽丝路径；
3. 提供通用路径重采样 / 法线与宽带预处理函数，以及 CPU 路径渲染器。
"""

from __future__ import annotations

import math
import random
from typing import Any, Iterable, Sequence

from PIL import Image, ImageChops, ImageDraw, ImageFilter

try:
    import numpy as np
except Exception:
    np = None  # type: ignore[assignment]


FLOW_STRIP_W = 512
FLOW_STRIP_H = 96

_STARRY_FLOW_PATHS_CACHE: list[dict[str, Any]] | None = None
_FLOW_STRIP_CACHE: dict[tuple[str, str], Image.Image] = {}


def clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    n = max(1, int(steps))
    for i in range(n + 1):
        t = i / n
        mt = 1.0 - t
        x = (mt ** 3) * p0[0] + 3.0 * (mt ** 2) * t * p1[0] + 3.0 * mt * (t ** 2) * p2[0] + (t ** 3) * p3[0]
        y = (mt ** 3) * p0[1] + 3.0 * (mt ** 2) * t * p1[1] + 3.0 * mt * (t ** 2) * p2[1] + (t ** 3) * p3[1]
        pts.append((x, y))
    return pts


def offset_pts(pts: Sequence[tuple[float, float]], dx: float, dy: float) -> list[tuple[float, float]]:
    return [(float(x) + dx, float(y) + dy) for x, y in pts]


def resample_path_pts(
    raw_pts: Sequence[tuple[float, float]],
    step_px: float = 8.0,
    *,
    min_step_dist: float = 0.5,
    closed: bool = False,
) -> list[tuple[float, float]]:
    """对折线路径做等步长平滑重采样，避免局部过密或长跨度出现纹理拉伸与分段纹。"""
    cleaned: list[tuple[float, float]] = []
    for px, py in raw_pts:
        fx, fy = float(px), float(py)
        if not cleaned or math.hypot(fx - cleaned[-1][0], fy - cleaned[-1][1]) > min_step_dist:
            cleaned.append((fx, fy))
    if len(cleaned) < 2:
        return cleaned

    if closed and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) > min_step_dist:
        cleaned.append(cleaned[0])

    if step_px <= 0.0:
        return cleaned

    dense: list[tuple[float, float]] = [cleaned[0]]
    for px, py in cleaned[1:]:
        x0, y0 = dense[-1]
        dist = math.hypot(px - x0, py - y0)
        if dist <= min_step_dist:
            continue
        steps = max(1, int(math.ceil(dist / step_px)))
        for k in range(1, steps + 1):
            f = k / steps
            dense.append((x0 + (px - x0) * f, y0 + (py - y0) * f))
    return dense


def _interp_width(w_points: Sequence[float] | None, w_start: float, w_end: float, t_i: float) -> float:
    if w_points and len(w_points) >= 2:
        pos_w = clamp01(t_i) * (len(w_points) - 1)
        idx_w = min(len(w_points) - 2, int(pos_w))
        frac_w = pos_w - idx_w
        return float(w_points[idx_w]) * (1.0 - frac_w) + float(w_points[idx_w + 1]) * frac_w
    return w_start + (w_end - w_start) * clamp01(t_i)


def prepare_flow_paths(
    paths: Sequence[dict[str, Any]],
    *,
    min_step_dist: float = 0.5,
    resample_step: float | None = None,
) -> list[dict[str, Any]]:
    """预处理流光路径：计算累计弧长、单位法线、变宽包络并按深度从远到近排序。"""
    prepared: list[dict[str, Any]] = []
    for spec in paths:
        raw_pts = spec.get("pts", ())
        closed = bool(spec.get("closed", False))
        if resample_step is not None and resample_step > 0.0:
            pts = resample_path_pts(raw_pts, step_px=resample_step, min_step_dist=min_step_dist, closed=closed)
        else:
            pts = []
            for px, py in raw_pts:
                fx, fy = float(px), float(py)
                if not pts or math.hypot(fx - pts[-1][0], fy - pts[-1][1]) > min_step_dist:
                    pts.append((fx, fy))
            if closed and len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) > min_step_dist:
                pts.append(pts[0])
        if len(pts) < 2:
            continue

        arc_s = [0.0]
        for i in range(1, len(pts)):
            dx = pts[i][0] - pts[i - 1][0]
            dy = pts[i][1] - pts[i - 1][1]
            arc_s.append(arc_s[-1] + math.hypot(dx, dy))
        total_s = max(1e-3, arc_s[-1])

        n = len(pts)
        normals: list[tuple[float, float]] = []
        for i in range(n):
            if closed and n >= 3:
                prev_idx = (i - 1) if i > 0 else (n - 2)
                next_idx = (i + 1) if i < n - 1 else 1
                tx = pts[next_idx][0] - pts[prev_idx][0]
                ty = pts[next_idx][1] - pts[prev_idx][1]
            else:
                i0 = max(0, i - 1)
                i1 = min(n - 1, i + 1)
                tx = pts[i1][0] - pts[i0][0]
                ty = pts[i1][1] - pts[i0][1]
            ln = math.hypot(tx, ty)
            if ln < 1e-6:
                normals.append((0.0, 1.0))
            else:
                normals.append((-ty / ln, tx / ln))

        w_points = spec.get("width_points")
        w_start = float(spec.get("width_start", 22.0))
        w_end = float(spec.get("width_end", w_start))
        fade_in = float(spec.get("fade_in", 0.0 if closed else 0.10))
        fade_out = float(spec.get("fade_out", 0.0 if closed else 0.10))
        alpha_scale = float(spec.get("alpha_scale", 0.85))

        vertices: list[tuple[float, float, float, float, float, float, float]] = []
        for i in range(n):
            t_i = arc_s[i] / total_s
            w_val = _interp_width(w_points, w_start, w_end, t_i)
            half_w = 0.5 * w_val
            e_in = 1.0 if fade_in <= 1e-4 else min(1.0, t_i / fade_in)
            e_out = 1.0 if fade_out <= 1e-4 else min(1.0, (1.0 - t_i) / fade_out)
            edge_a = e_in * e_out
            vertices.append((
                pts[i][0],
                pts[i][1],
                normals[i][0],
                normals[i][1],
                arc_s[i],
                half_w,
                clamp01(edge_a * alpha_scale),
            ))

        layer = str(spec.get("layer", "body"))
        default_z = 8.0 if layer == "deep" else (-10.0 if layer == "crest" else 0.0)
        prepared.append({
            "name": str(spec.get("name", "")),
            "layer": layer,
            "z": float(spec.get("z", default_z)),
            "speed": float(spec.get("speed", 0.08)),
            "amp": float(spec.get("amp", 2.5)),
            "phase": float(spec.get("phase", 0.0)),
            "closed": closed,
            "gold_boost": float(spec.get("gold_boost", 1.0)),
            "verts": vertices,
            "pts": pts,
            "arc_s": arc_s,
            "total_s": total_s,
            "width_points": list(w_points) if w_points else None,
            "width_start": w_start,
            "width_end": w_end,
            "fade_in": fade_in,
            "fade_out": fade_out,
            "alpha_scale": alpha_scale,
        })

    prepared.sort(key=lambda item: -item["z"])
    return prepared


def build_flow_sparks(
    prepared_paths: Sequence[dict[str, Any]],
    *,
    count: int = 36,
    min_x: float | None = None,
    seed: int = 2027,
) -> list[dict[str, Any]]:
    """在指定 crest 流光路径上生成飞扬星屑粒子种子列表。"""
    if min_x is None:
        crest_paths = [p for p in prepared_paths if p.get("layer") == "crest" and len(p.get("pts", ())) >= 2]
    else:
        crest_paths = [
            p
            for p in prepared_paths
            if p.get("layer") == "crest"
            and len(p.get("pts", ())) >= 2
            and max(x for x, _ in p["pts"]) >= min_x
        ]
    if not crest_paths or count <= 0:
        return []

    rng = random.Random(seed)
    sparks: list[dict[str, Any]] = []
    for idx in range(count):
        cp = crest_paths[idx % len(crest_paths)]
        sparks.append({
            "pts": cp["pts"],
            "t0": rng.random(),
            "spd": rng.uniform(0.24, 0.44),
            "off_n": rng.uniform(-6.0, 6.0),
            "size": rng.uniform(10.0, 20.0),
            "gold": rng.random() < 0.34,
            "phase": rng.uniform(0.0, math.tau),
        })
    return sparks


def build_starry_flow_paths() -> list[dict[str, Any]]:
    """生成《星月夜》全包裹平滑双环流光路径：左下起势，顺畅环绕新月与主面板四面，零交叉自右上角逸出。"""
    global _STARRY_FLOW_PATHS_CACHE
    if _STARRY_FLOW_PATHS_CACHE is not None:
        return _STARRY_FLOW_PATHS_CACHE

    w_scale = 0.98

    # 1. 上环主抱流：从左下角柔润起势后紧贴新月外弧自下而上，圆润转入主面板波浪顶缘并凌空飞向右上角
    crescent_outer_pts = (
        cubic_bezier((188.0, 528.0), (14.0, 456.0), (14.0, 122.0), (192.0, 52.0), 42)
    )
    crescent_top_tip_pts = (
        cubic_bezier((126.0, 88.0), (186.0, 54.0), (272.0, 54.0), (380.0, 64.0), 18)
    )
    top_pts = (
        cubic_bezier((168.0, 64.0), (266.0, 42.0), (410.0, 76.0), (595.0, 58.0), 16)
        + cubic_bezier((595.0, 58.0), (765.0, 42.0), (912.0, 64.0), (1054.0, 40.0), 14)[1:]
        + cubic_bezier((1054.0, 40.0), (1126.0, 28.0), (1174.0, 19.0), (1210.0, 14.0), 10)[1:]
    )
    top_fork_pts = (
        cubic_bezier((740.0, 58.0), (900.0, 70.0), (1048.0, 60.0), (1198.0, 32.0), 18)
    )

    # 2. 下环主抱流：同一左下弯月尾区顺势滑入主面板波浪底缘，绕过右下角紧贴右壁腰线攀升，在右上角冲出
    crescent_bottom_tip_pts = (
        cubic_bezier((112.0, 488.0), (170.0, 524.0), (260.0, 518.0), (374.0, 496.0), 18)
    )
    bot_pts = (
        cubic_bezier((124.0, 504.0), (206.0, 528.0), (336.0, 508.0), (496.0, 484.0), 14)
        + cubic_bezier((496.0, 484.0), (656.0, 464.0), (836.0, 510.0), (968.0, 434.0), 14)[1:]
        + cubic_bezier((968.0, 434.0), (1012.0, 392.0), (980.0, 276.0), (1000.0, 168.0), 14)[1:]
        + cubic_bezier((1000.0, 168.0), (1018.0, 94.0), (1098.0, 60.0), (1202.0, 42.0), 14)[1:]
    )

    # 3. 新月内弧微光与右侧顺势同向丝绸伴流（全部切线外扬向右上，零十字交叉）
    crescent_inner_pts = cubic_bezier((196.0, 514.0), (116.0, 404.0), (116.0, 176.0), (196.0, 64.0), 34)
    right_spine_pts = (
        cubic_bezier((916.0, 456.0), (1002.0, 412.0), (996.0, 286.0), (1020.0, 162.0), 18)
        + cubic_bezier((1020.0, 162.0), (1038.0, 102.0), (1096.0, 70.0), (1180.0, 54.0), 12)[1:]
    )
    lower_wing_pts = (
        cubic_bezier((846.0, 482.0), (992.0, 452.0), (1054.0, 354.0), (1138.0, 238.0), 18)
    )
    mid_wing_pts = (
        cubic_bezier((978.0, 340.0), (1038.0, 264.0), (1098.0, 196.0), (1184.0, 130.0), 16)
    )
    upper_wing_pts = (
        cubic_bezier((998.0, 194.0), (1050.0, 142.0), (1118.0, 106.0), (1200.0, 74.0), 16)
    )

    main_specs: list[dict[str, Any]] = [
        {
            "name": "top_crown",
            "pts": top_pts,
            "w_points": [20.0, 28.0, 30.0, 34.0, 46.0, 35.0, 7.0],
            "speed": 0.090,
            "amp": 2.7,
            "phase": 0.0,
            "fade_in": 0.12,
            "fade_out": 0.22,
            "alpha_scale_deep": 0.88,
            "alpha_scale_body": 0.94,
            "alpha_scale_crest": 1.0,
            "crest_ratio": 0.43,
            "crest_offset": (-1.5, -3.0),
            "gold_boost": 1.40,
            "layers": ("deep", "body", "crest"),
        },
        {
            "name": "top_fork",
            "pts": top_fork_pts,
            "w_points": [12.0, 20.0, 24.0, 16.0, 5.5],
            "speed": 0.124,
            "amp": 2.6,
            "phase": 0.8,
            "fade_in": 0.24,
            "fade_out": 0.34,
            "alpha_scale_body": 0.66,
            "alpha_scale_crest": 0.82,
            "crest_ratio": 0.42,
            "gold_boost": 1.25,
            "layers": ("body", "crest"),
        },
        {
            "name": "right_spine",
            "pts": right_spine_pts,
            "w_points": [16.0, 28.0, 30.0, 24.0, 11.0],
            "speed": 0.080,
            "amp": 2.2,
            "phase": 1.6,
            "fade_in": 0.22,
            "fade_out": 0.28,
            "alpha_scale_deep": 0.50,
            "alpha_scale_body": 0.56,
            "layers": ("deep", "body"),
        },
        {
            "name": "upper_wing",
            "pts": upper_wing_pts,
            "w_points": [13.0, 26.0, 28.0, 18.0, 5.5],
            "speed": 0.126,
            "amp": 3.0,
            "phase": 1.3,
            "fade_in": 0.24,
            "fade_out": 0.38,
            "alpha_scale_deep": 0.58,
            "alpha_scale_body": 0.76,
            "alpha_scale_crest": 0.90,
            "crest_ratio": 0.42,
            "gold_boost": 1.28,
            "layers": ("deep", "body", "crest"),
        },
        {
            "name": "mid_wing",
            "pts": mid_wing_pts,
            "w_points": [14.0, 28.0, 30.0, 20.0, 5.5],
            "speed": 0.118,
            "amp": 3.0,
            "phase": 2.4,
            "fade_in": 0.24,
            "fade_out": 0.40,
            "alpha_scale_deep": 0.54,
            "alpha_scale_body": 0.72,
            "alpha_scale_crest": 0.86,
            "crest_ratio": 0.42,
            "gold_boost": 1.20,
            "layers": ("deep", "body", "crest"),
        },
        {
            "name": "lower_wing",
            "pts": lower_wing_pts,
            "w_points": [13.0, 26.0, 28.0, 18.0, 5.0],
            "speed": 0.128,
            "amp": 2.8,
            "phase": 3.5,
            "fade_in": 0.22,
            "fade_out": 0.40,
            "alpha_scale_body": 0.70,
            "alpha_scale_crest": 0.84,
            "crest_ratio": 0.42,
            "gold_boost": 1.20,
            "layers": ("body", "crest"),
        },
        {
            "name": "bottom_tail",
            "pts": bot_pts,
            "w_points": [18.0, 26.0, 28.0, 30.0, 36.0, 38.0, 32.0, 21.0, 6.0],
            "speed": 0.088,
            "amp": 2.7,
            "phase": 0.9,
            "fade_in": 0.14,
            "fade_out": 0.24,
            "alpha_scale_deep": 0.88,
            "alpha_scale_body": 0.94,
            "alpha_scale_crest": 1.0,
            "crest_ratio": 0.44,
            "crest_offset": (1.5, 2.5),
            "gold_boost": 1.44,
            "layers": ("deep", "body", "crest"),
        },
    ]

    # 左侧新月全弧抱环流光（紧密贴合新月真实轮廓，自左下向上流动）
    crescent_specs: list[dict[str, Any]] = [
        {
            "name": "crescent_outer_arc",
            "pts": crescent_outer_pts,
            "w_points": [15.0, 25.0, 29.0, 25.0, 17.0],
            "speed": 0.086,
            "amp": 1.4,
            "phase": 0.5,
            "fade_in": 0.12,
            "fade_out": 0.12,
            "alpha_scale_deep": 0.82,
            "alpha_scale_body": 0.90,
            "alpha_scale_crest": 0.96,
            "crest_ratio": 0.48,
            "crest_offset": (-2.0, -0.8),
            "gold_boost": 1.22,
            "layers": ("deep", "body", "crest"),
        },
        {
            "name": "crescent_inner_arc",
            "pts": crescent_inner_pts,
            "w_points": [4.5, 7.5, 9.0, 7.5, 4.5],
            "speed": 0.074,
            "amp": 0.8,
            "phase": 2.1,
            "fade_in": 0.20,
            "fade_out": 0.20,
            "alpha_scale_body": 0.20,
            "alpha_scale_crest": 0.28,
            "crest_ratio": 0.50,
            "crest_offset": (1.5, 0.0),
            "gold_boost": 0.70,
            "layers": ("body", "crest"),
        },
        {
            "name": "crescent_top_tip",
            "pts": crescent_top_tip_pts,
            "w_points": [9.0, 17.0, 16.0, 10.0],
            "speed": 0.092,
            "amp": 1.5,
            "phase": 1.1,
            "fade_in": 0.18,
            "fade_out": 0.24,
            "alpha_scale_deep": 0.70,
            "alpha_scale_body": 0.80,
            "alpha_scale_crest": 0.88,
            "crest_ratio": 0.45,
            "crest_offset": (-1.0, -2.0),
            "gold_boost": 1.12,
            "layers": ("deep", "body", "crest"),
        },
        {
            "name": "crescent_bottom_tip",
            "pts": crescent_bottom_tip_pts,
            "w_points": [9.0, 17.0, 20.0, 17.0, 10.0],
            "speed": 0.090,
            "amp": 1.5,
            "phase": 2.8,
            "fade_in": 0.18,
            "fade_out": 0.24,
            "alpha_scale_deep": 0.72,
            "alpha_scale_body": 0.84,
            "alpha_scale_crest": 0.90,
            "crest_ratio": 0.45,
            "crest_offset": (1.0, 2.2),
            "gold_boost": 1.18,
            "layers": ("deep", "body", "crest"),
        },
    ]

    paths: list[dict[str, Any]] = []
    for sp in (*main_specs, *crescent_specs):
        wp = sp["w_points"]
        layers = sp["layers"]
        crest_ratio = float(sp.get("crest_ratio", 0.36))
        crest_dx, crest_dy = sp.get("crest_offset", (-2.5, -4.5))
        gold_boost = float(sp.get("gold_boost", 1.0))

        if "deep" in layers:
            paths.append({
                "name": f"{sp['name']}_deep",
                "layer": "deep",
                "z": 8.0,
                "pts": offset_pts(sp["pts"], 4.0, 5.0),
                "width_points": [w * 1.12 * w_scale for w in wp],
                "speed": sp["speed"] * 0.55,
                "amp": sp["amp"] * 0.75,
                "phase": sp["phase"] - 0.7,
                "alpha_scale": float(sp.get("alpha_scale_deep", 0.90)),
                "fade_in": sp["fade_in"],
                "fade_out": sp["fade_out"],
                "gold_boost": gold_boost,
            })
        if "body" in layers:
            paths.append({
                "name": f"{sp['name']}_body",
                "layer": "body",
                "z": 0.0,
                "pts": list(sp["pts"]),
                "width_points": [w * w_scale for w in wp],
                "speed": sp["speed"],
                "amp": sp["amp"],
                "phase": sp["phase"],
                "alpha_scale": float(sp.get("alpha_scale_body", 0.95)),
                "fade_in": sp["fade_in"],
                "fade_out": sp["fade_out"],
                "gold_boost": gold_boost,
            })
        if "crest" in layers:
            paths.append({
                "name": f"{sp['name']}_crest",
                "layer": "crest",
                "z": -10.0,
                "pts": offset_pts(sp["pts"], crest_dx, crest_dy),
                "width_points": [w * crest_ratio * w_scale for w in wp],
                "speed": sp["speed"] * 1.60,
                "amp": sp["amp"] * 1.20,
                "phase": sp["phase"] + 1.9,
                "alpha_scale": float(sp.get("alpha_scale_crest", 0.96)),
                "fade_in": sp["fade_in"],
                "fade_out": sp["fade_out"],
                "gold_boost": gold_boost,
            })

    _STARRY_FLOW_PATHS_CACHE = paths
    return paths


def _build_grad_strip(
    w: int,
    h: int,
    c_lo: tuple[int, int, int],
    c_hi: tuple[int, int, int],
    base_a: int,
    phase_shift: float,
) -> Image.Image:
    """生成水平周期渐变底带（优先使用 numpy，缺省时纯 Pillow 精确回退）。"""
    if np is not None:
        xs = np.linspace(0.0, math.tau * 2.0, w, endpoint=False, dtype=np.float32)
        wave = 0.5 + 0.5 * np.sin(xs + phase_shift)
        grad = np.zeros((h, w, 4), dtype=np.uint8)
        for ch in range(3):
            grad[:, :, ch] = np.clip(c_lo[ch] + (c_hi[ch] - c_lo[ch]) * wave, 0, 255).astype(np.uint8)[None, :]
        grad[:, :, 3] = np.clip(base_a + 30.0 * wave, 0, 255).astype(np.uint8)[None, :]
        return Image.fromarray(np.tile(grad, (1, 3, 1)), mode="RGBA")

    row = bytearray(w * 4)
    for x in range(w):
        ang = (x / float(w)) * math.tau * 2.0 + phase_shift
        wv = 0.5 + 0.5 * math.sin(ang)
        off = x * 4
        row[off] = max(0, min(255, int(c_lo[0] + (c_hi[0] - c_lo[0]) * wv)))
        row[off + 1] = max(0, min(255, int(c_lo[1] + (c_hi[1] - c_lo[1]) * wv)))
        row[off + 2] = max(0, min(255, int(c_lo[2] + (c_hi[2] - c_lo[2]) * wv)))
        row[off + 3] = max(0, min(255, int(base_a + 30.0 * wv)))
    single = Image.frombytes("RGBA", (w, 1), bytes(row)).resize((w, h), Image.Resampling.NEAREST)
    tiled = Image.new("RGBA", (w * 3, h), (0, 0, 0, 0))
    tiled.paste(single, (0, 0))
    tiled.paste(single, (w, 0))
    tiled.paste(single, (w * 2, 0))
    return tiled


def build_flow_strip(mode: str, layer: str = "body") -> Image.Image:
    """生成 512x96 蓝调梵高油画丝绸平铺纹理：深蓝厚涂、冰蓝高光丝与克制暖金丝交织。"""
    m_norm = "day" if mode == "day" else "night"
    l_norm = layer if layer in ("deep", "body", "crest") else "body"
    key = (m_norm, l_norm)
    cached = _FLOW_STRIP_CACHE.get(key)
    if cached is not None:
        return cached

    W, H = FLOW_STRIP_W, FLOW_STRIP_H
    wide = Image.new("RGBA", (W * 3, H), (0, 0, 0, 0))

    if l_norm in ("deep", "body"):
        if m_norm == "night":
            c_lo = (10, 32, 108) if l_norm == "deep" else (26, 78, 208)
            c_hi = (28, 72, 188) if l_norm == "deep" else (74, 152, 248)
            base_a = 132 if l_norm == "deep" else 138
        else:
            c_lo = (52, 74, 178) if l_norm == "deep" else (92, 136, 240)
            c_hi = (86, 114, 226) if l_norm == "deep" else (162, 202, 255)
            base_a = 118 if l_norm == "deep" else 128
        tile_grad = _build_grad_strip(W, H, c_lo, c_hi, base_a, 0.6 if l_norm == "body" else 0.0)
        wide.alpha_composite(tile_grad)

    if l_norm == "deep":
        rng = random.Random(2141)
        palette = (
            ((10, 32, 108), (20, 58, 162), (34, 84, 202), (16, 44, 132))
            if m_norm == "night"
            else ((52, 74, 178), (76, 104, 218), (64, 90, 198), (98, 128, 236))
        )
        n_strokes, lw_lo, lw_hi, len_lo, len_hi, blur_r, peak, exp_y = 36, 9, 17, 170.0, 330.0, 3.2, 235.0, 1.25
    elif l_norm == "crest":
        rng = random.Random(6283)
        palette = (
            ((154, 218, 255), (236, 248, 255), (255, 226, 128), (192, 234, 255))
            if m_norm == "night"
            else ((198, 228, 255), (248, 252, 255), (255, 232, 144), (170, 210, 254))
        )
        n_strokes, lw_lo, lw_hi, len_lo, len_hi, blur_r, peak, exp_y = 52, 3, 6, 180.0, 340.0, 1.50, 248.0, 1.28
    else:
        rng = random.Random(3141)
        palette = (
            ((26, 78, 210), (56, 132, 246), (114, 188, 255), (194, 230, 255), (250, 216, 126))
            if m_norm == "night"
            else ((92, 138, 242), (146, 190, 252), (200, 228, 255), (236, 246, 255), (254, 228, 148))
        )
        n_strokes, lw_lo, lw_hi, len_lo, len_hi, blur_r, peak, exp_y = 62, 5, 12, 155.0, 320.0, 1.95, 240.0, 1.35

    strokes_layer = Image.new("RGBA", (W * 3, H), (0, 0, 0, 0))
    dw = ImageDraw.Draw(strokes_layer, "RGBA")
    for i in range(n_strokes):
        x0 = rng.uniform(0.0, float(W))
        y0 = rng.uniform(14.0, float(H - 14))
        length = rng.uniform(len_lo, len_hi)
        lw = rng.randint(lw_lo, lw_hi)
        amp_s = rng.uniform(0.9, 2.6)
        freq = rng.uniform(0.010, 0.021)
        ph = rng.uniform(0.0, math.tau)

        if l_norm == "crest":
            if i % 4 == 0:
                col = palette[2]
                lw = rng.randint(3, 5)
                alpha = rng.randint(182, 236)
            else:
                col = palette[0 if (i % 3 == 0) else (1 if (i % 3 == 1) else 3)]
                alpha = rng.randint(155, 235)
        elif l_norm == "body":
            if i % 8 == 0:
                col = palette[4]
                lw = rng.randint(3, 5)
                alpha = rng.randint(108, 158)
            else:
                col = palette[0 if (i % 7) in (0, 1) else (1 if (i % 7) in (2, 3) else (2 if (i % 7) in (4, 5) else 3))]
                alpha = rng.randint(140, 228)
        else:
            col = palette[0 if (i % 7) in (0, 1) else (1 if (i % 7) in (2, 3) else (2 if (i % 7) in (4, 5) else 3))]
            alpha = rng.randint(125, 200)

        rel_pts: list[tuple[float, float]] = []
        steps = max(8, int(length // 16))
        for k in range(steps + 1):
            dx = (k / steps) * length
            dy = amp_s * math.sin(dx * freq + ph)
            rel_pts.append((dx, max(8.0, min(H - 8.0, y0 + dy))))
        for tile_off in (0.0, float(W), float(W * 2)):
            dw.line([(x0 + dx + tile_off, py) for dx, py in rel_pts], fill=(*col, alpha), width=lw, joint="curve")
        if x0 + length > W:
            dw.line([(x0 + dx - float(W), py) for dx, py in rel_pts], fill=(*col, alpha), width=lw, joint="curve")

    # 在预乘 RGBa 空间模糊后再转回 RGBA，彻底消除黑底半透明渗色导致的暗灰边缝与金丝变暗
    wide.alpha_composite(strokes_layer)
    blurred = wide.convert("RGBa").filter(ImageFilter.GaussianBlur(radius=blur_r)).convert("RGBA")
    mid = blurred.crop((W, 0, W * 2, H))

    col_env = Image.new("L", (1, H), 0)
    env_vals = [int(round(peak * (math.sin(math.pi * y / float(H - 1)) ** exp_y))) for y in range(H)]
    col_env.putdata(env_vals)
    env_2d = col_env.resize((W, H), Image.Resampling.NEAREST)
    mid.putalpha(ImageChops.multiply(mid.getchannel("A"), env_2d))

    _FLOW_STRIP_CACHE[key] = mid
    return mid


def draw_flow_paths_cpu(
    target: Image.Image,
    paths: Sequence[dict[str, Any]],
    now: float,
    mode: str,
    alpha_mult: float,
    sparks: bool = True,
    *,
    layer_filter: Iterable[str] | None = None,
    spark_list: Sequence[dict[str, Any]] | None = None,
    blur_radius: float = 2.2,
) -> None:
    """CPU 路径上绘制多层蓝调油画流体丝带与可选星屑（供主面板 CPU 回退及阶段 3 边框复用）。"""
    if alpha_mult <= 0.01 or not paths:
        return

    m_norm = "day" if mode == "day" else "night"
    allowed_layers = set(layer_filter) if layer_filter is not None else None
    prepared = prepare_flow_paths(paths, resample_step=8.0)
    if not prepared:
        return

    overlay = Image.new("RGBA", target.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay, "RGBA")

    if m_norm == "night":
        pal_map = {
            "deep": ((12, 36, 118), (28, 72, 188)),
            "body": ((34, 92, 224), (102, 178, 255)),
            "crest": ((188, 228, 255), (238, 249, 255)),
        }
        gold_col = (254, 218, 122)
    else:
        pal_map = {
            "deep": ((56, 78, 184), (88, 118, 228)),
            "body": ((104, 148, 244), (182, 218, 255)),
            "crest": ((214, 236, 255), (249, 253, 255)),
        }
        gold_col = (255, 228, 138)

    for path in prepared:
        layer = path["layer"]
        if allowed_layers is not None and layer not in allowed_layers:
            continue
        pts = path["pts"]
        arc_s = path["arc_s"]
        total_s = path["total_s"]
        n = len(pts)
        if n < 2:
            continue

        amp = path["amp"]
        phase = path["phase"]
        speed = path["speed"]
        wp = path["width_points"]
        w_start = path["width_start"]
        w_end = path["width_end"]
        fade_in = path["fade_in"]
        fade_out = path["fade_out"]
        gold_boost = path["gold_boost"]
        shift_px = now * speed * float(FLOW_STRIP_W)
        closed = path["closed"]

        displaced: list[tuple[float, float, float, float, float, float]] = []
        for i in range(n):
            nx, ny = path["verts"][i][2], path["verts"][i][3]
            t_i = arc_s[i] / total_s
            wob = amp * math.sin(arc_s[i] * 0.032 - now * 2.6 + phase)
            e_in = 1.0 if fade_in <= 1e-4 else min(1.0, t_i / fade_in)
            e_out = 1.0 if fade_out <= 1e-4 else min(1.0, (1.0 - t_i) / fade_out)
            displaced.append((pts[i][0] + nx * wob, pts[i][1] + ny * wob, nx, ny, arc_s[i], e_in * e_out))

        if layer == "deep":
            sub_strands: tuple[tuple[float, float, float, tuple[int, int, int] | None, float], ...] = (
                (0.0, 0.84, 0.2, None, 1.0),
                (0.20, 0.64, 1.4, None, 1.0),
            )
            gain = 0.68
        elif layer == "crest":
            sub_strands = (
                (-0.18, 0.34, 0.6, None, 1.0),
                (0.14, 0.30, 2.2, None, 1.0),
                (0.02, 0.16, 3.7, gold_col, clamp01(0.46 * gold_boost)),
            )
            gain = 0.84
        else:
            sub_strands = (
                (-0.22, 0.56, 0.0, None, 1.0),
                (0.0, 0.62, 1.3, None, 1.0),
                (0.22, 0.50, 2.7, None, 1.0),
            )
            gain = 0.74

        cols_pair = pal_map.get(layer, pal_map["body"])
        for s_idx, (lane_r, w_ratio, ph_off, custom_col, strand_gain) in enumerate(sub_strands):
            c_rgb = custom_col if custom_col is not None else cols_pair[s_idx % 2]
            if strand_gain <= 0.02:
                continue
            for i in range(n - 1):
                x0, y0, nx0, ny0, s0, a0 = displaced[i]
                x1, y1, nx1, ny1, s1, a1 = displaced[i + 1]
                t0, t1 = s0 / total_s, s1 / total_s
                w0_t = _interp_width(wp, w_start, w_end, t0)
                w1_t = _interp_width(wp, w_start, w_end, t1)
                hw0 = 0.5 * w0_t * w_ratio
                hw1 = 0.5 * w1_t * w_ratio
                off0 = lane_r * w0_t * 0.45
                off1 = lane_r * w1_t * 0.45
                wave_arg = (0.5 * (s0 + s1) - shift_px) * (0.014 if not closed else (math.tau / max(64.0, total_s)))
                pulse = 0.84 + 0.16 * math.sin(wave_arg + ph_off)
                if custom_col is not None:
                    pulse *= 0.65 + 0.35 * math.sin(wave_arg * 1.4 - now * 1.8 + ph_off)
                a_seg = int(round(
                    255.0 * min(1.0, 0.5 * (a0 + a1) * path["alpha_scale"] * alpha_mult * pulse * gain * strand_gain)
                ))
                if a_seg <= 4:
                    continue
                c0x, c0y = x0 + nx0 * off0, y0 + ny0 * off0
                c1x, c1y = x1 + nx1 * off1, y1 + ny1 * off1
                poly = [
                    (c0x - nx0 * hw0, c0y - ny0 * hw0),
                    (c1x - nx1 * hw1, c1y - ny1 * hw1),
                    (c1x + nx1 * hw1, c1y + ny1 * hw1),
                    (c0x + nx0 * hw0, c0y + ny0 * hw0),
                ]
                od.polygon(poly, fill=(*c_rgb, a_seg))

    if sparks and (allowed_layers is None or "crest" in allowed_layers):
        active_sparks = list(spark_list) if spark_list is not None else build_flow_sparks(prepared, count=36, min_x=None)
        if not active_sparks and spark_list is None:
            active_sparks = build_flow_sparks(prepared, count=12, min_x=None)
        for sp in active_sparks:
            pts = sp["pts"]
            if len(pts) < 2:
                continue
            t = (sp["t0"] + now * sp["spd"]) % 1.0
            vis_t = clamp01((t - 0.18) / 0.82)
            twinkle = 0.65 + 0.35 * math.sin(now * 5.2 + sp.get("phase", 0.0))
            a_sp = int(round(185.0 * alpha_mult * math.sin(vis_t * math.pi) * twinkle))
            if a_sp <= 8:
                continue
            pos = t * (len(pts) - 1)
            i0 = min(len(pts) - 2, int(pos))
            frac = pos - i0
            px = pts[i0][0] + (pts[i0 + 1][0] - pts[i0][0]) * frac
            py = pts[i0][1] + (pts[i0 + 1][1] - pts[i0][1]) * frac
            tx, ty = pts[i0 + 1][0] - pts[i0][0], pts[i0 + 1][1] - pts[i0][1]
            ln = math.hypot(tx, ty)
            ux, uy = (tx / ln, ty / ln) if ln > 1e-5 else (1.0, 0.0)
            px += -uy * sp["off_n"]
            py += ux * sp["off_n"]
            sz_s = float(sp["size"]) * 0.48
            col_s = (255, 224, 128, a_sp) if sp["gold"] else (218, 240, 255, a_sp)
            od.line(
                [(px - ux * sz_s * 1.4, py - uy * sz_s * 1.4), (px + ux * sz_s * 1.4, py + uy * sz_s * 1.4)],
                fill=col_s,
                width=2,
            )

    if blur_radius > 0.05:
        overlay = overlay.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    target.alpha_composite(overlay)


__all__ = [
    "FLOW_STRIP_W",
    "FLOW_STRIP_H",
    "clamp01",
    "cubic_bezier",
    "offset_pts",
    "resample_path_pts",
    "prepare_flow_paths",
    "build_flow_sparks",
    "build_starry_flow_paths",
    "build_flow_strip",
    "draw_flow_paths_cpu",
]
