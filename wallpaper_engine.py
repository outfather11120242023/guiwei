# -*- coding: utf-8 -*-
"""归位 · 收纳盒 Wallpaper Engine 壁纸发现、解析、索引库与多帧播放器。

仅作用于桌面「收纳盒」内部背景，绝不调用外部程序或系统 API
改动用户的电脑系统桌面壁纸。

核心组件（仅依赖 Python 标准库 + Pillow）：
1. Steam / Wallpaper Engine 目录发现与 project.json（scene/video/web/preset）解析。
2. WallpaperLibraryStore：原子读写 data_dir/wallpaper_library.json，移除仅删索引。
3. extract_wallpaper_frames & compose_box_frame：多帧动态 GIF 均匀采样、尺寸适配、
   暗化/模糊/圆角抗锯齿合成与 WCAG 相对亮度计算。
4. BoxWallpaperPlayer：面向桌面收纳盒的轻量多帧缓存与零闪烁切帧播放器。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
except Exception:  # pragma: no cover
    Image = None
    ImageDraw = None
    ImageFilter = None
    ImageTk = None

WALLPAPER_TYPE_LABELS: dict[str, str] = {
    "scene": "场景",
    "video": "视频",
    "web": "网页",
    "application": "应用",
    "preset": "预设",
    "video_file": "视频文件",
    "image_file": "图片/动图",
}

WALLPAPER_SOURCE_LABELS: dict[str, str] = {
    "steam_workshop": "Steam 工坊",
    "we_default": "官方内置",
    "we_myprojects": "我的项目",
    "imported": "已导入",
}

SUPPORTED_VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".avi")
SUPPORTED_IMAGE_EXTS = (".gif", ".png", ".jpg", ".jpeg", ".webp", ".bmp")
SUPPORTED_PREVIEW_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif")
_KNOWN_TYPES = ("scene", "video", "web", "application", "preset", "video_file", "image_file")
_VALID_SOURCES = ("steam_workshop", "we_default", "we_myprojects", "imported")
_RESAMPLE_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS", getattr(Image, "LANCZOS", 1)) if Image is not None else 1

_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)


def _norm_abs_path(path: Path | str) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(Path(path).resolve())))
    except Exception:
        return os.path.normcase(os.path.abspath(str(path)))


def make_entry_id(target_path: Path | str) -> str:
    """对规范化绝对路径生成稳定 16 位十六进制 ID。"""
    norm = _norm_abs_path(target_path)
    return hashlib.sha1(norm.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _hex_to_rgb(color: str, fallback: tuple[int, int, int] = (255, 253, 248)) -> tuple[int, int, int]:
    s = str(color or "").strip()
    if len(s) == 7 and s.startswith("#"):
        try:
            return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
        except ValueError:
            pass
    return fallback


def is_animated_gif(path: str | Path) -> bool:
    """轻量检测 GIF 文件是否含多帧动画。"""
    if Image is None or not path:
        return False
    p = Path(path)
    if p.suffix.lower() != ".gif" or not p.is_file():
        return False
    try:
        with Image.open(p) as im:
            return int(getattr(im, "n_frames", 1)) > 1
    except Exception:
        return False


@dataclass
class WallpaperEntry:
    """单条 Wallpaper Engine 或本地动图/图片壁纸记录。"""

    id: str
    title: str
    wp_type: str
    project_json: str
    folder: str
    content_file: str = ""
    preview_path: str = ""
    source: str = "imported"
    workshop_id: str = ""
    dependency_id: str = ""
    tags: list[str] = field(default_factory=list)
    added_at: float = 0.0

    @property
    def type_label(self) -> str:
        return WALLPAPER_TYPE_LABELS.get(self.wp_type, "场景")

    @property
    def source_label(self) -> str:
        return WALLPAPER_SOURCE_LABELS.get(self.source, "已导入")

    @property
    def is_probably_animated(self) -> bool:
        return bool(self.preview_path and self.preview_path.lower().endswith(".gif"))

    def is_available(self) -> bool:
        if self.preview_path and Path(self.preview_path).is_file():
            return True
        if self.project_json and Path(self.project_json).is_file():
            return True
        if self.content_file and Path(self.content_file).is_file():
            return True
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "wp_type": self.wp_type,
            "project_json": self.project_json,
            "folder": self.folder,
            "content_file": self.content_file,
            "preview_path": self.preview_path,
            "source": self.source,
            "workshop_id": self.workshop_id,
            "dependency_id": self.dependency_id,
            "tags": list(self.tags),
            "added_at": float(self.added_at),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "WallpaperEntry | None":
        if not isinstance(data, dict):
            return None
        proj = str(data.get("project_json") or "").strip()
        if not proj:
            return None
        folder = str(data.get("folder") or str(Path(proj).parent)).strip()
        title = str(data.get("title") or Path(folder).name or Path(proj).stem).strip() or "未命名壁纸"
        raw_type = str(data.get("wp_type") or "scene").strip().lower()
        wp_type = raw_type if raw_type in _KNOWN_TYPES else "scene"
        raw_src = str(data.get("source") or "imported").strip().lower()
        source = raw_src if raw_src in _VALID_SOURCES else "imported"
        raw_tags = data.get("tags")
        tags = [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else []
        try:
            added_at = float(data.get("added_at") or 0.0)
        except (TypeError, ValueError):
            added_at = 0.0
        entry_id = str(data.get("id") or "").strip() or make_entry_id(proj)
        return cls(
            id=entry_id,
            title=title,
            wp_type=wp_type,
            project_json=proj,
            folder=folder,
            content_file=str(data.get("content_file") or "").strip(),
            preview_path=str(data.get("preview_path") or "").strip(),
            source=source,
            workshop_id=str(data.get("workshop_id") or "").strip(),
            dependency_id=str(data.get("dependency_id") or "").strip(),
            tags=tags,
            added_at=added_at,
        )


# ---------------------------------------------------------------------------
# Steam 与 Wallpaper Engine 目录发现（仅用于定位壁纸资源，绝不运行 exe）
# ---------------------------------------------------------------------------


def parse_steam_library_vdf(vdf_path: Path | str) -> list[Path]:
    """解析 Steam libraryfolders.vdf 中登记的全部库目录（去重且仅保留存在的目录）。"""
    p = Path(vdf_path)
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    out: list[Path] = []
    seen: set[str] = set()
    for match in _VDF_PATH_RE.findall(text):
        raw = match.replace("\\\\", "\\").strip()
        if not raw:
            continue
        cand = Path(raw)
        key = _norm_abs_path(cand)
        if key in seen:
            continue
        seen.add(key)
        if cand.is_dir():
            out.append(cand)
    return out


def discover_steam_libraries(registry_roots: list[str] | None = None) -> list[Path]:
    """发现全部 Steam 库根目录；传入 registry_roots 时跳过系统注册表读取（便于测试）。"""
    seeds: list[Path] = []
    if registry_roots is not None:
        for r in registry_roots:
            if r:
                seeds.append(Path(r))
    elif sys.platform == "win32":
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (r"Software\Valve\Steam", r"Software\WOW6432Node\Valve\Steam"):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        for val_name in ("SteamPath", "InstallPath"):
                            try:
                                val = str(winreg.QueryValueEx(k, val_name)[0] or "").strip()
                                if val:
                                    seeds.append(Path(val))
                            except OSError:
                                pass
                except OSError:
                    pass

    libs: list[Path] = []
    seen: set[str] = set()

    def _add(path_obj: Path) -> None:
        key = _norm_abs_path(path_obj)
        if key not in seen and path_obj.is_dir():
            seen.add(key)
            libs.append(path_obj)

    for sp in seeds:
        _add(sp)
        vdf = sp / "steamapps" / "libraryfolders.vdf"
        for extra in parse_steam_library_vdf(vdf):
            _add(extra)
    return libs


def find_wallpaper_engine_exe(
    custom_path: str = "",
    steam_libs: list[Path] | None = None,
) -> Path | None:
    """定位 wallpaper_engine 目录（用于扫描官方内置与个人项目，绝不启动该程序）。"""
    raw_custom = str(custom_path or "").strip()
    if raw_custom:
        cand = Path(raw_custom)
        if cand.is_file() and cand.suffix.lower() == ".exe":
            return cand.resolve()

    libs = list(steam_libs) if steam_libs is not None else discover_steam_libraries()
    for lib in libs:
        we_dir = Path(lib) / "steamapps" / "common" / "wallpaper_engine"
        for exe_name in ("wallpaper64.exe", "wallpaper32.exe"):
            exe = we_dir / exe_name
            if exe.is_file():
                return exe.resolve()
    return None


# ---------------------------------------------------------------------------
# 壁纸解析与目录扫描
# ---------------------------------------------------------------------------


def _find_preview_in_dir(folder: Path, declared: str = "") -> str:
    if declared:
        cand = folder / declared
        if cand.is_file():
            return str(cand.resolve())
    for stem in ("preview", "cover", "thumbnail"):
        for ext in SUPPORTED_PREVIEW_EXTS:
            cand = folder / f"{stem}{ext}"
            if cand.is_file():
                return str(cand.resolve())
    return ""


def _infer_type_from_file(file_rel: str) -> str:
    low = str(file_rel or "").strip().lower()
    ext = Path(low).suffix
    if ext in SUPPORTED_VIDEO_EXTS:
        return "video"
    if ext in (".html", ".htm"):
        return "web"
    if ext == ".exe":
        return "application"
    return "scene"


def parse_wallpaper_dir(
    folder_path: Path | str,
    *,
    source: str = "imported",
) -> WallpaperEntry | None:
    """解析单个壁纸目录（支持 project.json 全类型、独立视频或独立图片/动图）。"""
    folder = Path(folder_path)
    if not folder.is_dir():
        return None
    eff_source = source if source in _VALID_SOURCES else "imported"

    pj = folder / "project.json"
    if pj.is_file():
        try:
            meta = json.loads(pj.read_text(encoding="utf-8-sig", errors="ignore"))
        except Exception:
            return None
        if not isinstance(meta, dict):
            return None

        title = str(meta.get("title") or folder.name).strip() or folder.name
        raw_type = str(meta.get("type") or "").strip().lower()
        rel_file = str(meta.get("file") or "").strip()
        dep_id = str(meta.get("dependency") or "").strip()
        has_preset = "preset" in meta

        if not raw_type and (dep_id or has_preset):
            wp_type = "preset"
        elif raw_type in ("scene", "video", "web", "application"):
            wp_type = raw_type
        elif rel_file:
            wp_type = _infer_type_from_file(rel_file)
        else:
            wp_type = "scene"

        content_file = ""
        if rel_file:
            cf = folder / rel_file
            content_file = str(cf.resolve()) if cf.exists() else str(cf)

        preview_path = _find_preview_in_dir(folder, str(meta.get("preview") or "").strip())
        workshop_id = str(meta.get("workshopid") or "").strip()
        if not workshop_id and eff_source == "steam_workshop" and folder.name.isdigit():
            workshop_id = folder.name

        raw_tags = meta.get("tags")
        tags = [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else []
        proj_abs = str(pj.resolve())
        return WallpaperEntry(
            id=make_entry_id(proj_abs),
            title=title,
            wp_type=wp_type,
            project_json=proj_abs,
            folder=str(folder.resolve()),
            content_file=content_file,
            preview_path=preview_path,
            source=eff_source,
            workshop_id=workshop_id,
            dependency_id=dep_id,
            tags=tags,
            added_at=time.time(),
        )

    # 无 project.json：尝试识别顶层独立视频或图片/动图
    children = sorted(folder.iterdir(), key=lambda x: x.name.lower())
    for child in children:
        if child.is_file() and child.suffix.lower() in SUPPORTED_VIDEO_EXTS:
            v_abs = str(child.resolve())
            preview_path = _find_preview_in_dir(folder)
            return WallpaperEntry(
                id=make_entry_id(v_abs),
                title=child.stem,
                wp_type="video_file",
                project_json=v_abs,
                folder=str(folder.resolve()),
                content_file=v_abs,
                preview_path=preview_path,
                source=eff_source,
                added_at=time.time(),
            )
    for child in children:
        if child.is_file() and child.suffix.lower() in SUPPORTED_IMAGE_EXTS:
            i_abs = str(child.resolve())
            return WallpaperEntry(
                id=make_entry_id(i_abs),
                title=child.stem,
                wp_type="image_file",
                project_json=i_abs,
                folder=str(folder.resolve()),
                content_file=i_abs,
                preview_path=i_abs,
                source=eff_source,
                added_at=time.time(),
            )
    return None


def parse_wallpaper_path(
    target_path: Path | str,
    *,
    source: str = "imported",
) -> list[WallpaperEntry]:
    """解析用户导入的文件（project.json / GIF / 图片 / 视频）或目录（单个或批量子目录）。"""
    p = Path(target_path)
    if not p.exists():
        return []
    eff_source = source if source in _VALID_SOURCES else "imported"
    if p.is_file():
        if p.name.lower() == "project.json":
            entry = parse_wallpaper_dir(p.parent, source=eff_source)
            return [entry] if entry is not None else []
        ext = p.suffix.lower()
        if ext in SUPPORTED_VIDEO_EXTS:
            v_abs = str(p.resolve())
            preview_path = _find_preview_in_dir(p.parent)
            return [
                WallpaperEntry(
                    id=make_entry_id(v_abs),
                    title=p.stem,
                    wp_type="video_file",
                    project_json=v_abs,
                    folder=str(p.parent.resolve()),
                    content_file=v_abs,
                    preview_path=preview_path,
                    source=eff_source,
                    added_at=time.time(),
                )
            ]
        if ext in SUPPORTED_IMAGE_EXTS:
            i_abs = str(p.resolve())
            return [
                WallpaperEntry(
                    id=make_entry_id(i_abs),
                    title=p.stem,
                    wp_type="image_file",
                    project_json=i_abs,
                    folder=str(p.parent.resolve()),
                    content_file=i_abs,
                    preview_path=i_abs,
                    source=eff_source,
                    added_at=time.time(),
                )
            ]
        return []

    single = parse_wallpaper_dir(p, source=eff_source)
    if single is not None:
        return [single]

    results: list[WallpaperEntry] = []
    try:
        children = sorted(p.iterdir(), key=lambda x: x.name.lower())
    except OSError:
        return []
    for child in children:
        if child.is_dir():
            entry = parse_wallpaper_dir(child, source=eff_source)
            if entry is not None:
                results.append(entry)
    return results


def scan_wallpaper_directories(
    exe_path: Path | str | None = None,
    steam_libs: list[Path] | None = None,
    extra_dirs: list[Path] | None = None,
) -> list[WallpaperEntry]:
    """扫描 Steam 创意工坊 431960、Wallpaper Engine 官方/个人项目目录及附加目录。"""
    libs = list(steam_libs) if steam_libs is not None else discover_steam_libraries()
    scan_targets: list[tuple[Path, str]] = []

    for lib in libs:
        ws = Path(lib) / "steamapps" / "workshop" / "content" / "431960"
        if ws.is_dir():
            scan_targets.append((ws, "steam_workshop"))

    eff_exe = Path(exe_path) if exe_path else find_wallpaper_engine_exe(steam_libs=libs)
    if eff_exe is not None:
        we_root = eff_exe.parent
        for rel, src in (
            ("projects/defaultprojects", "we_default"),
            ("projects/myprojects", "we_myprojects"),
        ):
            d = we_root / rel
            if d.is_dir():
                scan_targets.append((d, src))

    if extra_dirs:
        for d in extra_dirs:
            dp = Path(d)
            if dp.is_dir():
                scan_targets.append((dp, "imported"))

    dedup: dict[str, WallpaperEntry] = {}
    for root_dir, src in scan_targets:
        try:
            children = sorted(root_dir.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            entry = parse_wallpaper_dir(child, source=src)
            if entry is None:
                continue
            key = _norm_abs_path(entry.project_json)
            if key not in dedup:
                dedup[key] = entry

    entries = list(dedup.values())
    entries.sort(key=lambda e: (e.title.lower(), e.id))
    return entries


# ---------------------------------------------------------------------------
# 封面缩略图 & 收纳盒多帧合成引擎
# ---------------------------------------------------------------------------


def load_preview_pil(
    preview_path: str | Path,
    width: int,
    height: int,
) -> "Image.Image | None":
    """安全加载壁纸封面图（GIF 自动取首帧）并按 cover 模式居中裁切缩放到目标尺寸。"""
    if Image is None or not preview_path:
        return None
    p = Path(preview_path)
    if not p.is_file():
        return None
    tw = max(1, int(width))
    th = max(1, int(height))
    try:
        with Image.open(p) as raw:
            if getattr(raw, "is_animated", False):
                raw.seek(0)
            src = raw.convert("RGB")
        sw, sh = src.size
        if sw <= 0 or sh <= 0:
            return None
        ratio = max(tw / sw, th / sh)
        nw = max(tw, int(round(sw * ratio)))
        nh = max(th, int(round(sh * ratio)))
        resized = src.resize((nw, nh), _RESAMPLE_LANCZOS)
        left = max(0, (nw - tw) // 2)
        top = max(0, (nh - th) // 2)
        return resized.crop((left, top, left + tw, top + th))
    except Exception:
        return None


def _build_rounded_mask(pw: int, ph: int, radius_px: int) -> "Image.Image":
    r = max(0, min(int(radius_px), pw // 2, ph // 2))
    if r <= 0:
        return Image.new("L", (pw, ph), 255)
    oversample = 4 if max(pw, ph) <= 1400 else 2
    mw, mh = pw * oversample, ph * oversample
    mr = r * oversample
    mask = Image.new("L", (mw, mh), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, mw - 1, mh - 1), radius=mr, fill=255)
    return mask.resize((pw, ph), _RESAMPLE_LANCZOS)


def _mean_relative_luminance(rgb_img: "Image.Image") -> float:
    sample = rgb_img.resize((16, 16), Image.BILINEAR)
    pixels = list(sample.get_flattened_data()) if hasattr(sample, "get_flattened_data") else list(sample.getdata())
    if not pixels:
        return 0.85

    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    total = 0.0
    for r, g, b in pixels:
        total += 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)
    return total / len(pixels)


def _resolve_visual_source(entry_or_path: WallpaperEntry | str | Path) -> tuple[str, str]:
    """解析输入对应的 (可视图片/GIF路径, 默认标题)。"""
    if isinstance(entry_or_path, WallpaperEntry):
        cand = entry_or_path.preview_path or ""
        if cand and Path(cand).is_file():
            return cand, entry_or_path.title
        if entry_or_path.content_file and Path(entry_or_path.content_file).suffix.lower() in SUPPORTED_IMAGE_EXTS:
            return entry_or_path.content_file, entry_or_path.title
        return "", entry_or_path.title

    p = Path(str(entry_or_path or "").strip())
    if not str(entry_or_path or "").strip() or not p.exists():
        return "", ""
    if p.name.lower() == "project.json":
        parsed = parse_wallpaper_dir(p.parent)
        if parsed is not None:
            return _resolve_visual_source(parsed)
        return "", p.parent.name
    if p.is_dir():
        parsed = parse_wallpaper_dir(p)
        if parsed is not None:
            return _resolve_visual_source(parsed)
        return "", p.name
    if p.suffix.lower() in SUPPORTED_IMAGE_EXTS:
        return str(p.resolve()), p.stem
    # 视频文件尝试同目录 preview 封面图
    pv = _find_preview_in_dir(p.parent)
    return pv, p.stem


def _fit_rgb(
    src_rgb: "Image.Image",
    pw: int,
    ph: int,
    fit_mode: str,
    base_rgb: tuple[int, int, int],
) -> "Image.Image":
    sw, sh = src_rgb.size
    if sw <= 0 or sh <= 0:
        return Image.new("RGB", (pw, ph), base_rgb)
    mode = fit_mode if fit_mode in ("cover", "contain", "stretch", "tile") else "cover"
    if mode == "stretch":
        return src_rgb.resize((pw, ph), _RESAMPLE_LANCZOS)
    if mode == "contain":
        out = Image.new("RGB", (pw, ph), base_rgb)
        ratio = min(pw / sw, ph / sh)
        nw = max(1, min(pw, int(round(sw * ratio))))
        nh = max(1, min(ph, int(round(sh * ratio))))
        resized = src_rgb.resize((nw, nh), _RESAMPLE_LANCZOS)
        out.paste(resized, ((pw - nw) // 2, (ph - nh) // 2))
        return out
    if mode == "tile":
        out = Image.new("RGB", (pw, ph), base_rgb)
        th = max(32, min(ph // 2, 160))
        tw = max(32, int(round(sw * (th / max(1, sh)))))
        tile = src_rgb.resize((tw, th), _RESAMPLE_LANCZOS)
        for ty in range(0, ph, th):
            for tx in range(0, pw, tw):
                out.paste(tile, (tx, ty))
        return out
    # cover
    ratio = max(pw / sw, ph / sh)
    nw = max(pw, int(round(sw * ratio)))
    nh = max(ph, int(round(sh * ratio)))
    resized = src_rgb.resize((nw, nh), _RESAMPLE_LANCZOS)
    left = max(0, (nw - pw) // 2)
    top = max(0, (nh - ph) // 2)
    return resized.crop((left, top, left + pw, top + ph))


def _shrink_if_needed(img: "Image.Image", max_edge: int) -> "Image.Image":
    w, h = img.size
    m = max(w, h)
    if m <= max_edge or max_edge <= 0:
        return img
    ratio = max_edge / float(m)
    nw = max(1, int(round(w * ratio)))
    nh = max(1, int(round(h * ratio)))
    return img.resize((nw, nh), _RESAMPLE_LANCZOS)


def extract_wallpaper_frames(
    entry_or_path: WallpaperEntry | str | Path,
    *,
    max_frames: int = 48,
    max_edge: int = 720,
) -> tuple[list["Image.Image"], list[int], bool, str]:
    """抽取壁纸的可视帧序列，返回 (frames_rgb, durations_ms, is_animated, resolved_title)。"""
    if Image is None:
        return [], [], False, ""
    visual_path, title = _resolve_visual_source(entry_or_path)
    if not visual_path or not Path(visual_path).is_file():
        return [], [], False, title

    cap = max(1, int(max_frames))
    try:
        with Image.open(visual_path) as im:
            n_frames = int(getattr(im, "n_frames", 1))
            if n_frames <= 1:
                rgb = _shrink_if_needed(im.convert("RGB"), max_edge)
                return [rgb], [0], False, title

            # 均匀采样避免超大 GIF 占用过多内存与解码耗时
            if n_frames <= cap:
                indices = list(range(n_frames))
            else:
                indices = [int(round(i * (n_frames - 1) / (cap - 1))) for i in range(cap)]
                # 保序去重
                seen: set[int] = set()
                uniq: list[int] = []
                for idx in indices:
                    if idx not in seen:
                        seen.add(idx)
                        uniq.append(idx)
                indices = uniq

            # 采样步长补偿，保持总时长接近原动画
            step_factor = n_frames / float(max(1, len(indices)))
            frames: list[Image.Image] = []
            durations: list[int] = []
            for idx in indices:
                im.seek(idx)
                raw_dur = int(im.info.get("duration") or 80)
                if raw_dur <= 0:
                    raw_dur = 80
                eff_dur = max(65, min(220, int(round(raw_dur * step_factor))))
                frames.append(_shrink_if_needed(im.convert("RGB"), max_edge))
                durations.append(eff_dur)
            if not frames:
                return [], [], False, title
            return frames, durations, len(frames) > 1, title
    except Exception:
        return [], [], False, title


def compose_box_frame(
    src_rgb: "Image.Image",
    pw: int,
    ph: int,
    radius_px: int,
    *,
    fit_mode: str = "cover",
    dim_percent: int = 15,
    blur_level: str = "none",
    base_rgb: tuple[int, int, int] = (255, 253, 248),
) -> tuple["Image.Image", float]:
    """将单帧 RGB 壁纸合成为带圆角抗锯齿蒙版的收纳盒 RGBA 图，并返回平均相对亮度。"""
    tw = max(1, int(pw))
    th = max(1, int(ph))
    img = _fit_rgb(src_rgb, tw, th, fit_mode, base_rgb)
    if ImageFilter is not None:
        if blur_level == "soft":
            img = img.filter(ImageFilter.GaussianBlur(radius=1.8))
        elif blur_level == "medium":
            img = img.filter(ImageFilter.GaussianBlur(radius=4.0))
    dim = max(0, min(80, int(dim_percent)))
    if dim > 0:
        img = Image.blend(img, Image.new("RGB", (tw, th), (22, 21, 18)), dim / 100.0)
    lum = _mean_relative_luminance(img)
    rgba = img.convert("RGBA")
    rgba.putalpha(_build_rounded_mask(tw, th, radius_px))
    return rgba, lum


class BoxWallpaperPlayer:
    """面向桌面收纳盒的壁纸多帧缓存与切帧播放器（绝不改动电脑系统壁纸）。"""

    def __init__(self, *, max_cached_sizes: int = 24, max_frames: int = 48):
        self.max_cached_sizes = max(1, int(max_cached_sizes))
        self.max_frames = max(1, int(max_frames))
        self.active_source_path: str = ""
        self.active_title: str = ""
        self.is_animated: bool = False
        self.current_index: int = 0
        self.paused: bool = False
        self._source_frames: list[Any] = []
        self._durations_ms: list[int] = []
        self._rendered_cache: OrderedDict[tuple[Any, ...], tuple[list[Any], float]] = OrderedDict()
        self._rendered_tks: dict[tuple[Any, ...], Any] = {}

    @property
    def frame_count(self) -> int:
        return len(self._source_frames)

    @property
    def has_frames(self) -> bool:
        return bool(self._source_frames)

    def clear_rendered_cache(self) -> None:
        """仅清已按盒子尺寸渲染的 PhotoImage 缓存（调整暗化/模糊/填充后可瞬间重建）。"""
        self._rendered_cache.clear()
        self._rendered_tks.clear()

    def clear(self) -> None:
        """完全清空当前加载的壁纸帧与全部贴图缓存。"""
        self.active_source_path = ""
        self.active_title = ""
        self.is_animated = False
        self.current_index = 0
        self.paused = False
        self._source_frames.clear()
        self._durations_ms.clear()
        self.clear_rendered_cache()

    def load_wallpaper(
        self,
        entry_or_path: WallpaperEntry | str | Path,
        *,
        title: str = "",
    ) -> dict[str, Any]:
        """加载 Wallpaper Engine 壁纸（或动图/图片）帧序列供收纳盒内部播放。"""
        raw_path = entry_or_path.project_json if isinstance(entry_or_path, WallpaperEntry) else str(entry_or_path or "").strip()
        if not raw_path:
            return {
                "ok": False,
                "error": "未指定壁纸文件路径。",
                "animated": False,
                "frame_count": 0,
                "title": "",
            }
        frames, durations, animated, resolved_title = extract_wallpaper_frames(
            entry_or_path,
            max_frames=self.max_frames,
        )
        if not frames:
            return {
                "ok": False,
                "error": "该壁纸没有可渲染的封面或动图素材（支持 GIF/PNG/JPG/WebP）。",
                "animated": False,
                "frame_count": 0,
                "title": title or resolved_title,
            }
        self.clear()
        self._source_frames = frames
        self._durations_ms = durations
        self.is_animated = bool(animated and len(frames) > 1)
        self.active_source_path = raw_path
        self.active_title = title or resolved_title or Path(raw_path).stem
        self.current_index = 0
        self.paused = False
        return {
            "ok": True,
            "error": None,
            "animated": self.is_animated,
            "frame_count": len(frames),
            "title": self.active_title,
        }

    def current_delay_ms(self) -> int:
        if not self._durations_ms:
            return 90
        idx = self.current_index % len(self._durations_ms)
        return max(65, min(220, int(self._durations_ms[idx] or 90)))

    def advance_frame(self) -> int:
        if not self._source_frames:
            return 90
        self.current_index = (self.current_index + 1) % len(self._source_frames)
        return self.current_delay_ms()

    def get_box_frame(
        self,
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float = 22.0,
        fit_mode: str = "cover",
        dim_percent: int = 15,
        blur_level: str = "none",
        base_bg: str = "#fffdf8",
        master: Any = None,
        frame_index: int | None = None,
    ) -> tuple[Any, float | None]:
        """返回指定收纳盒尺寸的当前帧 PhotoImage 与背景相对亮度。"""
        if not self._source_frames or ImageTk is None:
            return None, None
        sc = max(0.25, min(6.0, float(scale)))
        pw = max(1, int(round(float(width) * sc)))
        ph = max(1, int(round(float(height) * sc)))
        rad_px = max(0, min(int(round(float(radius) * sc)), pw // 2, ph // 2))
        mode = fit_mode if fit_mode in ("cover", "contain", "stretch", "tile") else "cover"
        dim = max(0, min(80, int(dim_percent)))
        blur = blur_level if blur_level in ("none", "soft", "medium") else "none"
        bg_rgb = _hex_to_rgb(base_bg)
        key = (pw, ph, rad_px, mode, dim, blur, bg_rgb)

        master_tk = getattr(master, "tk", None) if master is not None else None
        cached = self._rendered_cache.get(key)
        if cached is not None:
            if master_tk is None or self._rendered_tks.get(key) is master_tk:
                self._rendered_cache.move_to_end(key)
                photos, lum = cached
                idx = (self.current_index if frame_index is None else int(frame_index)) % len(photos)
                return photos[idx], lum
            self._rendered_cache.pop(key, None)
            self._rendered_tks.pop(key, None)

        photos: list[Any] = []
        lum_acc = 0.0
        mask = _build_rounded_mask(pw, ph, rad_px)
        for src in self._source_frames:
            img = _fit_rgb(src, pw, ph, mode, bg_rgb)
            if ImageFilter is not None:
                if blur == "soft":
                    img = img.filter(ImageFilter.GaussianBlur(radius=1.8))
                elif blur == "medium":
                    img = img.filter(ImageFilter.GaussianBlur(radius=4.0))
            if dim > 0:
                img = Image.blend(img, Image.new("RGB", (pw, ph), (22, 21, 18)), dim / 100.0)
            if len(photos) < 3:
                lum_acc += _mean_relative_luminance(img)
            rgba = img.convert("RGBA")
            rgba.putalpha(mask)
            try:
                ph_img = ImageTk.PhotoImage(rgba, master=master) if master is not None else ImageTk.PhotoImage(rgba)
            except Exception:
                return None, None
            photos.append(ph_img)

        lum = lum_acc / float(min(3, len(photos)))
        self._rendered_cache[key] = (photos, lum)
        self._rendered_tks[key] = master_tk
        self._rendered_cache.move_to_end(key)
        while len(self._rendered_cache) > self.max_cached_sizes:
            old_key, _ = self._rendered_cache.popitem(last=False)
            self._rendered_tks.pop(old_key, None)

        idx = (self.current_index if frame_index is None else int(frame_index)) % len(photos)
        return photos[idx], lum


# ---------------------------------------------------------------------------
# 壁纸库索引持久化（仅管理归位自己的 JSON 索引，绝不删除原文件）
# ---------------------------------------------------------------------------


class WallpaperLibraryStore:
    """面向 data_dir/wallpaper_library.json 的原子读写壁纸索引库。"""

    def __init__(self, data_dir: Path | str):
        self.data_dir = Path(data_dir)
        self.file_path = self.data_dir / "wallpaper_library.json"

    def load(self) -> list[WallpaperEntry]:
        if not self.file_path.is_file():
            return []
        try:
            raw = json.loads(self.file_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return []
        items = raw.get("entries") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if not isinstance(items, list):
            return []
        dedup: dict[str, WallpaperEntry] = {}
        for item in items:
            entry = WallpaperEntry.from_dict(item)
            if entry is None:
                continue
            dedup[_norm_abs_path(entry.project_json)] = entry
        return list(dedup.values())

    def save(self, entries: list[WallpaperEntry]) -> list[WallpaperEntry]:
        dedup: dict[str, WallpaperEntry] = {}
        for e in entries:
            if not isinstance(e, WallpaperEntry):
                continue
            dedup[_norm_abs_path(e.project_json)] = e
        clean = list(dedup.values())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "entries": [e.to_dict() for e in clean],
        }
        tmp = self.file_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.file_path)
        return clean

    def merge_entries(self, incoming: list[WallpaperEntry]) -> tuple[list[WallpaperEntry], int]:
        """合并新条目至索引库：更新重复条目元数据，返回 (全部条目, 本次新增数量)。"""
        existing = self.load()
        by_key: dict[str, WallpaperEntry] = {_norm_abs_path(e.project_json): e for e in existing}
        added = 0
        for item in incoming:
            if not isinstance(item, WallpaperEntry):
                continue
            key = _norm_abs_path(item.project_json)
            if key in by_key:
                prev = by_key[key]
                item.added_at = prev.added_at or item.added_at
                if prev.source == "imported" and item.source != "imported":
                    item.source = prev.source
                by_key[key] = item
            else:
                by_key[key] = item
                added += 1
        saved = self.save(list(by_key.values()))
        return saved, added

    def import_path(self, target_path: Path | str, *, source: str = "imported") -> tuple[list[WallpaperEntry], int]:
        parsed = parse_wallpaper_path(target_path, source=source)
        if not parsed:
            return self.load(), 0
        return self.merge_entries(parsed)

    def remove(self, entry_id: str) -> bool:
        """仅从归位壁纸索引移除条目，绝不删除磁盘上的原始壁纸文件。"""
        existing = self.load()
        filtered = [e for e in existing if e.id != entry_id]
        if len(filtered) == len(existing):
            return False
        self.save(filtered)
        return True


# ---------------------------------------------------------------------------
# 电源状态检测（用于电池模式自动暂停收纳盒动态壁纸）
# ---------------------------------------------------------------------------


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def default_is_on_battery() -> bool | None:
    """读取 Windows 电源状态：电池返回 True，交流电返回 False，未知返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        status = _SYSTEM_POWER_STATUS()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
        if not ok:
            return None
        if status.ACLineStatus == 0:
            return True
        if status.ACLineStatus == 1:
            return False
    except Exception:
        pass
    return None
