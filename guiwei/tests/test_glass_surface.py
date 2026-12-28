# -*- coding: utf-8 -*-
"""真半透明玻璃底层（Scheme A）与不透明度调节端到端测试。"""

from __future__ import annotations

import ctypes
import importlib.util
import re
import shutil
import subprocess
import sys
import time
import tkinter as tk
import unittest
import uuid
from ctypes import wintypes as wt
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from glass_surface import GlassBackdropSurface  # noqa: E402
from liquid_glass import build_transparent_glass_shell_pil  # noqa: E402
from settings_store import (  # noqa: E402
    LIQUID_GLASS_DEFAULT_OPACITY,
    SettingsStore,
    default_settings,
    normalize_settings,
    resolve_appearance_palette,
)
from starry_settings import StarrySettingsDialog  # noqa: E402
from tests.test_desktop_smoke import FakeWin32Backend  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_real_glass_test", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E6-\U0001F1FF]"
)


class _SpyGlassBackdrop:
    """可观测的真半透明底窗替身，用于测试桌面渲染留空透底、鼠标回传和隐藏/关闭生命周期。"""

    def __init__(self):
        self.hwnd = 777001
        self.visible = False
        self.render_calls = []
        self.sync_calls = []
        self.hide_calls = 0
        self.closed = False

    def render(self, panels, scale=1.0):
        self.render_calls.append(([dict(p) for p in panels], float(scale)))
        self.visible = bool(panels)

    def sync_zorder(self, overlay_hwnd, desktop_host=0):
        self.sync_calls.append((int(overlay_hwnd or 0), int(desktop_host or 0)))

    def hide(self):
        self.hide_calls += 1
        self.visible = False

    def close(self):
        self.closed = True
        self.visible = False
        self.hwnd = None


