# -*- coding: utf-8 -*-
"""归位 · 纯 Python 几何布局引擎（不依赖 Tkinter / Win32）。

坐标系与 DPI 约定：
- 本模块只处理数值几何坐标，不绑定任何 UI 框架。
- 当调用方像 ``desktop.pyw`` 一样全程在**逻辑像素坐标系**下运算时（即
  ``work_w = self.W, work_h = self.H``，由物理工作区除以 ``SCALE`` 得到，
  画布绘制时再由 ``ScaledCanvas`` 乘回 ``SCALE``），应保持 ``scale=1.0``，
  避免与画布的双重缩放。
- 当调用方在**物理像素坐标系**下直接调用时，可传入实际 DPI 缩放倍率
  ``scale``（如 ``1.25``、``1.5``、``2.0``），引擎会自动将 ``margin``、
  ``gap``、``snap_threshold`` 按 ``scale`` 等比缩放。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

EPS = 1e-6

DEFAULT_MARGIN = 20.0
DEFAULT_GAP = 16.0
DEFAULT_SNAP_THRESHOLD = 42.0


@dataclass(frozen=True)
class LayoutConfig:
    """布局几何参数配置。

    Attributes:
        margin: 工作区四边留白空隙基准值（px，绝不贴边）。
        gap: 任意两个收纳盒之间的最小间距基准值（px）。
        snap_threshold: 拖动靠近工作区四角的自动吸附阈值基准值（px）。
        scale: DPI 缩放倍率。逻辑坐标系下保持 ``1.0``；物理坐标系下传实际缩放倍率。
    """

    margin: float = DEFAULT_MARGIN
    gap: float = DEFAULT_GAP
    snap_threshold: float = DEFAULT_SNAP_THRESHOLD
    scale: float = 1.0

    def __post_init__(self) -> None:
        if self.scale <= 0:
            raise ValueError("scale 必须大于 0")
        if self.margin < 0:
            raise ValueError("margin 不能为负数")
        if self.gap < 0:
            raise ValueError("gap 不能为负数")
        if self.snap_threshold < 0:
            raise ValueError("snap_threshold 不能为负数")

    @property
    def effective_margin(self) -> float:
        return float(round(self.margin * self.scale))

    @property
    def effective_gap(self) -> float:
        return float(round(self.gap * self.scale))

    @property
    def effective_snap_threshold(self) -> float:
        return float(round(self.snap_threshold * self.scale))


@dataclass(frozen=True)
class Rect:
    """轴对齐矩形（左上角坐标 + 宽高）。"""

    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.w, self.h)

    def as_xy(self) -> tuple[float, float]:
        return (self.x, self.y)


@dataclass(frozen=True)
class PlacementResult:
    """单个面板的定位结果。

    Attributes:
        x: 最终左上角 X 坐标。
        y: 最终左上角 Y 坐标。
        snapped_corner: 最终实际落入的角落名（``top_left`` / ``top_right`` /
            ``bottom_left`` / ``bottom_right``），未吸附或因碰撞避让离开角落时为 ``None``。
        relocated: 是否因与其他收纳盒碰撞而被避让移位。
        fell_back: 工作区放不下无碰撞新位置时，是否回退到了 ``fallback_pos``。
    """

    x: float
    y: float
    snapped_corner: str | None = None
    relocated: bool = False
    fell_back: bool = False

    @property
    def pos(self) -> tuple[float, float]:
        return (self.x, self.y)


RectLike = Rect | tuple[float, float, float, float] | Sequence[float]
OthersLike = Mapping[str, RectLike] | Iterable[RectLike]


def _resolve_config(
    config: LayoutConfig | None = None,
    *,
    margin: float | None = None,
    gap: float | None = None,
    snap_threshold: float | None = None,
    scale: float | None = None,
) -> LayoutConfig:
    base = config if config is not None else LayoutConfig()
    if margin is None and gap is None and snap_threshold is None and scale is None:
        return base
    return LayoutConfig(
        margin=base.margin if margin is None else float(margin),
        gap=base.gap if gap is None else float(gap),
        snap_threshold=base.snap_threshold if snap_threshold is None else float(snap_threshold),
        scale=base.scale if scale is None else float(scale),
    )


def to_rect(value: RectLike) -> Rect:
    if isinstance(value, Rect):
        return value
    return Rect(float(value[0]), float(value[1]), float(value[2]), float(value[3]))


def _iter_other_rects(others: OthersLike, ignore_key: str | None = None) -> list[Rect]:
    rects: list[Rect] = []
    if isinstance(others, Mapping):
        for key, val in others.items():
            if ignore_key is not None and key == ignore_key:
                continue
            rects.append(to_rect(val))
    else:
        for val in others:
            rects.append(to_rect(val))
    return rects


def _safe_bounds(
    w: float,
    h: float,
    work_w: float,
    work_h: float,
    eff_margin: float,
) -> tuple[float, float, float, float]:
    """计算矩形左上角在工作区内的合法范围 ``(min_x, max_x, min_y, max_y)``。"""
    if w + 2.0 * eff_margin <= work_w + EPS:
        min_x = eff_margin
        max_x = max(min_x, work_w - eff_margin - w)
    elif w <= work_w + EPS:
        center_x = max(0.0, (work_w - w) / 2.0)
        min_x = center_x
        max_x = center_x
    else:
        min_x = 0.0
        max_x = 0.0

    if h + 2.0 * eff_margin <= work_h + EPS:
        min_y = eff_margin
        max_y = max(min_y, work_h - eff_margin - h)
    elif h <= work_h + EPS:
        center_y = max(0.0, (work_h - h) / 2.0)
        min_y = center_y
        max_y = center_y
    else:
        min_y = 0.0
        max_y = 0.0

    return (min_x, max_x, min_y, max_y)


def clamp_position(
    x: float,
    y: float,
    w: float,
    h: float,
    work_w: float,
    work_h: float,
    *,
    config: LayoutConfig | None = None,
    margin: float | None = None,
    scale: float | None = None,
) -> tuple[float, float]:
    """将面板左上角裁剪到工作区内安全留白边界中。"""
    cfg = _resolve_config(config, margin=margin, scale=scale)
    min_x, max_x, min_y, max_y = _safe_bounds(w, h, work_w, work_h, cfg.effective_margin)
    cx = min(max(float(x), min_x), max_x)
    cy = min(max(float(y), min_y), max_y)
    return (cx, cy)


def rects_overlap(
    rect_a: RectLike,
    rect_b: RectLike,
    *,
    gap: float = DEFAULT_GAP,
    scale: float = 1.0,
    config: LayoutConfig | None = None,
) -> bool:
    """判断两个矩形是否重叠或间距小于最小盒间距（带 DPI 缩放）。"""
    cfg = _resolve_config(config, gap=gap if config is None else None, scale=scale if config is None else None)
    eff_gap = cfg.effective_gap
    a = to_rect(rect_a)
    b = to_rect(rect_b)
    return (
        a.x < b.right + eff_gap - EPS
        and a.right + eff_gap - EPS > b.x
        and a.y < b.bottom + eff_gap - EPS
        and a.bottom + eff_gap - EPS > b.y
    )


def has_collision(
    rect: RectLike,
    others: OthersLike,
    *,
    config: LayoutConfig | None = None,
    gap: float | None = None,
    scale: float | None = None,
    ignore_key: str | None = None,
) -> bool:
    """检查目标矩形是否与任意其他矩形发生重叠或违反最小间距。"""
    cfg = _resolve_config(config, gap=gap, scale=scale)
    target = to_rect(rect)
    for other in _iter_other_rects(others, ignore_key=ignore_key):
        if rects_overlap(target, other, config=cfg):
            return True
    return False


def snap_to_corner(
    x: float,
    y: float,
    w: float,
    h: float,
    work_w: float,
    work_h: float,
    *,
    config: LayoutConfig | None = None,
    margin: float | None = None,
    snap_threshold: float | None = None,
    scale: float | None = None,
) -> tuple[float, float, str | None]:
    """计算工作区四角的自动吸附位置（始终保留统一 ``margin`` 留白）。

    判定规则：
    - 先将输入坐标裁剪到工作区物理/逻辑边界 ``[0, work_w - w] x [0, work_h - h]``，
      这样即使拖拽略微冲出屏幕边缘，也能正确触发对应角落吸附。
    - 仅当水平方向靠近左/右边且垂直方向靠近上/下边（均在 ``effective_snap_threshold`` 内）时，
      吸附到对应角落的留白锚点；否则不吸附，仅做安全边界裁剪。

    Returns:
        ``(final_x, final_y, corner_name)``，其中 ``corner_name`` 为
        ``"top_left"`` / ``"top_right"`` / ``"bottom_left"`` / ``"bottom_right"`` 或 ``None``。
    """
    cfg = _resolve_config(config, margin=margin, snap_threshold=snap_threshold, scale=scale)
    eff_margin = cfg.effective_margin
    eff_thresh = cfg.effective_snap_threshold

    min_x, max_x, min_y, max_y = _safe_bounds(w, h, work_w, work_h, eff_margin)
    raw_max_x = max(0.0, work_w - w)
    raw_max_y = max(0.0, work_h - h)
    cx = min(max(float(x), 0.0), raw_max_x)
    cy = min(max(float(y), 0.0), raw_max_y)

    near_left = cx <= min_x + eff_thresh + EPS
    near_right = cx >= max_x - eff_thresh - EPS
    near_top = cy <= min_y + eff_thresh + EPS
    near_bottom = cy >= max_y - eff_thresh - EPS

    candidates: list[tuple[str, float, float]] = []
    if near_left and near_top:
        candidates.append(("top_left", min_x, min_y))
    if near_right and near_top:
        candidates.append(("top_right", max_x, min_y))
    if near_left and near_bottom:
        candidates.append(("bottom_left", min_x, max_y))
    if near_right and near_bottom:
        candidates.append(("bottom_right", max_x, max_y))

    if candidates:
        best_name, best_x, best_y = min(
            candidates,
            key=lambda item: ((item[1] - cx) ** 2 + (item[2] - cy) ** 2, item[0]),
        )
        return (best_x, best_y, best_name)

    clamped_x, clamped_y = clamp_position(x, y, w, h, work_w, work_h, config=cfg)
    return (clamped_x, clamped_y, None)


def _rect_collides_list(x: float, y: float, w: float, h: float, obstacles: list[Rect], eff_gap: float) -> bool:
    right = x + w + eff_gap - EPS
    bottom = y + h + eff_gap - EPS
    for o in obstacles:
        if x < o.right + eff_gap - EPS and right > o.x and y < o.bottom + eff_gap - EPS and bottom > o.y:
            return True
    return False


def _dedup_sorted_coords(values: Iterable[float], lo: float, hi: float) -> list[float]:
    filtered = [min(max(v, lo), hi) for v in values if lo - EPS <= v <= hi + EPS]
    filtered.sort()
    out: list[float] = []
    for v in filtered:
        if not out or abs(v - out[-1]) > 1e-4:
            out.append(v)
    return out


def find_nearest_valid_position(
    target_x: float,
    target_y: float,
    w: float,
    h: float,
    others: OthersLike,
    work_w: float,
    work_h: float,
    *,
    config: LayoutConfig | None = None,
    fallback_pos: tuple[float, float] | None = None,
    ignore_key: str | None = None,
) -> tuple[float, float, bool]:
    """在工作区内求解距离 ``(target_x, target_y)`` 最近的无碰撞合法位置。

    求解策略：
    1. 先将目标坐标裁剪进工作区安全留白范围，无碰撞则直接返回。
    2. 构造精确轴对齐推出候选集（所有障碍物四边扩展 ``eff_gap`` 后的紧邻坐标与工作区边界、
       目标正交投影坐标的组合），按欧氏距离平方最小选出最优解。
    3. 若精确候选无解，执行网格扫描兜底。
    4. 若整个工作区确实塞不下，回退到合法的 ``fallback_pos``（若有）并标记 ``fell_back=True``。

    Returns:
        ``(final_x, final_y, fell_back)``。
    """
    cfg = _resolve_config(config)
    eff_margin = cfg.effective_margin
    eff_gap = cfg.effective_gap
    obstacles = _iter_other_rects(others, ignore_key=ignore_key)

    min_x, max_x, min_y, max_y = _safe_bounds(w, h, work_w, work_h, eff_margin)
    tx = min(max(float(target_x), min_x), max_x)
    ty = min(max(float(target_y), min_y), max_y)

    if not _rect_collides_list(tx, ty, w, h, obstacles, eff_gap):
        return (tx, ty, False)

    raw_xs = [min_x, max_x, tx]
    raw_ys = [min_y, max_y, ty]
    for o in obstacles:
        raw_xs.append(o.x - eff_gap - w)
        raw_xs.append(o.right + eff_gap)
        raw_ys.append(o.y - eff_gap - h)
        raw_ys.append(o.bottom + eff_gap)

    cand_xs = _dedup_sorted_coords(raw_xs, min_x, max_x)
    cand_ys = _dedup_sorted_coords(raw_ys, min_y, max_y)
    # 按一维距目标点距离排序，便于剪枝加速
    cand_xs.sort(key=lambda vx: (abs(vx - tx), vx))
    cand_ys.sort(key=lambda vy: (abs(vy - ty), vy))

    best_pos: tuple[float, float] | None = None
    best_dist2 = float("inf")

    for cx in cand_xs:
        dx2 = (cx - tx) ** 2
        if dx2 > best_dist2 + EPS:
            break
        for cy in cand_ys:
            d2 = dx2 + (cy - ty) ** 2
            if d2 > best_dist2 + EPS:
                break
            if not _rect_collides_list(cx, cy, w, h, obstacles, eff_gap):
                if d2 < best_dist2 - EPS or (
                    abs(d2 - best_dist2) <= EPS
                    and (best_pos is None or (cy, cx) < (best_pos[1], best_pos[0]))
                ):
                    best_dist2 = d2
                    best_pos = (cx, cy)

    if best_pos is not None:
        return (best_pos[0], best_pos[1], False)

    # 兜底：均匀网格扫描，防止极端包围构型漏解
    step = max(8.0, eff_gap / 2.0)
    grid_xs = _frange(min_x, max_x, step)
    grid_ys = _frange(min_y, max_y, step)
    for gy in grid_ys:
        for gx in grid_xs:
            d2 = (gx - tx) ** 2 + (gy - ty) ** 2
            if d2 >= best_dist2 - EPS:
                continue
            if not _rect_collides_list(gx, gy, w, h, obstacles, eff_gap):
                best_dist2 = d2
                best_pos = (gx, gy)

    if best_pos is not None:
        return (best_pos[0], best_pos[1], False)

    # 工作区确实塞不下，回退到原合法位置
    if fallback_pos is not None:
        fx, fy = clamp_position(fallback_pos[0], fallback_pos[1], w, h, work_w, work_h, config=cfg)
        return (fx, fy, True)
    return (tx, ty, True)


def _frange(start: float, end: float, step: float) -> list[float]:
    if end < start - EPS:
        return [start]
    out: list[float] = []
    cur = start
    while cur < end - EPS:
        out.append(cur)
        cur += step
    if not out or abs(out[-1] - end) > 1e-4:
        out.append(end)
    return out


def place_panel(
    x: float,
    y: float,
    w: float,
    h: float,
    others: OthersLike,
    work_w: float,
    work_h: float,
    *,
    config: LayoutConfig | None = None,
    fallback_pos: tuple[float, float] | None = None,
    enable_corner_snap: bool = True,
    ignore_key: str | None = None,
) -> PlacementResult:
    """拖动松手（或预览）一体化定位：先执行四角留隙吸附，再执行防重叠避让。

    - 若启用角落吸附且处于吸附阈值内，优先尝试吸附到对应角落（保留 ``margin`` 空隙）。
    - 吸附结果同样经过防重叠校验：若同角已有其他收纳盒，会自动避让到最近无碰撞位置，
      绝不会两个盒子叠在同一个角落。
    - 若整个工作区放不下，回退到 ``fallback_pos``。
    """
    cfg = _resolve_config(config)
    if enable_corner_snap:
        sx, sy, corner = snap_to_corner(x, y, w, h, work_w, work_h, config=cfg)
    else:
        sx, sy = clamp_position(x, y, w, h, work_w, work_h, config=cfg)
        corner = None

    fx, fy, fell_back = find_nearest_valid_position(
        sx,
        sy,
        w,
        h,
        others,
        work_w,
        work_h,
        config=cfg,
        fallback_pos=fallback_pos,
        ignore_key=ignore_key,
    )
    relocated = (abs(fx - sx) > 1e-3) or (abs(fy - sy) > 1e-3)
    final_corner = corner if (corner is not None and not relocated and not fell_back) else None
    return PlacementResult(
        x=fx,
        y=fy,
        snapped_corner=final_corner,
        relocated=relocated,
        fell_back=fell_back,
    )


def _find_first_open_spot(
    w: float,
    h: float,
    placed: list[Rect],
    work_w: float,
    work_h: float,
    cfg: LayoutConfig,
) -> tuple[float, float, bool]:
    """为新建/未定位面板按从上到下、从左到右寻找整洁的空位。"""
    eff_margin = cfg.effective_margin
    eff_gap = cfg.effective_gap
    min_x, max_x, min_y, max_y = _safe_bounds(w, h, work_w, work_h, eff_margin)

    # 优先尝试与现有面板对齐的列/行候选，以及左上角起点
    cand_xs = [min_x]
    cand_ys = [min_y]
    for o in placed:
        cand_xs.append(o.x)
        cand_xs.append(o.right + eff_gap)
        cand_ys.append(o.y)
        cand_ys.append(o.bottom + eff_gap)

    xs = _dedup_sorted_coords(cand_xs, min_x, max_x)
    ys = _dedup_sorted_coords(cand_ys, min_y, max_y)

    # 先按列优先（与桌面收纳盒常规竖列排布一致）寻找第一个无碰撞位置
    for gx in xs:
        for gy in ys:
            if not _rect_collides_list(gx, gy, w, h, placed, eff_gap):
                return (gx, gy, False)

    # 若对齐点未找到，退回通用最近无碰撞位置求解（含网格扫描）
    return find_nearest_valid_position(min_x, min_y, w, h, placed, work_w, work_h, config=cfg)


def relayout_panels(
    panels: Sequence[tuple[str, float, float]],
    work_w: float,
    work_h: float,
    *,
    config: LayoutConfig | None = None,
) -> dict[str, tuple[float, float]]:
    """重新排列所有面板：按列整齐排布，并严格保证边界留白与互不重叠。"""
    cfg = _resolve_config(config)
    eff_margin = cfg.effective_margin
    eff_gap = cfg.effective_gap

    result: dict[str, tuple[float, float]] = {}
    placed: list[Rect] = []

    cols: list[dict] = []
    avail_h = max(1.0, work_h - 2.0 * eff_margin)
    for key, w, h in panels:
        w, h = float(w), float(h)
        added = False
        for col in cols:
            if col["h"] + eff_gap + h <= avail_h + EPS:
                col["items"].append((key, w, h))
                col["h"] += eff_gap + h
                col["w"] = max(col["w"], w)
                added = True
                break
        if not added:
            cols.append({"w": w, "h": h, "items": [(key, w, h)]})

    cur_x = eff_margin
    for col in cols:
        cur_y = eff_margin
        for key, w, h in col["items"]:
            fx, fy, _ = find_nearest_valid_position(cur_x, cur_y, w, h, placed, work_w, work_h, config=cfg)
            result[key] = (fx, fy)
            placed.append(Rect(fx, fy, w, h))
            cur_y = fy + h + eff_gap
        cur_x += col["w"] + eff_gap

    return result


def has_any_overlap(
    rects: Mapping[str, RectLike] | Sequence[RectLike],
    *,
    config: LayoutConfig | None = None,
    gap: float | None = None,
    scale: float | None = None,
) -> bool:
    """检查一组矩形中是否存在任意两两重叠或间距不足。"""
    cfg = _resolve_config(config, gap=gap, scale=scale)
    items = _iter_other_rects(rects)
    n = len(items)
    for i in range(n):
        for j in range(i + 1, n):
            if rects_overlap(items[i], items[j], config=cfg):
                return True
    return False


def resolve_layout(
    panels: Sequence[tuple[str, float, float]],
    desired_positions: Mapping[str, tuple[float, float]] | None,
    work_w: float,
    work_h: float,
    *,
    config: LayoutConfig | None = None,
    priority_key: str | None = None,
    fallback_positions: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, tuple[float, float]]:
    """全局无重叠消解与自动补位。

    适用场景：
    - 启动加载 ``desktop.json`` 恢复布局（清除历史重叠/越界）；
    - 盒子展开/折叠或图标增减导致尺寸变化（通过 ``priority_key`` 优先保持操作盒不动，
      将受影响的相邻盒子推开到最近无碰撞位置）；
    - 新建盒子（不在 ``desired_positions`` 中的 key 自动寻找整洁空位）；
    - 全部展开 / 重排。

    Args:
        panels: ``[(key, w, h), ...]`` 面板尺寸列表。
        desired_positions: 已有面板的期望左上角坐标 ``{key: (x, y)}``；为空时执行整洁重排。
        work_w: 工作区宽。
        work_h: 工作区高。
        config: 布局参数配置。
        priority_key: 优先保留位置的面板 key（如刚展开/刚拖动的盒子）。
        fallback_positions: 可选回退坐标映射（当某个面板无处安放时回退）。

    Returns:
        ``{key: (x, y)}`` 严格无重叠（在空间允许下）且位于安全边界内的布局坐标。
    """
    cfg = _resolve_config(config)
    if not panels:
        return {}

    desired = dict(desired_positions or {})
    if not desired:
        return relayout_panels(panels, work_w, work_h, config=cfg)

    fallbacks = dict(fallback_positions or {})
    panel_list = [(str(k), float(w), float(h)) for k, w, h in panels]
    panel_map = {k: (w, h) for k, w, h in panel_list}

    # 规划放置顺序：
    # 1. priority_key（若有期望位置）最先固定
    # 2. 其余已有期望位置的面板按原顺序依次放置
    # 3. 无期望位置的新建面板最后自动补位
    ordered_existing: list[tuple[str, float, float]] = []
    missing_panels: list[tuple[str, float, float]] = []

    if priority_key is not None and priority_key in panel_map and priority_key in desired:
        pw, ph = panel_map[priority_key]
        ordered_existing.append((priority_key, pw, ph))

    for key, w, h in panel_list:
        if key == priority_key and key in desired:
            continue
        if key in desired:
            ordered_existing.append((key, w, h))
        else:
            missing_panels.append((key, w, h))

    result: dict[str, tuple[float, float]] = {}
    placed_rects: dict[str, Rect] = {}
    any_fallback = False

    for key, w, h in ordered_existing:
        dx, dy = desired[key]
        fb = fallbacks.get(key)
        fx, fy, fell_back = find_nearest_valid_position(
            dx,
            dy,
            w,
            h,
            placed_rects,
            work_w,
            work_h,
            config=cfg,
            fallback_pos=fb,
        )
        if fell_back:
            any_fallback = True
        result[key] = (fx, fy)
        placed_rects[key] = Rect(fx, fy, w, h)

    for key, w, h in missing_panels:
        fx, fy, fell_back = _find_first_open_spot(
            w, h, list(placed_rects.values()), work_w, work_h, cfg
        )
        if fell_back:
            any_fallback = True
        result[key] = (fx, fy)
        placed_rects[key] = Rect(fx, fy, w, h)

    # 若贪心顺序导致某些面板放不下而产生重叠，尝试一次全局重排看能否得到无碰撞解
    if any_fallback and has_any_overlap(placed_rects, config=cfg):
        repacked = relayout_panels(panel_list, work_w, work_h, config=cfg)
        repacked_rects = {k: Rect(repacked[k][0], repacked[k][1], panel_map[k][0], panel_map[k][1]) for k in panel_map}
        if not has_any_overlap(repacked_rects, config=cfg):
            return repacked

    return result


def px_to_ratio(x: float, y: float, work_w: float, work_h: float) -> tuple[float, float]:
    """将工作区像素坐标换算为 ``desktop.json`` 归一化比例坐标。"""
    return (float(x) / max(1.0, float(work_w)), float(y) / max(1.0, float(work_h)))


def ratio_to_px(
    rx: float,
    ry: float,
    w: float,
    h: float,
    work_w: float,
    work_h: float,
    *,
    config: LayoutConfig | None = None,
) -> tuple[float, float]:
    """将 ``desktop.json`` 归一化比例坐标换算回工作区安全边界内像素坐标。"""
    raw_x = round(float(rx) * float(work_w))
    raw_y = round(float(ry) * float(work_h))
    return clamp_position(raw_x, raw_y, w, h, work_w, work_h, config=config)


__all__ = [
    "DEFAULT_GAP",
    "DEFAULT_MARGIN",
    "DEFAULT_SNAP_THRESHOLD",
    "EPS",
    "LayoutConfig",
    "PlacementResult",
    "Rect",
    "clamp_position",
    "find_nearest_valid_position",
    "has_any_overlap",
    "has_collision",
    "place_panel",
    "px_to_ratio",
    "ratio_to_px",
    "rects_overlap",
    "relayout_panels",
    "resolve_layout",
    "snap_to_corner",
    "to_rect",
]
