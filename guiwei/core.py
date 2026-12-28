"""归位 · 桌面收纳盒 —— 与本机桌面直接交互的核心逻辑（不依赖界面库）。"""

from __future__ import annotations

import copy
import ctypes
import hashlib
import json
import math
import os
import re
import secrets
import time
from dataclasses import dataclass
from functools import cmp_to_key
from pathlib import Path


COLORS = {
    "coral": {"label": "朱砂", "tone": "#c65f41", "tint": "#f8e4da"},
    "amber": {"label": "金桂", "tone": "#a97b2b", "tint": "#f6ebd2"},
    "sage": {"label": "青苔", "tone": "#5f8068", "tint": "#e3ede1"},
    "indigo": {"label": "暮蓝", "tone": "#586c9c", "tint": "#e5e9f3"},
    "plum": {"label": "紫藤", "tone": "#8d5d88", "tint": "#f0e3ef"},
    "teal": {"label": "松石", "tone": "#3d817a", "tint": "#deeeea"},
    "slate": {"label": "墨灰", "tone": "#6c6d64", "tint": "#eae8df"},
}
COLOR_KEYS = ["coral", "amber", "sage", "indigo", "plum", "teal", "slate"]

TYPE_GROUPS = [
    {"key": "apps", "name": "应用与快捷方式", "color": "coral", "kinds": ["shortcut", "app"]},
    {"key": "docs", "name": "文档资料", "color": "indigo", "kinds": ["doc"]},
    {"key": "images", "name": "图片素材", "color": "amber", "kinds": ["image"]},
    {"key": "archives", "name": "压缩包", "color": "plum", "kinds": ["archive"]},
    {"key": "folders", "name": "文件夹", "color": "sage", "kinds": ["folder"]},
    {"key": "others", "name": "其他", "color": "slate", "kinds": ["file"]},
]

KIND_EXT = {
    "shortcut": {"lnk", "url"},
    "app": {"exe", "msi", "msix", "appx", "bat", "cmd", "com", "ps1", "vbs", "reg"},
    "image": {"png", "jpg", "jpeg", "jfif", "webp", "gif", "bmp", "tif", "tiff", "heic", "avif", "svg", "ico"},
    "doc": {"txt", "md", "markdown", "doc", "docx", "pdf", "wps", "xls", "xlsx", "xlsm", "csv",
            "ppt", "pptx", "rtf", "odt", "ods", "odp", "epub", "mobi", "log", "json", "xml",
            "yaml", "yml", "ini", "js", "py", "html", "htm"},
    "archive": {"zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz", "iso", "cab", "lzh"},
}

EXT_LABEL = {
    "lnk": "快捷方式", "url": "网址快捷方式", "exe": "应用程序", "msi": "安装程序",
    "pdf": "PDF 文档", "doc": "Word 文档", "docx": "Word 文档", "wps": "WPS 文档",
    "xls": "Excel 表格", "xlsx": "Excel 表格", "xlsm": "Excel 表格", "csv": "CSV 表格",
    "ppt": "演示文稿", "pptx": "演示文稿", "txt": "文本文档", "md": "Markdown 文档",
    "png": "PNG 图片", "jpg": "JPEG 图片", "jpeg": "JPEG 图片", "webp": "WebP 图片",
    "gif": "GIF 图片", "bmp": "BMP 图片", "svg": "SVG 图片", "zip": "ZIP 压缩包",
    "rar": "RAR 压缩包", "7z": "7Z 压缩包", "mp3": "音频", "mp4": "视频",
    "wav": "音频", "flac": "音频", "mkv": "视频", "mov": "视频",
}

SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store", "iconcache.db"}
MAX_BOX_NAME = 18


class OrganizerError(ValueError):
    """可以直接展示给用户的错误。"""


@dataclass(slots=True)
class Item:
    id: str
    name: str
    title: str
    ext: str
    kind: str
    source: str
    source_label: str
    size: int
    mtime_ns: int
    type_label: str
    icon_key: str
    full_path: str


def desktop_sources(override: str | None = None) -> list[dict]:
    if override:
        return [{"id": "u", "label": "桌面", "path": Path(override)}]
    home = os.environ.get("USERPROFILE") or str(Path.home())
    sources = [{"id": "u", "label": "我的桌面", "path": Path(home) / "Desktop"}]
    public = os.environ.get("PUBLIC") or r"C:\Users\Public"
    sources.append({"id": "p", "label": "公共桌面", "path": Path(public) / "Desktop"})
    return sources


