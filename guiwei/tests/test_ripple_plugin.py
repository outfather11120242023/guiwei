# -*- coding: utf-8 -*-
"""归位 · 音乐波纹插件接入与回归测试。"""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import re
import shutil
import sys
import tkinter as tk
import unittest
import uuid
from ctypes import wintypes as wt
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ripple_plugin  # noqa: E402
from ripple_plugin.audio import MusicDetector  # noqa: E402
from ripple_plugin.plugin import RippleConfig, load_config  # noqa: E402
from ripple_plugin.surface import RippleSurface  # noqa: E402
from tests.test_desktop_smoke import FakeWin32Backend  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_ripple_test", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E6-\U0001F1FF]"
)


class _DummyCapture:
    def __init__(self, detector_args=None, log=lambda msg: None):
        self.detector_args = dict(detector_args or {})
        self.log = log
        self.beats = __import__("collections").deque()
        self.started = False
        self.stop_calls = 0

    def start(self):
        self.started = True

    def stop(self):
        self.started = False
        self.stop_calls += 1


class _DummySurface:
    def __init__(self, owner_hwnd, x, y, width, height):
        self.owner_hwnd = owner_hwnd
        self.rect = (x, y, width, height)
        self.render_calls = []
        self.keep_calls = 0
        self.hide_calls = 0
        self.closed = False

    def render(self, rings, panels, icons, scale, through, tint):
        self.render_calls.append({
            "rings": list(rings),
            "panels": list(panels),
            "icons": list(icons),
            "scale": scale,
            "through": through,
            "tint": tint,
        })

    def keep_above_owner(self):
        self.keep_calls += 1

    def hide(self):
        self.hide_calls += 1

    def close(self):
        self.closed = True


