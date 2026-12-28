# -*- coding: utf-8 -*-
"""归位 · 桌面剪切板收纳盒核心模块（数据模型、隐私过滤、原子持久化、Win32 与内存后端、轮询监控）。"""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import math
import os
import re
import secrets
import struct
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol

try:
    from PIL import Image, ImageGrab
except Exception:  # pragma: no cover - Pillow 在桌面运行环境已内置
    Image = None  # type: ignore[assignment]
    ImageGrab = None  # type: ignore[assignment]


VALID_ENTRY_KINDS = ("text", "files", "image")

# Win32 剪贴板标准格式常量
CF_TEXT = 1
CF_BITMAP = 2
CF_DIB = 8
CF_UNICODETEXT = 13
CF_HDROP = 15

GMEM_MOVEABLE = 0x0002
GMEM_ZEROINIT = 0x0040
GHND = GMEM_MOVEABLE | GMEM_ZEROINIT

# 隐私过滤规则
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN\s+(?:[A-Z0-9-]+\s+)*PRIVATE\s+KEY-----",
    re.IGNORECASE,
)
_WINDOWS_EXCLUDE_RE = re.compile(
    r"(?:ExcludeClipboardContentFromMonitorProcessing|CanIncludeInClipboardHistory\s*(?:==|=|:)\s*0)",
    re.IGNORECASE,
)
_KNOWN_SECRET_RE = re.compile(
    r"(?:"
    r"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r")"
)
_TOKEN_CANDIDATE_RE = re.compile(r"^[A-Za-z0-9+/=_-]{36,}$")
_HEX_CANDIDATE_RE = re.compile(r"^[0-9a-fA-F]{48,}$")


def _shannon_entropy(text: str) -> float:
    """计算字符串香农熵（bits/char）。"""
    if not text:
        return 0.0
    length = len(text)
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    entropy = 0.0
    for count in counts.values():
        p = count / length
        entropy -= p * math.log2(p)
    return entropy


def _has_mixed_token_classes(token: str) -> bool:
    """判断 token 是否包含多种字符类别，减少普通英文长串误判。"""
    classes = 0
    if any("a" <= ch <= "z" for ch in token):
        classes += 1
    if any("A" <= ch <= "Z" for ch in token):
        classes += 1
    if any("0" <= ch <= "9" for ch in token):
        classes += 1
    if any(ch in "+/=_-." for ch in token):
        classes += 1
    return classes >= 2


def is_sensitive_text(text: str) -> bool:
    """判断文本是否包含明显私钥、高熵敏感凭据或 Windows 剪贴板排除标记。"""
    if not isinstance(text, str) or not text:
        return False
    if _PRIVATE_KEY_RE.search(text):
        return True
    if _WINDOWS_EXCLUDE_RE.search(text):
        return True
    if _KNOWN_SECRET_RE.search(text):
        return True

    for raw_part in text.split():
        part = raw_part.strip(" \t\r\n\"'`()[]{}<>,;")
        if len(part) < 36:
            continue
        # 跳过常规 URL 与本地路径
        low = part.lower()
        if low.startswith(("http://", "https://", "file://", "ftp://")):
            continue
        if "\\" in part or "/" in part:
            # 注意 Base64 可能含 '/'，仅当同时不像常规路径且高熵时继续检测
            if part.startswith(("/", "./", "../")) or (len(part) >= 3 and part[1:3] == ":\\"):
                continue

        if _HEX_CANDIDATE_RE.match(part) and _has_mixed_token_classes(part):
            if _shannon_entropy(part) >= 3.5:
                return True
        if _TOKEN_CANDIDATE_RE.match(part) and _has_mixed_token_classes(part):
            entropy = _shannon_entropy(part)
            has_digit = any("0" <= ch <= "9" for ch in part)
            has_upper = any("A" <= ch <= "Z" for ch in part)
            has_lower = any("a" <= ch <= "z" for ch in part)
            # 含数字+字母混合的高熵长串视为敏感 token
            if has_digit and (has_upper or has_lower) and entropy >= 4.0:
                return True
            if len(part) >= 48 and entropy >= 4.3:
                return True
    return False


