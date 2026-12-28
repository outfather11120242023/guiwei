# -*- coding: utf-8 -*-
"""box_appearance.py 单元测试：真实 Pillow 临时图片、隐藏 Tk Canvas 与可控动效调度验证。"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tkinter as tk
import unittest
from unittest import mock
import uuid

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import COLORS  # noqa: E402
from settings_store import default_settings, merge_appearance_subsection  # noqa: E402
from box_appearance import (  # noqa: E402
    BoxMotionAnimator,
    BoxStyleSpec,
    BoxWallpaperRenderer,
    DEFAULT_INK,
    LIGHT_INK,
    contrast_ratio,
    draw_box_border,
    ease_out_cubic,
    motion_speed_spec,
    plan_fold_frames,
    plan_slide_frames,
    resolve_box_style,
)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


class FakeScheduler:
    """可控的 Tk after/after_cancel 替身，便于确定性推进与取消验证。"""

    def __init__(self):
        self._seq = 0
        self.pending: dict[str, tuple[int, object]] = {}
        self.scheduled_count = 0
        self.cancelled_tokens: list[str] = []

    def after(self, ms, callback):
        self._seq += 1
        token = f"after#{self._seq}"
        self.pending[token] = (int(ms), callback)
        self.scheduled_count += 1
        return token

    def after_cancel(self, token):
        if token in self.pending:
            del self.pending[token]
            self.cancelled_tokens.append(token)

    def run_next(self) -> bool:
        if not self.pending:
            return False
        token = next(iter(self.pending))
        _, cb = self.pending.pop(token)
        cb()
        return True

    def run_all(self, limit: int = 200) -> int:
        count = 0
        while self.pending and count < limit:
            self.run_next()
            count += 1
        return count


class FakeScaledCanvas:
    """模拟 desktop.pyw 的 ScaledCanvas，用于检验高 DPI 虚线步长与坐标缩放。"""

    def __init__(self, real_canvas: tk.Canvas, scale: float = 2.0):
        self.real = real_canvas
        self.scale = scale
        self.line_calls: list[dict] = []
        self.poly_calls: list[dict] = []

    def _s(self, v):
        return float(v) * self.scale

    def create_polygon(self, *args, **kw):
        self.poly_calls.append({"args": args, "kw": dict(kw)})
        return self.real.create_polygon(*args, **kw)

    def create_line(self, *args, **kw):
        self.line_calls.append({"args": args, "kw": dict(kw)})
        return self.real.create_line(*args, **kw)


class WallpaperRendererTests(unittest.TestCase):
    def setUp(self):
        self.base = TMP / ("boxfx-wp-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)
        self.renderer = BoxWallpaperRenderer(max_entries=8)

        # 生成左红右蓝宽图 (200x100)，用于检验 cover 与 contain
        self.split_img = self.base / "split.png"
        im = Image.new("RGB", (200, 100), (220, 40, 40))
        for x in range(100, 200):
            for y in range(100):
                im.putpixel((x, y), (40, 80, 220))
        im.save(self.split_img, "PNG")

        # 生成 16x16 棋盘格小图，用于检验 tile 无缝平铺
        self.tile_img = self.base / "tile.png"
        tile = Image.new("RGB", (16, 16), (20, 140, 90))
        for x in range(8, 16):
            for y in range(8, 16):
                tile.putpixel((x, y), (240, 220, 90))
        tile.save(self.tile_img, "PNG")

        # 生成带透明边缘的 RGBA 图
        self.rgba_img = self.base / "alpha.png"
        rgba = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
        for x in range(20, 60):
            for y in range(20, 60):
                rgba.putpixel((x, y), (180, 60, 40, 255))
        rgba.save(self.rgba_img, "PNG")

        # 生成损坏的图片文件
        self.corrupt_img = self.base / "corrupt.png"
        self.corrupt_img.write_bytes(b"not-a-valid-png-header-1234567890")

    def tearDown(self):
        self.renderer.clear()
        shutil.rmtree(self.base, ignore_errors=True)

    def test_cover_contain_tile_and_rounded_antialias_mask(self):
        # 1) cover：正方形盒子 (120x120) 裁切宽图，顶部应为图片红/蓝像素，而非底色绿色
        cov = self.renderer.render_pil(
            self.split_img, 120, 120,
            scale=1.0, radius=18, fit_mode="cover",
            opacity=100, scrim_color="none", scrim_opacity=0, base_bg="#00ff00",
        )
        self.assertIsNotNone(cov)
        self.assertEqual(cov.size, (120, 120))
        self.assertEqual(cov.mode, "RGBA")
        # 顶部中左像素应偏红，顶部中右应偏蓝，证明已等比铺满裁切
        r_l, g_l, b_l, a_l = cov.getpixel((45, 8))
        r_r, g_r, b_r, a_r = cov.getpixel((75, 8))
        self.assertGreater(r_l, 180)
        self.assertLess(g_l, 80)
        self.assertGreater(b_r, 180)
        self.assertEqual(a_l, 255)
        self.assertEqual(a_r, 255)

        # 圆角蒙版验证：四角透明 (alpha=0)，中心不透明 (alpha=255)，弧线有抗锯齿半透明过渡像素
        for corner in ((0, 0), (119, 0), (0, 119), (119, 119)):
            self.assertEqual(cov.getpixel(corner)[3], 0, f"corner {corner} should be transparent")
        self.assertEqual(cov.getpixel((60, 60))[3], 255)
        edge_alphas = {cov.getpixel((x, y))[3] for x in range(20) for y in range(20)}
        self.assertTrue(any(0 < a < 255 for a in edge_alphas), f"expected antialiased alpha in {edge_alphas}")

        # 2) contain：正方形盒子 (120x120) 放 2:1 宽图 -> 居中高度 60px，上下留 base_bg 绿色
        con = self.renderer.render_pil(
            self.split_img, 120, 120,
            scale=1.0, radius=0, fit_mode="contain",
            opacity=100, scrim_color="none", scrim_opacity=0, base_bg="#10e030",
        )
        self.assertIsNotNone(con)
        # radius=0 时四角不裁切
        self.assertEqual(con.getpixel((0, 0))[3], 255)
        # 顶部留白区应为 base_bg 绿
        tr, tg, tb, _ = con.getpixel((60, 10))
        self.assertGreater(tg, 200)
        self.assertLess(tr, 40)
        # 中间图像区应保留左红右蓝
        self.assertGreater(con.getpixel((20, 60))[0], 180)
        self.assertGreater(con.getpixel((100, 60))[2], 180)

        # 3) tile：16x16 图在 64x48 盒中无缝周期平铺
        til = self.renderer.render_pil(
            self.tile_img, 64, 48,
            scale=1.0, radius=0, fit_mode="tile",
            opacity=100, scrim_color="none", scrim_opacity=0, base_bg="#ffffff",
        )
        self.assertIsNotNone(til)
        self.assertEqual(til.getpixel((2, 2)), til.getpixel((18, 2)))
        self.assertEqual(til.getpixel((2, 2)), til.getpixel((2, 18)))
        self.assertEqual(til.getpixel((12, 12)), til.getpixel((28, 28)))
        self.assertNotEqual(til.getpixel((2, 2)), til.getpixel((12, 12)))

        # 4) RGBA 透明图边缘应自然合成底色，不发黑
        al = self.renderer.render_pil(
            self.rgba_img, 80, 80,
            scale=1.0, radius=0, fit_mode="cover",
            opacity=100, scrim_color="none", scrim_opacity=0, base_bg="#fffdf8",
        )
        self.assertIsNotNone(al)
        er, eg, eb, ea = al.getpixel((5, 5))
        self.assertEqual((er, eg, eb, ea), (255, 253, 248, 255))

    def test_opacity_and_scrim_blending(self):
        # 使用纯色中灰偏深测试图验证 warm / dark / none 遮罩和 opacity 混合
        gray_img = self.base / "mid.png"
        Image.new("RGB", (60, 60), (100, 100, 100)).save(gray_img, "PNG")

        raw = self.renderer.render_pil(
            gray_img, 60, 60, radius=0, opacity=100, scrim_color="none", scrim_opacity=60, base_bg="#fffdf8",
        )
        warm = self.renderer.render_pil(
            gray_img, 60, 60, radius=0, opacity=100, scrim_color="warm", scrim_opacity=60, base_bg="#fffdf8",
        )
        dark = self.renderer.render_pil(
            gray_img, 60, 60, radius=0, opacity=100, scrim_color="dark", scrim_opacity=60, base_bg="#fffdf8",
        )
        low_op = self.renderer.render_pil(
            gray_img, 60, 60, radius=0, opacity=30, scrim_color="none", scrim_opacity=0, base_bg="#ffffff",
        )

        raw_px = raw.getpixel((30, 30))[:3]
        warm_px = warm.getpixel((30, 30))[:3]
        dark_px = dark.getpixel((30, 30))[:3]
        low_px = low_op.getpixel((30, 30))[:3]

        self.assertEqual(raw_px, (100, 100, 100))
        # warm 遮罩显著变亮
        self.assertGreater(sum(warm_px), sum(raw_px) + 200)
        # dark 遮罩显著变暗
        self.assertLess(sum(dark_px), sum(raw_px) - 80)
        # 低壁纸透明度向白色 base_bg 靠拢
        self.assertGreater(sum(low_px), sum(raw_px) + 250)

    def test_graceful_fallback_on_missing_corrupt_invalid_and_permission_error(self):
        self.assertIsNone(self.renderer.render_pil("", 100, 100))
        self.assertIsNone(self.renderer.render_pil(self.base / "missing.png", 100, 100))
        self.assertIsNone(self.renderer.render_pil(self.base, 100, 100))  # 目录
        self.assertIsNone(self.renderer.render_pil(self.corrupt_img, 100, 100))
        self.assertIsNone(self.renderer.render_pil(self.split_img, 0, 100))
        self.assertIsNone(self.renderer.render_pil(self.split_img, 100, -10))

        # 模拟无读取权限
        with mock.patch("box_appearance.Image.open", side_effect=PermissionError("access denied")):
            self.assertIsNone(self.renderer.render_pil(self.split_img, 100, 100))
            self.assertIsNone(self.renderer.render(self.split_img, 100, 100))

    def test_tk_photoimage_dpi_scale_lru_cache_mtime_and_clear(self):
        root = tk.Tk()
        root.withdraw()
        try:
            renderer = BoxWallpaperRenderer(max_entries=2)

            # 150% DPI 物理尺寸检查 + 10 元组缓存键检查
            key1 = renderer.make_cache_key(
                self.split_img, 200, 100,
                scale=1.5, radius=20, fit_mode="cover",
                opacity=78, scrim_color="warm", scrim_opacity=45, base_bg="#FFFDF8",
            )
            self.assertIsNotNone(key1)
            self.assertEqual(len(key1), 10)
            self.assertEqual(key1[2:5], (300, 150, 30))
            self.assertEqual(key1[9], "#fffdf8")

            ph1 = renderer.render(
                self.split_img, 200, 100,
                scale=1.5, radius=20, fit_mode="cover",
                opacity=78, scrim_color="warm", scrim_opacity=45, base_bg="#fffdf8",
                master=root,
            )
            self.assertIsNotNone(ph1)
            self.assertEqual(ph1.width(), 300)
            self.assertEqual(ph1.height(), 150)
            self.assertEqual(renderer.cache_size, 1)

            # 同参命中同一对象
            ph1_again = renderer.render(
                self.split_img, 200, 100,
                scale=1.5, radius=20, fit_mode="cover",
                opacity=78, scrim_color="warm", scrim_opacity=45, base_bg="#fffdf8",
                master=root,
            )
            self.assertIs(ph1, ph1_again)

            # LRU 淘汰：放入 key2，再访问 key1 使其变为最近使用，再放入 key3 -> 应淘汰 key2
            ph2 = renderer.render(self.tile_img, 100, 80, scale=1.0, radius=10, fit_mode="tile", master=root)
            self.assertIsNotNone(ph2)
            self.assertEqual(renderer.cache_size, 2)
            key2 = renderer.cache_keys()[-1]

            # 再次命中 key1
            self.assertIs(
                renderer.render(
                    self.split_img, 200, 100,
                    scale=1.5, radius=20, fit_mode="cover",
                    opacity=78, scrim_color="warm", scrim_opacity=45, base_bg="#fffdf8",
                    master=root,
                ),
                ph1,
            )

            # 放入第 3 个条目
            ph3 = renderer.render(self.rgba_img, 90, 90, scale=1.0, radius=12, fit_mode="contain", master=root)
            self.assertIsNotNone(ph3)
            self.assertEqual(renderer.cache_size, 2)
            self.assertIn(key1, renderer.cache_keys())
            self.assertNotIn(key2, renderer.cache_keys())

            # 修改 mtime_ns -> 应命中新键重建对象
            old_stat = self.split_img.stat()
            os.utime(self.split_img, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns + 5_000_000))
            ph1_updated = renderer.render(
                self.split_img, 200, 100,
                scale=1.5, radius=20, fit_mode="cover",
                opacity=78, scrim_color="warm", scrim_opacity=45, base_bg="#fffdf8",
                master=root,
            )
            self.assertIsNotNone(ph1_updated)
            self.assertIsNot(ph1_updated, ph1)

            # render_for_box 集成便捷方法
            cfg = default_settings()
            self.assertIsNone(renderer.render_for_box(cfg, 200, 120, scale=1.0, master=root))
            cfg = merge_appearance_subsection(cfg, "box_wallpaper", {
                "enabled": True,
                "image_path": str(self.tile_img),
                "fit_mode": "tile",
            })
            ph_box = renderer.render_for_box(cfg, 200, 120, scale=1.0, master=root)
            self.assertIsNotNone(ph_box)
            self.assertEqual((ph_box.width(), ph_box.height()), (200, 120))

            # clear 彻底释放缓存
            renderer.pin(ph_box)
            renderer.clear()
            self.assertEqual(renderer.cache_size, 0)
            self.assertEqual(renderer.cache_keys(), [])
        finally:
            root.destroy()

    def test_cross_tk_root_cache_rebuilds_safely(self):
        renderer = BoxWallpaperRenderer(max_entries=4)
        root1 = tk.Tk()
        root1.withdraw()
        try:
            ph1 = renderer.render(self.tile_img, 80, 60, scale=1.0, radius=8, fit_mode="tile", master=root1)
            self.assertIsNotNone(ph1)
        finally:
            root1.destroy()

        root2 = tk.Tk()
        root2.withdraw()
        try:
            ph2 = renderer.render(self.tile_img, 80, 60, scale=1.0, radius=8, fit_mode="tile", master=root2)
            self.assertIsNotNone(ph2)
            self.assertIsNot(ph1, ph2)
            self.assertEqual((ph2.width(), ph2.height()), (80, 60))
        finally:
            renderer.clear()
            root2.destroy()


class StyleAndBorderTests(unittest.TestCase):
    def test_resolve_box_style_preserves_per_box_badges_across_themes_and_custom(self):
        box_coral = {"id": "b_1", "name": "应用", "color": "coral", "collapsed": False, "items": []}
        box_indigo = {"id": "b_2", "name": "文档", "color": "indigo", "collapsed": False, "items": []}
        box_coral_snapshot = dict(box_coral)

        cfg = default_settings()
        cfg["appearance"]["corner_style"] = "classic"
        cfg["appearance"]["spacing_density"] = "spacious"
        cfg = merge_appearance_subsection(cfg, "box_color", {
            "preset": "custom",
            "card_bg": "#eef5fa",
            "inbox_bg": "#e0ebf2",
            "accent_color": "#2f6b8a",
            "preserve_box_badges": True,
        })
        cfg = merge_appearance_subsection(cfg, "box_border", {
            "style": "double",
            "width": 3,
            "color_mode": "custom",
            "custom_color": "#3a5a78",
        })

        st_coral = resolve_box_style(cfg, box=box_coral)
        st_indigo = resolve_box_style(cfg, box=box_indigo)
        st_inbox = resolve_box_style(cfg, is_inbox=True)

        self.assertIsInstance(st_coral, BoxStyleSpec)
        # 全局底色、待归位底色、强调色、圆角、留白与边框参数正确解析
        self.assertEqual(st_coral.card_bg, "#eef5fa")
        self.assertEqual(st_coral.fill_bg, "#eef5fa")
        self.assertEqual(st_inbox.fill_bg, "#e0ebf2")
        self.assertEqual(st_coral.accent_color, "#2f6b8a")
        self.assertEqual(st_coral.corner_radius, 14)
        self.assertEqual((st_coral.margin, st_coral.gap), (28, 24))
        self.assertEqual(st_coral.border_style, "double")
        self.assertEqual(st_coral.border_width, 3)
        self.assertEqual(st_coral.border_color, "#3a5a78")
        self.assertFalse(st_coral.border_flow_glow)

        cfg_glow = merge_appearance_subsection(cfg, "box_border", {"flow_glow": True})
        self.assertTrue(resolve_box_style(cfg_glow, box=box_coral).border_flow_glow)

        # 核心红线：保留每个盒子原有的独立编号徽章色，且绝不修改原始 box 字典
        self.assertEqual(st_coral.badge_tone, COLORS["coral"]["tone"])
        self.assertEqual(st_indigo.badge_tone, COLORS["indigo"]["tone"])
        self.assertNotEqual(st_coral.badge_tone, st_indigo.badge_tone)
        self.assertNotEqual(st_coral.badge_tone, st_coral.accent_color)
        self.assertEqual(box_coral, box_coral_snapshot)

    def test_dark_custom_bg_and_broken_dark_wallpaper_text_contrast(self):
        # 1) 深色自定义盒底 -> 自动切浅色文字并保证 WCAG >= 4.5:1
        cfg_dark = merge_appearance_subsection(default_settings(), "box_color", {
            "preset": "custom",
            "card_bg": "#23252a",
            "inbox_bg": "#1d1f24",
            "accent_color": "#e07a5f",
        })
        st_dark = resolve_box_style(cfg_dark, box={"id": "b_d", "name": "夜色", "color": "teal"})
        self.assertEqual(st_dark.text_color, LIGHT_INK)
        self.assertGreaterEqual(contrast_ratio(st_dark.text_color, st_dark.fill_bg), 4.5)

        # 2) 配置了暗遮罩但壁纸路径不存在（回退浅宣纸底）-> 必须保持深墨字，不出现白底白字
        cfg_broken_wp = merge_appearance_subsection(default_settings(), "box_wallpaper", {
            "enabled": True,
            "image_path": str(TMP / "definitely_missing_wallpaper.png"),
            "scrim_color": "dark",
            "scrim_opacity": 75,
        })
        st_fallback = resolve_box_style(cfg_broken_wp, box={"id": "b_f", "name": "回退", "color": "amber"})
        self.assertEqual(st_fallback.text_color, DEFAULT_INK)
        self.assertGreaterEqual(contrast_ratio(st_fallback.text_color, st_fallback.fill_bg), 4.5)

        # 3) 当明确告知 wallpaper_active=True 且暗罩强时，文字切浅色保持可读
        st_active_dark = resolve_box_style(
            cfg_broken_wp,
            box={"id": "b_f", "name": "暗罩", "color": "amber"},
            wallpaper_active=True,
        )
        self.assertEqual(st_active_dark.text_color, LIGHT_INK)

    def test_draw_box_border_all_four_styles_hover_hot_and_high_dpi_dash(self):
        root = tk.Tk()
        root.withdraw()
        try:
            canvas = tk.Canvas(root, width=500, height=400, bg="#fffdf8")

            def rr_fn(c, x1, y1, x2, y2, r, *, fill, outline="", width=1, tags=()):
                return c.create_polygon(x1, y1, x2, y1, x2, y2, x1, y2,
                                        fill=fill, outline=outline or "", width=width if outline else 0, tags=tags)

            # 1) solid (1..4px + hover + hot)
            cfg_solid = merge_appearance_subsection(default_settings(), "box_border", {
                "style": "solid", "width": 3, "color_mode": "custom", "custom_color": "#887766",
            })
            spec_solid = resolve_box_style(cfg_solid)
            ids_solid = draw_box_border(canvas, rr_fn, 10, 10, 200, 120, 16, spec_solid, tags=("bx_1", "bd_1"))
            self.assertEqual(len(ids_solid), 1)
            self.assertEqual(canvas.itemcget(ids_solid[0], "outline"), "#887766")
            self.assertAlmostEqual(float(canvas.itemcget(ids_solid[0], "width")), 3.0)
            self.assertIn("bd_1", canvas.gettags(ids_solid[0]))

            ids_hover = draw_box_border(canvas, rr_fn, 10, 10, 200, 120, 16, spec_solid, hovered=True)
            self.assertEqual(canvas.itemcget(ids_hover[0], "outline"), spec_solid.hover_border_color)

            ids_hot = draw_box_border(canvas, rr_fn, 10, 10, 200, 120, 16, spec_solid, hot=True)
            self.assertEqual(canvas.itemcget(ids_hot[0], "outline"), spec_solid.hot_border_color)

            # 2) dashed + 高 DPI ScaledCanvas 虚线步长平滑放大
            cfg_dash = merge_appearance_subsection(default_settings(), "box_border", {
                "style": "dashed", "width": 2, "color_mode": "custom", "custom_color": "#556677",
            })
            spec_dash = resolve_box_style(cfg_dash)
            ids_dash_1x = draw_box_border(canvas, rr_fn, 20, 20, 180, 100, 14, spec_dash, tags="dash1")
            self.assertEqual(len(ids_dash_1x), 1)
            self.assertEqual(canvas.type(ids_dash_1x[0]), "line")
            dash_1x = tuple(int(x) for x in str(canvas.itemcget(ids_dash_1x[0], "dash")).split())

            scaled = FakeScaledCanvas(canvas, scale=2.0)
            ids_dash_2x = draw_box_border(scaled, rr_fn, 20, 20, 180, 100, 14, spec_dash, tags="dash2")
            self.assertEqual(len(ids_dash_2x), 1)
            dash_2x = scaled.line_calls[-1]["kw"]["dash"]
            self.assertGreater(dash_2x[0], dash_1x[0])
            self.assertGreater(dash_2x[1], dash_1x[1])

            # 3) double：内外双层圆角框
            cfg_double = merge_appearance_subsection(default_settings(), "box_border", {
                "style": "double", "width": 4, "color_mode": "custom", "custom_color": "#445566",
            })
            spec_double = resolve_box_style(cfg_double)
            ids_double = draw_box_border(canvas, rr_fn, 30, 30, 220, 140, 18, spec_double, tags=("dbl",))
            self.assertEqual(len(ids_double), 2)
            coords_out = canvas.coords(ids_double[0])
            coords_in = canvas.coords(ids_double[1])
            self.assertGreater(coords_in[0], coords_out[0])
            self.assertLess(coords_in[2], coords_out[2])

            # 4) none：常态 0 图元，悬停开启画轻柔提示线，悬停关闭不画，hot 仍画强调提示框
            cfg_none = merge_appearance_subsection(default_settings(), "box_border", {"style": "none"})
            spec_none = resolve_box_style(cfg_none)
            self.assertEqual(draw_box_border(canvas, rr_fn, 10, 10, 180, 90, 14, spec_none), [])
            ids_none_hover = draw_box_border(canvas, rr_fn, 10, 10, 180, 90, 14, spec_none, hovered=True)
            self.assertEqual(len(ids_none_hover), 1)
            self.assertAlmostEqual(float(canvas.itemcget(ids_none_hover[0], "width")), 1.0)
            ids_none_hot = draw_box_border(canvas, rr_fn, 10, 10, 180, 90, 14, spec_none, hot=True)
            self.assertEqual(len(ids_none_hot), 1)

            cfg_none_no_hover = merge_appearance_subsection(cfg_none, "box_motion", {"hover_feedback": False})
            spec_none_no_hover = resolve_box_style(cfg_none_no_hover)
            self.assertEqual(
                draw_box_border(canvas, rr_fn, 10, 10, 180, 90, 14, spec_none_no_hover, hovered=True),
                [],
            )

            # 5) 轻量 dict 输入兼容
            ids_dict = draw_box_border(
                canvas, None, 10, 10, 120, 80, 10,
                {"border_style": "solid", "border_width": 2, "border_color": "#c6502f"},
            )
            self.assertEqual(len(ids_dict), 1)

            # 6) 1..4 边框粗细与极小尺寸双层边框安全退化
            for w_px in (1, 2, 3, 4):
                c_w = merge_appearance_subsection(default_settings(), "box_border", {"style": "solid", "width": w_px})
                s_w = resolve_box_style(c_w)
                ids_w = draw_box_border(canvas, rr_fn, 5, 5, 100, 60, 10, s_w)
                self.assertAlmostEqual(float(canvas.itemcget(ids_w[0], "width")), float(w_px))
            ids_tiny = draw_box_border(canvas, rr_fn, 5, 5, 10, 10, 4, spec_double)
            self.assertEqual(len(ids_tiny), 1)
        finally:
            root.destroy()

    def test_all_theme_presets_and_invalid_box_color_fallback(self):
        box_bad = {"id": "b_x", "name": "未知色", "color": "not_a_color"}
        for preset in ("xuanzhi", "celadon", "frost", "ink_mist", "liquid_glass"):
            cfg = merge_appearance_subsection(default_settings(), "box_color", {"preset": preset})
            st = resolve_box_style(cfg, box=box_bad)
            self.assertEqual(st.preset, preset)
            self.assertEqual(st.badge_color_key, "slate")
            self.assertEqual(st.badge_tone, COLORS["slate"]["tone"])
            self.assertGreaterEqual(contrast_ratio(st.text_color, st.fill_bg), 4.5)


class MotionAnimatorTests(unittest.TestCase):
    def test_ease_out_cubic_speed_map_and_pure_frame_planners(self):
        self.assertEqual(ease_out_cubic(-1.0), 0.0)
        self.assertEqual(ease_out_cubic(0.0), 0.0)
        self.assertAlmostEqual(ease_out_cubic(0.5), 0.875, places=6)
        self.assertEqual(ease_out_cubic(1.0), 1.0)
        self.assertEqual(ease_out_cubic(2.0), 1.0)

        fast_dur, fast_steps, _ = motion_speed_spec("fast")
        norm_dur, norm_steps, _ = motion_speed_spec("normal")
        smooth_dur, smooth_steps, _ = motion_speed_spec("smooth")
        self.assertLess(fast_dur, norm_dur)
        self.assertLess(norm_dur, smooth_dur)
        self.assertLess(fast_steps, norm_steps)
        self.assertLess(norm_steps, smooth_steps)

        # 展开插值单调递增且末帧精确
        frames_up = plan_fold_frames(56, 260, "normal", enabled=True)
        self.assertEqual(len(frames_up), norm_steps)
        self.assertEqual(frames_up[-1], 260.0)
        self.assertTrue(all(frames_up[i] < frames_up[i + 1] for i in range(len(frames_up) - 1)))
        # 缓出特征：前半段走过的距离大于总距离一半
        self.assertGreater(frames_up[norm_steps // 2 - 1] - 56, (260 - 56) * 0.5)

        # 禁用时直接返回终态单帧
        self.assertEqual(plan_fold_frames(56, 260, "normal", enabled=False), [260.0])

        # 滑动插值精确到达目标
        slide = plan_slide_frames((120, 90), (20, 20), "smooth", enabled=True)
        self.assertEqual(len(slide), smooth_steps)
        self.assertEqual(slide[-1], (20.0, 20.0))
        self.assertEqual(plan_slide_frames((120, 90), (20, 20), "smooth", enabled=False), [(20.0, 20.0)])

    def test_fold_and_slide_disabled_complete_synchronously_without_timers(self):
        sched = FakeScheduler()
        cfg = merge_appearance_subsection(default_settings(), "box_motion", {
            "enabled": False,
            "fold_animation": True,
            "snap_animation": True,
            "hover_feedback": True,
        })
        anim = BoxMotionAnimator(sched, cfg)
        seen_h = []
        done_fold = []
        started = anim.animate_fold("b1", 240, 56, seen_h.append, on_complete=lambda: done_fold.append(True))
        self.assertFalse(started)
        self.assertEqual(seen_h, [56.0])
        self.assertEqual(done_fold, [True])
        self.assertEqual(sched.scheduled_count, 0)
        self.assertEqual(anim.active_count, 0)

        # 开启总开关但关闭 fold_animation / snap_animation 各自独立生效
        anim.update_settings(merge_appearance_subsection(default_settings(), "box_motion", {
            "enabled": True,
            "fold_animation": False,
            "snap_animation": False,
        }))
        seen_pos = []
        self.assertFalse(anim.animate_fold("b1", 56, 200, lambda _h: None))
        self.assertFalse(anim.animate_slide("b1", (100, 100), (20, 20), lambda x, y: seen_pos.append((x, y))))
        self.assertEqual(seen_pos, [(20.0, 20.0)])
        self.assertEqual(sched.scheduled_count, 0)

    def test_fold_retrigger_cancels_previous_and_slide_cancel_all_cleans_up(self):
        sched = FakeScheduler()
        cfg = merge_appearance_subsection(default_settings(), "box_motion", {
            "enabled": True,
            "fold_animation": True,
            "snap_animation": True,
            "speed": "fast",
        })
        anim = BoxMotionAnimator(sched, cfg)

        # 启动折叠动画跑 2 帧后立刻反转展开 -> 旧定时器应被取消，只推进到新目标 280
        heights = []
        done = []
        self.assertTrue(anim.animate_fold("b1", 280, 56, heights.append, on_complete=lambda: done.append("first")))
        self.assertEqual(anim.active_count, 1)
        sched.run_next()
        sched.run_next()
        mid_h = heights[-1]
        self.assertTrue(56 < mid_h < 280)

        self.assertTrue(anim.animate_fold("b1", mid_h, 280, heights.append, on_complete=lambda: done.append("second")))
        self.assertGreaterEqual(len(sched.cancelled_tokens), 1)
        sched.run_all()
        self.assertEqual(heights[-1], 280.0)
        self.assertEqual(done, ["second"])
        self.assertEqual(anim.active_count, 0)
        self.assertIsNone(anim.active_height("b1"))

        # 启动两个盒子的滑动动画，跑 1 帧后 cancel_all 彻底清理
        coords = []
        self.assertTrue(anim.animate_slide("b1", (200, 200), (20, 20), lambda x, y: coords.append(("b1", x, y))))
        self.assertTrue(anim.animate_slide("b2", (400, 300), (500, 420), lambda x, y: coords.append(("b2", x, y))))
        self.assertEqual(anim.active_count, 2)
        sched.run_next()
        self.assertGreater(len(coords), 0)
        anim.cancel_all()
        self.assertEqual(anim.active_count, 0)
        self.assertEqual(len(sched.pending), 0)
        self.assertIsNone(anim.active_position("b1"))
        self.assertIsNone(anim.active_position("b2"))

    def test_hover_feedback_state_only_fires_on_change(self):
        sched = FakeScheduler()
        anim = BoxMotionAnimator(sched, default_settings())
        changes = []

        self.assertTrue(anim.set_hovered("b1", on_change=lambda p, c: changes.append((p, c))))
        # 相同盒子重复移动不触发无谓重绘
        self.assertFalse(anim.set_hovered("b1", on_change=lambda p, c: changes.append((p, c))))
        self.assertTrue(anim.set_hovered("b2", on_change=lambda p, c: changes.append((p, c))))
        self.assertTrue(anim.clear_hover(on_change=lambda p, c: changes.append((p, c))))
        self.assertFalse(anim.clear_hover(on_change=lambda p, c: changes.append((p, c))))
        self.assertEqual(changes, [(None, "b1"), ("b1", "b2"), ("b2", None)])

        # 关闭 hover_feedback 后不再产生悬停高亮
        anim.set_hovered("b1")
        anim.update_settings(merge_appearance_subsection(default_settings(), "box_motion", {"hover_feedback": False}))
        self.assertIsNone(anim.hovered_key)
        changes.clear()
        self.assertFalse(anim.set_hovered("b1", on_change=lambda p, c: changes.append((p, c))))
        self.assertEqual(changes, [])

    def test_real_tk_after_scheduler_and_cancel_cleanup(self):
        root = tk.Tk()
        root.withdraw()
        try:
            cfg = merge_appearance_subsection(default_settings(), "box_motion", {
                "enabled": True,
                "fold_animation": True,
                "snap_animation": True,
                "speed": "fast",
            })
            anim = BoxMotionAnimator(root, cfg)
            # 启动一个动画并立刻 cancel_all，确认 Tk after_cancel 无异常且 active_count 归零
            self.assertTrue(anim.animate_slide("b_tk", (10, 10), (100, 100), lambda x, y: None))
            self.assertEqual(anim.active_count, 1)
            anim.cancel_all()
            self.assertEqual(anim.active_count, 0)
        finally:
            root.destroy()

    def test_animator_handles_widget_destroyed_exception_cleanly(self):
        sched = FakeScheduler()
        anim = BoxMotionAnimator(sched, default_settings())
        calls = []

        def broken_frame(h):
            calls.append(h)
            if len(calls) >= 2:
                raise tk.TclError("application has been destroyed")

        self.assertTrue(anim.animate_fold("b_err", 60, 220, broken_frame))
        sched.run_all()
        self.assertEqual(len(calls), 2)
        self.assertEqual(anim.active_count, 0)
        self.assertEqual(len(sched.pending), 0)
        self.assertIsNone(anim.active_height("b_err"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