class RealGlassTransparencyTests(unittest.TestCase):
    def setUp(self):
        self.case_dir = TMP / f"real_glass_{uuid.uuid4().hex[:8]}"
        self.desk_dir = self.case_dir / "desktop"
        self.data_dir = self.case_dir / "data"
        self.desk_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.desk_dir / "透明笔记.txt").write_text("hi", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.case_dir, ignore_errors=True)

    def test_01_settings_opacity_schema_and_box_color_slider(self):
        # 旧配置仅指定 liquid_glass 且无 opacity_percent 时，自动补默认 32%
        norm_lg = normalize_settings({"appearance": {"theme": "liquid_glass"}})
        self.assertEqual(norm_lg["appearance"]["box_color"]["preset"], "liquid_glass")
        self.assertEqual(norm_lg["appearance"]["box_color"]["opacity_percent"], LIQUID_GLASS_DEFAULT_OPACITY)
        self.assertEqual(resolve_appearance_palette(norm_lg)["opacity_percent"], LIQUID_GLASS_DEFAULT_OPACITY)

        # 显式指定 opacity_percent 应当保留并裁剪至 10..100
        norm_clamped = normalize_settings({
            "appearance": {"box_color": {"preset": "liquid_glass", "opacity_percent": 3}}
        })
        self.assertEqual(norm_clamped["appearance"]["box_color"]["opacity_percent"], 10)
        norm_high = normalize_settings({
            "appearance": {"box_color": {"preset": "xuanzhi", "opacity_percent": 150}}
        })
        self.assertEqual(norm_high["appearance"]["box_color"]["opacity_percent"], 100)

        # 《星月夜》设置面板外观页主题预设切换与透光度滑块读写验证
        store = SettingsStore(self.data_dir)
        stub_app = SimpleNamespace(
            data_dir=self.data_dir,
            settings_store=store,
            settings=default_settings(),
            root=None,
            scale=1.0,
            wx=0,
            wy=0,
            Wp=1920,
            Hp=1080,
            apply_settings=lambda cfg, **kw: (
                store.save(cfg) if kw.get("persist", True) else normalize_settings(cfg),
                setattr(stub_app, "settings", store.load() if kw.get("persist", True) else normalize_settings(cfg)),
            ),
        )
        dlg = StarrySettingsDialog(stub_app, initial_section="appearance", headless=True, prefer_gpu=False)
        try:
            dlg.renderer.compose_stage(100.0, expand_p=1.0, collapse_p=0.0)
            hits = {hid: (box, meta) for hid, box, meta in dlg.renderer.hitboxes}
            self.assertEqual(hits["sl:box_color.opacity"][1]["ext"]["val"], 100)
            lg_box, lg_meta = hits["s:appearance.theme:liquid_glass"]
            dlg._on_click("s:appearance.theme:liquid_glass", lg_meta, (lg_box[0] + lg_box[2]) * 0.5)
            self.assertEqual(dlg.model.data["appearance"]["box_color"]["opacity_percent"], LIQUID_GLASS_DEFAULT_OPACITY)

            sl_box, sl_meta = hits["sl:box_color.opacity"]
            sx1, sx2 = sl_meta["sx1"], sl_meta["sx2"]
            ratio = (45 - sl_meta["ext"]["min"]) / float(sl_meta["ext"]["max"] - sl_meta["ext"]["min"])
            dlg._apply_slider_at(sx1 + ratio * (sx2 - sx1), sl_meta, render=False)
            self.assertEqual(dlg.model.data["appearance"]["box_color"]["opacity_percent"], 45)
            dlg._on_click("btn:save", {}, 800.0)
            self.assertEqual(stub_app.settings["appearance"]["box_color"]["opacity_percent"], 45)
        finally:
            dlg._close()

    def test_02_real_win32_glass_surface_render_zorder_and_perf(self):
        root = tk.Tk()
        surf = None
        try:
            root.overrideredirect(True)
            root.geometry("640x400+0+0")
            root.withdraw()
            root.update_idletasks()
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
            user32.GetAncestor.restype = wt.HWND
            ov_hwnd = user32.GetAncestor(wt.HWND(root.winfo_id()), 2) or root.winfo_id()

            surf = GlassBackdropSurface(0, 0, 640, 400)
            self.assertTrue(bool(surf.hwnd))

            panels = [
                {
                    "id": "b1",
                    "x": 24.0,
                    "y": 24.0,
                    "w": 260.0,
                    "h": 200.0,
                    "radius": 22.0,
                    "opacity_percent": 32,
                    "is_liquid_glass": True,
                    "is_inbox": False,
                    "hovered": False,
                    "hot": False,
                    "fill_rgb": (238, 245, 251),
                    "accent_rgb": (45, 106, 142),
                    "border_rgb": (200, 218, 232),
                    "badge_rgb": (74, 101, 133),
                },
                {
                    "id": "_inbox",
                    "x": 310.0,
                    "y": 24.0,
                    "w": 260.0,
                    "h": 200.0,
                    "radius": 22.0,
                    "opacity_percent": 45,
                    "is_liquid_glass": False,
                    "is_inbox": True,
                    "hovered": True,
                    "hot": False,
                    "fill_rgb": (248, 242, 231),
                    "accent_rgb": (198, 80, 47),
                    "border_rgb": (215, 204, 184),
                    "badge_rgb": None,
                },
            ]
            # 校验青音 3.0 真半透明液态玻璃外壳质感：四角完全透明、中心真半透明、边缘卷边有明显立体高光与厚度
            shell_pil = build_transparent_glass_shell_pil(
                260,
                200,
                22,
                scale=1.5,
                opacity_percent=32,
                is_liquid_glass=True,
                badge_rgb=(74, 101, 133),
            )
            self.assertEqual(shell_pil.size, (260, 200))
            self.assertEqual(shell_pil.getpixel((0, 0))[3], 0)
            self.assertEqual(shell_pil.getpixel((259, 199))[3], 0)
            center_a = shell_pil.getpixel((130, 100))[3]
            edge_a = shell_pil.getpixel((130, 3))[3]
            self.assertGreaterEqual(center_a, 60)
            self.assertLessEqual(center_a, 105)
            self.assertGreater(edge_a, center_a + 30)

            t0 = time.perf_counter()
            for i in range(20):
                panels[0]["x"] = 24.0 + i * 3.0
                surf.render(panels, scale=1.5)
            avg_ms = (time.perf_counter() - t0) * 1000.0 / 20.0
            self.assertTrue(surf.visible)
            self.assertLess(avg_ms, 8.0)

            # 负坐标与超右下边界安全裁剪不越界崩溃
            panels[0]["x"] = -40.0
            panels[0]["y"] = -30.0
            panels[1]["x"] = 580.0
            panels[1]["y"] = 350.0
            surf.render(panels, scale=1.5)

            surf.sync_zorder(ov_hwnd, desktop_host=0)
            surf.hide()
            self.assertFalse(surf.visible)
            surf.close()
            self.assertIsNone(surf.hwnd)
        finally:
            if surf is not None:
                try:
                    surf.close()
                except Exception:
                    pass
            try:
                root.destroy()
            except Exception:
                pass

    def test_03_desktop_app_real_transparency_and_mouse_forwarding(self):
        root = tk.Tk()
        root.withdraw()
        app = None
        spy = _SpyGlassBackdrop()
        fake_backend = FakeWin32Backend()
        options = {
            "data_dir": str(self.data_dir),
            "desktop": str(self.desk_dir),
            "no_hide_icons": True,
            "win32_backend": fake_backend,
            "glass_backdrop_surface": spy,
            "mutex_name": f"Local\\GuiweiRealGlassTest_{uuid.uuid4().hex}",
        }
        try:
            app = desktop.DesktopApp(root, options)
            box = app.core.add_box("透明盒", "indigo")
            bid = box["id"]

            # 1) 默认暖宣纸（opacity=100）不使用真半透明底窗
            self.assertEqual(len(app._real_backdrop_panels), 0)
            self.assertGreaterEqual(spy.hide_calls, 1)

            # 2) 切换为液体玻璃（默认 opacity=32）后，下层收到面板，上层留空透底且不绘制 bx_glass_
            cfg_lg = default_settings()
            cfg_lg["appearance"]["box_color"]["preset"] = "liquid_glass"
            cfg_lg["appearance"]["box_color"]["opacity_percent"] = 32
            app.apply_settings(cfg_lg, persist=False, notify=False)

            self.assertEqual(app.canvas.find_withtag("bx_glass_" + bid), ())
            self.assertEqual(app.canvas.find_withtag("bx_glass__inbox"), ())
            self.assertIn(bid, app._real_backdrop_panels)
            self.assertIn("_inbox", app._real_backdrop_panels)
            self.assertTrue(spy.visible)
            last_panels, _sc = spy.render_calls[-1]
            self.assertTrue(any(p["id"] == bid and p["opacity_percent"] == 32 for p in last_panels))
            self.assertGreaterEqual(len(spy.sync_calls), 1)

            # 3) 通过底层窗口鼠标回调点击透明空白区域并拖动盒子
            bx0, by0, bw, bh = app.panel_rects[bid]
            px0 = int(round((bx0 + bw - 30) * desktop.SCALE))
            py0 = int(round((by0 + bh - 12) * desktop.SCALE))
            renders_before = len(spy.render_calls)
            app._on_backdrop_mouse("press", px0, py0, 0)
            app._on_backdrop_mouse("motion", px0 + int(round(36 * desktop.SCALE)), py0 + int(round(24 * desktop.SCALE)), 0)
            self.assertEqual(app.moving_box, bid)
            self.assertGreater(len(spy.render_calls), renders_before)
            self.assertAlmostEqual(app.panel_rects[bid][0] - bx0, 36.0, places=2)
            app._on_backdrop_mouse("release", px0 + int(round(36 * desktop.SCALE)), py0 + int(round(24 * desktop.SCALE)), 0)
            while app._motion_animator.is_animating():
                root.update()
                time.sleep(0.01)

            # 4) 调到 100% 不透明时底窗隐藏并退回不透明模式
            cfg_100 = default_settings()
            cfg_100["appearance"]["box_color"]["preset"] = "liquid_glass"
            cfg_100["appearance"]["box_color"]["opacity_percent"] = 100
            app.apply_settings(cfg_100, persist=False, notify=False)
            self.assertFalse(spy.visible)
            self.assertGreater(len(app.canvas.find_withtag("bx_glass_" + bid)), 0)

            app.quit_app()
            app = None
            self.assertTrue(spy.closed)
        finally:
            if app is not None:
                try:
                    app.quit_app()
                except Exception:
                    pass
            else:
                try:
                    root.destroy()
                except Exception:
                    pass

    def test_04_zero_emoji(self):
        for p in (ROOT / "glass_surface.py", Path(__file__)):
            text = p.read_text(encoding="utf-8")
            self.assertIsNone(_EMOJI_RE.search(text), f"检测到 Emoji: {p}")

    def test_05_mainloop_click_drag_no_gil_crash(self):
        """回归 Bug 1：真实 mainloop + ripple_plugin 下向底层玻璃窗口发送点击/拖动/滚轮绝不触发 Py_FatalError 闪退。"""
        child_code = """
import ctypes, importlib.util, sys, tkinter as tk
from ctypes import wintypes as wt
spec = importlib.util.spec_from_file_location('guiwei_desktop_sub', 'desktop.pyw')
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)
import ripple_plugin

desktop.enable_dpi_awareness()
root = tk.Tk()
app = desktop.DesktopApp(root, {
    'data_dir': sys.argv[1],
    'desktop': sys.argv[2],
    'no_hide_icons': True,
    'mutex_name': sys.argv[3],
})
box = app.core.add_box('防崩溃测试盒', 'indigo')
cfg = desktop.normalize_settings({'appearance': {'theme': 'liquid_glass'}})
app.apply_settings(cfg, persist=False, notify=False)
ripple_plugin.attach(app, demo=True)

u = ctypes.WinDLL('user32', use_last_error=True)
u.SendMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
u.SendMessageW.restype = ctypes.c_ssize_t
u.PostMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]

def step1():
    hwnd = app._glass_backdrop.hwnd
    p = app._real_backdrop_panels[box['id']]
    cx = int(p['x'] + p['w'] * 0.5)
    cy = int(p['y'] + 18)
    u.SendMessageW(hwnd, 0x0021, 0, 0x02010001)
    u.SendMessageW(hwnd, 0x0020, hwnd, 0x02010001)
    u.PostMessageW(hwnd, 0x0201, 1, (cy << 16) | cx)
    u.PostMessageW(hwnd, 0x0202, 0, (cy << 16) | cx)
    root.after(220, step2)

def step2():
    hwnd = app._glass_backdrop.hwnd
    p = app._real_backdrop_panels[box['id']]
    cx = int(p['x'] + p['w'] * 0.5)
    cy = int(p['y'] + p['h'] * 0.5)
    u.PostMessageW(hwnd, 0x0201, 1, (cy << 16) | cx)
    for i in range(1, 21):
        u.PostMessageW(hwnd, 0x0200, 1, ((cy + i * 3) << 16) | (cx + i * 4))
    u.PostMessageW(hwnd, 0x0202, 0, ((cy + 60) << 16) | (cx + 80))
    u.PostMessageW(hwnd, 0x020A, (-120 & 0xFFFF) << 16, (cy << 16) | cx)
    root.after(300, step3)

def step3():
    app.quit_app()

root.after(250, step1)
root.mainloop()
print('SUBPROCESS_MAINLOOP_OK')
"""
        proc = subprocess.run(
            [
                sys.executable,
                "-X",
                "faulthandler",
                "-c",
                child_code,
                str(self.data_dir),
                str(self.desk_dir),
                f"Local\\GuiweiCrashReg_{uuid.uuid4().hex}",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
        self.assertNotIn("Fatal Python error", proc.stderr)
        self.assertNotIn("PyEval_RestoreThread", proc.stderr)
        self.assertIn("SUBPROCESS_MAINLOOP_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
