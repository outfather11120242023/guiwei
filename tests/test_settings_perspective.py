# -*- coding: utf-8 -*-
"""归位 · 设置页 3D 折页透视数学、逆映射与离屏渲染单元测试。"""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from settings_perspective import (  # noqa: E402
    build_skewed_button_poly,
    compose_anim_stage_frame,
    compute_stage_geometry,
    find_perspective_coeffs,
    map_point_to_source,
    map_source_to_stage,
    point_in_polygon,
    render_ceiling_image,
    render_collapsed_sidebar_shadow,
    render_subbar_flat,
    render_subbar_wall,
)
from settings_store import APPEARANCE_SUBSECTION_KEYS, APPEARANCE_SUBSECTIONS  # noqa: E402


class SettingsPerspectiveTests(unittest.TestCase):
    def test_01_homography_forward_and_inverse_accuracy(self):
        src_quad = [(0.0, 0.0), (344.0, 0.0), (344.0, 1320.0), (0.0, 1320.0)]
        dst_quad = [(0.0, 0.0), (130.0, 52.0), (130.0, 598.0), (0.0, 660.0)]
        coeffs = find_perspective_coeffs(dst_quad, src_quad)
        self.assertEqual(len(coeffs), 8)

        # 四角点与中心点正逆映射往返误差均应 < 0.5px
        test_src_pts = [
            (0.0, 0.0),
            (344.0, 0.0),
            (344.0, 1320.0),
            (0.0, 1320.0),
            (172.0, 660.0),
            (85.0, 320.0),
        ]
        for su, sv in test_src_pts:
            mapped = map_source_to_stage(su, sv, dst_quad, src_quad)
            self.assertIsNotNone(mapped)
            dx, dy = mapped
            inv = map_point_to_source(dx, dy, dst_quad, src_quad)
            self.assertIsNotNone(inv)
            ru, rv = inv
            self.assertLess(abs(ru - su), 0.5)
            self.assertLess(abs(rv - sv), 0.5)

        # 斜壁外部点必须被过滤返回 None
        self.assertIsNone(map_point_to_source(-5.0, 100.0, dst_quad, src_quad))
        self.assertIsNone(map_point_to_source(160.0, 300.0, dst_quad, src_quad))
        self.assertIsNone(map_point_to_source(65.0, 5.0, dst_quad, src_quad))

    def test_02_stage_geometry_progression_and_small_screen_bounds(self):
        # p2 收起态 (t=0)
        g0 = compute_stage_geometry(820, 660, 0.0, scale=1.0)
        self.assertEqual(g0.cur_wall_w, 0)
        self.assertEqual(g0.cur_top_depth, 0)
        self.assertEqual(g0.button_skew, 0)
        self.assertEqual(g0.content_rect[0], 0)
        self.assertEqual(g0.content_rect[1], 0)
        self.assertEqual(g0.content_rect[2], 820)
        self.assertGreater(g0.bottom_h, 40)

        # 中间过渡帧 (t=0.5)
        g5 = compute_stage_geometry(820, 660, 0.5, scale=1.0)
        self.assertGreater(g5.cur_wall_w, 0)
        self.assertGreater(g5.cur_top_depth, 0)
        self.assertGreater(g5.button_skew, 0)

        # p1 满展开态 (t=1.0) 折角坐标严格吻合
        g1 = compute_stage_geometry(820, 660, 1.0, scale=1.0)
        self.assertEqual(g1.content_rect[0], g1.cur_wall_w)
        self.assertEqual(g1.content_rect[1], g1.cur_top_depth)
        self.assertEqual(g1.wall_quad[1], g1.ceiling_quad[3])
        self.assertEqual(g1.wall_quad[2], g1.floor_quad[1])
        self.assertEqual(g1.wall_quad[3], g1.floor_quad[0])
        self.assertGreaterEqual(g1.button_skew, 8)

        # 小屏与高 DPI 极限钳制：不能出现负宽高或内容区过窄
        gs = compute_stage_geometry(440, 380, 1.0, scale=1.75)
        self.assertGreaterEqual(gs.content_rect[2], 160)
        self.assertGreaterEqual(gs.content_rect[3], 140)

        # wall_w_override 精准控制展开宽度
        go = compute_stage_geometry(900, 580, 1.0, scale=1.0, wall_w_override=140)
        self.assertEqual(go.cur_wall_w, 140)
        self.assertEqual(go.content_rect[2], 900 - 140)

    def test_03_skewed_button_polygon_and_hit_test(self):
        rect = build_skewed_button_poly(100, 500, 210, 534, 0.0)
        self.assertEqual(rect, [(100.0, 500.0), (210.0, 500.0), (210.0, 534.0), (100.0, 534.0)])
        self.assertTrue(point_in_polygon(155, 517, rect))
        self.assertFalse(point_in_polygon(90, 517, rect))

        skewed = build_skewed_button_poly(100, 500, 210, 534, 12.0)
        self.assertLess(skewed[0][0], skewed[3][0])
        self.assertTrue(point_in_polygon(155, 517, skewed))

    def test_04_render_wall_ceiling_shadow_and_hotspot_roundtrip(self):
        g0 = compute_stage_geometry(820, 660, 0.0, scale=1.0)
        self.assertIsNone(render_ceiling_image(g0))
        wall0, hs0, _ = render_subbar_wall(g0, 1.0, APPEARANCE_SUBSECTIONS, {})
        self.assertIsNone(wall0)
        self.assertEqual(hs0, {})

        sh_img = render_collapsed_sidebar_shadow(g0.shadow_w, g0.stage_h)
        self.assertIsNotNone(sh_img)
        self.assertEqual(sh_img.mode, "RGBA")
        self.assertEqual(sh_img.size, (g0.shadow_w, g0.stage_h))

        g1 = compute_stage_geometry(820, 660, 1.0, scale=1.0)
        ceil_img = render_ceiling_image(g1)
        self.assertIsNotNone(ceil_img)
        self.assertEqual(ceil_img.mode, "RGBA")
        self.assertEqual(ceil_img.size[0], g1.stage_w)

        summaries = {
            "box_wallpaper": "未启用",
            "box_border": "实线 · 1px",
            "box_color": "暖宣纸",
            "box_motion": "标准 · 全部开启",
        }
        wall_img, hotspots, (fw, fh) = render_subbar_wall(
            g1,
            1.0,
            APPEARANCE_SUBSECTIONS,
            summaries,
            active_key="box_color",
            hover_key="box_border",
            collapse_hover=True,
        )
        self.assertIsNotNone(wall_img)
        self.assertEqual(wall_img.mode, "RGBA")
        self.assertGreater(fw, 0)
        self.assertGreater(fh, 0)

        # fast=True 动画过渡帧模式：BILINEAR 透视有效输出且兼容 1x 降采样源图
        flat_img, flat_hs = render_subbar_flat(172, g1.stage_h, 1.0, APPEARANCE_SUBSECTIONS, summaries)
        half_img = flat_img.resize((flat_img.width // 2, flat_img.height // 2))
        half_hs = {k: (v[0] * 0.5, v[1] * 0.5, v[2] * 0.5, v[3] * 0.5) for k, v in flat_hs.items()}
        fast_wall, fast_out_hs, (ffw, ffh) = render_subbar_wall(
            g1,
            1.0,
            APPEARANCE_SUBSECTIONS,
            summaries,
            flat_override=(half_img, half_hs),
            fast=True,
        )
        self.assertIsNotNone(fast_wall)
        self.assertEqual(fast_wall.mode, "RGBA")
        self.assertEqual((ffw, ffh), half_img.size)
        self.assertEqual(set(fast_out_hs.keys()), {"collapse", *APPEARANCE_SUBSECTION_KEYS})

        expected_keys = {"collapse", *APPEARANCE_SUBSECTION_KEYS}
        self.assertEqual(set(hotspots.keys()), expected_keys)

        src_quad = ((0.0, 0.0), (float(fw), 0.0), (float(fw), float(fh)), (0.0, float(fh)))
        for key in expected_keys:
            x1, y1, x2, y2 = hotspots[key]
            uc, vc = (x1 + x2) * 0.5, (y1 + y2) * 0.5
            pt = map_source_to_stage(uc, vc, g1.wall_quad, src_quad)
            self.assertIsNotNone(pt, f"target {key} projection failed")
            inv = map_point_to_source(pt[0], pt[1], g1.wall_quad, src_quad)
            self.assertIsNotNone(inv, f"target {key} inverse failed")
            self.assertTrue(x1 <= inv[0] <= x2 and y1 <= inv[1] <= y2, f"hotspot {key} roundtrip out of bounds")

    def test_05_compose_anim_stage_frame_rgb_output(self):
        from PIL import Image

        g_mid = compute_stage_geometry(820, 580, 0.55, scale=1.0, wall_w_override=140)
        ceil_img = render_ceiling_image(g_mid)
        wall_img, _, _ = render_subbar_wall(g_mid, 1.0, APPEARANCE_SUBSECTIONS, {}, fast=True)
        snap = Image.new("RGBA", (680, 520), (245, 240, 230, 255))

        frame_with_snap = compose_anim_stage_frame(
            g_mid,
            1.0,
            snapshot=snap,
            wall_img=wall_img,
            ceiling_img=ceil_img,
        )
        self.assertIsNotNone(frame_with_snap)
        self.assertEqual(frame_with_snap.mode, "RGB")
        self.assertEqual(frame_with_snap.size, (g_mid.stage_w, g_mid.stage_h))

        frame_no_snap = compose_anim_stage_frame(
            g_mid,
            1.0,
            snapshot=None,
            wall_img=wall_img,
            ceiling_img=ceil_img,
        )
        self.assertIsNotNone(frame_no_snap)
        self.assertEqual(frame_no_snap.mode, "RGB")
        self.assertEqual(frame_no_snap.size, (g_mid.stage_w, g_mid.stage_h))


if __name__ == "__main__":
    unittest.main(verbosity=2)
