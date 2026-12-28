# -*- coding: utf-8 -*-
"""《星月夜》昼夜 3D 设置面板集成与全项功能单元测试（严格隔离真实系统状态与正式 data/）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clipboard_box import MemoryClipboardBackend  # noqa: E402
from settings_store import SETTINGS_SECTIONS, SettingsStore, default_settings, normalize_settings  # noqa: E402
from startup_manager import (  # noqa: E402
    DEFAULT_VALUE_NAME,
    RUN_KEY_PATH,
    MemoryRegistryBackend,
    MemoryTaskSchedulerBackend,
    StartupManager,
)
from flow_glow import build_flow_strip, build_starry_flow_paths  # noqa: E402
from starry_gl_compositor import OpenGLHardwareCompositor  # noqa: E402
from starry_settings import (  # noqa: E402
    ART_W,
    CANVAS_H,
    CANVAS_W,
    MAX_TILT_DEG,
    PERSP_FOCAL_RATIO,
    PIVOT_X,
    PIVOT_Y,
    UI_FLOAT_Z,
    StarrySettingsDialog,
    StarrySettingsModel,
    StarrySettingsRenderer,
    apply_homography,
    compute_tilt_coeffs,
    project_corners_3d,
)
from tests.test_desktop_smoke import FakeWin32Backend  # noqa: E402
from win32_desktop import WindowInfo  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_starry", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)


class _StubApp:
    """无真实系统副作用的轻量 App 测试桩。"""

    def __init__(self, tmp_dir: Path):
        self.data_dir = tmp_dir
        self.store = SettingsStore(tmp_dir)
        self.settings_store = self.store
        self.settings = default_settings()
        self.root = None
        self.scale = 1.0
        self.wx, self.wy, self.Wp, self.Hp = 0, 0, 1920, 1080
        self.modal = None
        self.applied_calls: list[tuple[bool, bool, dict]] = []
        self.pet_field_calls: list[tuple[str, object]] = []
        self.clip_count = 3

    def _begin_modal(self, dlg):
        self.modal = dlg

    def _clear_modal(self, dlg):
        if self.modal is dlg:
            self.modal = None

    def apply_settings(self, new_settings, *, persist=True, notify=True, toast_text=None):  # noqa: ARG002
        clean = self.store.save(new_settings) if persist else normalize_settings(new_settings)
        self.settings = clean
        self.applied_calls.append((persist, notify, clean))

    def clipboard_history_count(self) -> int:
        return self.clip_count

    def clear_clipboard_history(self):
        self.clip_count = 0

    def set_desktop_pet_field(self, field, value):
        self.settings.setdefault("pet", {})[field] = value
        self.pet_field_calls.append((field, value))


class StarrySettingsTests(unittest.TestCase):
    def test_01_settings_store_ui_theme_persistence_and_sanitization(self):
        with tempfile.TemporaryDirectory() as td:
            store = SettingsStore(Path(td))
            cfg = store.load()
            self.assertEqual(cfg["general"]["settings_ui_theme"], "night")

            cfg["general"]["settings_ui_theme"] = "day"
            saved = store.save(cfg)
            self.assertEqual(saved["general"]["settings_ui_theme"], "day")
            self.assertEqual(store.load()["general"]["settings_ui_theme"], "day")

            bad = normalize_settings({"general": {"settings_ui_theme": "sunset"}})
            self.assertEqual(bad["general"]["settings_ui_theme"], "night")

    def test_02_all_sections_night_and_day_render_cleanly(self):
        model = StarrySettingsModel()
        renderer = StarrySettingsRenderer(model)
        for mode in ("night", "day"):
            model.mode = mode
            for sec in SETTINGS_SECTIONS:
                model.select_section(sec["key"], now=100.0, toggle_same_subbar=False)
                model.nav_ring_anim_start = -10.0
                model.page_fade_start = -10.0
                comp, _ = renderer.compose_stage(105.0, expand_p=1.0, collapse_p=0.0)
                self.assertEqual(comp.size, (CANVAS_W, CANVAS_H))

    def test_03_four_quadrant_sink_tilt_and_full_tilt_hit_mapping(self):
        for name, (lx, ly), corner_idx in (
            ("TL", (140.0, 100.0), 0),
            ("TR", (940.0, 100.0), 1),
            ("BR", (940.0, 480.0), 2),
            ("BL", (140.0, 480.0), 3),
        ):
            nx = max(-1.0, min(1.0, (lx - PIVOT_X) / (CANVAS_W * 0.44)))
            ny = max(-1.0, min(1.0, (ly - PIVOT_Y) / (CANVAS_H * 0.42)))
            pts = project_corners_3d(CANVAS_W, CANVAS_H, -ny * MAX_TILT_DEG, -nx * MAX_TILT_DEG)
            dists = [((x - PIVOT_X) ** 2 + (y - PIVOT_Y) ** 2) ** 0.5 for x, y in pts]
            opp_idx = (corner_idx + 2) % 4
            self.assertLess(dists[corner_idx], dists[opp_idx], f"{name} did not sink inward")

        model = StarrySettingsModel()
        renderer = StarrySettingsRenderer(model)
        model.select_section("appearance", now=100.0, toggle_same_subbar=False)
        model.nav_ring_anim_start = -10.0
        model.page_fade_start = -10.0
        scale = 1.32
        tw, th = int(round(CANVAS_W * scale)), int(round(CANVAS_H * scale))
        ptr = (180.0, 110.0)
        nx = max(-1.0, min(1.0, (ptr[0] - PIVOT_X) / (CANVAS_W * 0.44)))
        ny = max(-1.0, min(1.0, (ptr[1] - PIVOT_Y) / (CANVAS_H * 0.42)))
        rx_full, ry_full = -ny * MAX_TILT_DEG, -nx * MAX_TILT_DEG
        _, inv_c = renderer.compose_stage(
            105.0,
            expand_p=1.0,
            collapse_p=0.0,
            rx_deg=rx_full,
            ry_deg=ry_full,
            pointer_xy=ptr,
            target_size=(tw, th),
        )
        fwd_c = compute_tilt_coeffs(tw, th, rx_full, ry_full, z_offset=UI_FLOAT_Z * scale)[1]
        px_off, py_off = renderer.last_parallax
        checked = 0
        for hid, (x1, y1, x2, y2), _meta in renderer.hitboxes:
            if not (hid.startswith("nav:") or hid.startswith("t:")):
                continue
            checked += 1
            cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
            wx, wy = apply_homography(fwd_c, (cx + px_off) * scale, (cy + py_off) * scale)
            ux, uy = apply_homography(inv_c, wx, wy)
            rlx, rly = (ux / scale) - px_off, (uy / scale) - py_off
            matched = next(
                (h2 for h2, (ax1, ay1, ax2, ay2), _ in reversed(renderer.hitboxes) if ax1 <= rlx <= ax2 and ay1 <= rly <= ay2),
                None,
            )
            self.assertEqual(matched, hid)
        self.assertGreaterEqual(checked, 15)

    def test_04_headless_dialog_theme_save_subpopup_clipboard_and_orb(self):
        with tempfile.TemporaryDirectory() as td:
            app = _StubApp(Path(td))
            dlg = StarrySettingsDialog(app, initial_section="appearance", headless=True, prefer_gpu=False)
            try:
                self.assertEqual(dlg.state(), "normal")
                self.assertEqual(dlg.model.mode, "night")

                # 1. 未保存草稿变更 + 昼夜切换仅持久化主题偏好，不泄露未保存草稿
                dlg.model.data["audio"]["master_volume"] = 88
                dlg._on_click("hdr:theme", {}, 764.0)
                self.assertEqual(dlg.model.mode, "day")
                self.assertEqual(app.settings["general"]["settings_ui_theme"], "day")
                self.assertEqual(app.settings["audio"]["master_volume"], 65)
                self.assertEqual(app.store.load()["general"]["settings_ui_theme"], "day")

                # 2. 外观二级栏已随旧弹窗移除，外观页内置「边框流光特效」与盒体主题切换并保存落盘
                self.assertFalse(dlg.model.subbar_open)
                dlg.renderer.compose_stage(102.0, expand_p=1.0, collapse_p=0.0)
                app_hits = {hid: (box, meta) for hid, box, meta in dlg.renderer.hitboxes}
                self.assertIn("t:box_border.flow_glow", app_hits)
                self.assertFalse(any(hid.startswith("sub:") for hid in app_hits))
                fg_box, fg_meta = app_hits["t:box_border.flow_glow"]
                dlg._on_click("t:box_border.flow_glow", fg_meta, (fg_box[0] + fg_box[2]) * 0.5)
                lg_box, lg_meta = app_hits["s:appearance.theme:liquid_glass"]
                dlg._on_click("s:appearance.theme:liquid_glass", lg_meta, (lg_box[0] + lg_box[2]) * 0.5)

                # 3. 保存设置将全部草稿应用并持久化
                dlg._on_click("btn:save", {}, 800.0)
                self.assertEqual(app.settings["audio"]["master_volume"], 88)
                self.assertEqual(app.store.load()["audio"]["master_volume"], 88)
                self.assertEqual(app.settings["appearance"]["theme"], "liquid_glass")
                self.assertTrue(app.settings["appearance"]["box_border"]["flow_glow"])

                # 4. 验证壁纸页/AI页已移除旧弹窗跳转按钮；桌宠页保留4套伴侣形象二级弧栏
                dlg.select_section("wallpaper")
                dlg.model.nav_ring_anim_start = -10.0
                dlg.model.page_fade_start = -10.0
                dlg.renderer.compose_stage(103.0, expand_p=1.0, collapse_p=0.0)
                wp_hids = {hid for hid, _, _ in dlg.renderer.hitboxes}
                self.assertIn("act:wp_pick", wp_hids)
                self.assertNotIn("act:wp_library", wp_hids)

                dlg.select_section("ai")
                dlg.model.nav_ring_anim_start = -10.0
                dlg.model.page_fade_start = -10.0
                dlg.renderer.compose_stage(104.0, expand_p=1.0, collapse_p=0.0)
                ai_hids = {hid for hid, _, _ in dlg.renderer.hitboxes}
                self.assertNotIn("act:ai_config", ai_hids)

                dlg.select_section("pet")
                self.assertTrue(dlg.model.subbar_open)
                dlg.model.nav_ring_anim_start = -10.0
                dlg.model.page_fade_start = -10.0
                dlg.renderer.compose_stage(104.5, expand_p=1.0, collapse_p=0.0)
                pet_hids = {hid for hid, _, _ in dlg.renderer.hitboxes}
                self.assertEqual(sum(1 for h in pet_hids if h.startswith("sub:")), 4)

                # 4. 剪切板清空联动 + 外部状态同步
                dlg.select_section("clipboard")
                dlg._on_click("act:cb_clear", {}, 500.0)
                self.assertEqual(app.clip_count, 0)

                dlg.sync_external_startup_state(True)
                self.assertTrue(dlg.model.data["general"]["launch_at_startup"])
                dlg.sync_external_pet_field("style", "paper_crane")
                self.assertEqual(dlg.model.data["pet"]["style"], "paper_crane")

                # 5. 金星珠最小化状态 -> deiconify 重新展开
                dlg.state_mode = "orb"
                self.assertEqual(dlg.state(), "iconic")
                dlg.deiconify()
                self.assertEqual(dlg.state_mode, "expanding")
                self.assertEqual(dlg.state(), "normal")
            finally:
                dlg._close()
            self.assertEqual(dlg.state(), "withdrawn")
            self.assertEqual(dlg.winfo_exists(), 0)
            self.assertIsNone(app.modal)

    def test_05_desktop_app_opens_starry_dialog_and_handles_focus_alt_tab(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            desk_dir = td_path / "desktop"
            data_dir = td_path / "data"
            desk_dir.mkdir()
            data_dir.mkdir()
            fb = FakeWin32Backend()

            root = tk.Tk()
            root.withdraw()
            app = desktop.DesktopApp(
                root,
                {
                    "data_dir": str(data_dir),
                    "desktop": str(desk_dir),
                    "no_hide_icons": True,
                    "win32_backend": fb,
                    "clipboard_backend": MemoryClipboardBackend(),
                },
            )
            orig_cls_fn = desktop._get_starry_settings_dialog_cls
            try:
                fake_modal_hwnd = 77777
                fb.windows[fake_modal_hwnd] = WindowInfo(
                    hwnd=fake_modal_hwnd,
                    class_name="GuiweiStarrySettingsWnd",
                    title="归位 · 设置",
                    pid=fb.own_pid,
                    rect=(120, 120, 1200, 700),
                    visible=True,
                )

                class _HeadlessStarry(StarrySettingsDialog):
                    def __init__(self, host_app, initial_section="appearance"):
                        super().__init__(host_app, initial_section=initial_section, headless=True, prefer_gpu=False)
                        self.hwnd = fake_modal_hwnd

                desktop._get_starry_settings_dialog_cls = lambda: _HeadlessStarry
                app.open_settings_dialog("appearance")
                self.assertIsInstance(app._modal, StarrySettingsDialog)
                self.assertEqual(app._focused_modal_hwnd(), 0)

                ov_hwnd = int(app._overlay_hwnd)
                other_app = 8888
                fb.windows[other_app] = WindowInfo(
                    hwnd=other_app,
                    class_name="Chrome_WidgetWin_1",
                    title="Browser",
                    pid=9999,
                    rect=(0, 0, 1600, 900),
                    visible=True,
                )
                fb.z_order = [fake_modal_hwnd, other_app, ov_hwnd, fb.desktop_host]

                # 1. 打开并聚焦《星月夜》设置窗，且画布即便先前意外错位也立即沉回桌面层（不盖 other_app 或设置窗）
                fb.z_order = [ov_hwnd, fake_modal_hwnd, other_app, fb.desktop_host]
                fb.foreground_hwnd = fake_modal_hwnd
                self.assertTrue(app._is_modal_focused())
                self.assertEqual(app._focused_modal_hwnd(), fake_modal_hwnd)
                app._keep_bottom()
                self.assertEqual(fb.z_order.index(ov_hwnd), fb.z_order.index(fb.desktop_host) - 1)
                self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(other_app))
                self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(fake_modal_hwnd))

                # 2. Alt+Tab 切至外部应用 -> 画布继续沉在桌面宿主正上方
                fb.foreground_hwnd = other_app
                fb.z_order = [other_app, fake_modal_hwnd, ov_hwnd, fb.desktop_host]
                self.assertFalse(app._is_modal_focused())
                self.assertEqual(app._focused_modal_hwnd(), 0)
                app._keep_bottom()
                self.assertEqual(fb.z_order.index(ov_hwnd), fb.z_order.index(fb.desktop_host) - 1)
                self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(other_app))

                app._modal._close()
                self.assertIsNone(app._modal)
                app.quit_app()
            finally:
                desktop._get_starry_settings_dialog_cls = orig_cls_fn
                try:
                    root.destroy()
                except Exception:
                    pass

    def test_06_startup_toggle_immediately_syncs_and_rolls_back_registry(self):
        with tempfile.TemporaryDirectory() as td:
            app = _StubApp(Path(td))
            reg = MemoryRegistryBackend()
            sched = MemoryTaskSchedulerBackend()
            app.startup_manager = StartupManager(
                ROOT,
                registry_backend=reg,
                scheduler_backend=sched,
                pythonw_path=ROOT / "runtime" / "python" / "pythonw.exe",
                script_path=ROOT / "desktop.pyw",
            )
            dlg = StarrySettingsDialog(app, initial_section="general", headless=True, prefer_gpu=False)
            try:
                startup_item = {"id": "t:general.launch_at_startup", "label": "开机极速自启动", "val": False, "sec": "general", "field": "launch_at_startup"}
                dlg._on_click("t:general.launch_at_startup", {"item": startup_item}, 500.0)
                self.assertTrue(app.startup_manager.is_enabled())
                self.assertIsNotNone(reg.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))
                self.assertTrue(app.store.load()["general"]["launch_at_startup"])

                dlg._on_click("t:general.launch_at_startup", {"item": startup_item}, 500.0)
                self.assertFalse(app.startup_manager.is_enabled())
                self.assertIsNone(reg.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))
                self.assertFalse(app.store.load()["general"]["launch_at_startup"])

                reg.fail_on_write = PermissionError("模拟写保护")
                dlg._on_click("t:general.launch_at_startup", {"item": startup_item}, 500.0)
                self.assertFalse(dlg.model.data["general"]["launch_at_startup"])
                self.assertFalse(app.startup_manager.is_enabled())
            finally:
                dlg._close()

    def test_07_wndproc_non_reentrant_queue_and_global_dispatch(self):
        import gc
        from starry_settings import (
            _GLOBAL_WNDPROC_REF,
            _INSTANCES,
            WM_CLOSE,
            WM_MOUSEMOVE,
            WM_MOUSEWHEEL,
            WM_NCDESTROY,
            _global_starry_wndproc,
        )

        self.assertIsNotNone(_GLOBAL_WNDPROC_REF)
        with tempfile.TemporaryDirectory() as td:
            app = _StubApp(Path(td))
            dlg = StarrySettingsDialog(app, initial_section="appearance", headless=True, prefer_gpu=False)
            fake_hwnd = 987654
            dlg.hwnd = fake_hwnd
            import weakref
            _INSTANCES[fake_hwnd] = weakref.ref(dlg)
            try:
                dlg.state_mode = "open"
                # 连续触发 WM_MOUSEMOVE 应只入队并合并尾部，不直接调倾斜与渲染
                for mx in (200, 300, 420):
                    lp = (240 << 16) | (mx & 0xFFFF)
                    _global_starry_wndproc(fake_hwnd, WM_MOUSEMOVE, 0, lp)
                self.assertEqual(len(dlg._win_events), 1)
                self.assertEqual(dlg._win_events[0], ("move", 420, 240))
                self.assertEqual(dlg.tgt_rx, 0.0)

                # WM_MOUSEWHEEL 入队不重入
                wp = ((-120 & 0xFFFF) << 16)
                _global_starry_wndproc(fake_hwnd, WM_MOUSEWHEEL, wp, 0)
                self.assertEqual(dlg._win_events[-1], ("wheel", -120))

                # 在主线程消费事件队列才真正更新目标倾斜角与滚轮页码
                self.assertTrue(dlg._drain_win_events())
                self.assertEqual(len(dlg._win_events), 0)
                self.assertNotEqual(dlg.tgt_rx, 0.0)
                self.assertEqual(dlg.model.nav_scroll, 1)

                # WM_CLOSE 入队 close_req，主线程消费后有序关闭并注销实例表
                _global_starry_wndproc(fake_hwnd, WM_CLOSE, 0, 0)
                dlg._drain_win_events()
                self.assertTrue(dlg._closed)
                self.assertNotIn(fake_hwnd, _INSTANCES)

                # GC 回收实例后向旧 hwnd 发送 WM_NCDESTROY 不崩溃
                del dlg
                gc.collect()
                _global_starry_wndproc(fake_hwnd, WM_NCDESTROY, 0, 0)
            finally:
                _INSTANCES.pop(fake_hwnd, None)

    def test_08_flow_glow_paths_textures_motion_and_no_emoji(self):
        paths = build_starry_flow_paths()
        names = {str(p.get("name", "")) for p in paths}
        expected_bases = (
            "top_crown",
            "top_fork",
            "right_spine",
            "upper_wing",
            "mid_wing",
            "lower_wing",
            "bottom_tail",
            "crescent_outer_arc",
            "crescent_inner_arc",
            "crescent_top_tip",
            "crescent_bottom_tip",
        )
        for base in expected_bases:
            self.assertTrue(
                any(n == base or n.startswith(f"{base}_") for n in names),
                f"missing flow path group: {base}",
            )

        for mode in ("night", "day"):
            for layer in ("deep", "body", "crest"):
                strip = build_flow_strip(mode, layer)
                self.assertEqual(strip.size, (512, 96))
                self.assertEqual(strip.mode, "RGBA")
                self.assertIsNotNone(strip.getchannel("A").getbbox())

        import flow_glow
        orig_np = flow_glow.np
        orig_cache = dict(flow_glow._FLOW_STRIP_CACHE)
        try:
            flow_glow.np = None
            flow_glow._FLOW_STRIP_CACHE.clear()
            fallback_strip = build_flow_strip("night", "body")
            self.assertEqual(fallback_strip.size, (512, 96))
            self.assertIsNotNone(fallback_strip.getchannel("A").getbbox())
        finally:
            flow_glow.np = orig_np
            flow_glow._FLOW_STRIP_CACHE.clear()
            flow_glow._FLOW_STRIP_CACHE.update(orig_cache)

        model = StarrySettingsModel()
        renderer = StarrySettingsRenderer(model)
        model.select_section("appearance", now=100.0, toggle_same_subbar=False)
        model.nav_ring_anim_start = -10.0
        model.page_fade_start = -10.0

        img_a, _ = renderer.compose_stage(10.0, expand_p=1.0, collapse_p=0.0)
        img_b, _ = renderer.compose_stage(10.8, expand_p=1.0, collapse_p=0.0)
        self.assertEqual(img_a.size, (CANVAS_W, CANVAS_H))
        self.assertEqual(img_b.size, (CANVAS_W, CANVAS_H))

        # 验证流光主路径整体方向严格从左下流向右上，并全周包裹新月与主面板四周
        by_body = {str(p.get("name", "")): p for p in paths if p.get("layer") == "body"}
        self.assertLess(by_body["crescent_outer_arc_body"]["pts"][-1][1], by_body["crescent_outer_arc_body"]["pts"][0][1])
        self.assertLess(by_body["crescent_inner_arc_body"]["pts"][-1][1], by_body["crescent_inner_arc_body"]["pts"][0][1])
        self.assertGreater(by_body["top_crown_body"]["pts"][-1][0], 1180.0)
        self.assertLess(by_body["top_crown_body"]["pts"][-1][1], 60.0)
        self.assertGreater(by_body["bottom_tail_body"]["pts"][-1][0], 1180.0)
        self.assertLess(by_body["bottom_tail_body"]["pts"][-1][1], 80.0)

        # 验证右侧羽浪、左侧新月、顶缘与底缘四面全包裹区均存在流光动态差异
        for region_name, region_box in (
            ("right_exit", (ART_W - 60, 40, CANVAS_W - 20, 460)),
            ("left_crescent", (0, 60, 200, 520)),
            ("top_edge", (180, 15, 1140, 82)),
            ("bottom_edge", (160, 480, 1040, CANVAS_H - 10)),
        ):
            ra = img_a.crop(region_box).tobytes()
            rb = img_b.crop(region_box).tobytes()
            self.assertNotEqual(ra, rb, f"flow edge not animated in {region_name}")

        # 验证相关源码与测试文件严禁包含任何 Emoji
        for rel in ("flow_glow.py", "starry_gl_compositor.py", "starry_settings.py", "tests/test_starry_settings.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            for ch in text:
                cp = ord(ch)
                is_emoji = (
                    0x1F000 <= cp <= 0x1FAFF
                    or 0x2600 <= cp <= 0x27BF
                    or cp in (0xFE0F, 0x200D)
                )
                self.assertFalse(is_emoji, f"unexpected emoji char U+{cp:04X} in {rel}")

    def test_09_gl_compositor_flow_and_state_hygiene(self):
        import ctypes

        try:
            comp = OpenGLHardwareCompositor(CANVAS_W, CANVAS_H, CANVAS_W, CANVAS_H, PERSP_FOCAL_RATIO)
        except Exception as exc:
            self.skipTest(f"OpenGL context unavailable: {exc}")
        if not comp.available:
            self.skipTest("OpenGL context unavailable")
        try:
            model = StarrySettingsModel()
            renderer = StarrySettingsRenderer(model)
            c_n, p_n = renderer.backdrop_builder.get_layers("night")
            c_ui, p_ui = renderer.render_ui_overlays(10.0, draw_nav_ring=False, apply_page_fade=False, include_hover=False)
            comp.upload_static_art("night", c_n, p_n)
            comp.upload_ui_layers(c_ui, p_ui)
            for layer in ("deep", "body", "crest"):
                comp.upload_flow_strip("night", layer, build_flow_strip("night", layer))
            comp.set_flow_paths(build_starry_flow_paths())

            buf_a = (ctypes.c_ubyte * (CANVAS_W * CANVAS_H * 4))()
            buf_b = (ctypes.c_ubyte * (CANVAS_W * CANVAS_H * 4))()
            ptr_a = ctypes.addressof(buf_a)
            ptr_b = ctypes.addressof(buf_b)
            comp.render_frame_to_ptr(
                ptr_a,
                10.0,
                mode="night",
                expand_p=1.0,
                collapse_p=0.0,
                stars=renderer.starfield.stars,
                hover_rect=(400.0, 200.0, 560.0, 230.0, "ctrl"),
            )
            comp.render_flow_only_to_ptr(ptr_b, 10.8, mode="night")
            self.assertGreater(sum(buf_b[3::4]), 0)
            self.assertNotEqual(bytes(buf_a), bytes(buf_b))

            from PIL import Image
            flow_img = Image.frombuffer("RGBa", (CANVAS_W, CANVAS_H), bytes(buf_b), "raw", "BGRa", 0, -1).convert("RGBA")
            for edge_name, box in (
                ("left", (0, 60, 85, 520)),
                ("top", (100, 0, 1180, 75)),
                ("bottom", (40, 495, 1020, CANVAS_H)),
                ("right", (1015, 20, CANVAS_W, 460)),
            ):
                mx_alpha = flow_img.crop(box).getchannel("A").getextrema()[1]
                self.assertGreater(mx_alpha, 120, f"GL flow edge {edge_name} missing wrap coverage")
        finally:
            comp.close()

    def test_10_audio_bar_sound_ripple_toggle_render_hit_and_save(self):
        with tempfile.TemporaryDirectory() as td:
            app = _StubApp(Path(td))
            dlg = StarrySettingsDialog(app, initial_section="appearance", headless=True, prefer_gpu=False)
            try:
                # 1. 渲染初始页面并在左侧导航栏命中 audio_bar
                dlg.renderer.compose_stage(100.0, expand_p=1.0, collapse_p=0.0)
                nav_hit = next(
                    ((hid, box, meta) for hid, box, meta in dlg.renderer.hitboxes if hid == "nav:audio_bar"),
                    None,
                )
                self.assertIsNotNone(nav_hit)
                nav_hid, (nx1, ny1, nx2, ny2), nav_meta = nav_hit
                self.assertEqual(nav_meta.get("label"), "音频条")
                dlg._on_click(nav_hid, nav_meta, (nx1 + nx2) * 0.5)
                self.assertEqual(dlg.model.active_section, "audio_bar")

                # 2. 渲染音频条页，验证存在「开启本项功能」与「桌面声音音波」开关且互不重叠
                dlg.model.nav_ring_anim_start = -10.0
                dlg.model.page_fade_start = -10.0
                dlg.renderer.compose_stage(105.0, expand_p=1.0, collapse_p=0.0)
                toggles = [
                    (hid, box, meta)
                    for hid, box, meta in dlg.renderer.hitboxes
                    if hid.startswith("t:audio_bar.")
                ]
                by_id = {hid: (box, meta) for hid, box, meta in toggles}
                self.assertIn("t:audio_bar.enabled", by_id)
                self.assertIn("t:audio_bar.sound_ripple_enabled", by_id)
                en_box, en_meta = by_id["t:audio_bar.enabled"]
                rp_box, rp_meta = by_id["t:audio_bar.sound_ripple_enabled"]
                self.assertEqual(en_meta["item"]["label"], "开启本项功能")
                self.assertEqual(rp_meta["item"]["label"], "桌面声音音波")
                self.assertTrue(rp_meta["item"]["val"])
                # 同排展示且热区无重叠
                self.assertEqual(en_box[1], rp_box[1])
                self.assertLess(en_box[2], rp_box[0])

                # 3. 切换「桌面声音音波」为关闭并保存，校验持久化结果
                dlg._on_click("t:audio_bar.sound_ripple_enabled", rp_meta, (rp_box[0] + rp_box[2]) * 0.5)
                self.assertFalse(dlg.model.data["audio_bar"]["sound_ripple_enabled"])
                dlg._on_click("btn:save", {}, 800.0)
                self.assertFalse(app.settings["audio_bar"]["sound_ripple_enabled"])
                self.assertFalse(app.store.load()["audio_bar"]["sound_ripple_enabled"])

                # 4. 再次切换回开启并保存
                dlg.renderer.compose_stage(110.0, expand_p=1.0, collapse_p=0.0)
                rp_box2, rp_meta2 = next(
                    (box, meta)
                    for hid, box, meta in dlg.renderer.hitboxes
                    if hid == "t:audio_bar.sound_ripple_enabled"
                )
                self.assertFalse(rp_meta2["item"]["val"])
                dlg._on_click("t:audio_bar.sound_ripple_enabled", rp_meta2, (rp_box2[0] + rp_box2[2]) * 0.5)
                dlg._on_click("btn:save", {}, 800.0)
                self.assertTrue(app.settings["audio_bar"]["sound_ripple_enabled"])
                self.assertTrue(app.store.load()["audio_bar"]["sound_ripple_enabled"])
            finally:
                dlg._close()

    def test_11_collapse_on_close_handoff_for_min_close_and_cancel(self):
        with tempfile.TemporaryDirectory() as td:
            app = _StubApp(Path(td))
            handoffs: list[tuple[float, float]] = []
            origin = (480.0, 260.0)
            dlg = StarrySettingsDialog(
                app,
                initial_section="appearance",
                headless=True,
                prefer_gpu=False,
                orb_screen_center=origin,
                on_collapsed_to_orb=lambda xy: handoffs.append(xy),
                collapse_on_close=True,
            )
            self.assertEqual(dlg._final_orb_screen_center(), origin)
            dlg.state_mode = "open"
            dlg._on_click("hdr:close", {}, 800.0)
            self.assertEqual(dlg.state_mode, "collapsing")
            self.assertTrue(dlg.step_collapse_handoff_if_ready(dlg.anim_start + 1.0))
            self.assertTrue(dlg._closed)
            self.assertEqual(handoffs, [origin])
            self.assertIsNone(app.modal)

    def test_12_expand_animation_not_swallowed_and_shared_cache(self):
        import time
        from unittest import mock
        from starry_settings import StarryArtBackdropBuilder

        # 1. 验证二次实例化 StarryArtBackdropBuilder 命中进程级共享缓存
        b1 = StarryArtBackdropBuilder(CANVAS_W, CANVAS_H)
        b1.get_layers("night")
        b1.get_reveal_field()
        b2 = StarryArtBackdropBuilder(CANVAS_W, CANVAS_H)
        with mock.patch.object(b2, "_build_masks", side_effect=AssertionError("should reuse shared backdrop cache")):
            c2, p2 = b2.get_layers("night")
            rf2 = b2.get_reveal_field()
            self.assertEqual(c2.size, (CANVAS_W, CANVAS_H))
            self.assertEqual(p2.size, (CANVAS_W, CANVAS_H))
            self.assertEqual(rf2.size, (CANVAS_W, CANVAS_H))

        # 2. 验证模拟慢速初始化下，首帧前会重置 anim_start，且 on_ready_to_show 在就绪后触发
        with tempfile.TemporaryDirectory() as td:
            app = _StubApp(Path(td))
            events: list[str] = []
            seen_first_ep: list[float] = []

            test_case = self

            class _SlowWinDialog(StarrySettingsDialog):
                def _init_win32(self, *, prefer_gpu: bool) -> None:
                    self.hwnd = 555666
                    self.user32 = type(
                        "_U",
                        (),
                        {
                            "ShowWindow": staticmethod(lambda _h, _cmd: events.append("show")),
                            "BringWindowToTop": staticmethod(lambda _h: events.append("top")),
                            "SetForegroundWindow": staticmethod(lambda _h: events.append("fg")),
                        },
                    )()
                    time.sleep(0.85)

                def _render_present(self) -> None:
                    events.append("render")
                    ep, cp = self._compute_progress(time.monotonic())
                    seen_first_ep.append((ep, cp))
                    test_case.assertEqual(cp, 0.0)

                def _schedule_next_tick(self, _delay_ms: int) -> None:
                    events.append("tick")

            dlg = _SlowWinDialog(
                app,
                initial_section="appearance",
                headless=False,
                prefer_gpu=False,
                on_ready_to_show=lambda: events.append("hide_orb"),
            )
            try:
                self.assertEqual(dlg.state_mode, "expanding")
                self.assertEqual(len(seen_first_ep), 1)
                self.assertLess(seen_first_ep[0][0], 0.15)
                self.assertEqual(seen_first_ep[0][1], 0.0)
                self.assertEqual(events, ["render", "show", "top", "fg", "hide_orb", "tick"])
            finally:
                dlg._closed = True
                dlg.hwnd = 0
                app._clear_modal(dlg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
