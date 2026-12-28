# -*- coding: utf-8 -*-
"""归位 · 桌面可拖动金色芒星、设置面板缩回交棒与快捷方式单实例唤醒回归测试。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tkinter as tk
import unittest
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clipboard_box import MemoryClipboardBackend  # noqa: E402
from core import Organizer  # noqa: E402
from floating_star_orb import (  # noqa: E402
    ORB_BASE_RADIUS_LOGICAL,
    ORB_BOX_LOGICAL,
    ORB_HOVER_INTENSITY,
    ORB_HOVER_SCALE,
    ORB_IDLE_INTENSITY,
    FloatingStarOrb,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    compute_orb_box_px,
    compute_orb_scale,
    render_floating_orb_frame,
)
from starry_settings import StarrySettingsDialog, render_golden_orb  # noqa: E402
from tests.test_desktop_smoke import FakeWin32Backend, _seed_virtual_desktop  # noqa: E402
from win32_desktop import WindowInfo  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_floating_orb", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E6-\U0001F1FF]"
)


class FloatingStarOrbUnitTests(unittest.TestCase):
    def test_01_render_orb_matches_starry_golden_orb_and_rotates(self):
        orb_scale = compute_orb_scale(1920)
        sz = compute_orb_box_px(orb_scale)
        self.assertGreaterEqual(sz, ORB_BOX_LOGICAL)
        f_a = render_floating_orb_frame(sz, 0.0, orb_scale=orb_scale, hovering=False)
        f_b = render_floating_orb_frame(sz, 1.35, orb_scale=orb_scale, hovering=False)
        f_hov = render_floating_orb_frame(sz, 1.35, orb_scale=orb_scale, hovering=True)
        f_pulse = render_floating_orb_frame(sz, 1.35, orb_scale=orb_scale, hovering=False, pulse_boost=1.0)

        self.assertEqual(f_a.size, (sz, sz))
        self.assertEqual(f_a.mode, "RGBA")
        self.assertEqual(f_a.getpixel((0, 0))[3], 0)
        self.assertEqual(f_a.getpixel((sz - 1, sz - 1))[3], 0)

        ref = render_golden_orb(
            sz,
            (sz * 0.5, sz * 0.5),
            ORB_BASE_RADIUS_LOGICAL * orb_scale,
            0.0,
            intensity=ORB_IDLE_INTENSITY,
        )
        self.assertEqual(f_a.tobytes(), ref.tobytes())

        ref_hov = render_golden_orb(
            sz,
            (sz * 0.5, sz * 0.5),
            ORB_BASE_RADIUS_LOGICAL * orb_scale * ORB_HOVER_SCALE,
            1.35,
            intensity=ORB_HOVER_INTENSITY,
        )
        self.assertEqual(f_hov.tobytes(), ref_hov.tobytes())

        # 旋转呼吸动态帧变化 + 唤醒脉冲放大提亮
        self.assertNotEqual(f_a.tobytes(), f_b.tobytes())
        self.assertNotEqual(f_b.tobytes(), f_pulse.tobytes())

        # 无朱砂红底块像素
        raw_a = f_a.tobytes()
        cinnabar_hits = 0
        for off in range(0, len(raw_a), 4):
            r, g, b, a = raw_a[off], raw_a[off + 1], raw_a[off + 2], raw_a[off + 3]
            if a > 180 and 180 <= r <= 215 and g < 100 and b < 70:
                cinnabar_hits += 1
        self.assertEqual(cinnabar_hits, 0)

    def test_02_fallback_and_win32_drag_click_clamp_and_destroy(self):
        root = tk.Tk()
        root.withdraw()
        try:
            clicks: list[str] = []
            right_clicks: list[str] = []
            drag_ends: list[tuple[int, int]] = []
            hovers: list[bool] = []
            vis_flag = [True]

            orb = FloatingStarOrb(
                root,
                x=100,
                y=80,
                size_px=136,
                orb_scale=1.0,
                work_rect=(0, 0, 1280, 720),
                use_win32_layered=False,
                on_click=lambda _e: clicks.append("click"),
                on_right_click=lambda _e: right_clicks.append("rclick"),
                on_drag_end=lambda nx, ny: drag_ends.append((nx, ny)),
                on_hover_change=lambda h: hovers.append(bool(h)),
                is_visible_fn=lambda: vis_flag[0],
            )
            try:
                self.assertEqual(orb.winfo_exists(), 1)
                self.assertEqual(orb.center_screen(), (168.0, 148.0))
                self.assertIsNotNone(orb.canvas)
                self.assertEqual([orb.canvas.type(i) for i in orb.canvas.find_all()], ["image"])

                # 1. 轻按松开（位移 <= 6px）-> 触发 click，不触发 drag_end
                cx = orb.size_px // 2
                orb._tk_on_press(type("_E", (), {"x": cx, "y": cx, "x_root": 100 + cx, "y_root": 80 + cx})())
                orb._tk_on_motion(type("_E", (), {"x": cx + 2, "y": cx + 1, "x_root": 102 + cx, "y_root": 81 + cx})())
                orb._tk_on_release(type("_E", (), {"x": cx + 2, "y": cx + 1, "x_root": 102 + cx, "y_root": 81 + cx})())
                self.assertEqual(clicks, ["click"])
                self.assertEqual(drag_ends, [])

                # 2. 按住大幅拖动 -> 位置更新且被工作区钳位，松手触发 drag_end 不触发 click
                clicks.clear()
                orb._tk_on_press(type("_E", (), {"x": cx, "y": cx, "x_root": 100 + cx, "y_root": 80 + cx})())
                orb._tk_on_motion(type("_E", (), {"x": cx, "y": cx, "x_root": 5000, "y_root": 5000})())
                orb._tk_on_release(type("_E", (), {"x": cx, "y": cx, "x_root": 5000, "y_root": 5000})())
                self.assertEqual(clicks, [])
                self.assertEqual(len(drag_ends), 1)
                self.assertEqual((orb.x, orb.y), (1280 - 136, 720 - 136))

                # 3. 边界左上负向钳位 + 右键 + 悬停
                orb.move_to(-100, -50)
                self.assertEqual((orb.x, orb.y), (0, 0))
                orb._tk_on_right_click(None)
                self.assertEqual(right_clicks, ["rclick"])
                orb._dispatch_hover(True)
                orb._dispatch_hover(False)
                self.assertEqual(hovers, [True, False])

                orb.hide()
                self.assertFalse(orb._is_currently_visible())
                orb.show()
                self.assertTrue(orb._is_currently_visible())
            finally:
                orb.destroy()
            self.assertEqual(orb.winfo_exists(), 0)

            # Win32 真分层窗样式与队列消费
            if os.name == "nt":
                clicks.clear()
                right_clicks.clear()
                drag_ends.clear()
                w32_orb = FloatingStarOrb(
                    root,
                    x=120,
                    y=90,
                    size_px=136,
                    orb_scale=1.0,
                    work_rect=(0, 0, 1280, 720),
                    use_win32_layered=True,
                    on_click=lambda _e: clicks.append("click"),
                    on_right_click=lambda _e: right_clicks.append("rclick"),
                    on_drag_end=lambda nx, ny: drag_ends.append((nx, ny)),
                )
                try:
                    self.assertGreater(w32_orb.native_hwnd, 0)
                    u32 = ctypes.WinDLL("user32", use_last_error=True)
                    u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
                    u32.GetWindowLongW.restype = wt.LONG
                    ex = u32.GetWindowLongW(wt.HWND(w32_orb.native_hwnd), -20)
                    expected = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
                    self.assertEqual(ex & expected, expected)

                    w32_orb._events.extend([
                        ("click", 68, 68),
                        ("right_click", 68, 68),
                        ("drag_end", 300, 220),
                    ])
                    w32_orb.drain_events()
                    self.assertEqual(clicks, ["click"])
                    self.assertEqual(right_clicks, ["rclick"])
                    self.assertEqual(drag_ends, [(300, 220)])
                finally:
                    w32_orb.destroy()
                self.assertEqual(w32_orb.native_hwnd, 0)
                self.assertEqual(w32_orb.winfo_exists(), 0)
        finally:
            try:
                root.destroy()
            except Exception:
                pass


class FloatingStarOrbDesktopIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_ensure = desktop.DesktopApp._ensure_icons
        desktop.DesktopApp._ensure_icons = lambda self: None

    @classmethod
    def tearDownClass(cls):
        desktop.DesktopApp._ensure_icons = cls._orig_ensure

    def setUp(self):
        self.base = TMP / ("flt-orb-" + uuid.uuid4().hex[:8])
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
        self.app = self._create_app(self.root, self.fake_win32)

    def _create_app(self, tk_root, fb):
        orig_deiconify = tk.Tk.deiconify
        tk.Tk.deiconify = lambda me: None
        try:
            return desktop.DesktopApp(
                tk_root,
                {
                    "data_dir": str(self.data_dir),
                    "desktop": str(self.fake_desktop),
                    "no_hide_icons": True,
                    "win32_backend": fb,
                    "clipboard_backend": MemoryClipboardBackend(),
                },
            )
        finally:
            tk.Tk.deiconify = orig_deiconify

    def tearDown(self):
        try:
            if getattr(self.app, "_modal", None) is not None:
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

    def test_03_startup_orb_drag_persistence_menu_and_wake(self):
        app = self.app
        fb = self.fake_win32
        self.assertFalse(hasattr(app, "toolbar"))
        self.assertIsInstance(app.floating_orb, FloatingStarOrb)
        self.assertGreater(app._orb_hwnd, 0)
        self.assertIn(app._orb_hwnd, app._own_hwnds())
        self.assertTrue(fb.is_window_visible(app._orb_hwnd))

        # 1. 拖动桌面芒星 -> 持久化至 desktop.json 并重启还原位置
        app.floating_orb.move_center_to(420.0, 260.0)
        app._on_floating_orb_drag_end(app.floating_orb.x, app.floating_orb.y)
        saved_cx, saved_cy = app.floating_orb.center_screen()
        layout_data = json.loads((self.data_dir / "desktop.json").read_text(encoding="utf-8"))
        self.assertIn(desktop.STAR_ORB_POS_KEY, layout_data["positions"])

        app.quit_app()

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1280x720+0+0")
        self.root.update_idletasks()
        self.fake_win32 = FakeWin32Backend()
        self.app = self._create_app(self.root, self.fake_win32)
        app = self.app
        fb = self.fake_win32
        cx2, cy2 = app.floating_orb.center_screen()
        self.assertLessEqual(abs(cx2 - saved_cx), 2.0)
        self.assertLessEqual(abs(cy2 - saved_cy), 2.0)

        # 2. 右键主菜单含「隐藏芒星」且在四角位置均被钳位到工作区
        captured_items: list[str] = []
        popups: list[tuple[int, int]] = []
        orig_popup = tk.Menu.tk_popup

        def _fake_popup(m_self, px, py, *_a):
            last = m_self.index("end")
            if last is not None:
                for idx in range(last + 1):
                    if m_self.type(idx) == "command":
                        captured_items.append(str(m_self.entrycget(idx, "label")))
            popups.append((int(px), int(py)))

        tk.Menu.tk_popup = _fake_popup
        try:
            for corner_xy in ((app.wx, app.wy), (app.wx + app.Wp, app.wy + app.Hp)):
                captured_items.clear()
                app.floating_orb.move_center_to(*corner_xy)
                app._show_menu()
                self.assertIn("隐藏芒星", captured_items)
                self.assertIn("设置…", captured_items)
                mx, my = popups[-1]
                self.assertGreaterEqual(mx, app.wx)
                self.assertLessEqual(mx, app.wx + app.Wp)
                self.assertGreaterEqual(my, app.wy)
                self.assertLessEqual(my, app.wy + app.Hp)
        finally:
            tk.Menu.tk_popup = orig_popup

        # 3. 点「隐藏芒星」隐藏后，模拟重复运行「启动归位」唤醒信号 -> 重新浮现且保持宽限期
        app.hide_floating_orb()
        self.assertTrue(app._orb_user_hidden)
        self.assertFalse(fb.is_window_visible(app._orb_hwnd))

        other_hwnd = 8888
        fb.windows[other_hwnd] = WindowInfo(
            hwnd=other_hwnd,
            class_name="ExploreWClass",
            title="文件资源管理器",
            pid=9999,
            rect=(0, 0, 1400, 900),
            visible=True,
        )
        fb.z_order.insert(0, other_hwnd)
        fb.foreground_hwnd = other_hwnd

        # 模拟单实例冲突（mutex 已存在）时发信号唤醒
        mutex_name = f"Local\\GuiweiWakeTest_{uuid.uuid4().hex[:8]}"
        desktop.kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
        desktop.kernel32.CreateMutexW.restype = wt.HANDLE
        desktop.kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
        desktop.kernel32.CreateEventW.restype = wt.HANDLE
        h_mtx = desktop.kernel32.CreateMutexW(None, False, mutex_name)
        h_ev = desktop.kernel32.CreateEventW(None, False, False, desktop.wake_event_name_for_mutex(mutex_name))
        app._wake_event_handle = h_ev
        try:
            rc = desktop.main(["--data-dir", str(self.data_dir), "--mutex-name", mutex_name])
            self.assertEqual(rc, 0)
            self.assertTrue(app._poll_wake_orb_signal())
            self.assertFalse(app._orb_user_hidden)
            self.assertTrue(fb.is_window_visible(app._orb_hwnd))
        finally:
            if h_ev:
                desktop.kernel32.CloseHandle(h_ev)
            app._wake_event_handle = None
            if h_mtx:
                desktop.kernel32.CloseHandle(h_mtx)

        # 文件兜底唤醒同样有效
        app.hide_floating_orb()
        (self.data_dir / ".wake_orb").write_text("1", encoding="utf-8")
        self.assertTrue(app._poll_wake_orb_signal())
        self.assertFalse(app._orb_user_hidden)
        self.assertTrue(fb.is_window_visible(app._orb_hwnd))

    def test_04_click_orb_opens_starry_and_close_min_cancel_collapse_back(self):
        app = self.app
        fb = self.fake_win32
        orig_cls = desktop._get_starry_settings_dialog_cls

        class _HeadlessCollapsibleStarry(StarrySettingsDialog):
            def __init__(
                self,
                host_app,
                initial_section="appearance",
                *,
                orb_screen_center=None,
                on_collapsed_to_orb=None,
                collapse_on_close=False,
            ):
                super().__init__(
                    host_app,
                    initial_section=initial_section,
                    headless=True,
                    prefer_gpu=False,
                    orb_screen_center=orb_screen_center,
                    on_collapsed_to_orb=on_collapsed_to_orb,
                    collapse_on_close=collapse_on_close,
                )

        desktop._get_starry_settings_dialog_cls = lambda: _HeadlessCollapsibleStarry
        try:
            # 1. 把桌面芒星拖到指定位置再单击展开
            app.floating_orb.move_center_to(350.0, 220.0)
            expected_center = app.floating_orb.center_screen()
            app._on_floating_orb_click()

            dlg = app._modal
            self.assertIsInstance(dlg, StarrySettingsDialog)
            self.assertTrue(dlg.collapse_on_close)
            self.assertEqual(dlg._origin_orb_screen_center, expected_center)
            # 展开期间小芒星隐藏让位给面板，且不会重复建第二面板
            self.assertTrue(app._orb_suppressed_by_settings)
            self.assertFalse(fb.is_window_visible(app._orb_hwnd))
            app._on_floating_orb_click()
            self.assertIs(app._modal, dlg)

            # 2. 依次验证「×」「—」「取消」都平滑缩回桌面可拖动芒星并彻底释放 _modal 锁
            for action in ("hdr:close", "hdr:min", "btn:cancel"):
                if app._modal is None:
                    app._on_floating_orb_click()
                    dlg = app._modal
                dlg.state_mode = "open"
                dlg._on_click(action, {}, 800.0)
                self.assertEqual(dlg.state_mode, "collapsing", f"action={action} should start collapsing")
                # 驱动收拢完成并交棒回桌面芒星
                self.assertTrue(dlg.step_collapse_handoff_if_ready(dlg.anim_start + 1.0))
                self.assertTrue(dlg._closed)
                self.assertIsNone(app._modal)
                self.assertFalse(app._orb_suppressed_by_settings)
                self.assertTrue(fb.is_window_visible(app._orb_hwnd))
                c_after = app.floating_orb.center_screen()
                self.assertLessEqual(abs(c_after[0] - expected_center[0]), 2.0)
                self.assertLessEqual(abs(c_after[1] - expected_center[1]), 2.0)

            # 3. 确认模态锁释放后可正常打开其他对话框（如新建收纳盒）
            app.open_box_dialog(None)
            self.assertIsNotNone(app._modal)
            self.assertIsInstance(app._modal, desktop.BoxEditor)
            app._modal._close()
            self.assertIsNone(app._modal)
        finally:
            desktop._get_starry_settings_dialog_cls = orig_cls

    def test_05_no_deprecated_files_and_no_emoji(self):
        for rel_deleted in (
            "star_toolbar.py",
            "tests/test_star_toolbar.py",
            "settings_dialog.py",
            "settings_perspective.py",
            "morph_transition.py",
            "appearance_popups.py",
            "tests/test_settings.py",
            "tests/test_settings_perspective.py",
            "tests/test_morph_transition.py",
            "tests/test_appearance_popups.py",
        ):
            self.assertFalse((ROOT / rel_deleted).exists(), f"已淘汰文件仍存在: {rel_deleted}")
        for rel in (
            "floating_star_orb.py",
            "starry_settings.py",
            "desktop.pyw",
            "tests/test_floating_star_orb.py",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(_EMOJI_RE.search(text), f"检测到 Emoji: {rel}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