def _make_preview(
    kind: str,
    text: str,
    files: list[str],
    preview: str = "",
    max_len: int = 120,
) -> str:
    """生成紧凑单行展示摘要。"""
    if isinstance(preview, str) and preview.strip():
        clean = re.sub(r"\s+", " ", preview).strip()
    elif kind == "files" and files:
        first_name = Path(files[0]).name or files[0]
        if len(files) == 1:
            clean = first_name
        else:
            clean = f"{first_name} 等 {len(files)} 项"
    elif kind == "image":
        clean = re.sub(r"\s+", " ", text or "").strip() or "图片"
    else:
        clean = re.sub(r"\s+", " ", text or "").strip()
    if len(clean) > max_len:
        return clean[: max_len - 3].rstrip() + "..."
    return clean


def _compute_content_hash(
    kind: str,
    text: str,
    files: list[str],
    image_path: str,
) -> str:
    """根据条目类型与真实内容生成稳定去重指纹。"""
    h = hashlib.sha256()
    h.update(kind.encode("utf-8"))
    h.update(b"\x00")
    if kind == "files":
        for item in files:
            h.update(item.encode("utf-8", errors="replace"))
            h.update(b"\x00")
    elif kind == "image":
        img_bytes: bytes | None = None
        if image_path:
            p = Path(image_path)
            if p.is_file():
                try:
                    img_bytes = p.read_bytes()
                except OSError:
                    img_bytes = None
        if img_bytes is not None:
            h.update(hashlib.sha256(img_bytes).digest())
        elif image_path:
            h.update(image_path.encode("utf-8", errors="replace"))
        else:
            h.update(text.encode("utf-8", errors="replace"))
    else:
        h.update(text.encode("utf-8", errors="replace"))
    return h.hexdigest()


@dataclass
class ClipboardEntry:
    """单条剪切板历史记录。"""

    id: str
    kind: str
    text: str
    preview: str
    created_at: float
    last_used_at: float
    use_count: int = 0
    pinned: bool = False
    image_path: str = ""
    files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "text": self.text,
            "preview": self.preview,
            "created_at": float(self.created_at),
            "last_used_at": float(self.last_used_at),
            "use_count": int(self.use_count),
            "pinned": bool(self.pinned),
            "image_path": str(self.image_path or ""),
            "files": [str(f) for f in self.files],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ClipboardEntry:
        if not isinstance(raw, Mapping):
            raise ValueError("ClipboardEntry 数据必须是字典")
        kind = str(raw.get("kind") or "text").strip().lower()
        if kind not in VALID_ENTRY_KINDS:
            kind = "text"
        text = str(raw.get("text") or "")
        raw_files = raw.get("files")
        files = [str(f) for f in raw_files if isinstance(f, str) and f.strip()] if isinstance(raw_files, list) else []
        image_path = str(raw.get("image_path") or "").strip()
        preview = _make_preview(kind, text, files, str(raw.get("preview") or ""))
        now = time.time()
        try:
            created_at = float(raw.get("created_at", now))
            if not math.isfinite(created_at):
                created_at = now
        except (TypeError, ValueError):
            created_at = now
        try:
            last_used_at = float(raw.get("last_used_at", created_at))
            if not math.isfinite(last_used_at):
                last_used_at = created_at
        except (TypeError, ValueError):
            last_used_at = created_at
        try:
            use_count = max(0, int(raw.get("use_count", 0)))
        except (TypeError, ValueError):
            use_count = 0
        pinned = bool(raw.get("pinned", False))
        entry_id = str(raw.get("id") or "").strip() or f"clip_{secrets.token_hex(6)}"
        return cls(
            id=entry_id,
            kind=kind,
            text=text,
            preview=preview,
            created_at=created_at,
            last_used_at=last_used_at,
            use_count=use_count,
            pinned=pinned,
            image_path=image_path,
            files=files,
        )


