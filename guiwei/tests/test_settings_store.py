# -*- coding: utf-8 -*-
"""settings_store 单元测试：覆盖 10 项一级导航、4 项外观二级导航、深度清洗、旧版迁移与校验。"""

from __future__ import annotations

import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from settings_store import (  # noqa: E402
    APPEARANCE_SUBSECTIONS,
    APPEARANCE_SUBSECTION_KEYS,
    AUDIO_BAR_COLOR_PRESETS,
    BOX_MOTION_SPEED_MAP,
    BOX_WALLPAPER_SCRIMS,
    CORNER_RADIUS_MAP,
    DEFAULT_SETTINGS,
    SECTION_KEYS,
    SETTINGS_SECTIONS,
    SPACING_MAP,
    THEME_PRESETS,
    SettingsStore,
    default_appearance_subsection,
    default_settings,
    is_valid_hex_color,
    merge_appearance_subsection,
    normalize_appearance_subsection,
    normalize_hex_color,
    normalize_settings,
    resolve_appearance_palette,
    validate_appearance_subsection,
    validate_settings,
)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


class SettingsStoreSchemaTests(unittest.TestCase):
    def setUp(self):
        self.base = TMP / ("store-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = SettingsStore(self.base)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_sections_metadata_order_and_labels(self):
        keys = [s["key"] for s in SETTINGS_SECTIONS]
        labels = [s["label"] for s in SETTINGS_SECTIONS]
        self.assertEqual(
            keys,
            [
                "appearance",
                "wallpaper",
                "pet",
                "audio",
                "audio_bar",
                "interaction",
                "ai",
                "popup",
                "clipboard",
                "general",
            ],
        )
        self.assertEqual(
            labels,
            ["外观", "壁纸", "桌宠", "音频", "音频条", "操作", "AI", "弹窗", "剪切板", "设置"],
        )
        self.assertEqual(SECTION_KEYS, tuple(keys))
        self.assertEqual(tuple(DEFAULT_SETTINGS.keys()), SECTION_KEYS)
        for sec in SETTINGS_SECTIONS:
            self.assertTrue(sec["kicker"])
            self.assertTrue(sec["subtitle"])

    def test_appearance_subsections_metadata_and_compat_constants(self):
        sub_keys = [s["key"] for s in APPEARANCE_SUBSECTIONS]
        sub_labels = [s["label"] for s in APPEARANCE_SUBSECTIONS]
        self.assertEqual(sub_keys, ["box_wallpaper", "box_border", "box_color", "box_motion"])
        self.assertEqual(sub_labels, ["收纳盒壁纸", "收纳盒边框", "收纳盒颜色", "收纳盒动效"])
        self.assertEqual(APPEARANCE_SUBSECTION_KEYS, tuple(sub_keys))

        # 确认兼容常量与新增预设完整可用
        for preset_key in ("xuanzhi", "celadon", "frost", "ink_mist", "liquid_glass"):
            self.assertIn(preset_key, THEME_PRESETS)
            p = THEME_PRESETS[preset_key]
            for ck in ("card", "inbox", "inbox_border", "accent"):
                self.assertTrue(is_valid_hex_color(p[ck]), f"{preset_key}.{ck} invalid")
        self.assertEqual(CORNER_RADIUS_MAP, {"soft": 22, "classic": 14, "sharp": 8})
        self.assertEqual(SPACING_MAP, {"compact": (14, 12), "standard": (20, 18), "spacious": (28, 24)})
        self.assertEqual(set(AUDIO_BAR_COLOR_PRESETS.keys()), {"cinnabar", "ink", "celadon"})
        self.assertEqual(set(BOX_MOTION_SPEED_MAP.keys()), {"fast", "normal", "smooth"})
        self.assertEqual(set(BOX_WALLPAPER_SCRIMS.keys()), {"warm", "dark", "none"})

    def test_hex_color_validation_and_normalization(self):
        self.assertTrue(is_valid_hex_color("#c6502f"))
        self.assertTrue(is_valid_hex_color(" #FFFDF8 "))
        self.assertTrue(is_valid_hex_color("#00aB9f"))

        for bad in ("", "c6502f", "#fff", "#12345", "#1234567", "#zzzzzz", None, 123456, True):
            self.assertFalse(is_valid_hex_color(bad), f"expected invalid for {bad!r}")

        self.assertEqual(normalize_hex_color(" #C6502F ", "#000000"), "#c6502f")
        self.assertEqual(normalize_hex_color("bad", "#d7ccb8"), "#d7ccb8")

    def test_default_settings_deep_copy_and_schema_defaults(self):
        d1 = default_settings()
        d2 = default_settings()
        d1["appearance"]["box_wallpaper"]["enabled"] = True
        d1["wallpaper"]["dim_percent"] = 50
        self.assertFalse(d2["appearance"]["box_wallpaper"]["enabled"])
        self.assertEqual(d2["wallpaper"]["dim_percent"], 15)

        # 验证新增顶层默认值
        self.assertEqual(
            d2["wallpaper"],
            {
                "enabled": False,
                "image_path": "",
                "fit_mode": "cover",
                "dim_percent": 15,
                "blur_level": "none",
                "pause_on_battery": True,
                "source_mode": "image",
                "engine_exe": "",
                "active_project_json": "",
                "active_title": "",
                "target_monitor": "primary",
                "muted": False,
                "auto_apply_on_start": False,
            },
        )
        self.assertEqual(
            d2["audio_bar"],
            {
                "enabled": False,
                "sound_ripple_enabled": True,
                "style": "bars",
                "position": "bottom",
                "bar_count": 28,
                "height_px": 56,
                "sensitivity": 65,
                "color_mode": "cinnabar",
                "custom_color": "#c6502f",
                "opacity_percent": 82,
            },
        )
        self.assertEqual(
            d2["general"],
            {
                "launch_at_startup": False,
                "minimize_to_tray": True,
                "check_updates": False,
                "language": "zh_CN",
                "backup_interval_days": 7,
                "telemetry_opt_in": False,
                "settings_ui_theme": "night",
            },
        )

        # 验证外观 4 个嵌套子块默认值
        app = d2["appearance"]
        self.assertEqual(app["box_wallpaper"]["opacity_percent"], 78)
        self.assertEqual(app["box_wallpaper"]["scrim_opacity"], 45)
        self.assertEqual(app["box_border"], {"style": "solid", "width": 1, "color_mode": "theme", "custom_color": "#d7ccb8", "flow_glow": False})
        self.assertTrue(app["box_color"]["preserve_box_badges"])
        self.assertEqual(app["box_motion"]["speed"], "normal")

        # 单独获取外观子块默认值
        sub = default_appearance_subsection("box_border")
        sub["width"] = 4
        self.assertEqual(DEFAULT_SETTINGS["appearance"]["box_border"]["width"], 1)
        with self.assertRaises(ValueError):
            default_appearance_subsection("unknown_sub")

    def test_backward_compatibility_with_legacy_v1_settings_json(self):
        legacy = {
            "version": 1,
            "appearance": {
                "theme": "celadon",
                "corner_style": "sharp",
                "spacing_density": "spacious",
                "show_box_index": False,
                "toolbar_desktop_only": False,
            },
            "pet": {"enabled": True, "scale_percent": 120},
            "audio": {"master_volume": 42},
            "interaction": {"snap_threshold": 60, "wheel_step": 2},
            "ai": {"provider": "deepseek", "model": "deepseek-chat"},
            "popup": {"toast_duration_ms": 10000},
            "clipboard": {"max_history": 90, "hotkey": "Alt+V"},
        }
        (self.base / "settings.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

        loaded = self.store.load()
        # 旧字段完整保留
        self.assertEqual(loaded["appearance"]["theme"], "celadon")
        self.assertEqual(loaded["appearance"]["corner_style"], "sharp")
        self.assertEqual(loaded["appearance"]["spacing_density"], "spacious")
        self.assertFalse(loaded["appearance"]["show_box_index"])
        self.assertFalse(loaded["appearance"]["toolbar_desktop_only"])
        self.assertEqual(loaded["pet"]["scale_percent"], 120)
        self.assertEqual(loaded["audio"]["master_volume"], 42)
        self.assertEqual(loaded["clipboard"]["hotkey"], "Alt+V")

        # 旧版 theme 自动同步至 box_color 预设与配色
        bc = loaded["appearance"]["box_color"]
        self.assertEqual(bc["preset"], "celadon")
        self.assertEqual(bc["card_bg"], THEME_PRESETS["celadon"]["card"])
        self.assertEqual(bc["inbox_bg"], THEME_PRESETS["celadon"]["inbox"])
        self.assertEqual(bc["accent_color"], THEME_PRESETS["celadon"]["accent"])
        self.assertTrue(bc["preserve_box_badges"])

        # 新增一级分类与外观其他子块自动补全默认值
        self.assertEqual(loaded["wallpaper"], DEFAULT_SETTINGS["wallpaper"])
        self.assertEqual(loaded["audio_bar"], DEFAULT_SETTINGS["audio_bar"])
        self.assertEqual(loaded["general"], DEFAULT_SETTINGS["general"])
        self.assertEqual(loaded["appearance"]["box_wallpaper"], DEFAULT_SETTINGS["appearance"]["box_wallpaper"])
        self.assertEqual(loaded["appearance"]["box_border"], DEFAULT_SETTINGS["appearance"]["box_border"])
        self.assertEqual(loaded["appearance"]["box_motion"], DEFAULT_SETTINGS["appearance"]["box_motion"])

    def test_normalize_clamps_deep_nested_and_recovers_bad_types(self):
        raw = {
            "appearance": {
                "theme": "bad_theme",
                "box_wallpaper": {
                    "enabled": "yes",
                    "image_path": "  C:/pics/bg.png  ",
                    "fit_mode": "stretch",  # box_wallpaper 不支持 stretch，应回退 cover
                    "opacity_percent": 5,   # 下界 15
                    "scrim_color": "neon",  # 非法枚举回退 warm
                    "scrim_opacity": 999,   # 上界 85
                    "extra_field": "drop_me",
                },
                "box_border": {
                    "style": "double",
                    "width": 9,             # 上界 4
                    "color_mode": "custom",
                    "custom_color": " #AABBCC ",
                },
                "box_color": {
                    "preset": "custom",
                    "card_bg": "#F7F4EC",
                    "inbox_bg": "invalid_hex",
                    "accent_color": "#8E3B25",
                    "preserve_box_badges": "0",
                },
                "box_motion": {
                    "enabled": 0,
                    "fold_animation": "false",
                    "hover_feedback": "on",
                    "snap_animation": "off",
                    "speed": "turbo",       # 回退 normal
                },
            },
            "wallpaper": {
                "enabled": "true",
                "fit_mode": "stretch",
                "dim_percent": -10,         # 钳制 0
                "blur_level": "medium",
                "pause_on_battery": 0,
            },
            "audio_bar": {
                "enabled": True,
                "style": "wave",
                "position": "left",
                "bar_count": 999,           # 钳制 64
                "height_px": 10,            # 钳制 24
                "sensitivity": True,        # bool 不当作整数 1，应回退 65
                "color_mode": "custom",
                "custom_color": "not-hex",  # 回退 #c6502f
                "opacity_percent": float("nan"),  # 非有限数回退 82
            },
            "general": {
                "launch_at_startup": "1",
                "language": "en_US",
                "backup_interval_days": 0,  # 钳制 1
                "telemetry_opt_in": "yes",
            },
            "unknown_top": {"a": 1},
        }
        norm = normalize_settings(raw)
        self.assertNotIn("unknown_top", norm)

        bw = norm["appearance"]["box_wallpaper"]
        self.assertTrue(bw["enabled"])
        self.assertEqual(bw["image_path"], "C:/pics/bg.png")
        self.assertEqual(bw["fit_mode"], "cover")
        self.assertEqual(bw["opacity_percent"], 15)
        self.assertEqual(bw["scrim_color"], "warm")
        self.assertEqual(bw["scrim_opacity"], 85)
        self.assertNotIn("extra_field", bw)

        bb = norm["appearance"]["box_border"]
        self.assertEqual(bb["style"], "double")
        self.assertEqual(bb["width"], 4)
        self.assertEqual(bb["color_mode"], "custom")
        self.assertEqual(bb["custom_color"], "#aabbcc")

        bc = norm["appearance"]["box_color"]
        self.assertEqual(norm["appearance"]["theme"], "custom")
        self.assertEqual(bc["preset"], "custom")
        self.assertEqual(bc["card_bg"], "#f7f4ec")
        self.assertEqual(bc["inbox_bg"], "#f8f2e7")  # 回退默认
        self.assertEqual(bc["accent_color"], "#8e3b25")
        self.assertFalse(bc["preserve_box_badges"])

        bm = norm["appearance"]["box_motion"]
        self.assertFalse(bm["enabled"])
        self.assertFalse(bm["fold_animation"])
        self.assertTrue(bm["hover_feedback"])
        self.assertFalse(bm["snap_animation"])
        self.assertEqual(bm["speed"], "normal")

        wp = norm["wallpaper"]
        self.assertTrue(wp["enabled"])
        self.assertEqual(wp["fit_mode"], "stretch")
        self.assertEqual(wp["dim_percent"], 0)
        self.assertEqual(wp["blur_level"], "medium")
        self.assertFalse(wp["pause_on_battery"])

        ab = norm["audio_bar"]
        self.assertTrue(ab["enabled"])
        self.assertEqual(ab["style"], "wave")
        self.assertEqual(ab["position"], "left")
        self.assertEqual(ab["bar_count"], 64)
        self.assertEqual(ab["height_px"], 24)
        self.assertEqual(ab["sensitivity"], 65)
        self.assertEqual(ab["custom_color"], "#c6502f")
        self.assertEqual(ab["opacity_percent"], 82)

        gen = norm["general"]
        self.assertTrue(gen["launch_at_startup"])
        self.assertEqual(gen["language"], "en_US")
        self.assertEqual(gen["backup_interval_days"], 1)
        self.assertTrue(gen["telemetry_opt_in"])

        # 验证 flow_glow 布尔清洗与默认兼容
        self.assertFalse(normalize_settings({"appearance": {"box_border": {}}})["appearance"]["box_border"]["flow_glow"])
        self.assertTrue(normalize_settings({"appearance": {"box_border": {"flow_glow": "yes"}}})["appearance"]["box_border"]["flow_glow"])
        self.assertFalse(normalize_settings({"appearance": {"box_border": {"flow_glow": "bad"}}})["appearance"]["box_border"]["flow_glow"])
        broken_sub = normalize_settings({"appearance": {"box_border": "broken", "box_motion": None}})
        self.assertEqual(broken_sub["appearance"]["box_border"], DEFAULT_SETTINGS["appearance"]["box_border"])
        self.assertEqual(broken_sub["appearance"]["box_motion"], DEFAULT_SETTINGS["appearance"]["box_motion"])

    def test_theme_and_box_color_preset_coordination(self):
        # 1. 仅修改旧字段 appearance.theme（常见旧代码/旧测试路径）
        d = default_settings()
        d["appearance"]["theme"] = "frost"
        n1 = normalize_settings(d)
        self.assertEqual(n1["appearance"]["theme"], "frost")
        self.assertEqual(n1["appearance"]["box_color"]["preset"], "frost")
        self.assertEqual(n1["appearance"]["box_color"]["card_bg"], THEME_PRESETS["frost"]["card"])

        # 2. 修改 box_color.preset -> 同步 appearance.theme 与对应色板
        d2 = default_settings()
        d2["appearance"]["box_color"]["preset"] = "ink_mist"
        n2 = normalize_settings(d2)
        self.assertEqual(n2["appearance"]["theme"], "ink_mist")
        self.assertEqual(n2["appearance"]["box_color"]["card_bg"], THEME_PRESETS["ink_mist"]["card"])
        self.assertEqual(n2["appearance"]["box_color"]["inbox_bg"], THEME_PRESETS["ink_mist"]["inbox"])
        self.assertEqual(n2["appearance"]["box_color"]["accent_color"], THEME_PRESETS["ink_mist"]["accent"])

        # 3. 预设模式下强制对齐预设色值
        n3 = normalize_settings({
            "appearance": {
                "box_color": {
                    "preset": "celadon",
                    "card_bg": "#111111",
                }
            }
        })
        self.assertEqual(n3["appearance"]["theme"], "celadon")
        self.assertEqual(n3["appearance"]["box_color"]["card_bg"], THEME_PRESETS["celadon"]["card"])

        # 4. 自定义模式下保留合法 HEX
        n4 = normalize_settings({
            "appearance": {
                "box_color": {
                    "preset": "custom",
                    "card_bg": "#FBF7EF",
                    "inbox_bg": "#EFE6D8",
                    "accent_color": "#9A3C24",
                }
            }
        })
        self.assertEqual(n4["appearance"]["theme"], "custom")
        self.assertEqual(n4["appearance"]["box_color"]["card_bg"], "#fbf7ef")
        self.assertEqual(n4["appearance"]["box_color"]["inbox_bg"], "#efe6d8")
        self.assertEqual(n4["appearance"]["box_color"]["accent_color"], "#9a3c24")

    def test_resolve_appearance_palette(self):
        # 预设 + 主题边框色
        cfg = default_settings()
        cfg["appearance"]["theme"] = "celadon"
        pal = resolve_appearance_palette(cfg)
        self.assertEqual(pal["preset"], "celadon")
        self.assertEqual(pal["label"], "雅青瓷")
        self.assertEqual(pal["card"], THEME_PRESETS["celadon"]["card"])
        self.assertEqual(pal["card_bg"], THEME_PRESETS["celadon"]["card"])
        self.assertEqual(pal["inbox"], THEME_PRESETS["celadon"]["inbox"])
        self.assertEqual(pal["inbox_bg"], THEME_PRESETS["celadon"]["inbox"])
        self.assertEqual(pal["accent_color"], THEME_PRESETS["celadon"]["accent"])
        self.assertEqual(pal["border_color"], THEME_PRESETS["celadon"]["inbox_border"])
        self.assertEqual(pal["inbox_border"], THEME_PRESETS["celadon"]["inbox_border"])
        self.assertTrue(pal["preserve_box_badges"])

        # 自定义边框色覆盖 border_color，但 theme_border 仍保留预设值
        cfg["appearance"]["box_border"]["color_mode"] = "custom"
        cfg["appearance"]["box_border"]["custom_color"] = "#667788"
        pal2 = resolve_appearance_palette(cfg)
        self.assertEqual(pal2["border_color"], "#667788")
        self.assertEqual(pal2["inbox_border"], "#667788")
        self.assertEqual(pal2["theme_border"], THEME_PRESETS["celadon"]["inbox_border"])

        # 自定义 box_color
        custom_cfg = merge_appearance_subsection(
            default_settings(),
            "box_color",
            {
                "preset": "custom",
                "card_bg": "#F9F4EA",
                "inbox_bg": "#EDE4D3",
                "accent_color": "#B34224",
                "preserve_box_badges": True,
            },
        )
        pal3 = resolve_appearance_palette(custom_cfg)
        self.assertEqual(pal3["preset"], "custom")
        self.assertEqual(pal3["label"], "自定义")
        self.assertEqual(pal3["card_bg"], "#f9f4ea")
        self.assertEqual(pal3["inbox_bg"], "#ede4d3")
        self.assertEqual(pal3["accent_color"], "#b34224")

        # 空输入安全回退默认
        self.assertEqual(resolve_appearance_palette(None)["preset"], "xuanzhi")

    def test_merge_appearance_subsection_is_atomic_and_preserves_other_drafts(self):
        draft = default_settings()
        # 模拟用户在其他页面有尚未保存（甚至正在编辑中未校验通过）的草稿
        draft["audio"]["master_volume"] = 25
        draft["ai"]["enabled"] = True
        draft["ai"]["provider"] = "custom"
        draft["ai"]["base_url"] = "typing-in-progress"
        draft["wallpaper"]["dim_percent"] = 40
        draft["appearance"]["corner_style"] = "sharp"
        draft["appearance"]["box_motion"]["speed"] = "smooth"

        # 独立边框弹窗点「确定」
        updated = merge_appearance_subsection(
            draft,
            "box_border",
            {"style": "dashed", "width": 3, "color_mode": "custom", "custom_color": "#8899AA"},
        )
        # 原始 draft 未被就地篡改
        self.assertEqual(draft["appearance"]["box_border"]["style"], "solid")
        self.assertEqual(draft["appearance"]["box_border"]["width"], 1)

        # 目标子块已更新并清洗
        self.assertEqual(updated["appearance"]["box_border"]["style"], "dashed")
        self.assertEqual(updated["appearance"]["box_border"]["width"], 3)
        self.assertEqual(updated["appearance"]["box_border"]["custom_color"], "#8899aa")

        # 其他页与外观其他字段未保存草稿完整保留
        self.assertEqual(updated["audio"]["master_volume"], 25)
        self.assertEqual(updated["ai"]["base_url"], "typing-in-progress")
        self.assertEqual(updated["wallpaper"]["dim_percent"], 40)
        self.assertEqual(updated["appearance"]["corner_style"], "sharp")
        self.assertEqual(updated["appearance"]["box_motion"]["speed"], "smooth")

        # 独立颜色弹窗切预设 -> 同步 appearance.theme 且不破坏其他草稿
        updated2 = merge_appearance_subsection(updated, "box_color", {"preset": "ink_mist"})
        self.assertEqual(updated2["appearance"]["theme"], "ink_mist")
        self.assertEqual(updated2["appearance"]["box_color"]["card_bg"], THEME_PRESETS["ink_mist"]["card"])
        self.assertEqual(updated2["appearance"]["box_border"]["style"], "dashed")
        self.assertEqual(updated2["ai"]["base_url"], "typing-in-progress")

        with self.assertRaises(ValueError):
            merge_appearance_subsection(draft, "bad_sub", {})

    def test_validate_settings_and_subsections(self):
        # 默认配置合法
        ok, errs = validate_settings(default_settings())
        self.assertTrue(ok)
        self.assertEqual(errs, {})

        # 1. 自定义颜色非法校验（box_border / box_color / audio_bar）
        data = default_settings()
        data["appearance"]["box_border"]["color_mode"] = "custom"
        data["appearance"]["box_border"]["custom_color"] = "not-a-color"
        data["appearance"]["box_color"]["preset"] = "custom"
        data["appearance"]["box_color"]["card_bg"] = "#123"
        data["appearance"]["box_color"]["inbox_bg"] = "#gggggg"
        data["appearance"]["box_color"]["accent_color"] = "c6502f"
        data["audio_bar"]["color_mode"] = "custom"
        data["audio_bar"]["custom_color"] = "#xyz123"
        ok, errs = validate_settings(data)
        self.assertFalse(ok)
        self.assertIn("appearance.box_border.custom_color", errs)
        self.assertIn("appearance.box_color.card_bg", errs)
        self.assertIn("appearance.box_color.inbox_bg", errs)
        self.assertIn("appearance.box_color.accent_color", errs)
        self.assertIn("audio_bar.custom_color", errs)

        # 子块单独校验接口
        sub_ok, sub_errs = validate_appearance_subsection("box_border", data["appearance"]["box_border"])
        self.assertFalse(sub_ok)
        self.assertIn("custom_color", sub_errs)
        sub_ok2, sub_errs2 = validate_appearance_subsection("box_color", data["appearance"]["box_color"])
        self.assertFalse(sub_ok2)
        self.assertEqual(set(sub_errs2.keys()), {"card_bg", "inbox_bg", "accent_color"})

        # 非 custom 模式下不因隐藏的非法自定义色阻断保存
        data2 = default_settings()
        data2["audio_bar"]["color_mode"] = "cinnabar"
        data2["audio_bar"]["custom_color"] = "bad"
        data2["appearance"]["box_border"]["color_mode"] = "theme"
        data2["appearance"]["box_border"]["custom_color"] = "bad"
        ok2, errs2 = validate_settings(data2)
        self.assertTrue(ok2, errs2)

        # 2. 壁纸路径校验：允许清除为空，启用时拦截非法路径/不支持格式/目录/不存在文件
        wp_data = default_settings()
        wp_data["wallpaper"]["enabled"] = True
        wp_data["wallpaper"]["image_path"] = ""
        wp_data["appearance"]["box_wallpaper"]["enabled"] = True
        wp_data["appearance"]["box_wallpaper"]["image_path"] = ""
        ok_empty, errs_empty = validate_settings(wp_data)
        self.assertTrue(ok_empty, f"清空路径不应被拦截: {errs_empty}")

        # 指向不存在文件 -> 报错
        wp_data["wallpaper"]["image_path"] = str(self.base / "missing.png")
        wp_data["appearance"]["box_wallpaper"]["image_path"] = str(self.base / "missing_box.jpg")
        ok_miss, errs_miss = validate_settings(wp_data)
        self.assertFalse(ok_miss)
        self.assertIn("wallpaper.image_path", errs_miss)
        self.assertIn("appearance.box_wallpaper.image_path", errs_miss)

        # 指向目录 -> 报错
        wp_data["wallpaper"]["image_path"] = str(self.base)
        ok_dir, errs_dir = validate_settings(wp_data)
        self.assertFalse(ok_dir)
        self.assertIn("文件夹", errs_dir["wallpaper.image_path"])

        # 不支持的后缀 -> 报错
        txt_file = self.base / "note.txt"
        txt_file.write_text("hi", encoding="utf-8")
        wp_data["wallpaper"]["image_path"] = str(txt_file)
        ok_ext, errs_ext = validate_settings(wp_data)
        self.assertFalse(ok_ext)
        self.assertIn("PNG", errs_ext["wallpaper.image_path"])

        # 非法字符 -> 报错
        wp_data["wallpaper"]["image_path"] = "C:/bad<>path/a.png"
        ok_char, errs_char = validate_settings(wp_data)
        self.assertFalse(ok_char)
        self.assertIn("非法字符", errs_char["wallpaper.image_path"])

        # 真实存在图片文件 -> 通过
        img_file = self.base / "demo.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n")
        wp_data["wallpaper"]["image_path"] = str(img_file)
        wp_data["appearance"]["box_wallpaper"]["image_path"] = str(img_file)
        ok_valid, errs_valid = validate_settings(wp_data)
        self.assertTrue(ok_valid, errs_valid)

        # 关闭壁纸开关时，即使历史路径已不存在也不阻断保存
        wp_data["wallpaper"]["enabled"] = False
        wp_data["wallpaper"]["image_path"] = str(self.base / "deleted_later.png")
        wp_data["appearance"]["box_wallpaper"]["enabled"] = False
        wp_data["appearance"]["box_wallpaper"]["image_path"] = str(self.base / "deleted_box.png")
        ok_off, errs_off = validate_settings(wp_data)
        self.assertTrue(ok_off, errs_off)

    def test_store_save_load_roundtrip_and_corrupt_recovery(self):
        cfg = default_settings()
        cfg = merge_appearance_subsection(
            cfg,
            "box_wallpaper",
            {"enabled": True, "fit_mode": "tile", "opacity_percent": 65, "scrim_color": "dark", "scrim_opacity": 30},
        )
        cfg = merge_appearance_subsection(
            cfg,
            "box_border",
            {"style": "double", "width": 2, "color_mode": "custom", "custom_color": "#556677"},
        )
        cfg = merge_appearance_subsection(
            cfg,
            "box_color",
            {"preset": "custom", "card_bg": "#f9f5ee", "inbox_bg": "#eee6d8", "accent_color": "#b44324"},
        )
        cfg = merge_appearance_subsection(cfg, "box_motion", {"speed": "fast", "hover_feedback": False})
        cfg["wallpaper"]["dim_percent"] = 35
        cfg["audio_bar"]["bar_count"] = 40
        cfg["general"]["backup_interval_days"] = 14

        saved = self.store.save(cfg)
        loaded = self.store.load()
        self.assertEqual(loaded, saved)
        self.assertEqual(loaded["appearance"]["theme"], "custom")
        self.assertEqual(loaded["appearance"]["box_wallpaper"]["fit_mode"], "tile")
        self.assertEqual(loaded["appearance"]["box_border"]["custom_color"], "#556677")
        self.assertEqual(loaded["appearance"]["box_color"]["card_bg"], "#f9f5ee")
        self.assertEqual(loaded["appearance"]["box_motion"]["speed"], "fast")
        self.assertEqual(loaded["wallpaper"]["dim_percent"], 35)
        self.assertEqual(loaded["audio_bar"]["bar_count"], 40)
        self.assertEqual(loaded["general"]["backup_interval_days"], 14)

        # 确认磁盘 JSON 可解析且版本为 2，且未遗留 .tmp 文件
        raw_disk = json.loads((self.base / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(raw_disk["version"], 2)
        self.assertFalse((self.base / "settings.json.tmp").exists())

        # 损坏 JSON 与非 dict JSON 安全回退默认值
        (self.base / "settings.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(self.store.load(), default_settings())
        (self.base / "settings.json").write_text("[]", encoding="utf-8")
        self.assertEqual(self.store.load(), default_settings())

        # 子块归一化工具直接调用测试
        clean_sub = normalize_appearance_subsection("box_motion", {"speed": "smooth", "enabled": "false"})
        self.assertEqual(clean_sub["speed"], "smooth")
        self.assertFalse(clean_sub["enabled"])

    def test_audio_bar_sound_ripple_enabled_compat_sanitize_and_persist(self):
        # 1. 默认开启，且旧版仅含部分字段的 audio_bar 自动补全为 True
        self.assertTrue(default_settings()["audio_bar"]["sound_ripple_enabled"])
        compat = normalize_settings({"audio_bar": {"style": "wave"}})
        self.assertTrue(compat["audio_bar"]["sound_ripple_enabled"])
        self.assertEqual(compat["audio_bar"]["style"], "wave")

        # 2. 布尔类型清洗（字符串/数字/非法类型）
        for raw_val, expected in (
            (False, False),
            ("false", False),
            ("0", False),
            ("off", False),
            (0, False),
            (True, True),
            ("yes", True),
            ("on", True),
            (1, True),
            ("invalid-bool", True),
            (None, True),
        ):
            norm = normalize_settings({"audio_bar": {"sound_ripple_enabled": raw_val}})
            self.assertIs(norm["audio_bar"]["sound_ripple_enabled"], expected, f"raw={raw_val!r}")

        # 3. 持久化往返（关闭 -> 保存 -> 重载 -> 再开启）
        cfg = default_settings()
        cfg["audio_bar"]["sound_ripple_enabled"] = False
        saved = self.store.save(cfg)
        self.assertFalse(saved["audio_bar"]["sound_ripple_enabled"])
        self.assertFalse(self.store.load()["audio_bar"]["sound_ripple_enabled"])

        cfg["audio_bar"]["sound_ripple_enabled"] = True
        self.store.save(cfg)
        self.assertTrue(self.store.load()["audio_bar"]["sound_ripple_enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
