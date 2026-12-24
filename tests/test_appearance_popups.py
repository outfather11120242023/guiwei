# -*- coding: utf-8 -*-
"""外观 4 个独立配置弹窗的完整单元测试（仅使用临时目录，绝不触碰正式 data/）。"""

from __future__ import annotations

import shutil
import sys
import tkinter as tk
from types import SimpleNamespace
import unittest
import uuid
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import appearance_popups as ap  # noqa: E402
from appearance_popups import (  # noqa: E402
    APPEARANCE_POPUP_CLASSES,
    BaseAppearancePopup,
    BoxBorderDialog,
    BoxColorDialog,
    BoxMotionDialog,
    BoxWallpaperDialog,
    contrast_ratio,
    open_appearance_popup,
)
from core import COLORS as BOX_BADGE_COLORS  # noqa: E402
from settings_store import (  # noqa: E402
    APPEARANCE_SUBSECTION_KEYS,
    THEME_PRESETS,
    default_appearance_subsection,
    default_settings,
    merge_appearance_subsection,
)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


def _contains_emoji(text: str) -> bool:
    for ch in str(text or ""):
        cp = ord(ch)
        if (
            0x1F300 <= cp <= 0x1FAFF
            or 0x2600 <= cp <= 0x27BF
            or cp in (0xFE0F, 0x200D)
        ):
            return True
    return False


def _collect_all_widget_texts(widget: tk.Misc) -> list[str]:
    texts: list[str] = []
    try:
        t = widget.cget("text")
        if t:
            texts.append(str(t))
    except Exception:
        pass
    for child in widget.winfo_children():
        texts.extend(_collect_all_widget_texts(child))
    return texts


class AppearancePopupsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_present = BaseAppearancePopup._present
        BaseAppearancePopup._present = lambda self: self.withdraw()

    @classmethod
    def tearDownClass(cls):
        BaseAppearancePopup._present = cls._orig_present

    def setUp(self):
        self.base = TMP / ("popup-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("960x680+40+40")
        self.root.update_idletasks()
        self._open_popups: list[BaseAppearancePopup] = []

    def tearDown(self):
        for dlg in list(self._open_popups):
            try:
                dlg.close()
            except Exception:
                pass
        self._open_popups.clear()
        try:
            self.root.update()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        shutil.rmtree(self.base, ignore_errors=True)

    def _make_parent(self, wp: int = 1366, hp: int = 768, scale: float = 1.0) -> tk.Toplevel:
        parent = tk.Toplevel(self.root)
        parent.withdraw()
        parent.scale = scale
        parent.app = SimpleNamespace(
            wx=0,
            wy=0,
            Wp=wp,
            Hp=hp,
            family={"serif": "SimSun", "sans": "Segoe UI", "mono": "Consolas"},
        )
        return parent

    def _open(
        self,
        sub_key: str,
        settings: dict | None = None,
        *,
        parent: tk.Misc | None = None,
        on_confirm=None,
        on_close=None,
        file_picker=None,
    ) -> BaseAppearancePopup:
        confirmed = []
        cb = on_confirm if on_confirm is not None else (lambda k, d: confirmed.append((k, d)))
        dlg = open_appearance_popup(
            parent or self.root,
            sub_key,
            settings if settings is not None else default_settings(),
            on_confirm=cb,
            on_close=on_close,
            file_picker=file_picker,
        )
        self._open_popups.append(dlg)
        self.root.update_idletasks()
        return dlg

    def _make_sample_image(self, filename: str, size: tuple[int, int] = (160, 100), color=(92, 134, 118)) -> Path:
        path = self.base / filename
        img = Image.new("RGB", size, color)
        img.save(path)
        return path

    # ---------- 1. 导出契约、无循环导入、对比度与零 Emoji ----------

    def test_01_factory_exports_and_no_circular_import(self):
        self.assertEqual(tuple(APPEARANCE_POPUP_CLASSES.keys()), APPEARANCE_SUBSECTION_KEYS)
        self.assertIs(APPEARANCE_POPUP_CLASSES["box_wallpaper"], BoxWallpaperDialog)
        self.assertIs(APPEARANCE_POPUP_CLASSES["box_border"], BoxBorderDialog)
        self.assertIs(APPEARANCE_POPUP_CLASSES["box_color"], BoxColorDialog)
        self.assertIs(APPEARANCE_POPUP_CLASSES["box_motion"], BoxMotionDialog)

        # appearance_popups 不得导入 settings_dialog
        src_text = (ROOT / "appearance_popups.py").read_text(encoding="utf-8")
        self.assertNotIn("import settings_dialog", src_text)
        self.assertNotIn("from settings_dialog", src_text)

        with self.assertRaises(ValueError):
            open_appearance_popup(self.root, "unknown_sub", default_settings(), on_confirm=lambda *_: None)

    def test_02_wcag_aa_contrast_and_zero_emoji(self):
        # 核心文字色与背景色全部满足 WCAG AA >= 4.5:1
        pairs = [
            (ap.INK, ap.BG_CONTENT),
            (ap.INK, ap.BG_CARD),
            (ap.INK, ap.BG_INPUT),
            (ap.INK, ap.BG_HOVER),
            (ap.INK2, ap.BG_CONTENT),
            (ap.INK2, ap.BG_CARD),
            (ap.INK2, ap.BG_BTN_SEC),
            (ap.INK2, ap.BG_HOVER),
            (ap.INK3, ap.BG_CONTENT),
            (ap.INK3, ap.BG_CARD),
            (ap.INK3, ap.BG_HOVER),
            (ap.ACCENT_DARK, ap.BG_CONTENT),
            (ap.ACCENT_DARK, ap.BG_CARD),
            (ap.ACCENT_DARK, ap.BG_ACTIVE),
            (ap.GREEN, ap.BG_CONTENT),
            (ap.GREEN, ap.BG_CARD),
            (ap.WHITE_WARM, ap.DARK),
            (ap.WHITE_WARM, ap.ACCENT_DARK),
        ]
        for fg, bg in pairs:
            ratio = contrast_ratio(fg, bg)
            self.assertGreaterEqual(ratio, 4.5, f"对比度不足: {fg} on {bg} = {ratio:.2f}")

        # 4 个弹窗全部文本零 Emoji
        for sub_key in APPEARANCE_SUBSECTION_KEYS:
            dlg = self._open(sub_key)
            for txt in _collect_all_widget_texts(dlg):
                self.assertFalse(_contains_emoji(txt), f"{sub_key} 出现 Emoji: {txt!r}")
            dlg.close()

    def test_03_high_dpi_and_small_screen_clamping(self):
        for wp, hp, scale in ((800, 520, 1.0), (1366, 768, 1.5), (1280, 720, 2.0)):
            parent = self._make_parent(wp=wp, hp=hp, scale=scale)
            for sub_key in APPEARANCE_SUBSECTION_KEYS:
                dlg = self._open(sub_key, parent=parent)
                self.assertLessEqual(dlg.win_w, wp - dlg._s(24))
                self.assertLessEqual(dlg.win_h, hp - dlg._s(24))
                geom = dlg._compute_geometry()
                size_part, x_str, y_str = geom.split("+")
                w_str, h_str = size_part.split("x")
                gx, gy, gw, gh = int(x_str), int(y_str), int(w_str), int(h_str)
                self.assertGreaterEqual(gx, 0)
                self.assertGreaterEqual(gy, 0)
                self.assertLessEqual(gx + gw, wp)
                self.assertLessEqual(gy + gh, hp)
                dlg.close()
            parent.destroy()

    # ---------- 2. BoxWallpaperDialog 测试 ----------

    def test_04_wallpaper_dialog_pick_preview_clear_validate_confirm(self):
        img_png = self._make_sample_image("sample.png")
        img_webp = self._make_sample_image("sample.webp", size=(120, 120), color=(180, 110, 75))
        picked_queue = [str(img_png), str(img_webp)]

        confirmed: list[tuple[str, dict]] = []
        closed_keys: list[str] = []

        dlg = self._open(
            "box_wallpaper",
            on_confirm=lambda k, d: confirmed.append((k, d)),
            on_close=lambda k: closed_keys.append(k),
            file_picker=lambda: picked_queue.pop(0),
        )
        self.assertIsInstance(dlg, BoxWallpaperDialog)
        self.assertEqual(dlg._preview_mode_tag, "fallback")
        self.assertIsNone(dlg._preview_photo)

        # 选图 -> 自动填充并开启开关，Pillow 合成预览图
        dlg.pick_image()
        self.assertTrue(dlg.draft["enabled"])
        self.assertEqual(dlg.draft["image_path"], str(img_png))
        self.assertEqual(dlg._preview_mode_tag, "image")
        self.assertIsNotNone(dlg._preview_photo)

        # 切换填充模式、透明度与遮罩实时刷新不异常
        for mode in ("cover", "contain", "tile"):
            dlg.fit_seg.set_value(mode, notify=True)
            self.assertEqual(dlg._preview_mode_tag, "image")
        dlg.opacity_slider.set_value(62, notify=True)
        for scrim in ("warm", "dark", "none"):
            dlg.scrim_seg.set_value(scrim, notify=True)
        dlg.scrim_opacity_slider.set_value(55, notify=True)
        dlg.scrim_seg.set_value("warm", notify=True)

        # 更换 WebP 图片也正常工作
        dlg.pick_image()
        self.assertEqual(dlg.draft["image_path"], str(img_webp))
        self.assertEqual(dlg._preview_mode_tag, "image")

        # 写入不存在路径 -> 确定时拦截并保留输入不关闭
        bad_path = str(self.base / "missing.png")
        dlg.path_var.set(bad_path)
        self.assertEqual(dlg._preview_mode_tag, "fallback")
        self.assertFalse(dlg.confirm())
        self.assertFalse(dlg.is_closed)
        self.assertEqual(confirmed, [])
        self.assertTrue(dlg.path_error_var.get())
        self.assertEqual(dlg.path_var.get(), bad_path)

        # 损坏图片文件 -> 优雅降级宣纸底纹不崩溃
        corrupt = self.base / "corrupt.png"
        corrupt.write_bytes(b"not a real png image")
        dlg.path_var.set(str(corrupt))
        self.assertEqual(dlg._preview_mode_tag, "fallback")
        self.assertIsNone(dlg._preview_photo)

        # 一键清除图片 -> 回退宣纸底纹并允许正常确认
        dlg.clear_image()
        self.assertEqual(dlg.draft["image_path"], "")
        self.assertEqual(dlg.path_var.get(), "")
        self.assertEqual(dlg._preview_mode_tag, "fallback")

        # 恢复选图并确认提交
        dlg.path_var.set(str(img_png))
        self.assertTrue(dlg.confirm())
        self.assertTrue(dlg.is_closed)
        self.assertEqual(len(confirmed), 1)
        sub_key, payload = confirmed[0]
        self.assertEqual(sub_key, "box_wallpaper")
        self.assertTrue(payload["enabled"])
        self.assertEqual(payload["image_path"], str(img_png))
        self.assertEqual(payload["fit_mode"], "tile")
        self.assertEqual(payload["opacity_percent"], 62)
        self.assertEqual(payload["scrim_color"], "warm")
        self.assertEqual(payload["scrim_opacity"], 55)
        self.assertEqual(closed_keys, ["box_wallpaper"])

    def test_05_wallpaper_cancel_and_reset_defaults(self):
        img_png = self._make_sample_image("bg.png")
        init = default_settings()
        init["appearance"]["box_wallpaper"].update({
            "enabled": True,
            "image_path": str(img_png),
            "fit_mode": "contain",
            "opacity_percent": 50,
            "scrim_color": "dark",
            "scrim_opacity": 60,
        })

        confirmed = []
        zero_arg_closed = []
        dlg = self._open(
            "box_wallpaper",
            init,
            on_confirm=lambda k, d: confirmed.append((k, d)),
            on_close=lambda: zero_arg_closed.append(True),
        )
        # 恢复本项默认不直接提交，但控件与草稿回到默认
        dlg.reset_defaults()
        self.assertEqual(dlg.draft, default_appearance_subsection("box_wallpaper"))
        self.assertFalse(dlg.enabled_switch.value)
        self.assertEqual(dlg.path_var.get(), "")
        self.assertEqual(confirmed, [])

        # 点取消不触发 on_confirm，并触发 0 参 on_close
        dlg.cancel()
        self.assertTrue(dlg.is_closed)
        self.assertEqual(confirmed, [])
        self.assertEqual(zero_arg_closed, [True])

    # ---------- 3. BoxBorderDialog 测试 ----------

    def test_06_border_dialog_styles_preview_validation_and_confirm(self):
        confirmed = []
        dlg = self._open("box_border", on_confirm=lambda k, d: confirmed.append((k, d)))
        self.assertIsInstance(dlg, BoxBorderDialog)

        # 验证 4 种样式的实时预览图元
        dlg.style_seg.set_value("solid", notify=True)
        self.assertEqual(len(dlg.preview_canvas.find_withtag("border_preview")), 1)
        dlg.style_seg.set_value("dashed", notify=True)
        self.assertEqual(len(dlg.preview_canvas.find_withtag("border_preview")), 1)
        dlg.style_seg.set_value("double", notify=True)
        self.assertEqual(len(dlg.preview_canvas.find_withtag("border_preview")), 2)
        dlg.style_seg.set_value("none", notify=True)
        self.assertEqual(len(dlg.preview_canvas.find_withtag("border_preview")), 0)

        # 调节粗细与快捷色板（自动切 custom）
        dlg.style_seg.set_value("double", notify=True)
        dlg.width_slider.set_value(3, notify=True)
        dlg.select_swatch("#c6502f")
        self.assertEqual(dlg.draft["color_mode"], "custom")
        self.assertEqual(dlg.draft["custom_color"], "#c6502f")

        # 非法 HEX 拦截提交并显示错误
        dlg.set_custom_color("#12345")
        self.assertFalse(dlg.confirm())
        self.assertFalse(dlg.is_closed)
        self.assertTrue(dlg.color_swatch.error_var.get())
        self.assertEqual(confirmed, [])

        # 修正为合法大写 HEX，提交后规范为小写
        dlg.set_custom_color("#5F8068")
        self.assertTrue(dlg.confirm())
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(confirmed[0][0], "box_border")
        self.assertEqual(confirmed[0][1], {
            "style": "double",
            "width": 3,
            "color_mode": "custom",
            "custom_color": "#5f8068",
        })

    # ---------- 4. BoxColorDialog 测试 ----------

    def test_07_color_dialog_presets_custom_hex_and_preserve_badges(self):
        confirmed = []
        dlg = self._open("box_color", on_confirm=lambda k, d: confirmed.append((k, d)))
        self.assertIsInstance(dlg, BoxColorDialog)

        # 切换预设自动同步 3 组颜色
        dlg.select_preset("ink_mist")
        self.assertEqual(dlg.draft["preset"], "ink_mist")
        self.assertEqual(dlg.draft["card_bg"], THEME_PRESETS["ink_mist"]["card"])
        self.assertEqual(dlg.draft["inbox_bg"], THEME_PRESETS["ink_mist"]["inbox"])
        self.assertEqual(dlg.draft["accent_color"], THEME_PRESETS["ink_mist"]["accent"])

        # 切换到「液体玻璃」预设可生成实时折射预览，且独立编号徽章色保持原样
        dlg.select_preset("liquid_glass")
        self.assertEqual(dlg.draft["preset"], "liquid_glass")
        self.assertEqual(dlg.preset_seg.value, "liquid_glass")
        self.assertEqual(len(dlg.preview_canvas.find_withtag("preview_glass_box")), 1)
        self.assertEqual(len(dlg.preview_canvas.find_withtag("preview_glass_inbox")), 1)
        self.assertEqual(len(dlg.preview_canvas.find_withtag("preview_glass_bg")), 1)

        # 独立编号徽章色保持各自原色，不随盒体底色变化
        expected_badge_tones = {
            "01": BOX_BADGE_COLORS["coral"]["tone"],
            "02": BOX_BADGE_COLORS["amber"]["tone"],
            "03": BOX_BADGE_COLORS["sage"]["tone"],
            "04": BOX_BADGE_COLORS["indigo"]["tone"],
        }
        for num, tone in expected_badge_tones.items():
            items = dlg.preview_canvas.find_withtag(f"badge_sample_{num}")
            self.assertEqual(len(items), 1)
            self.assertEqual(dlg.preview_canvas.itemcget(items[0], "fill").lower(), tone.lower())

        # 手动改色自动切到 custom 模式
        dlg.set_color_field("card_bg", "#FDF6E9")
        self.assertEqual(dlg.draft["preset"], "custom")
        self.assertEqual(dlg.preset_seg.value, "custom")

        # 非法 HEX 拦截
        dlg.set_color_field("accent_color", "not-a-color")
        self.assertFalse(dlg.confirm())
        self.assertFalse(dlg.is_closed)
        self.assertTrue(dlg.color_rows["accent_color"].error_var.get())
        self.assertEqual(confirmed, [])

        # 修正后确认提交，并验证 preserve_box_badges=True 与徽章色仍不变
        dlg.set_color_field("inbox_bg", "#F4EAD8")
        dlg.set_color_field("accent_color", "#9A6B21")
        for num, tone in expected_badge_tones.items():
            items = dlg.preview_canvas.find_withtag(f"badge_sample_{num}")
            self.assertEqual(dlg.preview_canvas.itemcget(items[0], "fill").lower(), tone.lower())

        self.assertTrue(dlg.confirm())
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(confirmed[0][0], "box_color")
        self.assertEqual(confirmed[0][1], {
            "preset": "custom",
            "card_bg": "#fdf6e9",
            "inbox_bg": "#f4ead8",
            "accent_color": "#9a6b21",
            "preserve_box_badges": True,
        })

    # ---------- 5. BoxMotionDialog 测试 ----------

    def test_08_motion_dialog_toggles_speed_preview_and_timer_cleanup(self):
        confirmed = []
        dlg = self._open("box_motion", on_confirm=lambda k, d: confirmed.append((k, d)))
        self.assertIsInstance(dlg, BoxMotionDialog)

        # 切换速度与试播动效
        dlg.speed_seg.set_value("fast", notify=True)
        dlg.play_preview()
        self.assertTrue(dlg.is_animating)
        self.assertGreater(len(dlg._after_ids), 0)

        # 重复点击安全打断并重新试播
        dlg.play_preview()
        self.assertTrue(dlg.is_animating)
        self.assertEqual(len(dlg._after_ids), 1)

        # 调整细分开关并测试关闭总开关后试播不进入循环
        dlg.fold_switch.set_value(False, notify=True)
        dlg.hover_switch.set_value(True, notify=True)
        dlg.snap_switch.set_value(False, notify=True)
        self.assertFalse(dlg.is_animating)

        dlg.enabled_switch.set_value(False, notify=True)
        dlg.play_preview()
        self.assertFalse(dlg.is_animating)

        # 重新打开总开关，设为 smooth 并启动试播，直接点确定关闭 -> 所有定时器被安全清理
        dlg.enabled_switch.set_value(True, notify=True)
        dlg.speed_seg.set_value("smooth", notify=True)
        dlg.play_preview()
        self.assertTrue(dlg.is_animating)
        self.assertTrue(dlg.confirm())
        self.assertTrue(dlg.is_closed)
        self.assertFalse(dlg.is_animating)
        self.assertEqual(len(dlg._after_ids), 0)

        # 推进事件循环确保无遗留回调触发 TclError
        self.root.update()
        self.assertEqual(confirmed, [(
            "box_motion",
            {
                "enabled": True,
                "fold_animation": False,
                "hover_feedback": True,
                "snap_animation": False,
                "speed": "smooth",
            },
        )])

    # ---------- 6. 与 merge_appearance_subsection 联动：仅更新当前子块不丢其他页草稿 ----------

    def test_09_confirm_merges_atomically_without_losing_other_drafts(self):
        draft_all = default_settings()
        draft_all["audio"]["master_volume"] = 88
        draft_all["ai"]["model"] = "deepseek-chat"
        draft_all["appearance"]["box_motion"]["speed"] = "fast"

        merged_holder = []

        def on_confirm(sub_key, sub_data):
            merged_holder.append(merge_appearance_subsection(draft_all, sub_key, sub_data))

        dlg = self._open("box_color", draft_all, on_confirm=on_confirm)
        dlg.select_preset("celadon")
        self.assertTrue(dlg.confirm())

        self.assertEqual(len(merged_holder), 1)
        merged = merged_holder[0]
        self.assertEqual(merged["appearance"]["box_color"]["preset"], "celadon")
        self.assertEqual(merged["appearance"]["theme"], "celadon")
        # 其他页面与其他外观子项草稿完整保留
        self.assertEqual(merged["audio"]["master_volume"], 88)
        self.assertEqual(merged["ai"]["model"], "deepseek-chat")
        self.assertEqual(merged["appearance"]["box_motion"]["speed"], "fast")

    def test_10_shortcuts_cancel_picker_empty_and_all_resets(self):
        # 1. 壁纸选择器取消返回空字符串时，保留原路径且不误改状态
        img_png = self._make_sample_image("keep.png")
        init = default_settings()
        init["appearance"]["box_wallpaper"]["enabled"] = True
        init["appearance"]["box_wallpaper"]["image_path"] = str(img_png)

        confirmed = []
        dlg = self._open(
            "box_wallpaper",
            init,
            on_confirm=lambda k, d: confirmed.append((k, d)),
            file_picker=lambda: "",
        )
        dlg.pick_image()
        self.assertEqual(dlg.draft["image_path"], str(img_png))
        # 1b. Esc 快捷键与 WM_DELETE_WINDOW 均绑定并执行取消关闭（不触发 on_confirm）
        self.assertTrue(dlg.bind("<Escape>"))
        wm_del = dlg.protocol("WM_DELETE_WINDOW")
        self.assertTrue(wm_del)
        self.assertEqual(dlg._on_escape(), "break")
        self.assertTrue(dlg.is_closed)
        self.assertEqual(confirmed, [])

        # 1c. 窗口右上角关窗协议直接关闭且不触发 on_confirm
        dlg_wm = self._open("box_wallpaper", init, on_confirm=lambda k, d: confirmed.append((k, d)))
        dlg_wm.tk.call(dlg_wm.protocol("WM_DELETE_WINDOW"))
        self.assertTrue(dlg_wm.is_closed)
        self.assertEqual(confirmed, [])

        # 2. Ctrl+S 快捷键与「确定」「取消」「恢复本项默认」按钮链路
        dlg2 = self._open("box_border", init, on_confirm=lambda k, d: confirmed.append((k, d)))
        dlg2.style_seg.set_value("dashed", notify=True)
        self.assertTrue(dlg2.bind("<Control-s>"))
        self.assertTrue(dlg2.bind("<Control-S>"))
        self.assertEqual(dlg2._on_ctrl_s(), "break")
        self.assertTrue(dlg2.is_closed)
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(confirmed[0][1]["style"], "dashed")

        # 3. 4 个弹窗按钮 invoke（恢复本项默认 / 取消）与幂等 close()
        for sub_key in APPEARANCE_SUBSECTION_KEYS:
            d = self._open(sub_key)
            d.reset_btn.invoke()
            self.assertEqual(d.draft, default_appearance_subsection(sub_key))
            d.cancel_btn.invoke()
            d.close()
            self.assertTrue(d.is_closed)


if __name__ == "__main__":
    unittest.main()