class ClipboardHistoryStore:
    """剪切板历史原子持久化仓库。"""

    def __init__(self, data_dir: Path | str, max_history: int = 60):
        self.data_dir = Path(data_dir)
        self.file_path = self.data_dir / "clipboard_history.json"
        self.cache_dir = self.data_dir / "clipboard_cache"
        self.max_history = max(1, int(max_history))
        self._entries: list[ClipboardEntry] = []
        self._hashes: dict[str, str] = {}
        self.load()

    @property
    def entries(self) -> list[ClipboardEntry]:
        return list(self._entries)

    def list_entries(self) -> list[ClipboardEntry]:
        return list(self._entries)

    def _entry_hash(self, entry: ClipboardEntry) -> str:
        return _compute_content_hash(entry.kind, entry.text, entry.files, entry.image_path)

    def _sort_entries(self) -> None:
        self._entries.sort(
            key=lambda e: (1 if e.pinned else 0, e.last_used_at, e.created_at),
            reverse=True,
        )

    def _rebuild_hash_index(self) -> None:
        self._hashes = {e.id: self._entry_hash(e) for e in self._entries}

    def _cleanup_orphaned_image(self, image_path: str) -> None:
        if not image_path:
            return
        try:
            p = Path(image_path).resolve()
            cache_root = self.cache_dir.resolve()
            if p.parent != cache_root:
                return
            if any(Path(e.image_path).resolve() == p for e in self._entries if e.image_path):
                return
            if p.is_file():
                p.unlink(missing_ok=True)
        except OSError:
            pass

    def _evict_if_needed(self) -> list[ClipboardEntry]:
        removed: list[ClipboardEntry] = []
        while len(self._entries) > self.max_history:
            # 列表已按 (pinned desc, last_used_at desc) 排序，末尾非置顶项即最旧非置顶项
            victim_idx = -1
            for idx in range(len(self._entries) - 1, -1, -1):
                if not self._entries[idx].pinned:
                    victim_idx = idx
                    break
            if victim_idx < 0:
                victim_idx = len(self._entries) - 1
            victim = self._entries.pop(victim_idx)
            self._hashes.pop(victim.id, None)
            removed.append(victim)
        for victim in removed:
            self._cleanup_orphaned_image(victim.image_path)
        return removed

    def load(self) -> list[ClipboardEntry]:
        self._entries = []
        self._hashes = {}
        if not self.file_path.is_file():
            return []
        try:
            raw = json.loads(self.file_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        raw_items = raw.get("entries") if isinstance(raw, Mapping) else raw
        if not isinstance(raw_items, list):
            return []
        seen_ids: set[str] = set()
        seen_hashes: set[str] = set()
        for item in raw_items:
            try:
                entry = ClipboardEntry.from_dict(item)
            except Exception:
                continue
            if self._is_empty_entry(entry.kind, entry.text, entry.files, entry.image_path):
                continue
            if entry.id in seen_ids:
                continue
            h = self._entry_hash(entry)
            if h in seen_hashes:
                continue
            seen_ids.add(entry.id)
            seen_hashes.add(h)
            self._entries.append(entry)
        self._sort_entries()
        self._rebuild_hash_index()
        if len(self._entries) > self.max_history:
            self._evict_if_needed()
            self.save()
        return self.list_entries()

    def save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "max_history": self.max_history,
            "entries": [e.to_dict() for e in self._entries],
        }
        tmp = self.file_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.file_path)

    @staticmethod
    def _is_empty_entry(kind: str, text: str, files: list[str], image_path: str) -> bool:
        if kind == "files":
            return len(files) == 0
        if kind == "image":
            return not image_path and not (text or "").strip()
        return not (text or "").strip()

    def get(self, entry_id: str) -> ClipboardEntry | None:
        for entry in self._entries:
            if entry.id == entry_id:
                return entry
        return None

    def add_entry(
        self,
        kind: str,
        text: str,
        *,
        preview: str = "",
        files: list[str] | None = None,
        image_path: str = "",
        now: float | None = None,
    ) -> ClipboardEntry | None:
        norm_kind = str(kind or "text").strip().lower()
        if norm_kind not in VALID_ENTRY_KINDS:
            norm_kind = "text"
        norm_text = "" if text is None else str(text)
        norm_files = [str(f) for f in (files or []) if isinstance(f, str) and f.strip()]
        norm_image_path = str(image_path or "").strip()

        if self._is_empty_entry(norm_kind, norm_text, norm_files, norm_image_path):
            return None

        ts = float(now) if now is not None else time.time()
        content_hash = _compute_content_hash(norm_kind, norm_text, norm_files, norm_image_path)

        # 内容哈希去重：命中已有条目则刷新 last_used_at 并置顶排序
        for existing in self._entries:
            if self._hashes.get(existing.id) == content_hash:
                existing.last_used_at = ts
                if preview and preview.strip():
                    existing.preview = _make_preview(norm_kind, norm_text, norm_files, preview)
                if norm_image_path and not existing.image_path:
                    existing.image_path = norm_image_path
                # 把刚刷新的同组条目放到同时间戳之前
                self._entries.remove(existing)
                self._entries.insert(0, existing)
                self._sort_entries()
                self.save()
                return existing

        entry = ClipboardEntry(
            id=f"clip_{secrets.token_hex(6)}",
            kind=norm_kind,
            text=norm_text,
            preview=_make_preview(norm_kind, norm_text, norm_files, preview),
            created_at=ts,
            last_used_at=ts,
            use_count=0,
            pinned=False,
            image_path=norm_image_path,
            files=norm_files,
        )
        self._entries.insert(0, entry)
        self._hashes[entry.id] = content_hash
        self._sort_entries()
        self._evict_if_needed()
        self.save()
        return entry if entry in self._entries else None

    def mark_used(self, entry_id: str, now: float | None = None) -> ClipboardEntry | None:
        entry = self.get(entry_id)
        if entry is None:
            return None
        ts = float(now) if now is not None else time.time()
        entry.use_count += 1
        entry.last_used_at = ts
        self._entries.remove(entry)
        self._entries.insert(0, entry)
        self._sort_entries()
        self.save()
        return entry

    def toggle_pin(self, entry_id: str) -> bool:
        entry = self.get(entry_id)
        if entry is None:
            return False
        entry.pinned = not entry.pinned
        self._sort_entries()
        self.save()
        return True

    def remove(self, entry_id: str) -> bool:
        for idx, entry in enumerate(self._entries):
            if entry.id == entry_id:
                removed = self._entries.pop(idx)
                self._hashes.pop(entry_id, None)
                self._cleanup_orphaned_image(removed.image_path)
                self.save()
                return True
        return False

    def clear(self, keep_pinned: bool = False) -> int:
        if keep_pinned:
            kept = [e for e in self._entries if e.pinned]
            removed = [e for e in self._entries if not e.pinned]
        else:
            kept = []
            removed = list(self._entries)
        if not removed:
            return 0
        self._entries = kept
        self._rebuild_hash_index()
        for entry in removed:
            self._cleanup_orphaned_image(entry.image_path)
        self.save()
        return len(removed)

    def set_max_history(self, limit: int) -> None:
        new_limit = max(1, int(limit))
        if new_limit == self.max_history and len(self._entries) <= new_limit:
            return
        self.max_history = new_limit
        self._evict_if_needed()
        self.save()


