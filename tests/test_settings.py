# -*- coding: utf-8 -*-
"""设置存储与侧边栏设置页的集成测试：仅使用独立临时目录，绝不触碰正式 data/。"""

import importlib.util
import json
import shutil
import sys
import tkinter as tk
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from appearance_popups import BaseAppearancePopup  # noqa: E402
from core import Organizer  # noqa: E402
import settings_dialog as sd  # noqa: E402
from settings_dialog import SettingsDialog  # noqa: E402
from settings_store import (  # noqa: E402
    APPEARANCE_SUBSECTION_KEYS,
    APPEARANCE_SUBSECTIONS,
    SECTION_KEYS,
    SETTINGS_SECTIONS,
    SettingsStore,
    default_settings,
    normalize_settings,
    validate_settings,
)
from tests.test_desktop_smoke import FakeWin32Backend, _seed_virtual_desktop  # noqa: E402
from win32_desktop import WindowInfo  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_settings_test", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


class SettingsStoreTests(unittest.TestCase):
    def setUp(self):
        self.base = TMP / ("cfg-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = SettingsStore(self.base)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_sections_match_ten_required_categories(self):
        labels = [s["label"] for s in SETTINGS_SECTIONS]
        self.assertEqual(
            labels,
            ["外观", "壁纸", "桌宠", "音频", "音频条", "操作", "AI", "弹窗", "剪切板", "设置"],
        )
        self.assertEqual(len(SECTION_KEYS), 10)
        sub_labels = [s["label"] for s in APPEARANCE_SUBSECTIONS]
        self.assertEqual(sub_labels, ["收纳盒壁纸", "收纳盒边框", "收纳盒颜色", "收纳盒动效"])
        self.assertEqual(len(APPEARANCE_SUBSECTION_KEYS), 4)

    def test_normalize_clamps_and_recovers_corrupt_values(self):
        raw = {
            "appearance": {"theme": "invalid_theme", "corner_style": "sharp", "show_box_index": "false"},
            "pet": {"scale_percent": 999, "enabled": 1},
            "audio": {"master_volume": -20},
            "interaction": {"snap_threshold": 5, "wheel_step": 10},
            "clipboard": {"max_history": 9999, "hotkey": "BadKey"},
            "unknown_section": {"foo": "bar"},
        }
        norm = normalize_settings(raw)
        self.assertEqual(norm["appearance"]["theme"], "xuanzhi")
        self.assertEqual(norm["appearance"]["corner_style"], "sharp")
        self.assertFalse(norm["appearance"]["show_box_index"])
        self.assertEqual(norm["pet"]["scale_percent"], 150)
        self.assertTrue(norm["pet"]["enabled"])
        self.assertEqual(norm["audio"]["master_volume"], 0)
        self.assertEqual(norm["interaction"]["snap_threshold"], 24)
        self.assertEqual(norm["interaction"]["wheel_step"], 3)
        self.assertEqual(norm["clipboard"]["max_history"], 200)
        self.assertEqual(norm["clipboard"]["hotkey"], "Ctrl+Shift+V")
        self.assertNotIn("unknown_section", norm)

    def test_save_load_and_corrupt_json_fallback(self):
        data = default_settings()
        data["appearance"]["theme"] = "celadon"
        data["audio"]["master_volume"] = 80
        data["clipboard"]["max_history"] = 120
        self.store.save(data)
        self.assertTrue((self.base / "settings.json").is_file())
        loaded = self.store.load()
        self.assertEqual(loaded["appearance"]["theme"], "celadon")
        self.assertEqual(loaded["audio"]["master_volume"], 80)
        self.assertEqual(loaded["clipboard"]["max_history"], 120)

        # 损坏 JSON 安全回退默认值
        (self.base / "settings.json").write_text("{broken json", encoding="utf-8")
        self.assertEqual(self.store.load(), default_settings())

    def test_validate_ai_remote_fields(self):
        data = default_settings()
        ok, errs = validate_settings(data)
        self.assertTrue(ok)
        self.assertEqual(errs, {})

        data["ai"]["enabled"] = True
        data["ai"]["provider"] = "custom"
        data["ai"]["base_url"] = ""
        data["ai"]["model"] = ""
        ok, errs = validate_settings(data)
        self.assertFalse(ok)
        self.assertIn("ai.base_url", errs)
        self.assertIn("ai.model", errs)

        data["ai"]["base_url"] = "ftp://bad.example"
        data["ai"]["model"] = "deepseek-chat"
        ok, errs = validate_settings(data)
        self.assertFalse(ok)
        self.assertIn("ai.base_url", errs)
        self.assertNotIn("ai.model", errs)

        data["ai"]["base_url"] = "https://api.deepseek.com/v1"
        ok, errs = validate_settings(data)
        self.assertTrue(ok)
        self.assertEqual(errs, {})


class SettingsDialogIntegrationTests(unittest.TestCase):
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
        self.base = TMP / ("desk-cfg-" + uuid.uuid4().hex[:8])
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
        self.root.geometry("1420x900+20+20")
        self.root.update_idletasks()
        orig_deiconify = tk.Tk.deiconify
        tk.Tk.deiconify = lambda me: None
        try:
            self.app = desktop.DesktopApp(self.root, {
                "data_dir": str(self.data_dir),
                "desktop": str(self.fake_desktop),
                "no_hide_icons": True,
                "win32_backend": self.fake_win32,
            })
        finally:
            tk.Tk.deiconify = orig_deiconify
        try:
            self.app.toolbar.withdraw()
        except Exception:
            pass
        self.root.update_idletasks()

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

    def test_01_double_click_toolbar_opens_settings_without_menu(self):
        menu_called = []
        self.app._show_menu = lambda event=None: menu_called.append(True)

        # 快速两次单击朱砂「归」印 -> 取消延迟菜单，直接打开设置页
        self.app._on_toolbar_press()
        self.assertIsNotNone(self.app._toolbar_click_after)
        self.app._on_toolbar_press()

        self.assertIsNone(self.app._toolbar_click_after)
        self.assertEqual(menu_called, [])
        self.assertIsInstance(self.app._modal, SettingsDialog)
        self.assertTrue(self.app._toolbar_ctrl.modal_open)

        # 重复双击不重复创建第二个设置窗口
        first_dlg = self.app._modal
        self.app._on_toolbar_double_click()
        self.assertIs(self.app._modal, first_dlg)

        first_dlg._close()
        self.assertIsNone(self.app._modal)
        self.assertFalse(self.app._toolbar_ctrl.modal_open)

        # 直接触发 <Double-Button-1> 回调也能打开设置页
        self.app._on_toolbar_double_click()
        self.assertIsInstance(self.app._modal, SettingsDialog)
        self.app._modal._close()

    def test_02_sidebar_has_ten_sections_with_vector_icons_and_switches_cleanly(self):
        self.app.open_settings_dialog()
        dlg = self.app._modal
        self.assertIsInstance(dlg, SettingsDialog)
        self.assertEqual(list(dlg._nav_items.keys()), list(SECTION_KEYS))
        self.assertEqual(len(dlg._nav_items), 10)

        for sec in SETTINGS_SECTIONS:
            dlg.select_section(sec["key"])
            self.assertEqual(dlg.active_section, sec["key"])
            self.assertEqual(dlg.header_title.cget("text"), sec["label"])
            self.assertEqual(dlg.header_kicker.cget("text"), sec["kicker"])
            # 确认矢量图标已绘制（非空 Canvas）
            icon_canvas = dlg._nav_items[sec["key"]]["icon"]
            self.assertGreater(len(icon_canvas.find_all()), 0, f"section {sec['key']} missing vector icon")

        dlg._close()

    def test_03_edit_save_persists_and_applies_runtime_behavior(self):
        self.app.open_settings_dialog()
        dlg = self.app._modal

        # 修改主设置页中的多项设置
        dlg._controls["appearance.corner_style"].set_value("sharp", notify=True)
        dlg._controls["appearance.spacing_density"].set_value("spacious", notify=True)
        dlg._controls["appearance.show_box_index"].set_value(False, notify=True)
        dlg._controls["pet.enabled"].set_value(True, notify=True)
        dlg._controls["pet.scale_percent"].set_value(125, notify=True)
        dlg._controls["audio.master_volume"].set_value(40, notify=True)
        dlg._controls["interaction.corner_snap"].set_value(False, notify=True)
        dlg._controls["interaction.snap_threshold"].set_value(64, notify=True)
        dlg._controls["interaction.wheel_step"].set_value(2, notify=True)
        dlg._controls["popup.toast_enabled"].set_value(False, notify=True)
        dlg._controls["popup.toast_position"].set_value("top_center", notify=True)
        dlg._controls["clipboard.max_history"].set_value(140, notify=True)
        self.assertTrue(dlg._dirty)

        saved = dlg._save()
        self.assertTrue(saved)
        self.assertIsNone(self.app._modal)

        # 验证已持久化到临时 data_dir/settings.json
        cfg_file = self.data_dir / "settings.json"
        self.assertTrue(cfg_file.is_file())
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(raw["appearance"]["corner_style"], "sharp")
        self.assertEqual(raw["pet"]["scale_percent"], 125)
        self.assertEqual(raw["clipboard"]["max_history"], 140)

        # 验证 DesktopApp 运行时已实时联动生效
        self.assertEqual(self.app._corner_radius(), 8)
        self.assertEqual(self.app.layout_config.margin, 28)
        self.assertEqual(self.app.layout_config.gap, 24)
        self.assertEqual(self.app.layout_config.snap_threshold, 64)

        # 普通 toast 被关闭后不显示，但错误 toast 仍强制显示
        self.app.hide_toast()
        self.app.show_toast("普通提示")
        self.assertIsNone(self.app._toast)
        self.app.show_toast("严重错误", error=True)
        self.assertIsNotNone(self.app._toast)
        self.app.hide_toast()

    def test_04_validation_error_stays_open_and_reset_cancel_preserves_saved(self):
        # 先保存一份非默认配置
        custom = default_settings()
        custom["audio"]["master_volume"] = 35
        self.app.apply_settings(custom, persist=True, notify=False)

        self.app.open_settings_dialog("appearance")
        dlg = self.app._modal

        # 切换到 AI 并输入非法 URL -> 保存应被拦下并自动跳转到 AI 分类
        dlg._controls["ai.enabled"].set_value(True, notify=True)
        dlg._controls["ai.provider"].set_value("custom", notify=True)
        dlg._string_vars["ai.base_url"].set("not-a-url")
        dlg.select_section("appearance")
        self.assertFalse(dlg._save())
        self.assertEqual(dlg.active_section, "ai")
        self.assertTrue(bool(dlg._error_vars["ai.base_url"].get()))
        self.assertIsNotNone(self.app._modal)

        # 点击恢复默认仅修改草稿；随后取消不应覆盖磁盘上的已保存配置
        dlg._reset_defaults()
        self.assertEqual(dlg.draft["audio"]["master_volume"], 65)
        self.assertEqual(dlg._controls["audio.master_volume"].value, 65)
        dlg._close()

        reloaded = self.app.settings_store.load()
        self.assertEqual(reloaded["audio"]["master_volume"], 35)

    def test_05_toolbar_click_race_and_disable_double_click_setting(self):
        menus = []
        self.app._show_menu = lambda event=None: menus.append(True)

        # 单击 -> 延迟触发菜单 -> 紧接着再次单击不应误触发双击打开设置页
        self.app._on_toolbar_press()
        self.app._open_toolbar_menu_delayed()
        self.assertEqual(len(menus), 1)
        self.app._on_toolbar_press()
        self.assertIsNone(self.app._modal)
        self.app._cancel_toolbar_click_timer()

        # 关闭「双击归印打开设置」后：左键单击应立即弹菜单（无延迟定时器），双击不打开设置页
        cfg = default_settings()
        cfg["interaction"]["double_click_settings"] = False
        self.app.apply_settings(cfg, persist=False, notify=False)
        menus.clear()
        self.app._on_toolbar_press()
        self.assertEqual(len(menus), 1)
        self.assertIsNone(self.app._toolbar_click_after)
        self.app._on_toolbar_double_click()
        self.assertIsNone(self.app._modal)

    def test_06_re_double_click_preserves_active_section_and_icon_bg_matches(self):
        self.app.open_settings_dialog()
        dlg = self.app._modal
        dlg.select_section("clipboard")

        # 重复双击「归」印应保持当前停留在的分类，不强行跳回 appearance
        self.app._on_toolbar_double_click()
        self.assertEqual(dlg.active_section, "clipboard")

        # 选中态的 clipboard / interaction 矢量图标内部填充必须匹配 BG_ACTIVE，不留 BG_SIDEBAR 色块补丁
        for sec_key in ("clipboard", "interaction"):
            dlg.select_section(sec_key)
            ic = dlg._nav_items[sec_key]["icon"]
            fills = [ic.itemcget(i, "fill") for i in ic.find_all() if ic.type(i) in ("polygon", "oval")]
            self.assertNotIn(sd.BG_SIDEBAR, fills)
            self.assertIn(sd.BG_ACTIVE, fills)
        dlg._close()

    def test_07_desktop_only_popup_and_multi_box_relayout_no_overlap(self):
        # 外部应用在前台时，即使关闭了 toolbar_desktop_only，开启 desktop_only_popup=True 仍应屏蔽普通 toast，但错误 toast 强制显示
        cfg0 = default_settings()
        cfg0["appearance"]["toolbar_desktop_only"] = False
        cfg0["popup"]["desktop_only_popup"] = True
        self.app.apply_settings(cfg0, persist=False, notify=False)

        self.fake_win32.windows[99999] = WindowInfo(
            hwnd=99999,
            class_name="Chrome_WidgetWin_1",
            title="Browser",
            pid=7777,
            rect=(0, 0, 1420, 900),
            visible=True,
        )
        self.fake_win32.foreground_hwnd = 99999
        self.app.hide_toast()
        self.app.show_toast("普通通知")
        self.assertIsNone(self.app._toast)
        self.app.show_toast("严重错误", error=True)
        self.assertIsNotNone(self.app._toast)
        self.app.hide_toast()

        # 切回桌面并新建多个收纳盒，修改主题与留白密度为 spacious，验证所有盒子互不重叠
        self.fake_win32.foreground_hwnd = self.fake_win32.desktop_host
        self.fake_win32.windows.pop(99999, None)
        self.app.core.add_box("工作文档", "coral")
        self.app.core.add_box("设计素材", "teal")
        self.app.core.add_box("常用工具", "indigo")
        cfg = default_settings()
        cfg["appearance"]["theme"] = "frost"
        cfg["appearance"]["spacing_density"] = "spacious"
        self.app.apply_settings(cfg, persist=False, notify=False)
        rects = list(self.app.panel_rects.values())
        self.assertGreaterEqual(len(rects), 3)
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                ax1, ay1, ax2, ay2 = rects[i]
                bx1, by1, bx2, by2 = rects[j]
                overlaps = not (ax2 <= bx1 or bx2 <= ax1 or ay2 <= by1 or by2 <= ay1)
                self.assertFalse(overlaps, f"panels {i} and {j} overlap: {rects[i]} vs {rects[j]}")

    def test_08_small_screen_high_dpi_clamp_and_wcag_aa_contrast(self):
        # 模拟小屏高 DPI（1366x728 @ 200%）：窗口尺寸绝不溢出工作区
        orig_wp, orig_hp = self.app.Wp, self.app.Hp
        orig_fpixels = tk.Misc.winfo_fpixels
        self.app.Wp, self.app.Hp = 1366, 728
        tk.Misc.winfo_fpixels = lambda _s, _arg: 192.0
        try:
            self.app.open_settings_dialog()
            dlg = self.app._modal
            self.assertLessEqual(dlg.win_w, self.app.Wp)
            self.assertLessEqual(dlg.win_h, self.app.Hp)
            dlg._close()
        finally:
            self.app.Wp, self.app.Hp = orig_wp, orig_hp
            tk.Misc.winfo_fpixels = orig_fpixels

        # 验证关键文本与背景色彩令牌满足 WCAG AA >= 4.5:1
        def _lum(hx: str) -> float:
            hx = hx.lstrip("#")
            rgb = [int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
            lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

        def _cr(c1: str, c2: str) -> float:
            l1, l2 = sorted([_lum(c1), _lum(c2)], reverse=True)
            return (l1 + 0.05) / (l2 + 0.05)

        for fg, bg in (
            (sd.INK, sd.BG_CONTENT),
            (sd.INK2, sd.BG_SIDEBAR),
            (sd.INK3, sd.BG_CARD),
            (sd.ACCENT_DARK, sd.BG_SIDEBAR),
            (sd.ACCENT_DARK, sd.BG_ACTIVE),
            (sd.ACCENT_DARK, sd.BG_CONTENT),
            (sd.WHITE_WARM, sd.ACCENT_DARK),
            (sd.WHITE_WARM, sd.DARK),
            (sd.GREEN, sd.BG_CONTENT),
        ):
            self.assertGreaterEqual(_cr(fg, bg), 4.5, f"contrast failed for {fg} on {bg}")

    def test_09_appearance_subbar_expand_collapse_and_auto_hide(self):
        self.app.open_settings_dialog("appearance")
        dlg = self.app._modal
        # 1. 双击进设置默认落在「外观」页，但保持干净的 p2 收起态
        self.assertEqual(dlg.active_section, "appearance")
        self.assertFalse(dlg.subbar_expanded)
        self.assertAlmostEqual(dlg.stage_progress, 0.0, places=3)

        # 2. 主动点击「外观」摊开为 p1 3D 折页斜壁
        dlg._on_nav_click("appearance")
        self.assertTrue(dlg.subbar_expanded)
        self.assertAlmostEqual(dlg.stage_progress, 1.0, places=3)
        self.assertIsNotNone(dlg._stage_geom)
        self.assertGreater(dlg._stage_geom.cur_wall_w, 60)
        self.assertGreater(dlg._stage_geom.cur_top_depth, 20)
        self.assertGreater(dlg._stage_geom.button_skew, 0)

        # 3. 3D 斜壁 5 个热区（collapse + 4 个外观子项）全部可逆映射精确命中
        for target in ("collapse", *APPEARANCE_SUBSECTION_KEYS):
            pt = dlg.get_stage_target_center(target)
            self.assertIsNotNone(pt, f"missing 3D hotspot center for {target}")
            self.assertEqual(dlg.hit_test_stage(pt[0], pt[1]), target)

        # 4. 点击斜壁上的外观子项可直接弹出对应独立弹窗
        wp_pt = dlg.get_stage_target_center("box_wallpaper")
        dlg._on_stage_click(type("_Evt", (), {"x": wp_pt[0], "y": wp_pt[1]})())
        self.assertIsNotNone(dlg.active_sub_popup)
        self.assertEqual(dlg._sub_popup_key, "box_wallpaper")
        dlg.close_appearance_popup()

        # 5. 点击斜壁 << 折叠回 p2，再点「外观」重新展开为 p1
        col_pt = dlg.get_stage_target_center("collapse")
        dlg._on_stage_click(type("_Evt", (), {"x": col_pt[0], "y": col_pt[1]})())
        self.assertFalse(dlg.subbar_expanded)
        self.assertAlmostEqual(dlg.stage_progress, 0.0, places=3)

        dlg.toggle_appearance_subbar()
        self.assertTrue(dlg.subbar_expanded)
        self.assertAlmostEqual(dlg.stage_progress, 1.0, places=3)

        # 6. 切换到其他一级分类自动收起回 p2，切回「外观」自动摊开为 p1
        dlg.select_section("wallpaper")
        self.assertFalse(dlg.subbar_expanded)
        self.assertAlmostEqual(dlg.stage_progress, 0.0, places=3)
        dlg.select_section("general")
        self.assertFalse(dlg.subbar_expanded)
        dlg.select_section("appearance")
        self.assertTrue(dlg.subbar_expanded)
        self.assertAlmostEqual(dlg.stage_progress, 1.0, places=3)
        dlg._close()

    def test_10_appearance_four_popups_confirm_cancel_and_preserve_draft(self):
        from PIL import Image

        img_path = self.base / "box_wp.png"
        Image.new("RGB", (64, 64), (168, 196, 178)).save(img_path)

        self.app.open_settings_dialog("appearance")
        dlg = self.app._modal

        # 先在「音频」页制造一笔未保存草稿，验证后续独立弹窗确定绝不丢草稿
        dlg.select_section("audio")
        dlg._controls["audio.master_volume"].set_value(25, notify=True)
        self.assertTrue(dlg._dirty)
        dlg.select_section("appearance")

        # 1. 收纳盒颜色弹窗：取消不动
        p_color = dlg.open_appearance_subsection("box_color")
        self.assertIs(dlg.active_sub_popup, p_color)
        # 子弹窗打开期间主模态仍锁定且 hwnd 被 _own_hwnds 纳入保护
        self.assertTrue(self.app._toolbar_ctrl.modal_open)
        p_color.draft["preset"] = "celadon"
        p_color.cancel()
        self.assertIsNone(dlg.active_sub_popup)
        self.assertEqual(self.app.settings["appearance"]["box_color"]["preset"], "xuanzhi")
        self.assertTrue(self.app._toolbar_ctrl.modal_open)

        # 2. 收纳盒颜色弹窗：确定立即落盘 + 桌面生效 + 保留音频草稿
        p_color2 = dlg.open_appearance_subsection("box_color")
        p_color2.draft["preset"] = "custom"
        p_color2.draft["card_bg"] = "#eef4f0"
        p_color2.draft["inbox_bg"] = "#e3ebe6"
        p_color2.draft["accent_color"] = "#3b6e5c"
        self.assertTrue(p_color2.confirm())
        self.assertIsNone(dlg.active_sub_popup)
        self.assertEqual(self.app.settings["appearance"]["box_color"]["card_bg"], "#eef4f0")
        disk = self.app.settings_store.load()
        self.assertEqual(disk["appearance"]["box_color"]["card_bg"], "#eef4f0")
        self.assertEqual(dlg.draft["audio"]["master_volume"], 25)
        self.assertTrue(dlg._dirty)

        # 3. 收纳盒边框弹窗：设为 dashed + 3px + 自定义色
        p_border = dlg.open_appearance_subsection("box_border")
        p_border.draft["style"] = "dashed"
        p_border.draft["width"] = 3
        p_border.draft["color_mode"] = "custom"
        p_border.draft["custom_color"] = "#8f4a2e"
        self.assertTrue(p_border.confirm())
        self.assertEqual(self.app.settings["appearance"]["box_border"]["style"], "dashed")
        self.assertEqual(self.app.settings["appearance"]["box_border"]["width"], 3)

        # 4. 收纳盒壁纸弹窗：选图并确定
        p_wp = dlg.open_appearance_subsection("box_wallpaper", file_picker=lambda: str(img_path))
        p_wp.draft["enabled"] = True
        p_wp.draft["image_path"] = str(img_path)
        p_wp.draft["fit_mode"] = "contain"
        self.assertTrue(p_wp.confirm())
        self.assertTrue(self.app.settings["appearance"]["box_wallpaper"]["enabled"])
        self.assertEqual(self.app.settings["appearance"]["box_wallpaper"]["image_path"], str(img_path))

        # 5. 收纳盒动效弹窗：修改速度并确定
        p_motion = dlg.open_appearance_subsection("box_motion")
        p_motion.draft["speed"] = "fast"
        p_motion.draft["hover_feedback"] = False
        self.assertTrue(p_motion.confirm())
        self.assertEqual(self.app.settings["appearance"]["box_motion"]["speed"], "fast")
        self.assertFalse(self.app.settings["appearance"]["box_motion"]["hover_feedback"])

        # 打开子弹窗后直接关闭主设置窗 -> 子弹窗必须一并关闭
        p_open = dlg.open_appearance_subsection("box_border")
        self.assertFalse(p_open.is_closed)
        dlg._close()
        self.assertTrue(p_open.is_closed)
        self.assertIsNone(self.app._modal)

    def test_11_new_wallpaper_audio_bar_general_pages_and_persistence(self):
        from PIL import Image

        wp_path = self.base / "desk_wp.png"
        Image.new("RGB", (64, 36), (120, 140, 160)).save(wp_path)

        self.app.open_settings_dialog("wallpaper")
        dlg = self.app._modal

        dlg._controls["wallpaper.enabled"].set_value(True, notify=True)
        dlg._string_vars["wallpaper.image_path"].set(str(wp_path))
        dlg._controls["wallpaper.fit_mode"].set_value("contain", notify=True)
        dlg._controls["wallpaper.dim_percent"].set_value(30, notify=True)
        dlg._controls["wallpaper.blur_level"].set_value("soft", notify=True)

        dlg.select_section("audio_bar")
        dlg._controls["audio_bar.enabled"].set_value(True, notify=True)
        dlg._controls["audio_bar.style"].set_value("wave", notify=True)
        dlg._controls["audio_bar.position"].set_value("top", notify=True)
        dlg._controls["audio_bar.bar_count"].set_value(36, notify=True)
        dlg._controls["audio_bar.color_mode"].set_value("custom", notify=True)
        dlg._string_vars["audio_bar.custom_color"].set("#3b6e5c")

        dlg.select_section("general")
        dlg._controls["general.launch_at_startup"].set_value(True, notify=True)
        dlg._controls["general.minimize_to_tray"].set_value(False, notify=True)
        dlg._controls["general.backup_interval_days"].set_value(14, notify=True)

        self.assertTrue(dlg._save())
        saved = self.app.settings_store.load()
        self.assertTrue(saved["wallpaper"]["enabled"])
        self.assertEqual(saved["wallpaper"]["fit_mode"], "contain")
        self.assertEqual(saved["wallpaper"]["dim_percent"], 30)
        self.assertTrue(saved["audio_bar"]["enabled"])
        self.assertEqual(saved["audio_bar"]["style"], "wave")
        self.assertEqual(saved["audio_bar"]["custom_color"], "#3b6e5c")
        self.assertTrue(saved["general"]["launch_at_startup"])
        self.assertFalse(saved["general"]["minimize_to_tray"])
        self.assertEqual(saved["general"]["backup_interval_days"], 14)

    def test_12_stage_skewed_buttons_and_default_dimensions(self):
        self.app.open_settings_dialog("appearance")
        dlg = self.app._modal
        # p2 收起态更精致（<= 840x580 * scale），主内容区宽度记为 base_cw
        self.assertLessEqual(dlg.win_w, int(round(840 * dlg.scale)))
        self.assertLessEqual(dlg.win_h, int(round(580 * dlg.scale)))
        self.assertEqual(dlg.win_w, dlg.win_w_collapsed)
        base_cw = dlg._stage_geom.content_rect[2]

        # p2 平直态底栏按钮可命中
        save_pt0 = dlg.get_stage_target_center("save")
        cancel_pt0 = dlg.get_stage_target_center("cancel")
        self.assertIsNotNone(save_pt0)
        self.assertIsNotNone(cancel_pt0)
        self.assertEqual(dlg.hit_test_stage(save_pt0[0], save_pt0[1]), "save")
        self.assertEqual(dlg.hit_test_stage(cancel_pt0[0], cancel_pt0[1]), "cancel")

        # 展开至 p1：窗口向右同步扩宽，主内容区宽度保持恒定不挤压，按钮呈现微斜切透视
        dlg._on_nav_click("appearance")
        self.assertEqual(dlg.win_w, dlg.win_w_expanded)
        self.assertGreater(dlg.win_w_expanded, dlg.win_w_collapsed)
        self.assertEqual(dlg._stage_geom.content_rect[2], base_cw)
        self.assertGreater(dlg._stage_geom.button_skew, 0)
        save_poly = dlg._button_polys["save"]
        self.assertLess(save_poly[0][0], save_poly[3][0])

        # 单层过渡帧降级渲染（snapshot=None）无异常，落地回终态一切正常
        dlg._render_anim_frame(0.5, None)
        dlg._apply_stage_progress(1.0)
        self.assertIsNotNone(dlg.stage_canvas.find_withtag("stage_3d"))

        # 收起回 p2：窗口同步缩回窄窗，点击「取消」正常关闭
        dlg.set_subbar_expanded(False, animate=False)
        self.assertEqual(dlg.win_w, dlg.win_w_collapsed)
        cancel_pt1 = dlg.get_stage_target_center("cancel")
        self.assertEqual(dlg.hit_test_stage(cancel_pt1[0], cancel_pt1[1]), "cancel")
        dlg._on_stage_click(type("_Evt", (), {"x": cancel_pt1[0], "y": cancel_pt1[1]})())
        self.assertIsNone(self.app._modal)

    def test_13_settings_dialog_minimize_and_restore(self):
        import ctypes

        stub_present = SettingsDialog._present
        SettingsDialog._present = self.__class__._orig_present
        try:
            self.app.open_settings_dialog("appearance", animate=False)
            dlg = self.app._modal
            dlg.update()
            self.assertIsNone(dlg.grab_current())
            self.assertTrue(self.app._is_modal_visible())

            if sys.platform == "win32":
                u32 = ctypes.windll.user32
                hwnd = u32.GetParent(dlg.winfo_id()) or dlg.winfo_id()
                WM_SYSCOMMAND = 0x0112
                SC_MINIMIZE = 0xF020

                u32.SendMessageW(hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
                dlg.update()
                self.assertEqual(dlg.state(), "iconic")
                self.assertTrue(bool(u32.IsIconic(hwnd)))
                self.assertFalse(self.app._is_modal_visible())

                # 从归位入口再次打开应正常还原窗口
                self.app.open_settings_dialog(animate=False)
                dlg.update()
                self.assertEqual(dlg.state(), "normal")
                self.assertTrue(self.app._is_modal_visible())

                # 打开并关闭外观独立子弹窗后，不应重新加上 grab_set 锁死最小化
                popup = dlg.open_appearance_subsection("box_color")
                dlg.update()
                popup.cancel()
                dlg.update()
                self.assertIsNone(dlg.grab_current())
                u32.SendMessageW(hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
                dlg.update()
                self.assertEqual(dlg.state(), "iconic")
                self.assertTrue(bool(u32.IsIconic(hwnd)))

                self.app.open_settings_dialog(animate=False)
                dlg.update()
                self.assertEqual(dlg.state(), "normal")

            dlg._close()
            self.assertIsNone(self.app._modal)
        finally:
            SettingsDialog._present = stub_present

    def test_14_liquid_glass_live_preview_and_cancel_rollback(self):
        self.app.open_settings_dialog("appearance", animate=False)
        dlg = self.app._modal
        self.assertEqual(self.app.settings["appearance"]["box_color"]["preset"], "xuanzhi")

        # 点击「液体玻璃」应立即在桌面收纳盒预览生效，但不提前落盘
        p_color = dlg.open_appearance_subsection("box_color")
        p_color.select_preset("liquid_glass")
        self.assertEqual(self.app.settings["appearance"]["box_color"]["preset"], "liquid_glass")
        self.assertEqual(self.app.settings_store.load()["appearance"]["box_color"]["preset"], "xuanzhi")
        self.assertGreaterEqual(len(self.app.canvas.find_withtag("bx_glass__inbox")), 1)

        # 取消后桌面自动还原为原预设
        p_color.cancel()
        self.assertEqual(self.app.settings["appearance"]["box_color"]["preset"], "xuanzhi")
        self.assertEqual(len(self.app.canvas.find_withtag("bx_glass__inbox")), 0)

        # 再次选择「液体玻璃」并确定 -> 正式落盘且摘要显示「液体玻璃」
        p_color2 = dlg.open_appearance_subsection("box_color")
        p_color2.select_preset("liquid_glass")
        self.assertTrue(p_color2.confirm())
        self.assertEqual(self.app.settings["appearance"]["box_color"]["preset"], "liquid_glass")
        self.assertEqual(self.app.settings_store.load()["appearance"]["box_color"]["preset"], "liquid_glass")
        self.assertIn("液体玻璃", dlg._summary_widgets["box_color"]["label"].cget("text"))

        dlg._close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
