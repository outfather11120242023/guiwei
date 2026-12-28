# -*- coding: utf-8 -*-
"""归位 · 收纳盒径向流光边框单元测试与桌面/3D下沉联动集成测试。"""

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
import uuid

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from box_flow_glow import (  # noqa: E402
    BoxFlowGlowManager,
    BoxFlowGlowSurface,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TRANSPARENT,
    _composite_clipped,
    _draw_box_glow_local,
    build_radial_box_branches,
    compute_flow_energy_centroid,
)
from box_tilt import BoxTiltController, apply_homography  # noqa: E402
from clipboard_box import MemoryClipboardBackend  # noqa: E402
from core import Organizer  # noqa: E402
from tests.test_desktop_smoke import FakeWin32Backend, _seed_virtual_desktop  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_flow_glow", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E6-\U0001F1FF]"
)


class BoxFlowGlowMathTests(unittest.TestCase):
    def test_01_radial_branches_from_center_outward_five_positions(self):
        desk_w, desk_h = 1280, 720
        center = (desk_w * 0.5, desk_h * 0.5)
        cases = (
            ("top_left", (40.0, 40.0, 360.0, 220.0), False),
            ("top_right", (880.0, 40.0, 360.0, 220.0), False),
            ("bottom_left", (40.0, 460.0, 360.0, 220.0), False),
            ("bottom_right", (880.0, 460.0, 360.0, 220.0), False),
            ("center", (460.0, 250.0, 360.0, 220.0), True),
        )

        for label, rect, expect_center in cases:
            branches = build_radial_box_branches(rect, center, radius=18.0, step_px=12.0, outset=1.5)
            self.assertEqual(len(branches), 8 if expect_center else 2, label)
            for br in branches:
                pts = br["pts"]
                self.assertGreaterEqual(len(pts), 4, f"{label}:{br['name']}")
                d_start = math.hypot(pts[0][0] - center[0], pts[0][1] - center[1])
                d_end = math.hypot(pts[-1][0] - center[0], pts[-1][1] - center[1])
                self.assertLess(d_start, d_end, f"{label}:{br['name']} start not closer to D than end")

            # 验证在推进窗口内，渲染像素的能量质心/加权径向距随时间单调远离桌面中心 D
            centroid_dists: list[float] = []
            radial_means: list[float] = []
            for t in (0.28, 0.90, 1.52):
                frame = Image.new("RGBA", (desk_w, desk_h), (0, 0, 0, 0))
                res = _draw_box_glow_local(branches, t, scale=1.0, mode="night")
                self.assertIsNotNone(res)
                patch, px, py = res
                _composite_clipped(frame, patch, px, py)
                centroid, mean_r = compute_flow_energy_centroid(frame, center)
                centroid_dists.append(math.hypot(centroid[0] - center[0], centroid[1] - center[1]))
                radial_means.append(mean_r)

            self.assertTrue(
                radial_means[0] < radial_means[1] < radial_means[2],
                f"{label} radial mean distance not strictly increasing: {radial_means}",
            )
            if not expect_center:
                self.assertTrue(
                    centroid_dists[0] < centroid_dists[1] < centroid_dists[2],
                    f"{label} centroid distance not strictly increasing: {centroid_dists}",
                )

    def test_02_tilt_linkage_transforms_flow_vertices(self):
        rect = (120.0, 100.0, 360.0, 240.0)
        center = (640.0, 360.0)
        ctrl = BoxTiltController()
        ctrl.set_hover("b_1", rect, 120.0, 100.0)
        for _ in range(25):
            ctrl.step(0.016)
        tf = ctrl.get_active_transform()
        self.assertIsNotNone(tf)

        flat_branches = build_radial_box_branches(rect, center, radius=18.0, step_px=12.0)
        tilted_branches = build_radial_box_branches(rect, center, radius=18.0, step_px=12.0, tilt_transform=tf)
        self.assertEqual(len(flat_branches), len(tilted_branches))

        bx, by = rect[0], rect[1]
        fwd = tf["fwd_coeffs"]
        diff_count = 0
        for f_br, t_br in zip(flat_branches, tilted_branches):
            self.assertEqual(len(f_br["pts"]), len(t_br["pts"]))
            for (fx, fy), (tx, ty) in zip(f_br["pts"], t_br["pts"]):
                ex, ey = apply_homography(fwd, fx - bx, fy - by)
                self.assertLess(math.hypot((bx + ex) - tx, (by + ey) - ty), 1e-4)
                if math.hypot(fx - tx, fy - ty) > 0.5:
                    diff_count += 1
        self.assertGreater(diff_count, 10)


class BoxFlowGlowIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_ensure = desktop.DesktopApp._ensure_icons
        desktop.DesktopApp._ensure_icons = lambda self: None

    @classmethod
    def tearDownClass(cls):
        desktop.DesktopApp._ensure_icons = cls._orig_ensure

    def setUp(self):
        self.base = TMP / ("flow-" + uuid.uuid4().hex[:8])
        self.fake_desktop = self.base / "desktop"
        self.data_dir = self.base / "data"
        _seed_virtual_desktop(self.fake_desktop)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        org = Organizer(self.data_dir, str(self.fake_desktop))
        org.scan()
        org.save_state()

        self.fake_win32 = FakeWin32Backend()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1280x720+0+0")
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
                    "clipboard_backend": MemoryClipboardBackend(),
                },
            )
        finally:
            tk.Tk.deiconify = orig_deiconify
        try:
            self.app.floating_orb.withdraw()
        except Exception:
            pass
        self.box = self.app.core.add_box("流光收纳盒", "indigo")
        self.app.render_all()

    def tearDown(self):
        try:
            if self.app._modal is not None:
                self.app._modal._close()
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

    def test_03_manager_lifecycle_desktop_integration_and_no_emoji(self):
        mgr = self.app._box_flow_glow
        self.assertIsInstance(mgr, BoxFlowGlowManager)

        # 1. 默认关闭：不启用定时器，覆盖窗隐藏
        self.assertFalse(mgr.is_enabled())
        self.assertIsNone(mgr._after_id)
        self.assertFalse(mgr.surface.visible)

        # 2. 通过设置开启流光特效：立即启动定时器并渲染非空流光帧
        cfg_on = json.loads(json.dumps(self.app.settings, ensure_ascii=False))
        cfg_on["appearance"]["box_border"]["flow_glow"] = True
        self.app.apply_settings(cfg_on, persist=False, notify=False)

        self.assertTrue(mgr.is_enabled())
        self.assertIsNotNone(mgr._after_id)
        self.assertTrue(mgr.surface.visible)
        self.assertGreaterEqual(mgr.surface.render_calls, 1)

        flat_frame = mgr.render_frame_rgba(now=0.8)
        self.assertEqual(flat_frame.size, (self.app.Wp, self.app.Hp))
        self.assertIsNotNone(flat_frame.getchannel("A").getbbox())

        # 3. 联动 3D 倾斜：鼠标悬停盒角落步进倾斜后，流光帧产生透视位移联动
        bid = self.box["id"]
        bx, by, bw, bh = self.app.panel_rects[bid]
        self.app._box_tilt_last_ts = 0.0
        self.app._on_cursor(SimpleNamespace(x=bx + bw - 10.0, y=by + 10.0, x_root=0, y_root=0, delta=0))
        for _ in range(12):
            self.app._step_box_tilt(0.016)
        self.assertTrue(self.app._box_tilt.is_tilted())
        tilted_frame = mgr.render_frame_rgba(now=0.8)
        self.assertNotEqual(flat_frame.tobytes(), tilted_frame.tobytes())

        # 4. 《星月夜》外观页开关与收纳盒流光管理器双向联动
        from starry_settings import StarrySettingsDialog

        orig_starry_cls = desktop._get_starry_settings_dialog_cls

        class _HeadlessStarry(StarrySettingsDialog):
            def __init__(self, host_app, initial_section="appearance", **kwargs):
                kwargs["headless"] = True
                kwargs["prefer_gpu"] = False
                super().__init__(host_app, initial_section=initial_section, **kwargs)

        desktop._get_starry_settings_dialog_cls = lambda: _HeadlessStarry
        try:
            self.app.open_settings_dialog("appearance")
            dlg = self.app._modal
            self.assertIsInstance(dlg, StarrySettingsDialog)
            dlg.renderer.compose_stage(100.0, expand_p=1.0, collapse_p=0.0)
            fg_box, fg_meta = next(
                (box, meta)
                for hid, box, meta in dlg.renderer.hitboxes
                if hid == "t:box_border.flow_glow"
            )
            self.assertTrue(fg_meta["item"]["val"])
            dlg._on_click("t:box_border.flow_glow", fg_meta, (fg_box[0] + fg_box[2]) * 0.5)
            dlg._on_click("btn:save", {}, 800.0)
            self.assertFalse(mgr.is_enabled())
            dlg._on_click("t:box_border.flow_glow", fg_meta, (fg_box[0] + fg_box[2]) * 0.5)
            dlg._on_click("btn:save", {}, 800.0)
            self.assertTrue(mgr.is_enabled())
            dlg._close()
        finally:
            desktop._get_starry_settings_dialog_cls = orig_starry_cls

        # 5. 关闭开关后立刻停定时器并隐藏覆盖层
        cfg_off = json.loads(json.dumps(self.app.settings, ensure_ascii=False))
        cfg_off["appearance"]["box_border"]["flow_glow"] = False
        self.app.apply_settings(cfg_off, persist=False, notify=False)
        self.assertFalse(mgr.is_enabled())
        self.assertIsNone(mgr._after_id)
        self.assertFalse(mgr.surface.visible)

        # 6. Windows 真实穿透覆盖窗样式冒烟与零 Emoji 核查
        if os.name == "nt":
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
            u32.GetAncestor.restype = wt.HWND
            u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
            u32.GetWindowLongW.restype = wt.LONG
            owner_hwnd = u32.GetAncestor(wt.HWND(self.root.winfo_id()), 2) or self.root.winfo_id()
            surf = BoxFlowGlowSurface(owner_hwnd, 0, 0, 320, 240, headless=False)
            try:
                self.assertIsNotNone(surf.hwnd)
                ex = u32.GetWindowLongW(wt.HWND(surf.hwnd), -20)
                expected = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
                self.assertEqual(ex & expected, expected)
                patch = Image.new("RGBA", (80, 60), (60, 150, 255, 180))
                surf.render_patches([(patch, 20, 20)], overlay_hwnd=owner_hwnd)
                self.assertTrue(surf.visible)
                surf.hide()
                self.assertFalse(surf.visible)
            finally:
                surf.close()
                self.assertIsNone(surf.hwnd)

        for rel in (
            "settings_store.py",
            "box_appearance.py",
            "starry_settings.py",
            "box_flow_glow.py",
            "desktop.pyw",
            "tests/test_box_flow_glow.py",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(_EMOJI_RE.search(text), f"检测到 Emoji: {rel}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
