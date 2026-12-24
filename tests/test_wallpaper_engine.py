# -*- coding: utf-8 -*-
"""收纳盒专属 Wallpaper Engine 壁纸解析、多帧播放与设置页集成测试。

全部用例均在独立临时目录运行，绝不触碰正式 data/、不扫描真实 Steam 目录、
且通过静态断言确保绝不包含任何修改电脑全局桌面壁纸的系统调用。
"""

import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys
import tkinter as tk
import unittest
import uuid

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from appearance_popups import BaseAppearancePopup  # noqa: E402
from core import Organizer  # noqa: E402
from settings_dialog import SettingsDialog  # noqa: E402
from settings_store import SettingsStore, default_settings, normalize_settings, validate_settings  # noqa: E402
from tests.test_desktop_smoke import FakeWin32Backend, _seed_virtual_desktop  # noqa: E402
from wallpaper_engine import (  # noqa: E402
    BoxWallpaperPlayer,
    WallpaperLibraryStore,
    compose_box_frame,
    discover_steam_libraries,
    extract_wallpaper_frames,
    find_wallpaper_engine_exe,
    is_animated_gif,
    parse_steam_library_vdf,
    parse_wallpaper_dir,
    parse_wallpaper_path,
    scan_wallpaper_directories,
)

spec = importlib.util.spec_from_file_location("guiwei_desktop_we_box_test", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


def _make_fake_wallpaper(folder: Path, meta: dict, *, preview_name: str = "preview.jpg", gif: bool = False) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pj = folder / "project.json"
    pj.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    if preview_name:
        pv = folder / preview_name
        if gif:
            f1 = Image.new("RGB", (96, 54), (200, 90, 60))
            f2 = Image.new("RGB", (96, 54), (60, 140, 200))
            f3 = Image.new("RGB", (96, 54), (40, 50, 70))
            f1.save(pv, save_all=True, append_images=[f2, f3], duration=90, loop=0)
        else:
            Image.new("RGB", (96, 54), (92, 130, 118)).save(pv)
    return pj


class BoxWallpaperUnitTests(unittest.TestCase):
    def setUp(self):
        self.base = TMP / ("we-box-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_01_vdf_parsing_and_dir_discovery(self):
        steam_a = self.base / "SteamA"
        steam_b = self.base / "SteamB"
        (steam_a / "steamapps").mkdir(parents=True)
        we_dir = steam_b / "steamapps" / "common" / "wallpaper_engine"
        we_dir.mkdir(parents=True)
        vdf = steam_a / "steamapps" / "libraryfolders.vdf"
        escaped_b = str(steam_b).replace("\\", "\\\\")
        vdf.write_text(f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path" "{escaped_b}"\n  }}\n}}\n', encoding="utf-8")

        parsed = parse_steam_library_vdf(vdf)
        self.assertEqual([p.resolve() for p in parsed], [steam_b.resolve()])
        libs = discover_steam_libraries(registry_roots=[str(steam_a)])
        self.assertIn(steam_b.resolve(), [p.resolve() for p in libs])

        exe64 = we_dir / "wallpaper64.exe"
        exe64.write_bytes(b"MZ")
        self.assertEqual(find_wallpaper_engine_exe(steam_libs=libs), exe64.resolve())

    def test_02_parse_all_wallpaper_types_preset_and_gif(self):
        ws = self.base / "ws"
        _make_fake_wallpaper(ws / "1001", {"title": "山水场景", "type": "scene", "file": "scene.json", "preview": "preview.jpg"})
        _make_fake_wallpaper(ws / "1002", {"title": "动态视频", "type": "video", "file": "clip.mp4", "preview": "preview.gif"}, preview_name="preview.gif", gif=True)
        _make_fake_wallpaper(ws / "1003", {"title": "网页特效", "type": "web", "file": "index.html", "preview": "preview.jpg"})
        _make_fake_wallpaper(ws / "1004", {"title": "金克斯预设", "dependency": "99999", "preset": {"x": 1}, "preview": "preview.gif"}, preview_name="preview.gif", gif=True)
        bad = ws / "bad"
        bad.mkdir(parents=True)
        (bad / "project.json").write_text("{broken json", encoding="utf-8")
        solo_gif = self.base / "solo.gif"
        Image.new("RGB", (64, 36), (10, 20, 30)).save(solo_gif)

        e_scene = parse_wallpaper_dir(ws / "1001", source="steam_workshop")
        e_video = parse_wallpaper_dir(ws / "1002", source="steam_workshop")
        e_web = parse_wallpaper_dir(ws / "1003", source="steam_workshop")
        e_preset = parse_wallpaper_dir(ws / "1004", source="steam_workshop")
        self.assertEqual(e_scene.wp_type, "scene")
        self.assertEqual(e_video.wp_type, "video")
        self.assertTrue(e_video.is_probably_animated)
        self.assertTrue(is_animated_gif(e_video.preview_path))
        self.assertEqual(e_web.wp_type, "web")
        self.assertEqual(e_preset.wp_type, "preset")
        self.assertIsNone(parse_wallpaper_dir(bad))

        solo_entries = parse_wallpaper_path(solo_gif)
        self.assertEqual(len(solo_entries), 1)
        self.assertEqual(solo_entries[0].wp_type, "image_file")

    def test_03_library_store_import_batch_dedup_and_safe_remove(self):
        store = WallpaperLibraryStore(self.base / "data")
        batch_dir = self.base / "collection"
        pj1 = _make_fake_wallpaper(batch_dir / "w1", {"title": "竹林", "type": "scene", "file": "scene.json", "preview": "preview.jpg"})
        pj2 = _make_fake_wallpaper(batch_dir / "w2", {"title": "流云", "type": "video", "file": "cloud.mp4", "preview": "preview.gif"}, preview_name="preview.gif", gif=True)

        entries, added = store.import_path(batch_dir)
        self.assertEqual(added, 2)
        self.assertEqual(len(entries), 2)

        entries2, added2 = store.import_path(pj1)
        self.assertEqual(added2, 0)
        self.assertEqual(len(entries2), 2)

        target = next(e for e in entries2 if e.title == "竹林")
        self.assertTrue(store.remove(target.id))
        self.assertTrue(pj1.is_file())
        self.assertTrue(pj2.is_file())
        self.assertEqual(len(store.load()), 1)

    def test_04_box_wallpaper_player_gif_frames_and_compose(self):
        pj = _make_fake_wallpaper(
            self.base / "anim_wp",
            {"title": "霓虹流光", "type": "scene", "file": "scene.json", "preview": "preview.gif"},
            preview_name="preview.gif",
            gif=True,
        )
        frames, durs, animated, title = extract_wallpaper_frames(pj, max_frames=24)
        self.assertTrue(animated)
        self.assertEqual(len(frames), 3)
        self.assertEqual(len(durs), 3)
        self.assertEqual(title, "霓虹流光")

        rgba, lum = compose_box_frame(frames[0], 180, 120, 16, fit_mode="cover", dim_percent=25, blur_level="soft")
        self.assertEqual(rgba.mode, "RGBA")
        self.assertEqual(rgba.size, (180, 120))
        self.assertEqual(rgba.getpixel((0, 0))[3], 0)
        self.assertGreaterEqual(lum, 0.0)
        self.assertLessEqual(lum, 1.0)

        player = BoxWallpaperPlayer()
        res = player.load_wallpaper(pj, title="霓虹流光")
        self.assertTrue(res["ok"])
        self.assertTrue(res["animated"])
        self.assertEqual(player.frame_count, 3)
        self.assertEqual(player.current_index, 0)
        delay = player.advance_frame()
        self.assertGreaterEqual(delay, 65)
        self.assertEqual(player.current_index, 1)
        player.clear()
        self.assertFalse(player.has_frames)

    def test_05_zero_system_wallpaper_modification_and_zero_emoji(self):
        src = (ROOT / "wallpaper_engine.py").read_text(encoding="utf-8")
        for forbidden in ("openWallpaper", "-control", "SPI_SETDESKWALLPAPER", "subprocess.Popen", "SystemParametersInfo"):
            self.assertNotIn(forbidden, src, f"wallpaper_engine.py 不应包含系统壁纸调用: {forbidden}")
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        self.assertIsNone(emoji_re.search(src))

        # 扫描目录与向后兼容校验
        lib = self.base / "SteamLib"
        ws_dir = lib / "steamapps" / "workshop" / "content" / "431960"
        _make_fake_wallpaper(ws_dir / "2001", {"title": "工坊场景", "type": "scene", "file": "scene.json", "preview": "preview.jpg"})
        found = scan_wallpaper_directories(steam_libs=[lib])
        self.assertEqual(len(found), 1)
        bad = default_settings()
        bad["wallpaper"]["engine_exe"] = str(self.base / "missing.exe")
        self.assertFalse(validate_settings(bad)[0])


class BoxWallpaperIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_ensure = desktop.DesktopApp._ensure_icons
        cls._orig_present = SettingsDialog._present
        cls._orig_popup_present = BaseAppearancePopup._present
        desktop.DesktopApp._ensure_icons = lambda self: None
        SettingsDialog._present = lambda self: self.withdraw()
        BaseAppearancePopup._present = lambda self: self.withdraw()

    @classmethod
    def tearDownClass(cls):
        desktop.DesktopApp._ensure_icons = cls._orig_ensure
        SettingsDialog._present = cls._orig_present
        BaseAppearancePopup._present = cls._orig_popup_present

    def setUp(self):
        self.base = TMP / ("we-box-int-" + uuid.uuid4().hex[:8])
        self.fake_desktop = self.base / "desktop"
        self.data_dir = self.base / "data"
        _seed_virtual_desktop(self.fake_desktop)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        org = Organizer(self.data_dir, str(self.fake_desktop))
        org.scan()
        org.add_box("常用资料", "slate")
        org.save_state()

        self.battery_state = {"on_battery": False}
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1420x900+20+20")
        self.root.update_idletasks()
        orig_deiconify = tk.Tk.deiconify
        tk.Tk.deiconify = lambda me: None
        try:
            self.app = desktop.DesktopApp(self.root, {
                "data_dir": str(self.data_dir),
                "desktop": str(self.fake_desktop),
                "no_hide_icons": True,
                "win32_backend": FakeWin32Backend(),
                "steam_libs": [],
                "power_provider": lambda: self.battery_state["on_battery"],
            })
        finally:
            tk.Tk.deiconify = orig_deiconify
        try:
            self.app.toolbar.withdraw()
        except Exception:
            pass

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

    def test_06_desktop_box_apply_animate_pause_clear_and_battery(self):
        pj = _make_fake_wallpaper(
            self.base / "gif_wp",
            {"title": "晨露", "type": "scene", "file": "scene.json", "preview": "preview.gif"},
            preview_name="preview.gif",
            gif=True,
        )
        res = self.app.apply_wallpaper_engine_to_boxes(pj, title="晨露")
        self.assertTrue(res["ok"])
        self.assertTrue(res["animated"])
        self.assertTrue(bool(self.app._we_box_canvas_items))

        # 确认收纳盒画布上确实创建了 bx_wp_<bid> 图层
        bid = next(iter(self.app._we_box_canvas_items))
        self.assertTrue(bool(self.app.canvas.find_withtag("bx_wp_" + bid)))

        # 推进一帧应更新 frame_index 且不报错
        before_idx = self.app.box_we_player.current_index
        self.app._tick_box_we_anim()
        self.assertEqual(self.app.box_we_player.current_index, (before_idx + 1) % self.app.box_we_player.frame_count)

        # 电池切换自动暂停 / 恢复收纳盒动画
        self.app._poll_wallpaper_battery_state()
        self.assertFalse(self.app._we_paused)
        self.battery_state["on_battery"] = True
        self.app._poll_wallpaper_battery_state()
        self.assertTrue(self.app._we_paused)
        self.battery_state["on_battery"] = False
        self.app._poll_wallpaper_battery_state()
        self.assertFalse(self.app._we_paused)

        # 清除恢复默认样式
        self.app.control_wallpaper_engine("clear")
        self.assertFalse(self.app.box_we_player.has_frames)
        self.assertEqual(self.app.settings["wallpaper"]["source_mode"], "image")
        self.assertEqual(self.app.settings["wallpaper"]["active_project_json"], "")

    def test_07_settings_dialog_import_filter_apply_to_boxes_and_clear(self):
        pack = self.base / "imports"
        pj_scene = _make_fake_wallpaper(
            pack / "s1",
            {"title": "青岚松风", "type": "scene", "file": "scene.json", "preview": "preview.gif"},
            preview_name="preview.gif",
            gif=True,
        )
        pj_video = _make_fake_wallpaper(
            pack / "v1",
            {"title": "雨夜街灯", "type": "video", "file": "rain.mp4", "preview": "preview.jpg"},
        )

        dlg = SettingsDialog(
            self.app,
            initial_section="wallpaper",
            dir_picker=lambda: str(pack),
        )
        dlg._import_we_dir()
        self.assertEqual(len(dlg._we_entries), 2)

        # 筛选与搜索
        dlg._on_we_filter_change("video")
        self.assertEqual(len(dlg._filtered_we_entries()), 1)
        dlg._on_we_filter_change("all")
        dlg._we_search_var.set("青岚")
        matched = dlg._filtered_we_entries()
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0].title, "青岚松风")

        # 点击「应用到收纳盒」：仅作用于收纳盒并落盘
        dlg._select_we_entry(matched[0].id)
        dlg._run_selected_we_wallpaper()
        self.assertTrue(self.app.box_we_player.has_frames)
        self.assertTrue(bool(self.app._we_box_canvas_items))
        disk = SettingsStore(self.data_dir).load()
        self.assertEqual(disk["wallpaper"]["source_mode"], "wallpaper_engine")
        self.assertEqual(disk["wallpaper"]["active_project_json"], str(pj_scene.resolve()))

        # 暂停 / 恢复
        dlg._toggle_we_pause()
        self.assertTrue(self.app._we_paused)
        dlg._toggle_we_pause()
        self.assertFalse(self.app._we_paused)

        # 恢复默认（清除）
        dlg._we_control("clear")
        self.assertFalse(self.app.box_we_player.has_frames)
        disk2 = SettingsStore(self.data_dir).load()
        self.assertEqual(disk2["wallpaper"]["source_mode"], "image")

        # 移除仅删索引，原文件完好
        dlg._remove_we_entry(matched[0].id)
        self.assertTrue(pj_scene.is_file())
        self.assertTrue(pj_video.is_file())
        dlg._close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
