# -*- coding: utf-8 -*-
"""归位 · 设置存储与 Schema 校验模块（与界面解耦，原子持久化至 data_dir/settings.json）。"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from pathlib import Path
from typing import Any


SETTINGS_SECTIONS = (
    {
        "key": "appearance",
        "label": "外观",
        "kicker": "APPEARANCE",
        "subtitle": "精调收纳盒壁纸、边框、色调、动效与圆角留白布局。",
    },
    {
        "key": "wallpaper",
        "label": "壁纸",
        "kicker": "WALLPAPER",
        "subtitle": "配置壁纸预览效果、填充方式、暗化遮罩、柔化模糊与电池节能策略。",
    },
    {
        "key": "pet",
        "label": "桌宠",
        "kicker": "DESKTOP PET",
        "subtitle": "配置桌面伴侣的形象风格、缩放比例、停靠偏好与全屏避让规则。",
    },
    {
        "key": "audio",
        "label": "音频",
        "kicker": "AUDIO & SOUND",
        "subtitle": "控制归盒音效、通知提示音、全局音量与勿扰静音状态。",
    },
    {
        "key": "audio_bar",
        "label": "音频条",
        "kicker": "AUDIO BAR",
        "subtitle": "自定义桌面音频频谱条样式、停靠位置、柱数高度、灵敏度与配色。",
    },
    {
        "key": "interaction",
        "label": "操作",
        "kicker": "INTERACTION",
        "subtitle": "自定义收纳盒样式、四角吸附灵敏度、「归」印双击行为、滚轮步长与桌面图标接管。",
    },
    {
        "key": "ai",
        "label": "AI",
        "kicker": "AI ASSISTANT",
        "subtitle": "配置智能归类引擎、模型服务提供方、接口地址与分类建议策略。",
    },
    {
        "key": "popup",
        "label": "弹窗",
        "kicker": "POPUP & TOAST",
        "subtitle": "管理底部提示条停留时长、弹出位置、删除二次确认与防打扰规则。",
    },
    {
        "key": "clipboard",
        "label": "剪切板",
        "kicker": "CLIPBOARD",
        "subtitle": "设置剪切板历史容量、隐私过滤、图片缓存与快捷唤起方式。",
    },
    {
        "key": "general",
        "label": "设置",
        "kicker": "GENERAL",
        "subtitle": "管理启动偏好、托盘驻留、界面语言、自动备份周期与应用信息。",
    },
)

SECTION_KEYS = tuple(s["key"] for s in SETTINGS_SECTIONS)

APPEARANCE_SUBSECTIONS = (
    {
        "key": "box_wallpaper",
        "label": "收纳盒壁纸",
        "kicker": "BOX WALLPAPER",
        "subtitle": "为桌面收纳盒设置本地图片背景、填充方式与防遮字遮罩。",
    },
    {
        "key": "box_border",
        "label": "收纳盒边框",
        "kicker": "BOX BORDER",
        "subtitle": "调整收纳盒圆角边框的实线、虚线、双层或无框样式与粗细配色。",
    },
    {
        "key": "box_color",
        "label": "收纳盒颜色",
        "kicker": "BOX COLOR",
        "subtitle": "切换色调预设或自定义盒体色，始终保留各盒子独立编号徽章色。",
    },
    {
        "key": "box_motion",
        "label": "收纳盒动效",
        "kicker": "BOX MOTION",
        "subtitle": "控制收纳盒折叠展开、悬停微高亮与角落吸附的平滑动效及速度。",
    },
)

APPEARANCE_SUBSECTION_KEYS = tuple(s["key"] for s in APPEARANCE_SUBSECTIONS)

THEME_PRESETS = {
    "xuanzhi": {
        "label": "暖宣纸",
        "card": "#fffdf8",
        "inbox": "#f8f2e7",
        "inbox_border": "#d7ccb8",
        "accent": "#c6502f",
    },
    "celadon": {
        "label": "雅青瓷",
        "card": "#f6faf7",
        "inbox": "#eaf3ec",
        "inbox_border": "#c5d8cb",
        "accent": "#4c7356",
    },
    "frost": {
        "label": "素霜白",
        "card": "#fafbfc",
        "inbox": "#eff2f6",
        "inbox_border": "#cfd6e0",
        "accent": "#4f6488",
    },
    "ink_mist": {
        "label": "墨青雾",
        "card": "#eef2f1",
        "inbox": "#e3eae8",
        "inbox_border": "#bcc9c5",
        "accent": "#3d5a58",
    },
    "liquid_glass": {
        "label": "液体玻璃",
        "card": "#eef5fb",
        "inbox": "#e6eff7",
        "inbox_border": "#c8dae8",
        "accent": "#2d6a8e",
    },
}

LIQUID_GLASS_DEFAULT_OPACITY = 32

BOX_STYLE_OPTIONS = (
    ("normal", "普通收纳盒"),
    ("wheel", "滚轮收纳盒"),
    ("fan", "扇形收纳盒"),
)

AUDIO_BAR_COLOR_PRESETS = {
    "cinnabar": {"label": "朱砂红", "color": "#c6502f"},
    "ink": {"label": "松烟墨", "color": "#27261f"},
    "celadon": {"label": "雅青瓷", "color": "#4c7356"},
}

BOX_MOTION_SPEED_MAP = {
    "fast": {"label": "轻快", "duration_ms": 110, "steps": 6},
    "normal": {"label": "标准", "duration_ms": 180, "steps": 10},
    "smooth": {"label": "舒缓", "duration_ms": 280, "steps": 14},
}

BOX_WALLPAPER_SCRIMS = {
    "warm": {"label": "暖纸柔光", "color": "#fffaf0"},
    "dark": {"label": "雅墨柔暗", "color": "#23221c"},
    "none": {"label": "无遮罩", "color": None},
}

CORNER_RADIUS_MAP = {
    "soft": 22,
    "classic": 14,
    "sharp": 8,
}

SPACING_MAP = {
    "compact": (14, 12),
    "standard": (20, 18),
    "spacious": (28, 24),
}

SUPPORTED_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif")

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_INVALID_PATH_CHARS = set('\x00\r\n<>"|?*')

DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "appearance": {
        "theme": "xuanzhi",            # xuanzhi | celadon | frost | ink_mist | custom
        "corner_style": "soft",        # soft | classic | sharp
        "spacing_density": "standard", # compact | standard | spacious
        "show_box_index": True,
        "toolbar_desktop_only": True,
        "box_wallpaper": {
            "enabled": False,
            "image_path": "",
            "fit_mode": "cover",       # cover | contain | tile
            "opacity_percent": 78,     # 15..100
            "scrim_color": "warm",     # warm | dark | none
            "scrim_opacity": 45,       # 0..85
        },
        "box_border": {
            "style": "solid",          # solid | dashed | double | none
            "width": 1,                # 1..4
            "color_mode": "theme",     # theme | custom
            "custom_color": "#d7ccb8",
            "flow_glow": False,
        },
        "box_color": {
            "preset": "xuanzhi",       # xuanzhi | celadon | frost | ink_mist | liquid_glass | custom
            "card_bg": "#fffdf8",
            "inbox_bg": "#f8f2e7",
            "accent_color": "#c6502f",
            "preserve_box_badges": True,
            "opacity_percent": 100,    # 10..100（100 为不透明；液体玻璃默认 32）
        },
        "box_motion": {
            "enabled": True,
            "fold_animation": True,
            "hover_feedback": True,
            "snap_animation": True,
            "speed": "normal",         # fast | normal | smooth
        },
    },
    "wallpaper": {
        "enabled": False,
        "image_path": "",
        "fit_mode": "cover",           # cover | contain | stretch | tile
        "dim_percent": 15,             # 0..80
        "blur_level": "none",          # none | soft | medium
        "pause_on_battery": True,
        "source_mode": "image",        # image | wallpaper_engine
        "engine_exe": "",              # 空串自动检测 wallpaper64.exe
        "active_project_json": "",
        "active_title": "",
        "target_monitor": "primary",   # primary | 0 | 1 | all
        "muted": False,
        "auto_apply_on_start": False,
    },
    "pet": {
        "enabled": False,
        "style": "xiaolu",             # xiaolu | cinnabar_cat | ink_mochi | paper_crane
        "scale_percent": 100,          # 80..150
        "dock_position": "bottom_right",  # bottom_right | bottom_left | free
        "hide_on_fullscreen": True,
        "interactive": True,
        "always_on_top": False,
        "music_reactive": True,
    },
    "audio": {
        "enabled": True,
        "master_volume": 65,           # 0..100
        "box_action_sound": True,
        "popup_sound": False,
        "dnd_mute": False,
    },
    "audio_bar": {
        "enabled": False,
        "sound_ripple_enabled": True,
        "style": "bars",               # bars | wave | dots
        "position": "bottom",          # bottom | top | left | right
        "bar_count": 28,               # 12..64
        "height_px": 56,               # 24..140
        "sensitivity": 65,             # 20..100
        "color_mode": "cinnabar",      # cinnabar | ink | celadon | custom
        "custom_color": "#c6502f",
        "opacity_percent": 82,         # 20..100
    },
    "interaction": {
        "box_style": "normal",        # normal | wheel | fan
        "corner_snap": True,
        "snap_threshold": 48,          # 24..80
        "double_click_settings": True,
        "wheel_step": 1,               # 1..3
        "auto_hide_desktop_icons": True,
    },
    "ai": {
        "enabled": False,
        "provider": "local",           # local | openai | deepseek | custom
        "base_url": "",
        "model": "gpt-4o-mini",
        "api_key": "",
        "suggestion_mode": "balanced", # conservative | balanced | proactive
    },
    "popup": {
        "toast_enabled": True,
        "toast_duration_ms": 6800,     # 3000 | 6800 | 10000
        "toast_position": "bottom_center",  # bottom_center | bottom_right | top_center
        "confirm_delete_box": True,
        "desktop_only_popup": True,
    },
    "clipboard": {
        "enabled": True,
        "desktop_box_enabled": True,
        "max_history": 60,             # 20..200
        "ignore_sensitive": True,
        "cache_images": True,
        "hotkey": "Ctrl+Shift+V",      # Ctrl+Shift+V | Alt+V | Ctrl+Alt+C
    },
    "general": {
        "launch_at_startup": False,
        "minimize_to_tray": True,
        "check_updates": False,
        "language": "zh_CN",           # zh_CN | en_US
        "backup_interval_days": 7,     # 1..30
        "telemetry_opt_in": False,
        "settings_ui_theme": "night",  # night | day
    },
}

_ENUMS: dict[tuple[str, ...], tuple[Any, ...]] = {
    ("appearance", "theme"): ("xuanzhi", "celadon", "frost", "ink_mist", "liquid_glass", "custom"),
    ("appearance", "corner_style"): ("soft", "classic", "sharp"),
    ("appearance", "spacing_density"): ("compact", "standard", "spacious"),
    ("appearance", "box_wallpaper", "fit_mode"): ("cover", "contain", "tile"),
    ("appearance", "box_wallpaper", "scrim_color"): ("warm", "dark", "none"),
    ("appearance", "box_border", "style"): ("solid", "dashed", "double", "none"),
    ("appearance", "box_border", "color_mode"): ("theme", "custom"),
    ("appearance", "box_color", "preset"): ("xuanzhi", "celadon", "frost", "ink_mist", "liquid_glass", "custom"),
    ("appearance", "box_motion", "speed"): ("fast", "normal", "smooth"),
    ("wallpaper", "fit_mode"): ("cover", "contain", "stretch", "tile"),
    ("wallpaper", "blur_level"): ("none", "soft", "medium"),
    ("wallpaper", "source_mode"): ("image", "wallpaper_engine"),
    ("wallpaper", "target_monitor"): ("primary", "0", "1", "all"),
    ("pet", "style"): ("xiaolu", "cinnabar_cat", "ink_mochi", "paper_crane"),
    ("pet", "dock_position"): ("bottom_right", "bottom_left", "free"),
    ("audio_bar", "style"): ("bars", "wave", "dots"),
    ("audio_bar", "position"): ("bottom", "top", "left", "right"),
    ("audio_bar", "color_mode"): ("cinnabar", "ink", "celadon", "custom"),
    ("interaction", "box_style"): ("normal", "wheel", "fan"),
    ("ai", "provider"): ("local", "openai", "deepseek", "custom"),
    ("ai", "suggestion_mode"): ("conservative", "balanced", "proactive"),
    ("popup", "toast_duration_ms"): (3000, 6800, 10000),
    ("popup", "toast_position"): ("bottom_center", "bottom_right", "top_center"),
    ("clipboard", "hotkey"): ("Ctrl+Shift+V", "Alt+V", "Ctrl+Alt+C"),
    ("general", "language"): ("zh_CN", "en_US"),
    ("general", "settings_ui_theme"): ("night", "day"),
}

_INT_RANGES: dict[tuple[str, ...], tuple[int, int]] = {
    ("appearance", "box_wallpaper", "opacity_percent"): (15, 100),
    ("appearance", "box_wallpaper", "scrim_opacity"): (0, 85),
    ("appearance", "box_border", "width"): (1, 4),
    ("appearance", "box_color", "opacity_percent"): (10, 100),
    ("wallpaper", "dim_percent"): (0, 80),
    ("pet", "scale_percent"): (80, 150),
    ("audio", "master_volume"): (0, 100),
    ("audio_bar", "bar_count"): (12, 64),
    ("audio_bar", "height_px"): (24, 140),
    ("audio_bar", "sensitivity"): (20, 100),
    ("audio_bar", "opacity_percent"): (20, 100),
    ("interaction", "snap_threshold"): (24, 80),
    ("interaction", "wheel_step"): (1, 3),
    ("clipboard", "max_history"): (20, 200),
    ("general", "backup_interval_days"): (1, 30),
}

_HEX_COLOR_PATHS: frozenset[tuple[str, ...]] = frozenset({
    ("appearance", "box_border", "custom_color"),
    ("appearance", "box_color", "card_bg"),
    ("appearance", "box_color", "inbox_bg"),
    ("appearance", "box_color", "accent_color"),
    ("audio_bar", "custom_color"),
})


def is_valid_hex_color(value: Any) -> bool:
    """校验是否为合法 6 位 HEX 颜色字符串（如 #c6502f）。"""
    if not isinstance(value, str):
        return False
    return bool(_HEX_COLOR_RE.match(value.strip()))


