# -*- coding: utf-8 -*-
"""layout_engine 几何布局引擎单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from layout_engine import (  # noqa: E402
    LayoutConfig,
    Rect,
    clamp_position,
    find_nearest_valid_position,
    has_any_overlap,
    has_collision,
    place_panel,
    px_to_ratio,
    ratio_to_px,
    rects_overlap,
    relayout_panels,
    resolve_layout,
    snap_to_corner,
)


class TestCornerSnap(unittest.TestCase):
    def setUp(self):
        self.cfg = LayoutConfig(margin=20, gap=16, snap_threshold=42, scale=1.0)
        self.work_w = 1920.0
        self.work_h = 1040.0
        self.w = 360.0
        self.h = 240.0

    def test_snap_all_four_corners_with_margin(self):
        # 左上角阈值内
        x, y, corner = snap_to_corner(50, 48, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertEqual(corner, "top_left")
        self.assertEqual((x, y), (20.0, 20.0))

        # 右上角阈值内
        right_anchor = self.work_w - 20.0 - self.w
        x, y, corner = snap_to_corner(right_anchor - 35, 45, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertEqual(corner, "top_right")
        self.assertEqual((x, y), (right_anchor, 20.0))

        # 左下角阈值内
        bottom_anchor = self.work_h - 20.0 - self.h
        x, y, corner = snap_to_corner(58, bottom_anchor - 40, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertEqual(corner, "bottom_left")
        self.assertEqual((x, y), (20.0, bottom_anchor))

        # 右下角阈值内
        x, y, corner = snap_to_corner(
            right_anchor - 20, bottom_anchor - 25, self.w, self.h, self.work_w, self.work_h, config=self.cfg
        )
        self.assertEqual(corner, "bottom_right")
        self.assertEqual((x, y), (right_anchor, bottom_anchor))

    def test_snap_when_dragged_past_screen_edges(self):
        # 拖出左上角屏幕外，仍应吸附到留白锚点，绝不贴边
        x, y, corner = snap_to_corner(-80, -60, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertEqual(corner, "top_left")
        self.assertEqual((x, y), (20.0, 20.0))

        # 拖出右下角屏幕外
        x, y, corner = snap_to_corner(self.work_w + 100, self.work_h + 100, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertEqual(corner, "bottom_right")
        self.assertEqual((x, y), (self.work_w - 20.0 - self.w, self.work_h - 20.0 - self.h))

    def test_no_false_snap_outside_threshold_or_single_edge(self):
        # 仅靠近左边但纵坐标在中间：不误吸
        x, y, corner = snap_to_corner(25, 400, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertIsNone(corner)
        self.assertEqual((x, y), (25.0, 400.0))

        # 仅靠近上边但横坐标在中间：不误吸
        x, y, corner = snap_to_corner(700, 22, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertIsNone(corner)
        self.assertEqual((x, y), (700.0, 22.0))

        # 刚好在阈值之外（min_x + threshold + 1 = 63）：不误吸
        x, y, corner = snap_to_corner(63, 25, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertIsNone(corner)
        self.assertEqual((x, y), (63.0, 25.0))

        # 工作区正中央：不误吸
        x, y, corner = snap_to_corner(780, 380, self.w, self.h, self.work_w, self.work_h, config=self.cfg)
        self.assertIsNone(corner)
        self.assertEqual((x, y), (780.0, 380.0))


class TestCollisionAndPlacement(unittest.TestCase):
    def setUp(self):
        self.cfg = LayoutConfig(margin=20, gap=16, snap_threshold=42, scale=1.0)
        self.work_w = 1920.0
        self.work_h = 1040.0

    def test_gap_boundary_detection(self):
        a = Rect(20, 20, 360, 200)
        # 间距正好 16px：合法无碰撞
        b_ok = Rect(20 + 360 + 16, 20, 360, 200)
        self.assertFalse(rects_overlap(a, b_ok, config=self.cfg))
        # 间距 15px（小于最小间距 16px）：判定冲突
        b_too_close = Rect(20 + 360 + 15, 20, 360, 200)
        self.assertTrue(rects_overlap(a, b_too_close, config=self.cfg))

    def test_two_box_collision_avoidance(self):
        others = {"a": (200, 200, 360, 200)}
        # 拖到与 a 重叠的位置，应自动推到最近无碰撞位置且满足最小间距
        res = place_panel(
            240, 220, 360, 200, others, self.work_w, self.work_h,
            config=self.cfg, fallback_pos=(800, 200), enable_corner_snap=False,
        )
        self.assertTrue(res.relocated)
        self.assertFalse(res.fell_back)
        self.assertFalse(has_collision((res.x, res.y, 360, 200), others, config=self.cfg))

    def test_same_corner_snap_prevents_overlap(self):
        # 盒子 A 已占左上角 (20, 20)
        others = {"a": (20, 20, 360, 200)}
        # 盒子 B 也拖向左上角阈值内，试图吸附左上角
        res = place_panel(
            35, 30, 360, 200, others, self.work_w, self.work_h,
            config=self.cfg, fallback_pos=(800, 400), enable_corner_snap=True,
        )
        self.assertIsNone(res.snapped_corner)
        self.assertTrue(res.relocated)
        self.assertFalse(res.fell_back)
        self.assertFalse(has_collision((res.x, res.y, 360, 200), others, config=self.cfg))
        # 最近位置应紧贴 A 正下方 (20, 236)（距 (20,20) 为 216 < 右侧 376）
        self.assertEqual((res.x, res.y), (20.0, 236.0))

    def test_multi_box_dense_avoidance(self):
        others = {
            "b1": (20, 20, 360, 200),
            "b2": (396, 20, 360, 200),
            "b3": (20, 236, 360, 200),
            "b4": (396, 236, 360, 200),
        }
        # 拖到四盒交界处
        res = place_panel(
            250, 150, 360, 200, others, self.work_w, self.work_h,
            config=self.cfg, fallback_pos=(1000, 500),
        )
        self.assertFalse(res.fell_back)
        self.assertFalse(has_collision((res.x, res.y, 360, 200), others, config=self.cfg))
        self.assertGreaterEqual(res.x, 20.0)
        self.assertGreaterEqual(res.y, 20.0)
        self.assertLessEqual(res.x + 360.0, self.work_w - 20.0)
        self.assertLessEqual(res.y + 200.0, self.work_h - 20.0)

    def test_fallback_when_workspace_completely_full(self):
        # 工作区仅 800x600，放一个 360x540 在左侧，再放一个 360x540 在右侧，已无处可塞第三个 360x300
        work_w, work_h = 800.0, 600.0
        others = {
            "left": (20, 20, 360, 540),
            "right": (396, 20, 360, 540),
        }
        fallback = (100.0, 100.0)
        fx, fy, fell_back = find_nearest_valid_position(
            200, 200, 360, 300, others, work_w, work_h, config=self.cfg, fallback_pos=fallback
        )
        self.assertTrue(fell_back)
        self.assertEqual((fx, fy), fallback)


class TestResolveLayoutAndExpand(unittest.TestCase):
    def setUp(self):
        self.cfg = LayoutConfig(margin=20, gap=16, snap_threshold=42, scale=1.0)
        self.work_w = 1920.0
        self.work_h = 1040.0

    def test_expand_pushes_neighbor_without_overlap(self):
        # 盒子 A 折叠时高 56 在 (20, 20)，盒子 B 在 (20, 92)
        # 现在 A 展开成高 320，指定 priority_key="a"
        panels = [("a", 360, 320), ("b", 360, 220), ("_inbox", 360, 220)]
        desired = {"a": (20, 20), "b": (20, 92), "_inbox": (396, 20)}

        resolved = resolve_layout(panels, desired, self.work_w, self.work_h, config=self.cfg, priority_key="a")
        # A 保持原位
        self.assertEqual(resolved["a"], (20.0, 20.0))
        # B 被推开到 A 下方留足 16px 间距
        self.assertEqual(resolved["b"], (20.0, 356.0))
        rects = {k: (resolved[k][0], resolved[k][1], w, h) for k, w, h in panels}
        self.assertFalse(has_any_overlap(rects, config=self.cfg))

    def test_expand_all_resolves_all_overlaps(self):
        # 5 个原本折叠竖排的盒子全部展开
        panels = [(f"b{i}", 360, 280) for i in range(5)]
        desired = {f"b{i}": (20, 20 + i * 72) for i in range(5)}
        resolved = resolve_layout(panels, desired, self.work_w, self.work_h, config=self.cfg)
        rects = {k: (resolved[k][0], resolved[k][1], w, h) for k, w, h in panels}
        self.assertFalse(has_any_overlap(rects, config=self.cfg))
        for k, (x, y, w, h) in rects.items():
            self.assertGreaterEqual(x, 20.0, msg=k)
            self.assertGreaterEqual(y, 20.0, msg=k)
            self.assertLessEqual(x + w, self.work_w - 20.0, msg=k)
            self.assertLessEqual(y + h, self.work_h - 20.0, msg=k)

    def test_load_corrupt_overlapping_layout_and_new_box(self):
        # 模拟从 desktop.json 恢复时存在重叠、负越界，外加一个新建盒子 "new_box"
        panels = [
            ("b1", 360, 220),
            ("b2", 360, 220),
            ("b3", 430, 260),
            ("new_box", 360, 120),
        ]
        desired = {
            "b1": (-50, -30),
            "b2": (10, 15),
            "b3": (1800, 950),
        }
        resolved = resolve_layout(panels, desired, self.work_w, self.work_h, config=self.cfg)
        self.assertEqual(set(resolved.keys()), {"b1", "b2", "b3", "new_box"})
        rects = {k: (resolved[k][0], resolved[k][1], w, h) for k, w, h in panels}
        self.assertFalse(has_any_overlap(rects, config=self.cfg))
        for k, (x, y, w, h) in rects.items():
            self.assertGreaterEqual(x, 20.0, msg=k)
            self.assertGreaterEqual(y, 20.0, msg=k)
            self.assertLessEqual(x + w, self.work_w - 20.0, msg=k)
            self.assertLessEqual(y + h, self.work_h - 20.0, msg=k)

    def test_relayout_panels_no_overlap(self):
        panels = [(f"b{i}", 360 if i % 2 == 0 else 430, 220) for i in range(8)]
        resolved = relayout_panels(panels, self.work_w, self.work_h, config=self.cfg)
        rects = {k: (resolved[k][0], resolved[k][1], w, h) for k, w, h in panels}
        self.assertFalse(has_any_overlap(rects, config=self.cfg))


class TestBoundaryAndDpiScaling(unittest.TestCase):
    def test_clamp_out_of_bounds_and_oversized_panel(self):
        cfg = LayoutConfig(margin=20, gap=16, scale=1.0)
        self.assertEqual(clamp_position(-100, -50, 360, 200, 1920, 1040, config=cfg), (20.0, 20.0))
        self.assertEqual(clamp_position(2500, 1500, 360, 200, 1920, 1040, config=cfg), (1540.0, 820.0))
        # 超大面板不崩溃且不翻转
        cx, cy = clamp_position(50, 50, 500, 400, 480, 380, config=cfg)
        self.assertEqual((cx, cy), (0.0, 0.0))

    def test_dpi_scaling_variants(self):
        for scale in (1.0, 1.25, 1.5, 2.0):
            cfg = LayoutConfig(margin=20, gap=16, snap_threshold=42, scale=scale)
            eff_m = round(20 * scale)
            eff_g = round(16 * scale)
            eff_t = round(42 * scale)
            self.assertEqual(cfg.effective_margin, eff_m)
            self.assertEqual(cfg.effective_gap, eff_g)
            self.assertEqual(cfg.effective_snap_threshold, eff_t)

            work_w = 1920.0 * scale
            work_h = 1040.0 * scale
            w = 360.0 * scale
            h = 200.0 * scale

            # 阈值内吸附到按 DPI 缩放后的留白锚点
            sx, sy, corner = snap_to_corner(eff_m + eff_t, eff_m + eff_t, w, h, work_w, work_h, config=cfg)
            self.assertEqual(corner, "top_left")
            self.assertEqual((sx, sy), (float(eff_m), float(eff_m)))

            # 阈值外 1px 不误吸
            _, _, no_corner = snap_to_corner(eff_m + eff_t + 1, eff_m + eff_t, w, h, work_w, work_h, config=cfg)
            self.assertIsNone(no_corner)

            # 同角防叠后间距正好满足 eff_g
            others = {"a": (eff_m, eff_m, w, h)}
            res = place_panel(eff_m + 5, eff_m + 5, w, h, others, work_w, work_h, config=cfg)
            self.assertEqual((res.x, res.y), (float(eff_m), float(eff_m + h + eff_g)))
            self.assertFalse(has_collision((res.x, res.y, w, h), others, config=cfg))

    def test_ratio_roundtrip(self):
        cfg = LayoutConfig(margin=20, gap=16, scale=1.0)
        rx, ry = px_to_ratio(400, 300, 1920, 1040)
        px, py = ratio_to_px(rx, ry, 360, 200, 1920, 1040, config=cfg)
        self.assertEqual((px, py), (400.0, 300.0))


if __name__ == "__main__":
    unittest.main()
