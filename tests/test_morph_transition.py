# -*- coding: utf-8 -*-
"""归位 · 5 块 3D 内凹窗口 ↔ 桌面散落无缝变形动效单元测试。"""

from __future__ import annotations

from pathlib import Path
import sys
import tkinter as tk
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop import parse_args  # noqa: E402
from morph_transition import (  # noqa: E402
    BLOCK_KEYS,
    DEFAULT_DESKTOP_RADIUS,
    MorphOverlay,
    RECT_POLY,
    SETTINGS_POLYS,
    collect_desktop_block_specs,
    compute_fallback_desktop_rects,
    compute_settings_block_rects,
    ease_in_out_cubic,
    evaluate_morph_frame,
    titlebar_scale_y,
)


class MorphTransitionMathTests(unittest.TestCase):
    def test_01_settings_five_blocks_seamless_seams_across_resolutions(self):
        for win_x, content_y, win_w, content_h in (
            (100.0, 96.0, 980.0, 544.0),
            (0.0, 36.0, 1469.0, 815.0),
            (40.0, 60.0, 680.0, 420.0),
        ):
            rects = compute_settings_block_rects(win_x, content_y, win_w, content_h)
            frame = evaluate_morph_frame(1.0, rects, rects)
            by_key = {b.key: b for b in frame.blocks}

            # 块 3（左斜墙）四角
            b3_tl, b3_tr, b3_br, b3_bl = by_key["block_3"].screen_poly
            # 块 4（顶斜顶）四角
            b4_tl, b4_tr, b4_br, b4_bl = by_key["block_4"].screen_poly
            # 块 5（底操作栏）四角
            b5_tl, b5_tr, b5_br, b5_bl = by_key["block_5"].screen_poly
            # 块 2（主设置页）四角
            b2_tl, b2_tr, b2_br, b2_bl = by_key["block_2"].screen_poly
            # 块 1（左导航栏）四角
            b1_tl, b1_tr, b1_br, b1_bl = by_key["block_1"].screen_poly

            # 验证所有接缝顶点严格重合（误差 < 1e-6）
            for pt_a, pt_b in (
                (b3_tl, b4_tl),
                (b3_tl, b1_tr),
                (b3_bl, b5_bl),
                (b3_bl, b1_br),
                (b3_tr, b4_bl),
                (b3_tr, b2_tl),
                (b3_br, b5_tl),
                (b3_br, b2_bl),
                (b4_br, b2_tr),
                (b5_tr, b2_br),
            ):
                self.assertAlmostEqual(pt_a[0], pt_b[0], places=5)
                self.assertAlmostEqual(pt_a[1], pt_b[1], places=5)

    def test_02_midpoint_hard_switch_and_radius_endpoints(self):
        desk = compute_fallback_desktop_rects(0, 0, 1920, 1080, scale=1.5)
        sett = compute_settings_block_rects(220, 180, 1469, 815)

        f0 = evaluate_morph_frame(0.0, desk, sett)
        self.assertFalse(f0.show_settings)
        for b in f0.blocks:
            self.assertAlmostEqual(b.radius, DEFAULT_DESKTOP_RADIUS, places=4)
            self.assertEqual(b.poly_pct, RECT_POLY)

        f_before = evaluate_morph_frame(0.49, desk, sett)
        self.assertLess(f_before.eased, 0.5)
        self.assertFalse(f_before.show_settings)

        f_mid = evaluate_morph_frame(0.5, desk, sett)
        self.assertAlmostEqual(f_mid.eased, 0.5, places=6)
        self.assertTrue(f_mid.show_settings)

        f1 = evaluate_morph_frame(1.0, desk, sett)
        self.assertTrue(f1.show_settings)
        for b in f1.blocks:
            self.assertAlmostEqual(b.radius, 0.0, places=4)
            self.assertEqual(b.poly_pct, SETTINGS_POLYS[b.key])

    def test_03_titlebar_scale_y_strict_range(self):
        self.assertEqual(titlebar_scale_y(0.0), 0.0)
        self.assertEqual(titlebar_scale_y(0.5), 0.0)
        self.assertEqual(titlebar_scale_y(0.78), 0.0)
        mid = titlebar_scale_y(0.89)
        self.assertAlmostEqual(mid, 0.5, places=4)
        self.assertEqual(titlebar_scale_y(1.0), 1.0)

    def test_04_dynamic_area_z_index_sorting_every_frame(self):
        desk = compute_fallback_desktop_rects(0, 0, 1920, 1080, scale=1.0)
        sett = compute_settings_block_rects(400, 200, 980, 544)

        for step in range(21):
            p = step / 20.0
            frame = evaluate_morph_frame(p, desk, sett)
            self.assertEqual([b.z_index for b in frame.blocks], [10, 20, 30, 40, 50])
            areas = [b.area for b in frame.blocks]
            self.assertEqual(areas, sorted(areas), f"area z-order violated at p={p}")

    def test_05_easing_monotonic_and_endpoints(self):
        self.assertEqual(ease_in_out_cubic(0.0), 0.0)
        self.assertEqual(ease_in_out_cubic(0.5), 0.5)
        self.assertEqual(ease_in_out_cubic(1.0), 1.0)
        vals = [ease_in_out_cubic(i / 20.0) for i in range(21)]
        self.assertEqual(vals, sorted(vals))

    def test_06_fallback_specs_when_desktop_has_zero_or_one_box(self):
        class _FakeCore:
            state = {"boxes": [{"id": "b1", "name": "猪窝", "color": "#4f6488"}], "inbox": ["a", "b"]}
            by_id = {}

        class _FakeApp:
            wx, wy, Wp, Hp, scale = 0, 0, 1280, 720, 1.0
            panel_rects = {"inbox": (24, 420, 300, 200), "b1": (24, 24, 280, 190)}
            tile_rects = {}
            core = _FakeCore()
            toolbar_win = None

        rects, meta = collect_desktop_block_specs(_FakeApp())
        self.assertEqual(set(rects.keys()), set(BLOCK_KEYS))
        self.assertEqual(set(meta.keys()), set(BLOCK_KEYS))
        self.assertIn("待归位", meta["block_1"]["title"])
        self.assertEqual(meta["block_2"]["title"], "猪窝")
        self.assertEqual(meta["block_2"]["badge"], "01")

    def test_07_parse_args_morph_speed_and_clamp(self):
        self.assertAlmostEqual(parse_args([])["morph_speed"], 1.0)
        self.assertAlmostEqual(parse_args(["--morph-speed", "0.4"])["morph_speed"], 0.4)
        self.assertAlmostEqual(parse_args(["--morph-speed", "0.01"])["morph_speed"], 0.1)
        self.assertAlmostEqual(parse_args(["--morph-speed", "9.9"])["morph_speed"], 4.0)

    def test_08_morph_overlay_renders_keyframes_without_error(self):
        class _DummyApp:
            wx, wy, Wp, Hp, scale = 0, 0, 1280, 720, 1.0
            family = {"serif": "SimSun", "sans": "Segoe UI"}

        root = tk.Tk()
        root.withdraw()
        try:
            app = _DummyApp()
            app.root = root
            desk = compute_fallback_desktop_rects(0, 0, 1280, 720, scale=1.0)
            _, meta = collect_desktop_block_specs(app)
            ov = MorphOverlay(
                app,
                desktop_rects=desk,
                desktop_meta=meta,
                settings_win_rect=(150, 70, 980, 580),
                direction="to_settings",
                speed_scale=0.4,
            )
            ov.withdraw()
            self.assertAlmostEqual(ov.duration_s, 0.9 / 0.4, places=3)
            for p in (0.0, 0.35, 0.5, 0.65, 0.9, 1.0):
                fr = ov.render_frame(p)
                self.assertEqual(len(fr.blocks), 5)
                self.assertGreater(len(ov.canvas.find_all()), 0)
            ov.close()
        finally:
            root.destroy()

    def test_09_desktop_app_scale_property_and_animated_open_close(self):
        import tempfile
        import time
        from desktop import DesktopApp
        from settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            desk_dir = td_path / "desktop"
            data_dir = td_path / "data"
            desk_dir.mkdir()
            data_dir.mkdir()
            # 放入 2 个桌面文件以完整覆盖 core.by_id (Item 对象) 路径
            (desk_dir / "文档A.txt").write_text("a", encoding="utf-8")
            (desk_dir / "笔记B.txt").write_text("b", encoding="utf-8")

            root = tk.Tk()
            root.withdraw()
            try:
                app = DesktopApp(
                    root,
                    {
                        "data_dir": str(data_dir),
                        "desktop": str(desk_dir),
                        "no_hide_icons": True,
                        "morph_speed": 4.0,
                    },
                )
                self.assertGreaterEqual(app.scale, 1.0)
                rects, meta = collect_desktop_block_specs(app)
                self.assertEqual(set(rects.keys()), set(BLOCK_KEYS))
                self.assertEqual(set(meta.keys()), set(BLOCK_KEYS))
                target_rect = app._compute_settings_target_rect()
                self.assertEqual(len(target_rect), 4)
                self.assertGreater(target_rect[2], 300)

                # 模拟真实可见桌面走完整 0 -> 1 变形动效落地打开 SettingsDialog
                app._can_play_morph = lambda animate=None: True
                orig_present = SettingsDialog._present
                SettingsDialog._present = lambda s: s.withdraw()
                try:
                    app.open_settings_dialog("appearance", animate=True)
                    self.assertIsNotNone(app._morph_overlay)
                    deadline = time.perf_counter() + 2.0
                    while app._modal is None and time.perf_counter() < deadline:
                        root.update()
                        time.sleep(0.01)
                    self.assertIsInstance(app._modal, SettingsDialog)
                    self.assertTrue(app._modal.subbar_expanded)
                    app._modal._close()
                finally:
                    SettingsDialog._present = orig_present
                app.quit_app()
            finally:
                try:
                    root.destroy()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