def normalize_hex_color(value: Any, fallback: str) -> str:
    """将合法 6 位 HEX 规范化为小写；非法时回退到 fallback。"""
    if is_valid_hex_color(value):
        return str(value).strip().lower()
    return fallback


def default_settings() -> dict[str, dict[str, Any]]:
    """返回一份全新的默认配置深拷贝。"""
    return copy.deepcopy(DEFAULT_SETTINGS)


def default_appearance_subsection(sub_key: str) -> dict[str, Any]:
    """返回指定外观子分类的全新默认配置深拷贝。"""
    if sub_key not in APPEARANCE_SUBSECTION_KEYS:
        raise ValueError(f"未知的外观子分类: {sub_key}")
    return copy.deepcopy(DEFAULT_SETTINGS["appearance"][sub_key])


def _coerce_value(path: tuple[str, ...], value: Any, fallback: Any) -> Any:
    if path in _ENUMS:
        allowed = _ENUMS[path]
        if not isinstance(value, bool) and value in allowed:
            return value
        if isinstance(fallback, int) and not isinstance(value, bool):
            try:
                iv = int(value)
                if iv in allowed:
                    return iv
            except (TypeError, ValueError):
                pass
        return fallback
    if path in _INT_RANGES:
        lo, hi = _INT_RANGES[path]
        if isinstance(value, bool):
            return fallback
        try:
            fv = float(value)
            if not math.isfinite(fv):
                return fallback
            iv = int(round(fv))
            return max(lo, min(hi, iv))
        except (TypeError, ValueError):
            return fallback
    if path in _HEX_COLOR_PATHS:
        return normalize_hex_color(value, str(fallback))
    if isinstance(fallback, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("1", "true", "yes", "on"):
                return True
            if low in ("0", "false", "no", "off"):
                return False
        return fallback
    if isinstance(fallback, str):
        if value is None:
            return fallback
        return str(value).strip()
    return fallback


def _normalize_tree(path: tuple[str, ...], src: Any, defaults: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(defaults)
    if not isinstance(src, dict):
        return out
    for key, fallback in defaults.items():
        if key not in src:
            continue
        child_path = path + (key,)
        if isinstance(fallback, dict):
            out[key] = _normalize_tree(child_path, src[key], fallback)
        else:
            out[key] = _coerce_value(child_path, src[key], fallback)
    return out


def _apply_preset_colors(box_color: dict[str, Any], preset: str) -> None:
    if preset in THEME_PRESETS:
        p = THEME_PRESETS[preset]
        box_color["card_bg"] = p["card"]
        box_color["inbox_bg"] = p["inbox"]
        box_color["accent_color"] = p["accent"]


def _matches_preset_colors(box_color: dict[str, Any], preset: str) -> bool:
    p = THEME_PRESETS.get(preset)
    if not p:
        return False
    return (
        box_color.get("card_bg") == p["card"]
        and box_color.get("inbox_bg") == p["inbox"]
        and box_color.get("accent_color") == p["accent"]
    )


def _sync_appearance_theme_and_colors(app_out: dict[str, Any], raw_app: Any) -> None:
    """协调 appearance.theme 与 appearance.box_color.preset 及颜色字段。"""
    raw_dict = raw_app if isinstance(raw_app, dict) else {}
    raw_box_color = raw_dict.get("box_color") if isinstance(raw_dict.get("box_color"), dict) else None
    has_theme = "theme" in raw_dict
    has_box_color = raw_box_color is not None
    has_preset = bool(has_box_color and "preset" in raw_box_color)

    theme = app_out["theme"]
    box_color = app_out["box_color"]
    preset = box_color["preset"]

    if not has_box_color or not has_preset:
        if has_box_color and any(k in raw_box_color for k in ("card_bg", "inbox_bg", "accent_color")):
            if theme in THEME_PRESETS and _matches_preset_colors(box_color, theme):
                effective_preset = theme
            else:
                effective_preset = "custom"
        else:
            effective_preset = theme
    elif not has_theme:
        effective_preset = preset
    elif theme == preset:
        effective_preset = preset
    else:
        default_preset = DEFAULT_SETTINGS["appearance"]["box_color"]["preset"]
        if (
            preset == default_preset
            and theme != default_preset
            and _matches_preset_colors(box_color, default_preset)
        ):
            # 兼容仅修改旧字段 appearance.theme 的调用方式
            effective_preset = theme
        else:
            effective_preset = preset

    app_out["theme"] = effective_preset
    box_color["preset"] = effective_preset
    if effective_preset in THEME_PRESETS:
        _apply_preset_colors(box_color, effective_preset)
    has_opacity = bool(has_box_color and "opacity_percent" in raw_box_color)
    if not has_opacity and effective_preset == "liquid_glass":
        box_color["opacity_percent"] = LIQUID_GLASS_DEFAULT_OPACITY


def normalize_appearance_subsection(sub_key: str, raw_sub: Any) -> dict[str, Any]:
    """清洗单个外观子分类配置字典。"""
    if sub_key not in APPEARANCE_SUBSECTION_KEYS:
        raise ValueError(f"未知的外观子分类: {sub_key}")
    defaults = DEFAULT_SETTINGS["appearance"][sub_key]
    clean = _normalize_tree(("appearance", sub_key), raw_sub, defaults)
    if sub_key == "box_color":
        preset = clean["preset"]
        if preset in THEME_PRESETS:
            _apply_preset_colors(clean, preset)
        has_opacity = isinstance(raw_sub, dict) and "opacity_percent" in raw_sub
        if not has_opacity and preset == "liquid_glass":
            clean["opacity_percent"] = LIQUID_GLASS_DEFAULT_OPACITY
    return clean


def normalize_settings(raw: Any) -> dict[str, dict[str, Any]]:
    """把任意外部字典规范化为合法、完整的设置结构（支持深度合并与旧版向后兼容）。"""
    out = _normalize_tree((), raw, DEFAULT_SETTINGS)
    raw_app = raw.get("appearance") if isinstance(raw, dict) else None
    _sync_appearance_theme_and_colors(out["appearance"], raw_app)
    return out


def resolve_appearance_palette(settings: dict[str, Any] | None) -> dict[str, Any]:
    """从设置解析当前生效的收纳盒色板（同时兼容旧版 card/inbox/inbox_border 键名）。"""
    norm = normalize_settings(settings) if isinstance(settings, dict) else default_settings()
    app = norm["appearance"]
    box_color = app["box_color"]
    box_border = app["box_border"]
    preset = box_color["preset"]

    base_preset = THEME_PRESETS.get(preset, THEME_PRESETS["xuanzhi"])
    label = base_preset["label"] if preset in THEME_PRESETS else "自定义"
    card_bg = box_color["card_bg"]
    inbox_bg = box_color["inbox_bg"]
    accent_color = box_color["accent_color"]
    theme_border = base_preset["inbox_border"]
    border_color = box_border["custom_color"] if box_border["color_mode"] == "custom" else theme_border

    return {
        "preset": preset,
        "label": label,
        "card": card_bg,
        "inbox": inbox_bg,
        "inbox_border": border_color,
        "card_bg": card_bg,
        "inbox_bg": inbox_bg,
        "accent_color": accent_color,
        "border_color": border_color,
        "theme_border": theme_border,
        "preserve_box_badges": bool(box_color["preserve_box_badges"]),
        "opacity_percent": int(box_color.get("opacity_percent", 100)),
    }


def merge_appearance_subsection(
    settings: dict[str, Any] | None,
    sub_key: str,
    sub_data: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """原子合并更新单个外观子块，不覆盖其他分类或外观其他字段的未保存内容。"""
    if sub_key not in APPEARANCE_SUBSECTION_KEYS:
        raise ValueError(f"未知的外观子分类: {sub_key}")

    merged = copy.deepcopy(settings) if isinstance(settings, dict) else default_settings()
    for section, sec_defaults in DEFAULT_SETTINGS.items():
        if section not in merged or not isinstance(merged[section], dict):
            merged[section] = copy.deepcopy(sec_defaults)

    app = merged["appearance"]
    for key, fallback in DEFAULT_SETTINGS["appearance"].items():
        if key not in app or (isinstance(fallback, dict) and not isinstance(app[key], dict)):
            app[key] = copy.deepcopy(fallback)

    existing_sub = copy.deepcopy(app[sub_key]) if isinstance(app[sub_key], dict) else default_appearance_subsection(sub_key)
    incoming = sub_data if isinstance(sub_data, dict) else {}
    existing_sub.update(copy.deepcopy(incoming))

    clean_sub = normalize_appearance_subsection(sub_key, existing_sub)
    app[sub_key] = clean_sub
    if sub_key == "box_color":
        app["theme"] = clean_sub["preset"]
    return merged


def _validate_image_path(path_value: Any, *, enabled: bool) -> str | None:
    """校验壁纸图片路径：允许清空为空，开启且填了非空路径时检查合法性与文件存在。"""
    if not enabled:
        return None
    raw = "" if path_value is None else str(path_value).strip()
    if not raw:
        return None
    if any(ch in _INVALID_PATH_CHARS for ch in raw):
        return "壁纸路径包含非法字符，请重新选择有效图片文件。"
    colon_positions = [idx for idx, ch in enumerate(raw) if ch == ":"]
    if any(pos != 1 for pos in colon_positions):
        return "壁纸路径格式不正确，请重新选择有效图片文件。"
    p = Path(raw)
    if p.is_dir():
        return "壁纸路径不能是文件夹，请选择具体图片文件。"
    ext = p.suffix.lower()
    if ext not in SUPPORTED_IMAGE_EXTENSIONS:
        return "壁纸仅支持 PNG、JPG、JPEG、BMP、WebP 或 GIF 格式图片。"
    if not p.is_file():
        return "壁纸文件不存在，请重新选择图片或清空路径。"
    return None


def validate_appearance_subsection(sub_key: str, sub_data: dict[str, Any] | None) -> tuple[bool, dict[str, str]]:
    """校验单个外观子分类配置；返回 (是否通过, {'field': 中文错误信息})。"""
    if sub_key not in APPEARANCE_SUBSECTION_KEYS:
        raise ValueError(f"未知的外观子分类: {sub_key}")
    data = sub_data if isinstance(sub_data, dict) else {}
    errors: dict[str, str] = {}

    if sub_key == "box_wallpaper":
        enabled = _coerce_value(("appearance", "box_wallpaper", "enabled"), data.get("enabled", False), False)
        err = _validate_image_path(data.get("image_path", ""), enabled=enabled)
        if err:
            errors["image_path"] = err
    elif sub_key == "box_border":
        if data.get("color_mode") == "custom":
            if not is_valid_hex_color(data.get("custom_color")):
                errors["custom_color"] = "收纳盒边框自定义颜色格式无效，请输入如 #d7ccb8 的 6 位 HEX 色值。"
    elif sub_key == "box_color":
        if data.get("preset") == "custom":
            if not is_valid_hex_color(data.get("card_bg")):
                errors["card_bg"] = "盒体底色格式无效，请输入如 #fffdf8 的 6 位 HEX 色值。"
            if not is_valid_hex_color(data.get("inbox_bg")):
                errors["inbox_bg"] = "待归位底色格式无效，请输入如 #f8f2e7 的 6 位 HEX 色值。"
            if not is_valid_hex_color(data.get("accent_color")):
                errors["accent_color"] = "强调色格式无效，请输入如 #c6502f 的 6 位 HEX 色值。"

    return (len(errors) == 0, errors)


def validate_settings(data: dict[str, dict[str, Any]]) -> tuple[bool, dict[str, str]]:
    """校验用户提交的表单配置；返回 (是否通过, {'section.field': 错误信息})。"""
    errors: dict[str, str] = {}
    root = data if isinstance(data, dict) else {}

    # 1. 外观 4 个子分类校验
    appearance = root.get("appearance") if isinstance(root.get("appearance"), dict) else {}
    for sub_key in APPEARANCE_SUBSECTION_KEYS:
        sub_val = appearance.get(sub_key)
        if isinstance(sub_val, dict):
            _, sub_errs = validate_appearance_subsection(sub_key, sub_val)
            for field, msg in sub_errs.items():
                errors[f"appearance.{sub_key}.{field}"] = msg

    # 2. 壁纸分类校验（启用且路径非空时检查合法性；允许清空为空）
    wallpaper = root.get("wallpaper") if isinstance(root.get("wallpaper"), dict) else {}
    wp_enabled = _coerce_value(("wallpaper", "enabled"), wallpaper.get("enabled", False), False)
    wp_err = _validate_image_path(wallpaper.get("image_path", ""), enabled=wp_enabled)
    if wp_err:
        errors["wallpaper.image_path"] = wp_err
    we_exe = str(wallpaper.get("engine_exe") or "").strip()
    if we_exe:
        exe_p = Path(we_exe)
        if not exe_p.is_file() or exe_p.suffix.lower() != ".exe":
            errors["wallpaper.engine_exe"] = "Wallpaper Engine 程序路径无效，请选择 wallpaper64.exe 或 wallpaper32.exe。"

    # 3. 音频条自定义颜色校验
    audio_bar = root.get("audio_bar") if isinstance(root.get("audio_bar"), dict) else {}
    if audio_bar.get("color_mode") == "custom":
        if not is_valid_hex_color(audio_bar.get("custom_color")):
            errors["audio_bar.custom_color"] = "音频条自定义颜色格式无效，请输入如 #c6502f 的 6 位 HEX 色值。"

    # 4. AI 远程服务字段校验
    ai = root.get("ai") if isinstance(root.get("ai"), dict) else {}
    if ai.get("enabled") and ai.get("provider") in ("openai", "deepseek", "custom"):
        url = str(ai.get("base_url") or "").strip()
        if url and not (url.startswith("http://") or url.startswith("https://")):
            errors["ai.base_url"] = "接口地址需以 http:// 或 https:// 开头。"
        if ai.get("provider") == "custom" and not url:
            errors["ai.base_url"] = "自定义服务提供方必须填写接口地址。"
        model = str(ai.get("model") or "").strip()
        if not model:
            errors["ai.model"] = "启用远程 AI 服务时，模型名称不能为空。"

    return (len(errors) == 0, errors)


class SettingsStore:
    """面向单个 data_dir 的设置文件原子读写器。"""

    def __init__(self, data_dir: Path | str):
        self.data_dir = Path(data_dir)
        self.file_path = self.data_dir / "settings.json"

    def load(self) -> dict[str, dict[str, Any]]:
        if not self.file_path.is_file():
            return default_settings()
        try:
            raw = json.loads(self.file_path.read_text(encoding="utf-8"))
        except Exception:
            return default_settings()
        return normalize_settings(raw)

    def save(self, data: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        clean = normalize_settings(data)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {"version": 2, **clean}
        tmp = self.file_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.file_path)
        return clean