class RipplePluginTests(unittest.TestCase):
    def setUp(self):
        self.case_dir = TMP / f"ripple_{uuid.uuid4().hex[:8]}"
        self.desk_dir = self.case_dir / "desktop"
        self.data_dir = self.case_dir / "data"
        self.desk_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.desk_dir / "笔记.txt").write_text("demo", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.case_dir, ignore_errors=True)

    def test_01_exports_and_music_detector(self):
        self.assertTrue(callable(ripple_plugin.attach))
        self.assertIs(ripple_plugin.RippleConfig, RippleConfig)

        det = MusicDetector(threshold_db=-55.0, start_after=1.5, stop_after=2.5)
        # 短促提示音（0.4s）不应判定为音乐
        now = 0.0
        for _ in range(20):
            self.assertIsNone(det.feed(now, 0.05, 0.04))
            now += 0.02
        self.assertFalse(det.playing)

        # 随后静音 1.0s
        for _ in range(50):
            self.assertIsNone(det.feed(now, 0.0, 0.0))
            now += 0.02
        self.assertFalse(det.playing)

        # 持续播放声音超过 start_after（2.2s），应当触发 playing=True 并产生节拍
        beats = []
        for i in range(110):
            rms = 0.12 if i % 20 == 0 else 0.06
            bass = 0.10 if i % 20 == 0 else 0.02
            beat = det.feed(now, rms, bass)
            if beat is not None:
                beats.append(beat)
            now += 0.02
        self.assertTrue(det.playing)
        self.assertTrue(len(beats) >= 1)
        for strength in beats:
            self.assertGreater(strength, 0.0)
            self.assertLessEqual(strength, 1.0)

        # 静音达到 stop_after（2.6s），应当恢复 playing=False
        for _ in range(130):
            self.assertIsNone(det.feed(now, 0.0, 0.0))
            now += 0.02
        self.assertFalse(det.playing)

    def test_02_load_config_precedence_and_bad_json(self):
        errors = []
        fake_app = SimpleNamespace(
            data_dir=self.data_dir,
            core=SimpleNamespace(log_error=errors.append),
        )

        # 默认值
        cfg_default = load_config(fake_app, {})
        self.assertTrue(cfg_default.enabled)
        self.assertEqual(cfg_default.fps, 30)
        self.assertFalse(cfg_default.demo)

        # ripple.json 覆盖默认值，overrides 优先级最高，未知键被忽略
        (self.data_dir / "ripple.json").write_text(
            json.dumps({"fps": 20, "intensity": 0.8, "unknown_key": 123, "demo": False}),
            encoding="utf-8",
        )
        cfg = load_config(fake_app, {"fps": 24, "demo": True})
        self.assertEqual(cfg.fps, 24)
        self.assertAlmostEqual(cfg.intensity, 0.8)
        self.assertTrue(cfg.demo)
        self.assertEqual(errors, [])

        # 非法 JSON 自动回退默认值并记录错误
        (self.data_dir / "ripple.json").write_text("{bad json", encoding="utf-8")
        cfg_bad = load_config(fake_app, {})
        self.assertEqual(cfg_bad.fps, 30)
        self.assertEqual(len(errors), 1)
        self.assertIn("ripple.json", errors[0])

    def test_03_desktop_app_integration_glass_and_demo(self):
        root = tk.Tk()
        root.withdraw()
        app = None
        plugin = None
        fake_backend = FakeWin32Backend()
        options = {
            "data_dir": str(self.data_dir),
            "desktop": str(self.desk_dir),
            "no_hide_icons": True,
            "win32_backend": fake_backend,
            "mutex_name": f"Local\\GuiweiRippleTest_{uuid.uuid4().hex}",
        }
        try:
            with (
                mock.patch("ripple_plugin.plugin.LoopbackCapture", _DummyCapture),
                mock.patch("ripple_plugin.plugin.RippleSurface", _DummySurface),
                mock.patch.dict(os.environ, {"GUIWEI_RIPPLE_DEMO": ""}, clear=False),
            ):
                app = desktop.DesktopApp(root, options)
                box = app.core.add_box("测试收纳盒", "slate")
                note_item = next(it for it in app.core.items if it.title == "笔记")
                app.core.move_item(note_item.id, box["id"])
                app.render_all()

                plugin = ripple_plugin.attach(app, demo=True)
                self.assertIsNotNone(plugin)
                self.assertIs(app.ripple_plugin, plugin)
                self.assertIs(ripple_plugin.attach(app, demo=True), plugin)

                # 默认非液态玻璃主题：不采样、不创建分层窗口
                self.assertEqual(plugin._glass_panels(), [])
                delay = plugin._step()
                self.assertEqual(delay, 400)
                self.assertIsNone(plugin.surface)
                self.assertFalse(plugin.capture.started)

                # 切换至液态玻璃并重绘
                app.settings["appearance"]["theme"] = "liquid_glass"
                app.settings["appearance"]["box_color"]["preset"] = "liquid_glass"
                app.render_all()

                plugin._next_check = 0.0
                plugin._last_emit = 0.0
                with mock.patch.object(plugin, "_desktop_covered", return_value=False):
                    app.moving_box = box["id"]
                    delay_moving = plugin._step()
                    self.assertEqual(delay_moving, 60)
                    self.assertIsNone(plugin.surface)
                    app.moving_box = None

                    delay_glass = plugin._step()
                self.assertGreaterEqual(delay_glass, 8)
                self.assertTrue(len(plugin._glass_panels()) >= 1)
                self.assertIsNotNone(plugin.surface)
                self.assertEqual(plugin.surface.keep_calls, 1)
                self.assertEqual(len(plugin.surface.render_calls), 1)
                call = plugin.surface.render_calls[0]
                self.assertTrue(len(call["rings"]) >= 1)
                self.assertTrue(len(call["panels"]) >= 1)
                self.assertTrue(len(call["icons"]) >= 1)

                # 当某个盒子正在 3D 倾斜隐藏静态层时，音波折射矩形列表应自动排除该盒以免在静态位置画出亮边残影
                panels_all = plugin._glass_panels()
                self.assertGreaterEqual(len(panels_all), 2)
                app._box_tilt_hidden_key = box["id"]
                panels_tilting = plugin._glass_panels()
                self.assertEqual(len(panels_tilting), len(panels_all) - 1)
                app._box_tilt_hidden_key = None

                surface_ref = plugin.surface
                capture_ref = plugin.capture
                app.quit_app()
                app = None
                self.assertTrue(plugin._closed)
                self.assertTrue(surface_ref.closed)
                self.assertGreaterEqual(capture_ref.stop_calls, 1)
        finally:
            if plugin is not None:
                try:
                    plugin.close()
                except Exception:
                    pass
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

    def test_04_real_gdiplus_surface_smoke(self):
        root = tk.Tk()
        surface = None
        try:
            root.overrideredirect(True)
            root.geometry("320x200+0+0")
            root.withdraw()
            root.update_idletasks()
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
            user32.GetAncestor.restype = wt.HWND
            hwnd = user32.GetAncestor(wt.HWND(root.winfo_id()), 2) or root.winfo_id()

            surface = RippleSurface(hwnd, 0, 0, 320, 200)
            rings = [{"r": 120.0, "a": 0.7, "wobble": [0.0] * 121}]
            panels = [(20.0, 20.0, 140.0, 100.0, 16.0)]
            icons = [(40.0, 40.0, 32.0, 32.0)]
            surface.render(rings, panels, icons, 1.0, 0.55, (176, 214, 255))
            self.assertTrue(surface.visible)
            surface.hide()
            self.assertFalse(surface.visible)
            surface.close()
            self.assertIsNone(surface.hwnd)
        finally:
            if surface is not None:
                try:
                    surface.close()
                except Exception:
                    pass
            try:
                root.destroy()
            except Exception:
                pass

    def test_05_desktop_main_wiring_and_no_emoji(self):
        desktop_src = (ROOT / "desktop.pyw").read_text(encoding="utf-8")
        self.assertIn("import ripple_plugin", desktop_src)
        self.assertIn("ripple_plugin.attach(app)", desktop_src)
        self.assertIn("波纹插件加载失败", desktop_src)
        self.assertIn("plugin.close()", desktop_src)

        py_files = list((ROOT / "ripple_plugin").glob("*.py")) + [Path(__file__)]
        self.assertTrue(len(py_files) >= 5)
        for path in py_files:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(_EMOJI_RE.search(text), f"检测到 Emoji: {path}")

    def test_06_sound_ripple_setting_toggle_stops_and_resumes_immediately(self):
        from PIL import Image

        wp_file = self.case_dir / "wp.png"
        Image.new("RGB", (64, 64), (36, 56, 82)).save(wp_file)

        root = tk.Tk()
        root.withdraw()
        app = None
        plugin = None
        fake_backend = FakeWin32Backend()
        options = {
            "data_dir": str(self.data_dir),
            "desktop": str(self.desk_dir),
            "no_hide_icons": True,
            "win32_backend": fake_backend,
            "mutex_name": f"Local\\GuiweiRippleToggleTest_{uuid.uuid4().hex}",
        }
        try:
            with (
                mock.patch("ripple_plugin.plugin.LoopbackCapture", _DummyCapture),
                mock.patch("ripple_plugin.plugin.RippleSurface", _DummySurface),
                mock.patch.dict(os.environ, {"GUIWEI_RIPPLE_DEMO": ""}, clear=False),
            ):
                app = desktop.DesktopApp(root, options)
                box = app.core.add_box("音波开关测试盒", "slate")
                note_item = next(it for it in app.core.items if it.title == "笔记")
                app.core.move_item(note_item.id, box["id"])

                cfg = json.loads(json.dumps(app.settings, ensure_ascii=False))
                cfg["wallpaper"]["enabled"] = True
                cfg["wallpaper"]["image_path"] = str(wp_file)
                cfg["appearance"]["theme"] = "liquid_glass"
                cfg["appearance"]["box_color"]["preset"] = "liquid_glass"
                cfg["audio_bar"]["sound_ripple_enabled"] = True
                app.apply_settings(cfg, persist=False, notify=False)

                plugin = ripple_plugin.attach(app, demo=False)
                self.assertTrue(plugin._is_setting_enabled())

                # 1. 液态玻璃开启且允许桌面音波时，注入节拍后开始采样并渲染波纹
                plugin._next_check = 0.0
                plugin.capture.beats.append(0.85)
                with mock.patch.object(plugin, "_desktop_covered", return_value=False):
                    delay_on = plugin._step()
                self.assertGreaterEqual(delay_on, 8)
                self.assertTrue(plugin.capture.started)
                self.assertIsNotNone(plugin.surface)
                self.assertEqual(len(plugin.surface.render_calls), 1)
                self.assertTrue(len(plugin.rings) >= 1)

                # 2. 关闭 audio_bar.sound_ripple_enabled 并 apply_settings：立刻停止采集、隐藏 surface、清空波纹
                prev_stop_calls = plugin.capture.stop_calls
                prev_hide_calls = plugin.surface.hide_calls
                cfg_off = json.loads(json.dumps(app.settings, ensure_ascii=False))
                cfg_off["audio_bar"]["sound_ripple_enabled"] = False
                app.apply_settings(cfg_off, persist=False, notify=False)

                self.assertFalse(plugin._is_setting_enabled())
                self.assertFalse(plugin.capture.started)
                self.assertGreaterEqual(plugin.capture.stop_calls, prev_stop_calls + 1)
                self.assertEqual(plugin.surface.hide_calls, prev_hide_calls + 1)
                self.assertEqual(plugin.rings, [])
                self.assertEqual(len(plugin.capture.beats), 0)

                # 关闭后继续 tick 也不再采样、不再渲染新波纹
                plugin.capture.beats.append(0.95)
                with mock.patch.object(plugin, "_desktop_covered", return_value=False):
                    delay_off = plugin._step()
                self.assertEqual(delay_off, 400)
                self.assertFalse(plugin.capture.started)
                self.assertEqual(len(plugin.surface.render_calls), 1)
                self.assertEqual(plugin.rings, [])

                # 3. 重新开启后下一次 tick 立刻恢复采样与波纹渲染
                cfg_resume = json.loads(json.dumps(app.settings, ensure_ascii=False))
                cfg_resume["audio_bar"]["sound_ripple_enabled"] = True
                app.apply_settings(cfg_resume, persist=False, notify=False)
                self.assertTrue(plugin._is_setting_enabled())

                plugin.capture.beats.append(0.90)
                with mock.patch.object(plugin, "_desktop_covered", return_value=False):
                    delay_resume = plugin._step()
                self.assertGreaterEqual(delay_resume, 8)
                self.assertTrue(plugin.capture.started)
                self.assertEqual(len(plugin.surface.render_calls), 2)
                self.assertTrue(len(plugin.rings) >= 1)

                # 4. 演示模式下同样受开关控制（关闭隐藏并停帧，开启立即恢复）
                plugin.cfg.demo = True
                app.apply_settings(cfg_off, persist=False, notify=False)
                self.assertEqual(plugin.rings, [])
                with mock.patch.object(plugin, "_desktop_covered", return_value=False):
                    self.assertEqual(plugin._step(), 400)
                self.assertEqual(len(plugin.surface.render_calls), 2)

                app.apply_settings(cfg_resume, persist=False, notify=False)
                with mock.patch.object(plugin, "_desktop_covered", return_value=False):
                    self.assertGreaterEqual(plugin._step(), 8)
                self.assertEqual(len(plugin.surface.render_calls), 3)
                self.assertTrue(len(plugin.rings) >= 1)
        finally:
            if plugin is not None:
                try:
                    plugin.close()
                except Exception:
                    pass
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


if __name__ == "__main__":
    unittest.main()