def _natural_compare(a: Item, b: Item) -> int:
    try:
        fn = ctypes.windll.shlwapi.StrCmpLogicalW
        fn.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        fn.restype = ctypes.c_int
        result = fn(a.title, b.title)
        if result:
            return int(result)
        result = fn(a.name, b.name)
        if result:
            return int(result)
    except Exception:
        if a.title != b.title:
            return (a.title > b.title) - (a.title < b.title)
    return (a.source > b.source) - (a.source < b.source)


def _classify(name: str, is_dir: bool) -> tuple[str, str]:
    if is_dir:
        return "folder", ""
    ext = Path(name).suffix[1:].lower() if Path(name).suffix else ""
    for kind, extensions in KIND_EXT.items():
        if ext in extensions:
            return kind, ext
    return "file", ext


def _display_title(name: str, kind: str) -> str:
    if kind == "folder":
        return name
    suffix = Path(name).suffix
    if not suffix:
        return name
    base = name[: -len(suffix)]
    return base or name


def _type_label(kind: str, ext: str) -> str:
    if kind == "folder":
        return "文件夹"
    if ext in EXT_LABEL:
        return EXT_LABEL[ext]
    return f"{ext.upper()} 文件" if ext else "文件"


def clean_box_name(value: str) -> str:
    if not isinstance(value, str):
        raise OrganizerError("请填写收纳盒的名字。")
    name = re.sub(r"\s+", " ", value).strip()
    if not name:
        raise OrganizerError("名字不能是空的。")
    if len(name) > MAX_BOX_NAME:
        raise OrganizerError(f"名字最多 {MAX_BOX_NAME} 个字。")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise OrganizerError("名字里有不可用的字符。")
    return name