class ClipboardBackend(Protocol):
    """剪切板后端协议（Win32 真实后端与内存测试后端共享）。"""

    def get_sequence_number(self) -> int: ...

    def is_sensitive_clipboard(self) -> bool: ...

    def read_snapshot(
        self,
        cache_images: bool = True,
        cache_dir: Path | str | None = None,
    ) -> dict[str, Any] | None: ...

    def write_text(self, text: str) -> bool: ...

    def write_entry(self, entry: ClipboardEntry) -> bool: ...


class Win32ClipboardBackend:
    """基于 ctypes 显式 64 位绑定的 Windows 剪贴板后端。"""

    def __init__(self) -> None:
        self._is_windows = sys.platform == "win32"
        self._user32 = None
        self._kernel32 = None
        self._shell32 = None
        self._fmt_exclude_monitor = 0
        self._fmt_can_include_history = 0
        self._fmt_viewer_ignore = 0
        if self._is_windows:
            self._bind_win32_apis()

    def _bind_win32_apis(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        user32.GetClipboardSequenceNumber.argtypes = []
        user32.GetClipboardSequenceNumber.restype = wintypes.DWORD

        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL

        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL

        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = wintypes.BOOL

        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE

        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE

        user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

        user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterClipboardFormatW.restype = wintypes.UINT

        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL

        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p

        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL

        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalFree.restype = wintypes.HGLOBAL

        kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalSize.restype = ctypes.c_size_t

        shell32.DragQueryFileW.argtypes = [
            wintypes.HANDLE,
            wintypes.UINT,
            wintypes.LPWSTR,
            wintypes.UINT,
        ]
        shell32.DragQueryFileW.restype = wintypes.UINT

        self._user32 = user32
        self._kernel32 = kernel32
        self._shell32 = shell32

        self._fmt_exclude_monitor = int(
            user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
        )
        self._fmt_can_include_history = int(
            user32.RegisterClipboardFormatW("CanIncludeInClipboardHistory")
        )
        self._fmt_viewer_ignore = int(
            user32.RegisterClipboardFormatW("Clipboard Viewer Ignore")
        )

    def _open_clipboard(self, retries: int = 3, delay_s: float = 0.01) -> bool:
        if not self._user32:
            return False
        for idx in range(max(1, retries)):
            if self._user32.OpenClipboard(None):
                return True
            if idx + 1 < retries:
                time.sleep(delay_s)
        return False

    def get_sequence_number(self) -> int:
        if not self._user32:
            return 0
        return int(self._user32.GetClipboardSequenceNumber())

    def is_sensitive_clipboard(self) -> bool:
        if not self._user32 or not self._kernel32:
            return False
        if self._fmt_exclude_monitor and self._user32.IsClipboardFormatAvailable(self._fmt_exclude_monitor):
            return True
        if self._fmt_viewer_ignore and self._user32.IsClipboardFormatAvailable(self._fmt_viewer_ignore):
            return True
        if self._fmt_can_include_history and self._user32.IsClipboardFormatAvailable(self._fmt_can_include_history):
            if not self._open_clipboard():
                return False
            try:
                handle = self._user32.GetClipboardData(self._fmt_can_include_history)
                if handle and int(self._kernel32.GlobalSize(handle)) >= 4:
                    ptr = self._kernel32.GlobalLock(handle)
                    if ptr:
                        try:
                            flag = ctypes.c_uint32.from_address(ptr).value
                            if flag == 0:
                                return True
                        finally:
                            self._kernel32.GlobalUnlock(handle)
            finally:
                self._user32.CloseClipboard()
        return False

    def read_snapshot(
        self,
        cache_images: bool = True,
        cache_dir: Path | str | None = None,
    ) -> dict[str, Any] | None:
        if not self._user32 or not self._kernel32 or not self._shell32:
            return None

        # 1. 优先读取文件列表 CF_HDROP
        if self._user32.IsClipboardFormatAvailable(CF_HDROP):
            if self._open_clipboard():
                try:
                    hdrop = self._user32.GetClipboardData(CF_HDROP)
                    if hdrop:
                        count = int(self._shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0))
                        files: list[str] = []
                        for i in range(count):
                            length = int(self._shell32.DragQueryFileW(hdrop, i, None, 0))
                            if length <= 0:
                                continue
                            buf = ctypes.create_unicode_buffer(length + 1)
                            copied = int(self._shell32.DragQueryFileW(hdrop, i, buf, length + 1))
                            if copied > 0 and buf.value.strip():
                                files.append(buf.value)
                        if files:
                            return {
                                "kind": "files",
                                "text": "\n".join(files),
                                "files": files,
                                "image_path": "",
                                "preview": _make_preview("files", "", files),
                            }
                finally:
                    self._user32.CloseClipboard()

        # 2. 读取 Unicode 文本 CF_UNICODETEXT
        if self._user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            if self._open_clipboard():
                try:
                    handle = self._user32.GetClipboardData(CF_UNICODETEXT)
                    if handle:
                        ptr = self._kernel32.GlobalLock(handle)
                        if ptr:
                            try:
                                text = ctypes.wstring_at(ptr)
                            finally:
                                self._kernel32.GlobalUnlock(handle)
                            if text and text.strip():
                                return {
                                    "kind": "text",
                                    "text": text,
                                    "files": [],
                                    "image_path": "",
                                    "preview": _make_preview("text", text, []),
                                }
                finally:
                    self._user32.CloseClipboard()

        # 3. 读取位图并缓存缩略图
        if cache_images and ImageGrab is not None and (
            self._user32.IsClipboardFormatAvailable(CF_DIB)
            or self._user32.IsClipboardFormatAvailable(CF_BITMAP)
        ):
            try:
                grabbed = ImageGrab.grabclipboard()
            except Exception:
                grabbed = None
            if Image is not None and isinstance(grabbed, Image.Image):
                w, h = grabbed.size
                img_copy = grabbed.copy()
                img_copy.thumbnail((480, 320))
                buf = io.BytesIO()
                img_copy.save(buf, format="PNG")
                png_bytes = buf.getvalue()
                digest = hashlib.sha256(png_bytes).hexdigest()[:16]
                saved_path = ""
                if cache_dir is not None:
                    target_dir = Path(cache_dir)
                    target_dir.mkdir(parents=True, exist_ok=True)
                    out_file = target_dir / f"clip_{digest}.png"
                    if not out_file.exists():
                        tmp = out_file.with_suffix(".png.tmp")
                        tmp.write_bytes(png_bytes)
                        os.replace(tmp, out_file)
                    saved_path = str(out_file)
                label = f"图片 {w}x{h}"
                return {
                    "kind": "image",
                    "text": label,
                    "files": [],
                    "image_path": saved_path,
                    "preview": label,
                }
            if isinstance(grabbed, list):
                files = [str(p) for p in grabbed if isinstance(p, str) and p.strip()]
                if files:
                    return {
                        "kind": "files",
                        "text": "\n".join(files),
                        "files": files,
                        "image_path": "",
                        "preview": _make_preview("files", "", files),
                    }
        return None

    def _alloc_and_set(self, fmt: int, payload: bytes) -> bool:
        if not self._user32 or not self._kernel32:
            return False
        hmem = self._kernel32.GlobalAlloc(GHND, len(payload))
        if not hmem:
            return False
        ptr = self._kernel32.GlobalLock(hmem)
        if not ptr:
            self._kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, payload, len(payload))
        finally:
            self._kernel32.GlobalUnlock(hmem)

        if not self._open_clipboard():
            self._kernel32.GlobalFree(hmem)
            return False
        try:
            self._user32.EmptyClipboard()
            res = self._user32.SetClipboardData(fmt, hmem)
            if not res:
                self._kernel32.GlobalFree(hmem)
                return False
            return True
        finally:
            self._user32.CloseClipboard()

    def write_text(self, text: str) -> bool:
        if not isinstance(text, str):
            return False
        payload = text.encode("utf-16-le") + b"\x00\x00"
        return self._alloc_and_set(CF_UNICODETEXT, payload)

    def write_entry(self, entry: ClipboardEntry) -> bool:
        if entry.kind == "files" and entry.files:
            # DROPFILES: DWORD pFiles(20), POINT pt(0,0), BOOL fNC(0), BOOL fWide(1)
            header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
            body = "".join(f"{path}\x00" for path in entry.files).encode("utf-16-le") + b"\x00\x00"
            if self._alloc_and_set(CF_HDROP, header + body):
                return True
            return self.write_text("\n".join(entry.files))

        if entry.kind == "image" and entry.image_path and Image is not None:
            p = Path(entry.image_path)
            if p.is_file():
                try:
                    with Image.open(p) as im:
                        rgb = im.convert("RGB")
                        bmp_buf = io.BytesIO()
                        rgb.save(bmp_buf, format="BMP")
                        dib_bytes = bmp_buf.getvalue()[14:]
                    if dib_bytes and self._alloc_and_set(CF_DIB, dib_bytes):
                        return True
                except Exception:
                    pass
            return self.write_text(entry.text or entry.preview)

        return self.write_text(entry.text)


