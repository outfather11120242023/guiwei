# -*- coding: utf-8 -*-
"""液态玻璃光学渲染引擎与预设集成测试（仅用内存/临时目录，不触碰正式 data/）。"""

import sys
import time
import tkinter as tk
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from box_appearance import draw_box_border, resolve_box_style  # noqa: E402
from liquid_glass import DesktopBackdropProvider, LiquidGlassRenderer  # noqa: E402
from settings_store import (  # noqa: E402
    THEME_PRESETS,
    default_settings,
    merge_appearance_subsection,
    normalize_settings,
    resolve_appearance_palette,
)


def _make_striped_backdrop(w: int = 800, h: int = 600) -> Image.Image:
    img = Image.new("RGB", (w, h), (30, 56, 88))
    dr = ImageDraw.Draw(img)
    for x in range(0, w, 24):
        dr.rectangle((x, 0, x + 10, h), fill=(224, 154, 92) if (x // 24) % 2 == 0 else (72, 178, 172))
    for y in range(0, h, 36):
        dr.line((0, y, w, y), fill=(250, 248, 240), width=4)
    return img


class LiquidGlassUnitTests(unittest.TestCase):
    def test_01_preset_schema_and_palette_resolution(self):
        self.assertIn("liquid_glass", THEME_PRESETS)
        self.assertEqual(THEME_PRESETS["liquid_glass"]["label"], "液体玻璃")
        cfg = merge_appearance_subsection(default_settings(), "box_color", {"preset": "liquid_glass"})
        norm = normalize_settings(cfg)
        self.assertEqual(norm["appearance"]["theme"], "liquid_glass")
        self.assertEqual(norm["appearance"]["box_color"]["preset"], "liquid_glass")
        pal = resolve_appearance_palette(norm)
        self.assertEqual(pal["label"], "液体玻璃")
        st = resolve_box_style(norm, box={"color": "coral"}, surface_luminance=0.25)
        self.assertTrue(st.is_liquid_glass)
        self.assertEqual(st.text_color, "#f6f9ff")
        self.assertIsNotNone(st.text_shadow_color)
        st_light = resolve_box_style(norm, box={"color": "coral"}, surface_luminance=0.82)
        self.assertEqual(st_light.text_color, "#1b2430")
        self.assertIsNotNone(st_light.text_shadow_color)

    def test_02_edge_refraction_and_zero_corner_leak(self):
        backdrop = _make_striped_backdrop(800, 600)
        renderer = LiquidGlassRenderer(max_entries=16)
        sx, sy, w, h = 120, 90, 320, 220
        out, lum, dark_ink = renderer.render_pil(
            sx, sy, w, h,
            scale=1.0,
            radius=22,
            screen_size=(800, 600),
            badge_tone="#c6502f",
            custom_backdrop=backdrop,
            premultiply_backdrop=True,
        )
        self.assertEqual(out.mode, "RGBA")
        self.assertEqual(out.size, (w, h))
        self.assertGreater(lum, 0.0)
        self.assertLess(lum, 1.0)
        self.assertIsInstance(dark_ink, bool)

        # 四个最外角必须在圆角之外且完全透明（零黑边泄漏）
        for cx, cy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            self.assertEqual(out.getpixel((cx, cy))[3], 0)
        # 中心必须完全不透明
        self.assertEqual(out.getpixel((w // 2, h // 2))[3], 255)

        # 边缘像素应与未折射原图存在明显光学差异（折射 + 菲涅尔高光）
        raw_crop = backdrop.crop((sx, sy, sx + w, sy + h))
        edge_diffs = []
        for ex in range(10, w - 10, 8):
            p_out = out.getpixel((ex, 2))[:3]
            p_raw = raw_crop.getpixel((ex, 2))
            edge_diffs.append(sum(abs(p_out[i] - p_raw[i]) for i in range(3)))
        self.assertGreater(sum(edge_diffs) / len(edge_diffs), 12.0)

        # 非预乘预览模式输出圆角抗锯齿半透明边缘
        pv, _, _ = renderer.render_pil(
            sx, sy, w, h,
            scale=1.0,
            radius=22,
            screen_size=(800, 600),
            custom_backdrop=backdrop,
            premultiply_backdrop=False,
        )
        self.assertEqual(pv.getpixel((0, 0))[3], 0)
        self.assertEqual(pv.getpixel((w // 2, h // 2))[3], 255)

    def test_03_auto_ink_polarity_and_no_wallpaper_fallback(self):
        renderer = LiquidGlassRenderer(max_entries=16)
        dark_bg = Image.new("RGB", (600, 400), (14, 20, 32))
        light_bg = Image.new("RGB", (600, 400), (240, 245, 250))

        _, lum_d, dk_d = renderer.render_pil(80, 60, 260, 180, screen_size=(600, 400), custom_backdrop=dark_bg)
        _, lum_l, dk_l = renderer.render_pil(80, 60, 260, 180, screen_size=(600, 400), custom_backdrop=light_bg)
        self.assertLess(lum_d, 0.35)
        self.assertFalse(dk_d)
        self.assertGreater(lum_l, 0.70)
        self.assertTrue(dk_l)

        # 缺失壁纸路径且无系统壁纸时应优雅降级为晨光渐变而不抛异常
        from unittest import mock

        with mock.patch("liquid_glass._read_windows_wallpaper_info", return_value=(None, "10", "0", None)):
            out_fb, lum_fb, _ = renderer.render_pil(
                40, 40, 220, 140,
                screen_size=(600, 400),
                wallpaper_path_override=str(ROOT / "nonexistent_wallpaper_12345.png"),
            )
        self.assertEqual(out_fb.size, (220, 140))
        self.assertGreater(lum_fb, 0.4)

    def test_04_border_defers_to_fresnel_rim_until_hover_or_custom(self):
        root = tk.Tk()
        root.withdraw()
        try:
            cv = tk.Canvas(root, width=400, height=300)
            cfg = merge_appearance_subsection(default_settings(), "box_color", {"preset": "liquid_glass"})
            st_default = resolve_box_style(cfg, box={"color": "slate"})
            self.assertEqual(draw_box_border(cv, None, 10, 10, 200, 120, 18, st_default, hovered=False, hot=False), [])
            self.assertTrue(len(draw_box_border(cv, None, 10, 10, 200, 120, 18, st_default, hovered=True, hot=False)) >= 1)
            self.assertTrue(len(draw_box_border(cv, None, 10, 10, 200, 120, 18, st_default, hovered=False, hot=True)) >= 1)

            cfg_dash = merge_appearance_subsection(cfg, "box_border", {"style": "dashed"})
            st_dash = resolve_box_style(cfg_dash, box={"color": "slate"})
            self.assertTrue(len(draw_box_border(cv, None, 10, 10, 200, 120, 18, st_dash)) >= 1)
        finally:
            root.destroy()

    def test_05_lru_cache_hit_and_render_performance(self):
        root = tk.Tk()
        root.withdraw()
        try:
            cv = tk.Canvas(root, width=600, height=400)
            backdrop = _make_striped_backdrop(1200, 800)
            renderer = LiquidGlassRenderer(max_entries=8)

            t0 = time.perf_counter()
            ph1, lum1, dk1 = renderer.render(
                100, 80, 320, 220, scale=1.5, radius=22, screen_size=(1200, 800), custom_backdrop=backdrop, master=cv
            )
            cold_ms = (time.perf_counter() - t0) * 1000.0
            self.assertIsNotNone(ph1)

            t1 = time.perf_counter()
            ph2, lum2, dk2 = renderer.render(
                100, 80, 320, 220, scale=1.5, radius=22, screen_size=(1200, 800), custom_backdrop=backdrop, master=cv
            )
            warm_ms = (time.perf_counter() - t1) * 1000.0
            self.assertIs(ph1, ph2)
            self.assertEqual(lum1, lum2)
            self.assertEqual(dk1, dk2)
            self.assertLess(warm_ms, 10.0)
            # 确认冷启动单盒在合理范围内（LUT + MESH 首次计算）
            self.assertLess(cold_ms, 800.0)

            pv_bg = DesktopBackdropProvider.build_preview_backdrop(320, 160)
            self.assertEqual(pv_bg.size, (320, 160))
        finally:
            root.destroy()

    def test_06_render_fast_drag_channel_and_cache_isolation(self):
        root = tk.Tk()
        root.withdraw()
        try:
            cv = tk.Canvas(root, width=600, height=400)
            backdrop = _make_striped_backdrop(1000, 700)
            renderer = LiquidGlassRenderer(max_entries=8)

            # 预热壁纸缓存后，拖动底图缓存应生效且 clear 后清空
            s1, d1, v1 = renderer.backdrop.get_drag_backdrop(1000, 700, custom_image=backdrop, use_cached=False)
            s2, d2, v2 = renderer.backdrop.get_drag_backdrop(1000, 700, custom_image=backdrop, use_cached=True)
            self.assertIs(s1, s2)
            self.assertIs(d1, d2)
            self.assertEqual(v1, v2)

            ph_full, _, _ = renderer.render(
                80, 60, 260, 180, scale=1.5, radius=18, screen_size=(1000, 700), custom_backdrop=backdrop, master=cv
            )
            self.assertIsNotNone(ph_full)
            cache_before = renderer.cache_size
            pinned_before = len(renderer._pinned_refs)

            ph_fast = renderer.render_fast(
                140, 110, 260, 180, scale=1.5, radius=18, screen_size=(1000, 700), dark_ink=True, master=cv
            )
            self.assertIsNotNone(ph_fast)
            self.assertEqual((ph_fast.width(), ph_fast.height()), (ph_full.width(), ph_full.height()))
            # 极速拖动通道不得污染主 LRU 缓存与 pinned 引用列表
            self.assertEqual(renderer.cache_size, cache_before)
            self.assertEqual(len(renderer._pinned_refs), pinned_before)

            renderer.clear()
            self.assertEqual(renderer.cache_size, 0)
            self.assertEqual(len(renderer.backdrop._drag_bodies), 0)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
