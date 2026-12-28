# -*- coding: utf-8 -*-
"""归位 · 桌面收纳盒 3D 鼠标下沉效果单元测试与交互防回归集成测试。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from box_tilt import (  # noqa: E402
    BOX_TILT_PAD_PX,
    MAX_BOX_TILT_DEG,
    BoxSnapshotCache,
    BoxTiltController,
    BoxTiltOverlaySurface,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TRANSPARENT,
    _load_pil_font,
    apply_homography,
    build_tilt_hit_alpha,
    compute_box_tilt_coeffs,
    compute_box_tilt_target,
    project_box_corners_3d,
    render_box_snapshot_rgba,
    warp_box_snapshot_3d,
)
from clipboard_box import MemoryClipboardBackend  # noqa: E402
from core import Organizer  # noqa: E402
from tests.test_desktop_smoke import FakeWin32Backend, _seed_virtual_desktop  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_box_tilt", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E6-\U0001F1FF]"
)


class _DummyGlassBackdrop:
    """记录真透明玻璃底窗收到的面板集合与显隐调用的轻量替身。"""

    def __init__(self):
        self.hwnd = 55555
        self.visible = False
        self.render_history: list[list[str]] = []
        self.hide_calls = 0
        self.closed = False

    def drain_events(self):
        return []

    def set_dragging(self, dragging):
        pass

    def render(self, panels, scale=1.0):
        self.visible = bool(panels)
        self.render_history.append([str(p.get("id")) for p in panels])

    def sync_zorder(self, overlay_hwnd, desktop_host=0):
        pass

    def hide(self):
        self.visible = False
        self.hide_calls += 1

    def close(self):
        self.closed = True


class BoxTiltMathAndControllerTests(unittest.TestCase):
    def test_01_four_quadrant_geometry_and_damping_rebound(self):
        w, h = 360.0, 280.0
        rect = (100.0, 80.0, w, h)
        cx, cy = w * 0.5, h * 0.5

        # 中心位置无倾斜
        rx0, ry0 = compute_box_tilt_target(rect, 100.0 + cx, 80.0 + cy)
        self.assertAlmostEqual(rx0, 0.0, places=6)
        self.assertAlmostEqual(ry0, 0.0, places=6)

        # 四象限下沉断言：鼠标压在哪个角，该角距中心距离必须严格小于其对角
        for name, (mx, my), corner_idx in (
            ("TL", (100.0, 80.0), 0),
            ("TR", (100.0 + w, 80.0), 1),
            ("BR", (100.0 + w, 80.0 + h), 2),
            ("BL", (100.0, 80.0 + h), 3),
        ):
            rx, ry = compute_box_tilt_target(rect, mx, my)
            self.assertAlmostEqual(abs(rx), MAX_BOX_TILT_DEG, places=5)
            self.assertAlmostEqual(abs(ry), MAX_BOX_TILT_DEG, places=5)
            pts = project_box_corners_3d(w, h, rx, ry)
            dists = [math.hypot(px - cx, py - cy) for px, py in pts]
            opp_idx = (corner_idx + 2) % 4
            self.assertLess(dists[corner_idx], dists[opp_idx], f"{name} did not sink inward")

        # 阻尼平滑收敛 + 离开弹性回弹 + 阶段 3 get_active_transform() 接口
        ctrl = BoxTiltController()
        self.assertFalse(ctrl.is_tilted())
        self.assertIsNone(ctrl.get_active_transform())

        ctrl.set_hover("box_1", rect, 100.0, 80.0)
        self.assertAlmostEqual(ctrl.tgt_rx, MAX_BOX_TILT_DEG, places=5)
        self.assertAlmostEqual(ctrl.tgt_ry, MAX_BOX_TILT_DEG, places=5)

        prev_rx = 0.0
        for _ in range(12):
            running = ctrl.step(0.016)
            self.assertTrue(running)
            self.assertGreater(ctrl.cur_rx, prev_rx)
            prev_rx = ctrl.cur_rx
        self.assertTrue(ctrl.is_tilted())

        tf = ctrl.get_active_transform()
        self.assertIsNotNone(tf)
        self.assertEqual(tf["key"], "box_1")
        self.assertEqual(tf["rect"], rect)
        self.assertEqual(len(tf["corners_local"]), 4)
        self.assertEqual(len(tf["fwd_coeffs"]), 8)
        self.assertEqual(len(tf["inv_coeffs"]), 8)

        # 离开后目标置 (0, 0)，多步阻尼回弹归零并自动停帧
        ctrl.set_hover(None, None)
        steps = 0
        while ctrl.step(0.016) and steps < 200:
            steps += 1
        self.assertLess(steps, 120)
        self.assertFalse(ctrl.is_tilted())
        self.assertIsNone(ctrl.active_key)
        self.assertEqual(ctrl.cur_rx, 0.0)
        self.assertEqual(ctrl.cur_ry, 0.0)
        self.assertIsNone(ctrl.get_active_transform())

    def test_02_full_tilt_homography_closed_loop_and_warp_padding(self):
        w, h = 430.0, 320.0
        for rx, ry in (
            (MAX_BOX_TILT_DEG, MAX_BOX_TILT_DEG),
            (MAX_BOX_TILT_DEG, -MAX_BOX_TILT_DEG),
            (-MAX_BOX_TILT_DEG, -MAX_BOX_TILT_DEG),
            (-MAX_BOX_TILT_DEG, MAX_BOX_TILT_DEG),
        ):
            inv_c, fwd_c = compute_box_tilt_coeffs(w, h, rx, ry)
            max_err = 0.0
            for gx in (0.0, 48.0, w * 0.5, w - 52.0, w):
                for gy in (0.0, 23.0, h * 0.5, h - 14.0, h):
                    wx, wy = apply_homography(fwd_c, gx, gy)
                    ux, uy = apply_homography(inv_c, wx, wy)
                    err = math.hypot(ux - gx, uy - gy)
                    max_err = max(max_err, err)
            self.assertLess(max_err, 1e-4, f"homography closed-loop error {max_err} too large")

        # 离屏快照变形：含安全 padding、返回图像尺寸正确且指尖星辉严格裁切在盒体 Alpha 内
        snap = Image.new("RGBA", (360, 240), (248, 242, 230, 255))
        warped, inv_warp = warp_box_snapshot_3d(
            snap,
            MAX_BOX_TILT_DEG,
            -MAX_BOX_TILT_DEG,
            pad=BOX_TILT_PAD_PX,
            pointer_local=(345.0, 225.0),
            scale=1.0,
        )
        self.assertEqual(warped.mode, "RGBA")
        self.assertEqual(warped.size, (360 + 2 * BOX_TILT_PAD_PX, 240 + 2 * BOX_TILT_PAD_PX))
        # 最外缘 padding 像素必须全透明
        self.assertEqual(warped.getpixel((0, 0))[3], 0)
        self.assertEqual(warped.getpixel((warped.width - 1, warped.height - 1))[3], 0)

        # 验证 warp_box_snapshot_3d 返回的 inv_warp 对 (pad + fwd) 坐标逆映射误差 < 1px
        _, fwd_c = compute_box_tilt_coeffs(360.0, 240.0, MAX_BOX_TILT_DEG, -MAX_BOX_TILT_DEG)
        fx, fy = apply_homography(fwd_c, 180.0, 120.0)
        ux, uy = apply_homography(inv_warp, BOX_TILT_PAD_PX + fx, BOX_TILT_PAD_PX + fy)
        self.assertLess(math.hypot(ux - 180.0, uy - 120.0), 1e-4)


class BoxTiltIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_ensure = desktop.DesktopApp._ensure_icons
        desktop.DesktopApp._ensure_icons = lambda self: None

    @classmethod
    def tearDownClass(cls):
        desktop.DesktopApp._ensure_icons = cls._orig_ensure

    def setUp(self):
        self.base = TMP / ("tilt-" + uuid.uuid4().hex[:8])
        self.fake_desktop = self.base / "desktop"
        self.data_dir = self.base / "data"
        _seed_virtual_desktop(self.fake_desktop)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.wp_file = self.base / "wall.png"
        Image.new("RGB", (64, 64), (42, 68, 96)).save(self.wp_file)

        org = Organizer(self.data_dir, str(self.fake_desktop))
        org.scan()
        org.save_state()

        self.fake_win32 = FakeWin32Backend()
        self.clip_backend = MemoryClipboardBackend()
        self.clip_backend.push_text("测试剪切板置顶文本")
        self.glass_backdrop = _DummyGlassBackdrop()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1420x900+20+20")
        self.root.update_idletasks()
        orig_deiconify = tk.Tk.deiconify
        tk.Tk.deiconify = lambda me: None
        try:
            self.app = desktop.DesktopApp(
                self.root,
                {
                    "data_dir": str(self.data_dir),
                    "desktop": str(self.fake_desktop),
                    "no_hide_icons": True,
                    "win32_backend": self.fake_win32,
                    "clipboard_backend": self.clip_backend,
                    "glass_backdrop_surface": self.glass_backdrop,
                },
            )
        finally:
            tk.Tk.deiconify = orig_deiconify
        try:
            self.app.floating_orb.withdraw()
        except Exception:
            pass
        self.app.clipboard_monitor.poll()
        self.box = self.app.core.add_box("开发资料", "coral")
        for it in list(self.app.core.items)[:2]:
            self.app.core.move_item(it.id, self.box["id"])
        self.app.render_all()

    def tearDown(self):
        try:
            if self.app._modal is not None:
                self.app._modal.destroy()
        except Exception:
            pass
        try:
            self.app.quit_app()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        shutil.rmtree(self.base, ignore_errors=True)

    def _tilt_box_to(self, key: str, corner: str = "TR") -> tuple[float, float]:
        bx, by, bw, bh = self.app.panel_rects[key]
        if corner == "TL":
            mx, my = bx + 12.0, by + 12.0
        elif corner == "TR":
            mx, my = bx + bw - 12.0, by + 12.0
        elif corner == "BR":
            mx, my = bx + bw - 12.0, by + bh - 12.0
        elif corner == "BL":
            mx, my = bx + 12.0, by + bh - 12.0
        else:
            mx, my = bx + bw * 0.5, by + bh * 0.5
        self.app._box_tilt_last_ts = 0.0
        self.app._on_cursor(SimpleNamespace(x=mx, y=my, x_root=int(mx), y_root=int(my), delta=0))
        for _ in range(12):
            self.app._step_box_tilt(0.016)
        self.assertTrue(self.app._box_tilt.is_tilted())
        self.assertEqual(self.app._box_tilt.active_key, key)
        return mx, my

    def _fwd_point(self, key: str, lx: float, ly: float) -> tuple[float, float]:
        bx, by, _bw, _bh = self.app.panel_rects[key]
        wx, wy = apply_homography(self.app._box_tilt.fwd_coeffs, lx - bx, ly - by)
        return bx + wx, by + wy

    def test_03_offscreen_snapshots_all_box_types_and_themes(self):
        cache = BoxSnapshotCache()
        # 1. 默认暖宣纸：普通盒 / 待归位 / 剪切板盒
        for key in (self.box["id"], "_inbox", "_clipboard"):
            snap = render_box_snapshot_rgba(self.app, key, scale=1.0, hovered=True, cache=cache)
            self.assertIsNotNone(snap)
            bx, by, bw, bh = self.app.panel_rects[key]
            self.assertEqual(snap.size, (int(round(bw)), int(round(bh))))
            self.assertEqual(snap.mode, "RGBA")
            self.assertGreater(snap.getpixel((int(bw // 2), int(bh // 2)))[3], 200)
            self.assertEqual(snap.getpixel((0, 0))[3], 0)
            # 验证命中同一 revision 缓存
            self.assertIs(render_box_snapshot_rgba(self.app, key, scale=1.0, hovered=True, cache=cache), snap)

        # 2. 液态玻璃（真透明外壳路径 & 降级路径）+ 盒内壁纸路径
        cfg = json.loads(json.dumps(self.app.settings, ensure_ascii=False))
        cfg["wallpaper"]["enabled"] = True
        cfg["wallpaper"]["image_path"] = str(self.wp_file)
        cfg["appearance"]["theme"] = "liquid_glass"
        cfg["appearance"]["box_color"]["preset"] = "liquid_glass"
        cfg["appearance"]["box_color"]["opacity_percent"] = 32
        self.app.apply_settings(cfg, persist=False, notify=False)
        cache.clear()
        for key in (self.box["id"], "_inbox", "_clipboard"):
            snap_glass = render_box_snapshot_rgba(self.app, key, scale=1.0, hovered=False, cache=cache)
            self.assertIsNotNone(snap_glass)
            warped_glass, _ = warp_box_snapshot_3d(snap_glass, 7.5, -7.5, pointer_local=(40.0, 24.0))
            self.assertGreater(warped_glass.getchannel("A").getbbox()[2], 0)

        # 3. 盒内本地壁纸快照
        cfg_wp = json.loads(json.dumps(self.app.settings, ensure_ascii=False))
        cfg_wp["appearance"]["theme"] = "xuanzhi"
        cfg_wp["appearance"]["box_color"]["preset"] = "xuanzhi"
        cfg_wp["appearance"]["box_color"]["opacity_percent"] = 100
        cfg_wp["appearance"]["box_wallpaper"]["enabled"] = True
        cfg_wp["appearance"]["box_wallpaper"]["image_path"] = str(self.wp_file)
        self.app.apply_settings(cfg_wp, persist=False, notify=False)
        cache.clear()
        snap_wp = render_box_snapshot_rgba(self.app, self.box["id"], scale=1.0, cache=cache)
        self.assertIsNotNone(snap_wp)

        # 4. 校验剪切板盒左上角「剪」徽章使用中文字体，绝非缺失字形方框豆腐块
        zh_font = _load_pil_font("sans", 12, bold=True)
        g_real = Image.new("L", (24, 24), 0)
        g_miss = Image.new("L", (24, 24), 0)
        ImageDraw.Draw(g_real).text((12, 12), "剪", font=zh_font, fill=255, anchor="mm")
        ImageDraw.Draw(g_miss).text((12, 12), "\ufffe", font=zh_font, fill=255, anchor="mm")
        self.assertNotEqual(g_real.tobytes(), g_miss.tobytes())

        snap_clip = render_box_snapshot_rgba(self.app, "_clipboard", scale=1.0, cache=cache)
        self.assertIsNotNone(snap_clip)
        badge_crop = snap_clip.crop((16, 12, 38, 34)).convert("RGB")
        # 徽章内应出现接近纯白(#fff8ea)的笔画像素，且内部中线行(y=11)存在笔画而非仅空心方框外框
        bright_pts = [
            (px, py)
            for py in range(badge_crop.height)
            for px in range(badge_crop.width)
            if min(badge_crop.getpixel((px, py))) >= 220
        ]
        self.assertGreaterEqual(len(bright_pts), 15)
        self.assertTrue(any(8 <= px <= 14 and 8 <= py <= 14 for px, py in bright_pts))

    def test_04_desktop_app_tilt_hide_restore_and_no_regression_interactions(self):
        # 切到真透明液态玻璃模式，验证玻璃底窗排他与恢复同步
        cfg = json.loads(json.dumps(self.app.settings, ensure_ascii=False))
        cfg["appearance"]["theme"] = "liquid_glass"
        cfg["appearance"]["box_color"]["preset"] = "liquid_glass"
        cfg["appearance"]["box_color"]["opacity_percent"] = 32
        self.app.apply_settings(cfg, persist=False, notify=False)

        bid = self.box["id"]
        # 1. 激活倾斜态：静态 Canvas 隐藏，GlassBackdrop 排除当前盒，透视浮层显示
        self._tilt_box_to(bid, "TR")
        canvas_items = self.app.canvas.find_withtag("bx_" + bid)
        self.assertGreater(len(canvas_items), 0)
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "hidden" for i in canvas_items))
        self.assertNotIn(bid, self.glass_backdrop.render_history[-1])
        self.assertIn("_inbox", self.glass_backdrop.render_history[-1])
        self.assertTrue(self.app._box_tilt_surface.visible)
        self.assertGreaterEqual(self.app._box_tilt_surface.render_calls, 1)

        # 2. 倾斜态点击右上角编辑「...」按钮（即使 Canvas 静态项全隐藏仍能精准命中）
        edit_rect = self.app._box_hit_rects[bid]["edit_rect"]
        ex_t, ey_t = self._fwd_point(bid, edit_rect[0] + edit_rect[2] * 0.5, edit_rect[1] + edit_rect[3] * 0.5)
        opened_boxes = []
        orig_open_dlg = self.app.open_box_dialog
        self.app.open_box_dialog = lambda b=None: opened_boxes.append(b["id"] if b else None)
        try:
            self.app._on_press(SimpleNamespace(x=ex_t, y=ey_t, x_root=int(ex_t), y_root=int(ey_t), delta=0))
        finally:
            self.app.open_box_dialog = orig_open_dlg
        self.assertEqual(opened_boxes, [bid])
        self.assertFalse(self.app._box_tilt.is_tilted())
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "normal" for i in self.app.canvas.find_withtag("bx_" + bid)))

        # 3. 倾斜态点击「折叠」按钮并松手 -> 正常切换折叠并恢复静态层
        self._tilt_box_to(bid, "TR")
        col_rect = self.app._box_hit_rects[bid]["collapse_rects"][0]
        cx_t, cy_t = self._fwd_point(bid, col_rect[0] + col_rect[2] * 0.5, col_rect[1] + col_rect[3] * 0.5)
        self.app._on_press(SimpleNamespace(x=cx_t, y=cy_t, x_root=int(cx_t), y_root=int(cy_t), delta=0))
        self.app._on_release(SimpleNamespace(x=cx_t, y=cy_t, x_root=int(cx_t), y_root=int(cy_t), delta=0))
        # 清完折叠动画落地
        self.app._motion_animator.cancel_all()
        self.app.render_all()
        cur_box = next(b for b in self.app.core.state["boxes"] if b["id"] == bid)
        self.assertTrue(cur_box["collapsed"])
        self.assertFalse(self.app._box_tilt.is_tilted())
        self.app.toggle_box(bid)
        self.app._motion_animator.cancel_all()
        self.app.render_all()

        # 4. 倾斜态双击图标正常打开 + 拖拽图标正常启动
        self._tilt_box_to(bid, "TL")
        first_iid = self.box["items"][0]
        tx, ty, tw, th = self.app.tile_rects[first_iid]
        ix_t, iy_t = self._fwd_point(bid, tx + tw * 0.5, ty + th * 0.5)
        opened_items = []
        orig_open_item = self.app.open_item
        self.app.open_item = lambda iid: opened_items.append(iid)
        try:
            self.app._on_press(SimpleNamespace(x=ix_t, y=iy_t, x_root=int(ix_t), y_root=int(iy_t), delta=0))
            self.app._on_release(SimpleNamespace(x=ix_t, y=iy_t, x_root=int(ix_t), y_root=int(iy_t), delta=0))
            self.app._on_press(SimpleNamespace(x=ix_t, y=iy_t, x_root=int(ix_t), y_root=int(iy_t), delta=0))
        finally:
            self.app.open_item = orig_open_item
        self.assertEqual(opened_items, [first_iid])
        self.assertFalse(self.app._box_tilt.is_tilted())

        self._tilt_box_to(bid, "TL")
        ix2, iy2 = self._fwd_point(bid, tx + tw * 0.5, ty + th * 0.5)
        self.app._on_press(SimpleNamespace(x=ix2, y=iy2, x_root=int(ix2), y_root=int(iy2), delta=0))
        self.app._on_motion(SimpleNamespace(x=ix2 + 16, y=iy2 + 16, x_root=int(ix2 + 16), y_root=int(iy2 + 16), delta=0))
        self.assertEqual(self.app.drag_item, first_iid)
        self.assertFalse(self.app._box_tilt.is_tilted())
        self.app._end_drag()

        # 5. 倾斜态拖拽盒子本身（留白处按下移动 > 3px -> moving_box 启动且复位倾斜）
        self._tilt_box_to(bid, "BR")
        bx, by, bw, bh = self.app.panel_rects[bid]
        gx_t, gy_t = self._fwd_point(bid, bx + bw - 14.0, by + bh - 14.0)
        self.app._on_press(SimpleNamespace(x=gx_t, y=gy_t, x_root=int(gx_t), y_root=int(gy_t), delta=0))
        self.app._on_motion(SimpleNamespace(x=gx_t + 25, y=gy_t + 20, x_root=int(gx_t + 25), y_root=int(gy_t + 20), delta=0))
        self.assertEqual(self.app.moving_box, bid)
        self.assertFalse(self.app._box_tilt.is_tilted())
        self.app._on_release(SimpleNamespace(x=gx_t + 25, y=gy_t + 20, x_root=int(gx_t + 25), y_root=int(gy_t + 20), delta=0))
        self.app._motion_animator.cancel_all()
        self.app.render_all()

        # 6. 倾斜态点击剪切板「清空」按钮正常清空历史
        self._tilt_box_to("_clipboard", "TR")
        clr_rect = self.app._box_hit_rects["_clipboard"]["clip_clear_rect"]
        clx_t, cly_t = self._fwd_point("_clipboard", clr_rect[0] + clr_rect[2] * 0.5, clr_rect[1] + clr_rect[3] * 0.5)
        self.assertGreater(self.app.clipboard_history_count(), 0)
        self.app._on_press(SimpleNamespace(x=clx_t, y=cly_t, x_root=int(clx_t), y_root=int(cly_t), delta=0))
        self.app._on_release(SimpleNamespace(x=clx_t, y=cly_t, x_root=int(clx_t), y_root=int(cly_t), delta=0))
        self.assertEqual(self.app.clipboard_history_count(), 0)

        # 7. 倾斜态滚轮复位倾斜 + 右键点击图标复位倾斜 + 跨盒切换不留残影 + 离开画布阻尼回弹归零后恢复静态层
        self._tilt_box_to(bid, "TL")
        bx, by, bw, bh = self.app.panel_rects[bid]
        self.app._on_wheel(SimpleNamespace(x=bx + 20, y=by + 20, x_root=0, y_root=0, delta=-120))
        self.assertFalse(self.app._box_tilt.is_tilted())

        # 右键点击倾斜盒内图标（先经逆映射定位图标，弹出菜单前复位倾斜）
        self._tilt_box_to(bid, "TL")
        tx, ty, tw, th = self.app.tile_rects[first_iid]
        rx_t, ry_t = self._fwd_point(bid, tx + tw * 0.5, ty + th * 0.5)
        ctx_calls = []
        orig_popup = self.app._popup_context_menu
        self.app._popup_context_menu = lambda menu, xr, yr: (ctx_calls.append(menu.index("end")), menu.destroy())
        try:
            self.app._on_context(SimpleNamespace(x=rx_t, y=ry_t, x_root=100, y_root=100, delta=0))
        finally:
            self.app._popup_context_menu = orig_popup
        self.assertGreaterEqual(len(ctx_calls), 1)
        self.assertFalse(self.app._box_tilt.is_tilted())

        # 跨盒切换：从 bid 直接移动到 _inbox，旧盒 bid 静态层立刻恢复 normal
        self._tilt_box_to(bid, "TR")
        tf_active = self.app._box_tilt.get_active_transform()
        self.assertIsNotNone(tf_active)
        self.assertEqual(tf_active["key"], bid)
        self._tilt_box_to("_inbox", "BR")
        self.assertEqual(self.app._box_tilt.active_key, "_inbox")
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "normal" for i in self.app.canvas.find_withtag("bx_" + bid)))
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "hidden" for i in self.app.canvas.find_withtag("bx__inbox")))

        # 事件泵消费验证：模拟 hit_hwnd 入队 cursor / wheel / leave 事件投递到 _pump_tilt_events
        ibx, iby, ibw, ibh = self.app.panel_rects["_inbox"]
        self.app._box_tilt_surface._events.append(("cursor", self.app.wx + int(ibx + 18), self.app.wy + int(iby + 18), 0))
        self.app._box_tilt_surface._events.append(("leave", 0, 0, 0))
        self.app._pump_tilt_events()

        self._tilt_box_to(bid, "TR")
        self.app._on_canvas_leave()
        for _ in range(120):
            self.app._step_box_tilt(0.016)
            if not self.app._box_tilt.is_tilted() and self.app._box_tilt.active_key is None:
                break
        self.assertFalse(self.app._box_tilt.is_tilted())
        self.assertFalse(self.app._box_tilt_surface.visible)
        self.assertIn(bid, self.glass_backdrop.render_history[-1])
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "normal" for i in self.app.canvas.find_withtag("bx_" + bid)))

        # 8. 切换回普通暖宣纸模式（非真透明）仍正常激活倾斜与恢复
        cfg_xz = json.loads(json.dumps(self.app.settings, ensure_ascii=False))
        cfg_xz["appearance"]["theme"] = "xuanzhi"
        cfg_xz["appearance"]["box_color"]["preset"] = "xuanzhi"
        cfg_xz["appearance"]["box_color"]["opacity_percent"] = 100
        self.app.apply_settings(cfg_xz, persist=False, notify=False)
        self._tilt_box_to(bid, "BL")
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "hidden" for i in self.app.canvas.find_withtag("bx_" + bid)))
        self.app._reset_box_tilt()
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "normal" for i in self.app.canvas.find_withtag("bx_" + bid)))

        # 9. 关闭 hover_feedback 后不再激活 3D 倾斜
        cfg_off = json.loads(json.dumps(self.app.settings, ensure_ascii=False))
        cfg_off["appearance"]["box_motion"]["hover_feedback"] = False
        self.app.apply_settings(cfg_off, persist=False, notify=False)
        self.app._on_cursor(SimpleNamespace(x=bx + 12, y=by + 12, x_root=0, y_root=0, delta=0))
        self.app._step_box_tilt(0.016)
        self.assertFalse(self.app._box_tilt.is_tilted())

    def test_05_box_tilt_overlay_surface_real_win32_smoke_and_no_emoji(self):
        if os.name == "nt":
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
            u32.GetAncestor.restype = wt.HWND
            u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
            u32.GetWindowLongW.restype = wt.LONG
            owner_hwnd = u32.GetAncestor(wt.HWND(self.root.winfo_id()), 2) or self.root.winfo_id()
            surf = BoxTiltOverlaySurface(owner_hwnd=owner_hwnd, headless=False)
            try:
                self.assertIsNotNone(surf.hwnd)
                ex = u32.GetWindowLongW(wt.HWND(surf.hwnd), -20)
                expected = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
                self.assertEqual(ex & expected, expected)
                img = Image.new("RGBA", (120, 90), (240, 232, 218, 220))
                surf.render(10, 10, img, overlay_hwnd=owner_hwnd)
                self.assertTrue(surf.visible)
                surf.hide()
                self.assertFalse(surf.visible)
            finally:
                surf.close()
                self.assertIsNone(surf.hwnd)

        for rel in ("box_tilt.py", "desktop.pyw", "tests/test_box_tilt.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(_EMOJI_RE.search(text), f"检测到 Emoji: {rel}")

    def test_06_no_shadow_ghost_flush_order_spurious_leave_and_border_suppression(self):
        bid = self.box["id"]
        bx, by, bw, bh = self.app.panel_rects[bid]
        trace: list[str] = []

        orig_itemconfigure = self.app.canvas.itemconfigure
        orig_flush = self.app._flush_canvas_paint
        orig_render = self.app._box_tilt_surface.render
        orig_hide = self.app._box_tilt_surface.hide

        def _spy_itemcfg(tag_or_id, *args, **kwargs):
            res = orig_itemconfigure(tag_or_id, *args, **kwargs)
            if tag_or_id == f"bx_{bid}" and "state" in kwargs:
                trace.append(f"canvas:{kwargs['state']}")
            return res

        def _spy_flush():
            trace.append("flush")
            orig_flush()

        def _spy_render(*args, **kwargs):
            trace.append("tilt_render")
            return orig_render(*args, **kwargs)

        def _spy_hide(*args, **kwargs):
            trace.append("tilt_hide")
            return orig_hide(*args, **kwargs)

        with (
            mock.patch.object(self.app.canvas, "itemconfigure", side_effect=_spy_itemcfg),
            mock.patch.object(self.app, "_flush_canvas_paint", side_effect=_spy_flush),
            mock.patch.object(self.app._box_tilt_surface, "render", side_effect=_spy_render),
            mock.patch.object(self.app._box_tilt_surface, "hide", side_effect=_spy_hide),
        ):
            # 1. 进入倾斜态必须严格先 hide 静态盒 -> flush 刷屏抹净 -> 再 render 3D 倾斜窗
            self._tilt_box_to(bid, "TR")
            self.assertIn("canvas:hidden", trace)
            self.assertIn("flush", trace)
            self.assertIn("tilt_render", trace)
            idx_hidden = trace.index("canvas:hidden")
            idx_flush = trace.index("flush")
            idx_render = trace.index("tilt_render")
            self.assertLess(idx_hidden, idx_flush)
            self.assertLess(idx_flush, idx_render)

            # 2. 倾斜期间静态盒隐藏触发的伪 <Leave>（鼠标仍落在盒内）必须忽略，不得归零或露边框
            sc = desktop.SCALE
            fake_spurious_ev = SimpleNamespace(
                x_root=self.app.wx + int(round((bx + bw * 0.5) * sc)),
                y_root=self.app.wy + int(round((by + bh * 0.5) * sc)),
            )
            self.app._on_canvas_leave(fake_spurious_ev)
            self.assertEqual(self.app._box_tilt.active_key, bid)
            self.assertNotEqual(self.app._box_tilt.tgt_rx, 0.0)
            self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "hidden" for i in self.app.canvas.find_withtag("bx_" + bid)))

            # 3. 倾斜期间若触发 _on_hover_change，绝不重建或露出可见静态边框
            trace.clear()
            self.app._on_hover_change(bid, None)
            self.assertIn(bid, self.app._box_tilt_dirty_border_keys)
            self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "hidden" for i in self.app.canvas.find_withtag("bx_" + bid)))

            # 4. 来自命中垫 hit_hwnd 的真实离开，退回归零后再退出倾斜：先 normal -> flush -> 再 hide 倾斜窗
            trace.clear()
            self.app._on_canvas_leave(from_hit=True)
            self.assertEqual(self.app._box_tilt.tgt_rx, 0.0)
            self.assertEqual(self.app._box_tilt.tgt_ry, 0.0)
            for _ in range(120):
                self.app._step_box_tilt(0.016)
                if not self.app._box_tilt.is_tilted() and self.app._box_tilt.active_key is None:
                    break
            self.assertNotIn(bid, self.app._box_tilt_dirty_border_keys)
            self.assertIn("canvas:normal", trace)
            self.assertIn("flush", trace)
            self.assertIn("tilt_hide", trace)
            self.assertLess(trace.index("canvas:normal"), trace.index("flush"))
            self.assertLess(trace.index("flush"), trace.index("tilt_hide"))

    def test_07_real_win32_tilt_flow_and_glass_stay_below_settings_window(self):
        if os.name != "nt":
            self.skipTest("仅在 Windows 环境验证真实 Win32 窗口 Z 序")

        from box_flow_glow import BoxFlowGlowSurface
        from glass_surface import GlassBackdropSurface
        from win32_desktop import (
            SWP_NOACTIVATE,
            SWP_NOMOVE,
            SWP_NOOWNERZORDER,
            SWP_NOSIZE,
            SWP_SHOWWINDOW,
            Win32Backend,
        )

        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        hinst = k.GetModuleHandleW(None)
        u.CreateWindowExW.argtypes = [
            wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
        ]
        u.CreateWindowExW.restype = wt.HWND
        u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
        u.SetWindowPos.restype = wt.BOOL
        u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u.ShowWindow.restype = wt.BOOL
        u.IsWindowVisible.argtypes = [wt.HWND]
        u.IsWindowVisible.restype = wt.BOOL
        u.DestroyWindow.argtypes = [wt.HWND]
        u.DestroyWindow.restype = wt.BOOL
        enum_cb_type = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u.EnumWindows.argtypes = [enum_cb_type, wt.LPARAM]
        u.EnumWindows.restype = wt.BOOL

        ov_root = tk.Tk()
        ov_root.overrideredirect(True)
        ov_root.geometry("240x240+20+20")
        ov_root.configure(bg="#010203")
        ov_root.attributes("-transparentcolor", "#010203")
        ov_root.update_idletasks()

        backend = Win32Backend()
        ov_hwnd = int(backend.get_ancestor(int(ov_root.winfo_id()), 2) or int(ov_root.winfo_id()))
        backend.apply_tool_style(ov_hwnd)

        # 模拟与 StarrySettingsDialog 同样式（WS_EX_LAYERED, WS_POPUP|WS_MINIMIZEBOX|WS_SYSMENU, 无 owner）的设置窗
        settings_hwnd = int(
            u.CreateWindowExW(
                0x00080000,
                "STATIC",
                "guiwei-test-settings-ceiling",
                0x80000000 | 0x00020000 | 0x00080000,
                60,
                60,
                260,
                260,
                None,
                None,
                hinst,
                None,
            )
        )
        tilt_surf = BoxTiltOverlaySurface(owner_hwnd=ov_hwnd, headless=False)
        flow_surf = BoxFlowGlowSurface(ov_hwnd, 20, 20, 240, 240, headless=False)
        glass_surf = GlassBackdropSurface(20, 20, 240, 240)

        def _read_z_order():
            order: list[int] = []

            def _cb(h, _lp):
                hi = int(h)
                if hi in (settings_hwnd, ov_hwnd, tilt_surf.hwnd, tilt_surf.hit_hwnd, flow_surf.hwnd, glass_surf.hwnd):
                    order.append(hi)
                return True

            u.EnumWindows(enum_cb_type(_cb), 0)
            return order

        def _assert_all_below_settings(stage: str, *, expect_tilt: bool, expect_flow: bool, expect_glass: bool):
            z = _read_z_order()
            self.assertEqual(
                z[0],
                settings_hwnd,
                f"{stage}: 设置窗未位于最顶层，当前 Z 序={z}",
            )
            self.assertEqual(bool(u.IsWindowVisible(tilt_surf.hwnd)), expect_tilt)
            self.assertEqual(bool(u.IsWindowVisible(tilt_surf.hit_hwnd)), expect_tilt)
            self.assertEqual(bool(u.IsWindowVisible(flow_surf.hwnd)), expect_flow)
            self.assertEqual(bool(u.IsWindowVisible(glass_surf.hwnd)), expect_glass)
            self.assertLess(z.index(settings_hwnd), z.index(ov_hwnd))
            if expect_tilt:
                self.assertLess(z.index(settings_hwnd), z.index(tilt_surf.hwnd))
                self.assertLess(z.index(settings_hwnd), z.index(tilt_surf.hit_hwnd))
                self.assertLess(z.index(tilt_surf.hwnd), z.index(ov_hwnd))
                self.assertLess(z.index(ov_hwnd), z.index(tilt_surf.hit_hwnd))
            if expect_flow:
                self.assertLess(z.index(settings_hwnd), z.index(flow_surf.hwnd))
                if expect_tilt:
                    self.assertLess(z.index(flow_surf.hwnd), z.index(tilt_surf.hwnd))
            if expect_glass:
                self.assertLess(z.index(ov_hwnd), z.index(glass_surf.hwnd))

        try:
            swp_base = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
            u.ShowWindow(settings_hwnd, 5)
            u.SetWindowPos(ov_hwnd, settings_hwnd, 0, 0, 0, 0, swp_base | SWP_SHOWWINDOW)
            glass_surf.sync_zorder(ov_hwnd)

            patch = Image.new("RGBA", (90, 90), (110, 170, 235, 210))
            panel = [{"id": "b1", "x": 10.0, "y": 10.0, "w": 80.0, "h": 80.0, "radius": 12.0}]

            for cycle in range(2):
                glass_surf.render(panel, scale=1.0)
                _assert_all_below_settings(f"cycle{cycle}-glass", expect_tilt=False, expect_flow=False, expect_glass=True)

                tilt_surf.render(30, 30, patch, overlay_hwnd=ov_hwnd, ceiling_hwnds=(settings_hwnd,))
                tilt_surf.render(32, 30, patch, overlay_hwnd=ov_hwnd, ceiling_hwnds=(settings_hwnd,))
                _assert_all_below_settings(f"cycle{cycle}-tilt", expect_tilt=True, expect_flow=False, expect_glass=True)

                flow_surf.render_patches(
                    [(patch, 20, 20)],
                    overlay_hwnd=ov_hwnd,
                    tilt_hwnd=tilt_surf.hwnd,
                    ceiling_hwnds=(settings_hwnd,),
                )
                _assert_all_below_settings(f"cycle{cycle}-flow+tilt", expect_tilt=True, expect_flow=True, expect_glass=True)

                tilt_surf.hide()
                glass_surf.hide()
                flow_surf.render_patches(
                    [(patch, 20, 20)],
                    overlay_hwnd=ov_hwnd,
                    ceiling_hwnds=(settings_hwnd,),
                )
                _assert_all_below_settings(f"cycle{cycle}-after-hide", expect_tilt=False, expect_flow=True, expect_glass=False)
                flow_surf.hide()
        finally:
            for surf_obj in (glass_surf, flow_surf, tilt_surf):
                try:
                    surf_obj.close()
                except Exception:
                    pass
            try:
                u.DestroyWindow(settings_hwnd)
            except Exception:
                pass
            try:
                ov_root.destroy()
            except Exception:
                pass

    def test_08_zero_flicker_precompute_before_hide_union_hit_mask_and_no_redundant_hover_paint(self):
        bid = self.box["id"]
        bx, by, bw, bh = self.app.panel_rects[bid]
        trace: list[str] = []
        border_deletes: list[str] = []

        orig_snap = desktop.render_box_snapshot_rgba
        orig_warp = desktop.warp_box_snapshot_3d
        orig_prep = self.app._box_tilt_surface.prepare_frame
        orig_itemcfg = self.app.canvas.itemconfigure
        orig_flush = self.app._flush_canvas_paint
        orig_render = self.app._box_tilt_surface.render
        orig_delete = self.app.canvas.delete

        def _spy_snap(*args, **kwargs):
            trace.append("snap")
            return orig_snap(*args, **kwargs)

        def _spy_warp(*args, **kwargs):
            trace.append("warp")
            return orig_warp(*args, **kwargs)

        def _spy_prep(*args, **kwargs):
            trace.append("prepare_frame")
            return orig_prep(*args, **kwargs)

        def _spy_itemcfg(tag_or_id, *args, **kwargs):
            res = orig_itemcfg(tag_or_id, *args, **kwargs)
            if tag_or_id == f"bx_{bid}" and "state" in kwargs:
                trace.append(f"canvas:{kwargs['state']}")
            return res

        def _spy_flush():
            trace.append("flush")
            return orig_flush()

        def _spy_render(*args, **kwargs):
            trace.append("tilt_render")
            return orig_render(*args, **kwargs)

        def _spy_delete(*args):
            if args and args[0] == f"bx_border_{bid}":
                border_deletes.append(args[0])
            return orig_delete(*args)

        # 1. 验证首次移入直接切入倾斜态时：先离线预计算，后隐藏擦除静态盒，且跳过冗余静态边框删建
        with (
            mock.patch.object(desktop, "render_box_snapshot_rgba", side_effect=_spy_snap),
            mock.patch.object(desktop, "warp_box_snapshot_3d", side_effect=_spy_warp),
            mock.patch.object(self.app._box_tilt_surface, "prepare_frame", side_effect=_spy_prep),
            mock.patch.object(self.app.canvas, "itemconfigure", side_effect=_spy_itemcfg),
            mock.patch.object(self.app, "_flush_canvas_paint", side_effect=_spy_flush),
            mock.patch.object(self.app._box_tilt_surface, "render", side_effect=_spy_render),
            mock.patch.object(self.app.canvas, "delete", side_effect=_spy_delete),
        ):
            self.app._box_tilt_last_ts = 0.0
            mx, my = bx + bw - 12.0, by + 12.0
            self.app._on_cursor(SimpleNamespace(x=mx, y=my, x_root=int(mx), y_root=int(my), delta=0))
            for _ in range(8):
                self.app._step_box_tilt(0.016)
                if self.app._box_tilt.is_tilted():
                    break

        self.assertTrue(self.app._box_tilt.is_tilted())
        for step_name in ("snap", "warp", "prepare_frame", "canvas:hidden", "flush", "tilt_render"):
            self.assertIn(step_name, trace, f"缺少关键步骤: {step_name}, trace={trace}")
        self.assertLess(trace.index("snap"), trace.index("warp"))
        self.assertLess(trace.index("warp"), trace.index("prepare_frame"))
        self.assertLess(trace.index("prepare_frame"), trace.index("canvas:hidden"))
        self.assertLess(trace.index("canvas:hidden"), trace.index("flush"))
        self.assertLess(trace.index("flush"), trace.index("tilt_render"))
        self.assertEqual(border_deletes, [], f"首次移入切入倾斜期间不应多余删建静态边框: {border_deletes}")

        # 退出倾斜回正后应恢复静态盒与正常边框
        self.app._reset_box_tilt()
        self.assertTrue(all(self.app.canvas.itemcget(i, "state") == "normal" for i in self.app.canvas.find_withtag("bx_" + bid)))

        # 2. 验证原盒并集命中垫掩膜：大角度透视收缩后，原盒四角与四边内侧 1px 仍全部命中 (alpha==1)，外部保持 0
        w_src, h_src = 220, 150
        pad = 24
        src_box = Image.new("RGBA", (w_src, h_src), (40, 80, 160, 220))
        warped, _ = warp_box_snapshot_3d(src_box, MAX_BOX_TILT_DEG, -MAX_BOX_TILT_DEG, pad=pad)
        hit_mask = build_tilt_hit_alpha(warped, base_rect_local=(pad, pad, pad + w_src, pad + h_src))
        # 四角与四边内侧 1px
        must_hit = (
            (pad + 1, pad + 1),
            (pad + w_src - 2, pad + 1),
            (pad + w_src - 2, pad + h_src - 2),
            (pad + 1, pad + h_src - 2),
            (pad + w_src // 2, pad + 1),
            (pad + w_src // 2, pad + h_src - 2),
            (pad + 1, pad + h_src // 2),
            (pad + w_src - 2, pad + h_src // 2),
        )
        for px, py in must_hit:
            self.assertEqual(hit_mask.getpixel((px, py)), 1, f"边缘点 ({px}, {py}) 掉出命中区")
        # 远外角像素应保持完全透明穿透
        self.assertEqual(hit_mask.getpixel((0, 0)), 0)
        self.assertEqual(hit_mask.getpixel((hit_mask.width - 1, hit_mask.height - 1)), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