class MemoryClipboardBackend:
    """内存剪贴板模拟后端（供单元测试注入，完全不触碰真实系统剪贴板）。"""

    def __init__(self, initial_seq: int = 0) -> None:
        self._seq = int(initial_seq)
        self._sensitive = False
        self._snapshot: dict[str, Any] | None = None
        self._pending_image_bytes: bytes | None = None
        self._pending_image_size: tuple[int, int] = (0, 0)
        self.written_entries: list[ClipboardEntry] = []

    def get_sequence_number(self) -> int:
        return self._seq

    def is_sensitive_clipboard(self) -> bool:
        return self._sensitive

    def set_sensitive(self, sensitive: bool) -> None:
        self._sensitive = bool(sensitive)

    def push_text(self, text: str, *, sensitive: bool = False) -> int:
        self._seq += 1
        self._sensitive = bool(sensitive)
        self._pending_image_bytes = None
        if text and text.strip():
            self._snapshot = {
                "kind": "text",
                "text": text,
                "files": [],
                "image_path": "",
                "preview": _make_preview("text", text, []),
            }
        else:
            self._snapshot = None
        return self._seq

    def push_files(self, files: list[str], *, sensitive: bool = False) -> int:
        self._seq += 1
        self._sensitive = bool(sensitive)
        self._pending_image_bytes = None
        clean_files = [str(f) for f in files if isinstance(f, str) and f.strip()]
        if clean_files:
            self._snapshot = {
                "kind": "files",
                "text": "\n".join(clean_files),
                "files": clean_files,
                "image_path": "",
                "preview": _make_preview("files", "", clean_files),
            }
        else:
            self._snapshot = None
        return self._seq

    def push_image(
        self,
        image_path: str = "",
        *,
        width: int = 120,
        height: int = 80,
        text: str = "",
        image_bytes: bytes | None = None,
        sensitive: bool = False,
    ) -> int:
        self._seq += 1
        self._sensitive = bool(sensitive)
        self._pending_image_bytes = image_bytes
        self._pending_image_size = (width, height)
        label = text.strip() if text and text.strip() else f"图片 {width}x{height}"
        self._snapshot = {
            "kind": "image",
            "text": label,
            "files": [],
            "image_path": str(image_path or ""),
            "preview": label,
        }
        return self._seq

    def clear_clipboard(self, *, sensitive: bool = False) -> int:
        self._seq += 1
        self._sensitive = bool(sensitive)
        self._pending_image_bytes = None
        self._snapshot = None
        return self._seq

    def read_snapshot(
        self,
        cache_images: bool = True,
        cache_dir: Path | str | None = None,
    ) -> dict[str, Any] | None:
        if self._snapshot is None:
            return None
        snap = dict(self._snapshot)
        snap["files"] = list(snap.get("files") or [])
        if snap["kind"] == "image":
            if not cache_images:
                return None
            if self._pending_image_bytes and cache_dir is not None and not snap["image_path"]:
                target_dir = Path(cache_dir)
                target_dir.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256(self._pending_image_bytes).hexdigest()[:16]
                out_file = target_dir / f"clip_{digest}.png"
                if not out_file.exists():
                    tmp = out_file.with_suffix(".png.tmp")
                    tmp.write_bytes(self._pending_image_bytes)
                    os.replace(tmp, out_file)
                snap["image_path"] = str(out_file)
        return snap

    def write_text(self, text: str) -> bool:
        if not isinstance(text, str):
            return False
        self._seq += 1
        self._sensitive = False
        self._pending_image_bytes = None
        self._snapshot = {
            "kind": "text",
            "text": text,
            "files": [],
            "image_path": "",
            "preview": _make_preview("text", text, []),
        }
        return True

    def write_entry(self, entry: ClipboardEntry) -> bool:
        self._seq += 1
        self._sensitive = False
        self._pending_image_bytes = None
        self._snapshot = {
            "kind": entry.kind,
            "text": entry.text,
            "files": list(entry.files),
            "image_path": entry.image_path,
            "preview": entry.preview,
        }
        self.written_entries.append(ClipboardEntry.from_dict(entry.to_dict()))
        return True