def blend(color_a: str, color_b: str, amount: float) -> str:
    """把两种 #rrggbb 颜色按 amount（0..1，取 color_a 的比例）混合。"""
    a = [int(color_a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(color_b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(a[i] * amount + b[i] * (1 - amount)):02x}" for i in range(3))


class Organizer:
    def __init__(self, data_dir: str | os.PathLike, desktop_override: str | None = None):
        self.data_dir = Path(data_dir)
        self.icons_dir = self.data_dir / "icons"
        self.cache_dir = self.data_dir / "cache"
        self.state_file = self.data_dir / "state.json"
        self.error_log = self.data_dir / "error.log"
        self.desktop_override = desktop_override
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.icons_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.items: list[Item] = []
        self.by_id: dict[str, Item] = {}
        self.state: dict = {"version": 1, "boxes": [], "updatedAt": 0}
        self.last_undo: dict | None = None
        self._signature: str | None = None
        self._load_state()

    # ---------- 错误日志与持久化 ----------

    def log_error(self, message: str) -> None:
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            with self.error_log.open("a", encoding="utf-8") as fp:
                fp.write(f"[{stamp}] {message}\n")
        except Exception:
            pass

    def _load_state(self) -> None:
        try:
            raw = self.state_file.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("state is not an object")
            boxes = []
            seen = set()
            for entry in parsed.get("boxes", []):
                box = self._normalize_box(entry)
                if box and box["id"] not in seen:
                    seen.add(box["id"])
                    boxes.append(box)
            free = {}
            raw_free = parsed.get("free")
            if isinstance(raw_free, dict):
                for key, value in raw_free.items():
                    if not isinstance(key, str) or not isinstance(value, (list, tuple)) or len(value) < 2:
                        continue
                    try:
                        x, y = float(value[0]), float(value[1])
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(x) and math.isfinite(y):
                        free[key] = [min(1.0, max(0.0, x)), min(1.0, max(0.0, y))]
            self.state = {"version": 1, "boxes": boxes, "free": free, "updatedAt": int(parsed.get("updatedAt", 0) or 0)}
        except FileNotFoundError:
            self.state = {"version": 1, "boxes": [], "free": {}, "updatedAt": 0}
        except Exception as exc:
            try:
                if self.state_file.exists():
                    backup = self.data_dir / f"state.corrupt-{int(time.time())}.json"
                    backup.write_bytes(self.state_file.read_bytes())
            except Exception:
                pass
            self.log_error(f"状态文件读取失败，已重新开始：{exc}")
            self.state = {"version": 1, "boxes": [], "free": {}, "updatedAt": 0}

    @staticmethod
    def _normalize_box(raw) -> dict | None:
        if not isinstance(raw, dict):
            return None
        box_id = raw.get("id")
        name = raw.get("name")
        if not isinstance(box_id, str) or not isinstance(name, str) or not box_id or not name.strip():
            return None
        name = re.sub(r"\s+", " ", name).strip()[:24]
        color = raw.get("color") if raw.get("color") in COLORS else "slate"
        items = [x for x in raw.get("items", []) if isinstance(x, str)] if isinstance(raw.get("items", []), list) else []
        return {"id": box_id[:64], "name": name, "color": color, "collapsed": bool(raw.get("collapsed")),
                "items": items}

    def save_state(self) -> None:
        try:
            self.state["updatedAt"] = int(time.time())
            tmp = self.state_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.state_file)
        except Exception as exc:
            self.log_error(f"保存状态失败：{exc}")

    # ---------- 扫描桌面 ----------

    def scan(self) -> bool:
        built: list[Item] = []
        for source in desktop_sources(self.desktop_override):
            try:
                entries = list(os.scandir(source["path"]))
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                lower = name.lower()
                if lower.startswith(".") or lower in SKIP_NAMES or name.startswith("~$"):
                    continue
                full_path = os.path.join(source["path"], name)
                try:
                    stat = entry.stat(follow_symlinks=True)
                except OSError:
                    continue
                is_dir = entry.is_dir(follow_symlinks=True)
                kind, ext = _classify(name, is_dir)
                source_id = source["id"]
                icon_key = hashlib.sha1(
                    f"v2|{full_path}|{stat.st_mtime_ns}|{stat.st_size}|{kind}".encode("utf-8", "surrogatepass")
                ).hexdigest()[:16]
                built.append(Item(
                    id=f"{source_id}:{name}", name=name, title=_display_title(name, kind), ext=ext, kind=kind,
                    source=source_id, source_label=source["label"], size=stat.st_size, mtime_ns=stat.st_mtime_ns,
                    type_label=_type_label(kind, ext), icon_key=icon_key, full_path=full_path,
                ))
        built.sort(key=cmp_to_key(_natural_compare))
        signature = "\x1e".join(f"{i.id}\x1f{i.mtime_ns}\x1f{i.size}\x1f{i.kind}" for i in built)
        if signature == self._signature:
            return False
        self._signature = signature
        self.items = built
        self.by_id = {item.id: item for item in built}
        state_changed = self._reconcile_state()
        if state_changed:
            self.save_state()
        return True

    def _reconcile_state(self) -> bool:
        alive = set(self.by_id)
        seen: set[str] = set()
        changed = False
        for box in self.state["boxes"]:
            kept = []
            for item_id in box["items"]:
                if item_id in alive and item_id not in seen:
                    seen.add(item_id)
                    kept.append(item_id)
                else:
                    changed = True
            if len(kept) != len(box["items"]):
                changed = True
            box["items"] = kept
        free = self.state.setdefault("free", {})
        for item_id in list(free):
            if item_id not in alive or item_id in seen:
                del free[item_id]
                changed = True
        return changed

    # ---------- 查询 ----------

    def assigned_ids(self) -> set[str]:
        result: set[str] = set()
        for box in self.state["boxes"]:
            result.update(box["items"])
        result.update(self.state.get("free", {}).keys())
        return result

    def owner_of(self, item_id: str) -> str | None:
        for box in self.state["boxes"]:
            if item_id in box["items"]:
                return box["id"]
        return None

    def assign_box(self, item_id: str, box_id: str | None) -> None:
        for box in self.state["boxes"]:
            box["items"] = [i for i in box["items"] if i != item_id]
        self.state.setdefault("free", {}).pop(item_id, None)
        if box_id is not None:
            box = self._box(box_id)
            box["items"].append(item_id)

    def _box(self, box_id: str) -> dict:
        for box in self.state["boxes"]:
            if box["id"] == box_id:
                return box
        raise OrganizerError("这个收纳盒已经不存在了。")

    def item_of(self, item_id: str) -> Item:
        item = self.by_id.get(item_id)
        if item is None:
            raise OrganizerError("这个项目已经不在桌面上了。")
        return item

    def icon_path_for(self, item: Item) -> Path:
        return self.icons_dir / f"{item.icon_key}.png"

    def missing_icon_items(self) -> list[Item]:
        return [item for item in self.items if not self.icon_path_for(item).is_file()]

    # ---------- 编辑操作 ----------

    def add_box(self, name: str, color: str) -> dict:
        name = clean_box_name(name)
        if any(b["name"].casefold() == name.casefold() for b in self.state["boxes"]):
            raise OrganizerError("已经有同名的收纳盒了。")
        if color not in COLORS:
            raise OrganizerError("没有这种颜色。")
        box = {"id": "b_" + secrets.token_hex(4), "name": name, "color": color, "collapsed": False, "items": []}
        self.state["boxes"].append(box)
        self.last_undo = None
        self.save_state()
        return box

    def update_box(self, box_id: str, *, name: str | None = None, color: str | None = None,
                   collapsed: bool | None = None) -> bool:
        box = self._box(box_id)
        changed = False
        content_changed = False
        if name is not None:
            clean = clean_box_name(name)
            if any(b["id"] != box_id and b["name"].casefold() == clean.casefold() for b in self.state["boxes"]):
                raise OrganizerError("已经有同名的收纳盒了。")
            if clean != box["name"]:
                box["name"] = clean
                changed = content_changed = True
        if color is not None:
            if color not in COLORS:
                raise OrganizerError("没有这种颜色。")
            if color != box["color"]:
                box["color"] = color
                changed = content_changed = True
        if collapsed is not None:
            value = bool(collapsed)
            if value != box["collapsed"]:
                box["collapsed"] = value
                changed = True
        if changed:
            if content_changed:
                self.last_undo = None
            self.save_state()
        return changed

    def delete_box(self, box_id: str) -> str:
        box = self._box(box_id)
        previous = self._snapshot()
        self.state["boxes"] = [b for b in self.state["boxes"] if b["id"] != box_id]
        token = self._remember(previous)
        self.save_state()
        return token

    def move_item(self, item_id: str, box_id: str | None) -> str | None:
        self.item_of(item_id)
        if box_id is not None:
            self._box(box_id)
        was_free = item_id in self.state.get("free", {})
        if box_id is None and self.owner_of(item_id) is None and not was_free:
            return None
        if box_id is not None and self.owner_of(item_id) == box_id and not was_free:
            return None
        previous = self._snapshot()
        self.assign_box(item_id, box_id)
        token = self._remember(previous)
        self.save_state()
        return token

    def float_item(self, item_id: str, x: float, y: float) -> str:
        """把项目放到桌面上的任意位置（x、y 是占可用区域的 0..1 归一化坐标）。"""
        self.item_of(item_id)
        previous = self._snapshot()
        for box in self.state["boxes"]:
            box["items"] = [i for i in box["items"] if i != item_id]
        self.state.setdefault("free", {})[item_id] = [
            min(1.0, max(0.0, float(x))), min(1.0, max(0.0, float(y))),
        ]
        token = self._remember(previous)
        self.save_state()
        return token

    def _snapshot(self) -> dict:
        return {"boxes": copy.deepcopy(self.state["boxes"]), "free": copy.deepcopy(self.state.get("free", {}))}

    def _remember(self, previous: dict) -> str:
        token = secrets.token_hex(6)
        self.last_undo = {"token": token, "boxes": previous["boxes"], "free": previous["free"], "at": time.time()}
        return token

    def organize_preview(self) -> dict:
        assigned = self.assigned_ids()
        unassigned = [item for item in self.items if item.id not in assigned]
        groups = []
        for definition in TYPE_GROUPS:
            members = [item for item in unassigned if item.kind in definition["kinds"]]
            if not members:
                continue
            existing = next((b for b in self.state["boxes"] if b["name"].strip().casefold() == definition["name"].casefold()), None)
            groups.append({
                "key": definition["key"], "name": definition["name"], "color": definition["color"],
                "count": len(members), "existing_box_id": existing["id"] if existing else None,
                "samples": [item.title for item in members[:6]],
            })
        return {"total": sum(g["count"] for g in groups), "groups": groups}

    def organize(self, group_keys: list[str] | None = None) -> dict | None:
        wanted = set(group_keys) if group_keys is not None else {g["key"] for g in TYPE_GROUPS}
        assigned = self.assigned_ids()
        previous = self._snapshot()
        summary = {"total": 0, "created": 0, "boxes": []}
        for definition in TYPE_GROUPS:
            if definition["key"] not in wanted:
                continue
            members = [item for item in self.items if item.id not in assigned and item.kind in definition["kinds"]]
            if not members:
                continue
            box = next((b for b in self.state["boxes"] if b["name"].strip().casefold() == definition["name"].casefold()), None)
            if box is None:
                box = {"id": "b_" + secrets.token_hex(4), "name": definition["name"], "color": definition["color"],
                       "collapsed": False, "items": []}
                self.state["boxes"].append(box)
                summary["created"] += 1
            for item in members:
                self.assign_box(item.id, box["id"])
                assigned.add(item.id)
                summary["total"] += 1
            summary["boxes"].append({"name": box["name"], "count": len(members)})
        if summary["total"] == 0:
            self.state["boxes"] = previous["boxes"]
            self.state["free"] = previous["free"]
            return None
        self._remember(previous)
        self.save_state()
        return summary

    def undo(self, token: str) -> None:
        if not self.last_undo or token != self.last_undo.get("token"):
            raise OrganizerError("这次撤销已经过期了，因为之后又有新的改动。")
        self.state["boxes"] = copy.deepcopy(self.last_undo["boxes"])
        self.state["free"] = copy.deepcopy(self.last_undo.get("free", {}))
        self.last_undo = None
        self._reconcile_state()
        self.save_state()

    def assigned_count(self) -> int:
        assigned = self.assigned_ids()
        return sum(1 for item in self.items if item.id in assigned)