class ClipboardMonitor:
    """剪贴板变化轮询器：基于序列号零开销判定，支持自写回防重与隐私过滤。"""

    def __init__(
        self,
        store: ClipboardHistoryStore,
        *,
        backend: ClipboardBackend | None = None,
        enabled: bool = True,
        ignore_sensitive: bool = True,
        cache_images: bool = True,
    ) -> None:
        self.store = store
        if backend is not None:
            self.backend: ClipboardBackend = backend
        elif sys.platform == "win32":
            self.backend = Win32ClipboardBackend()
        else:
            self.backend = MemoryClipboardBackend()
        self.enabled = bool(enabled)
        self.ignore_sensitive = bool(ignore_sensitive)
        self.cache_images = bool(cache_images)
        self._last_seq: int | None = None
        self._last_written_seq: int | None = None

    def poll(self, *, now: float | None = None) -> ClipboardEntry | None:
        if not self.enabled:
            return None

        seq = self.backend.get_sequence_number()
        if self._last_seq is not None and seq == self._last_seq:
            return None
        if self._last_written_seq is not None and seq == self._last_written_seq:
            self._last_seq = seq
            return None

        self._last_seq = seq

        if self.ignore_sensitive and self.backend.is_sensitive_clipboard():
            return None

        snap = self.backend.read_snapshot(
            cache_images=self.cache_images,
            cache_dir=self.store.cache_dir,
        )
        if not snap:
            return None

        kind = str(snap.get("kind") or "text")
        text = str(snap.get("text") or "")
        preview = str(snap.get("preview") or "")
        files = list(snap.get("files") or [])
        image_path = str(snap.get("image_path") or "")

        if self.ignore_sensitive:
            if kind == "text" and is_sensitive_text(text):
                return None
            if kind == "files" and any(is_sensitive_text(f) for f in files):
                return None

        return self.store.add_entry(
            kind,
            text,
            preview=preview,
            files=files,
            image_path=image_path,
            now=now,
        )

    def copy_entry(self, entry_id: str, *, now: float | None = None) -> ClipboardEntry | None:
        entry = self.store.get(entry_id)
        if entry is None:
            return None
        if not self.backend.write_entry(entry):
            return None
        new_seq = self.backend.get_sequence_number()
        self._last_written_seq = new_seq
        self._last_seq = new_seq
        return self.store.mark_used(entry_id, now=now)

    def update_config(
        self,
        *,
        enabled: bool | None = None,
        max_history: int | None = None,
        ignore_sensitive: bool | None = None,
        cache_images: bool | None = None,
    ) -> None:
        if enabled is not None:
            new_enabled = bool(enabled)
            if new_enabled and not self.enabled:
                # 重新启用时对齐当前序号，避免把禁用期间遗留的旧内容补抓进来
                self._last_seq = self.backend.get_sequence_number()
            self.enabled = new_enabled
        if max_history is not None:
            self.store.set_max_history(max_history)
        if ignore_sensitive is not None:
            self.ignore_sensitive = bool(ignore_sensitive)
        if cache_images is not None:
            self.cache_images = bool(cache_images)
