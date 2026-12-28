# -*- coding: utf-8 -*-
"""归位 · 桌面悬浮收纳盒（Windows 桌面层原生版）。

整个工作区是一张透明画布：收纳盒和自由摆放的图标都直接画在桌面上。
另有一颗可自由拖动的旋转发光金色芒星作为统一设置与主菜单入口。不使用浏览器，不写系统文件。
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib.util
import inspect
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox

from PIL import Image, ImageTk

BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
for _p in (str(BUNDLE_DIR), str(APP_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from core import COLORS, COLOR_KEYS, Organizer, OrganizerError, blend, desktop_sources  # noqa: E402
from layout_engine import (  # noqa: E402
    DEFAULT_SNAP_THRESHOLD,
    LayoutConfig,
    clamp_position,
    place_panel,
    px_to_ratio,
    ratio_to_px,
    relayout_panels,
    resolve_layout,
)
from win32_desktop import (  # noqa: E402
    ToolbarVisibilityController,
    attach_overlay,
    detach_overlay,
    ensure_overlay_visible,
    window_hwnd as win32_window_hwnd,
)
from box_appearance import (  # noqa: E402
    BoxMotionAnimator,
    BoxWallpaperRenderer,
    draw_box_border,
    hex_to_rgb,
    resolve_box_style,
)
from box_styles import (  # noqa: E402
    FAN_BOX_H,
    FAN_BOX_W,
    FAN_COLLAPSED_H,
    FAN_COLLAPSED_W,
    FanBoxState,
    WHEEL_BOX_H,
    WHEEL_BOX_W,
    WHEEL_EMPTY_H,
    WHEEL_VIEW_W,
    WHEEL_VIEW_X,
    WheelBoxState,
    fan_hit_test,
    normalize_box_style,
    render_fan_box_pil,
    render_wheel_body_pil,
    rgba_to_premul_bgra,
    wheel_hit_test,
)
from box_tilt import (  # noqa: E402
    BOX_TILT_PAD_PX,
    BoxSnapshotCache,
    BoxTiltController,
    BoxTiltOverlaySurface,
    apply_homography,
    render_box_snapshot_rgba,
    warp_box_snapshot_3d,
)
from box_flow_glow import BoxFlowGlowManager  # noqa: E402
from clipboard_box import (  # noqa: E402
    ClipboardHistoryStore,
    ClipboardMonitor,
    MemoryClipboardBackend,
)
from glass_surface import GlassBackdropSurface  # noqa: E402
from liquid_glass import LiquidGlassRenderer  # noqa: E402
from settings_store import (  # noqa: E402
    CORNER_RADIUS_MAP,
    SPACING_MAP,
    THEME_PRESETS,
    SettingsStore,
    normalize_settings,
    resolve_appearance_palette,
)
from startup_manager import MemoryRegistryBackend, MemoryTaskSchedulerBackend, StartupManager  # noqa: E402


def _get_starry_settings_dialog_cls():
    """延迟加载《星月夜》昼夜 3D 设置面板模块。"""
    from starry_settings import StarrySettingsDialog
    return StarrySettingsDialog


def _get_floating_orb_cls():
    """延迟加载桌面可自由拖动金色芒星入口模块。"""
    from floating_star_orb import FloatingStarOrb, compute_orb_box_px, compute_orb_scale
    return FloatingStarOrb, compute_orb_box_px, compute_orb_scale


STAR_ORB_POS_KEY = "_star_orb"
ORB_DEFAULT_LOGICAL_X = 860.0
ORB_DEFAULT_LOGICAL_Y = 108.0
STARRY_ART_LOGICAL_W = 1080
STARRY_CANVAS_LOGICAL_W = 1220
STARRY_CANVAS_LOGICAL_H = 580
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0x00000000

APP_TITLE = "归位 · 桌面收纳盒"
CLIPBOARD_BOX_KEY = "_clipboard"
CLIPBOARD_W = 360
CLIPBOARD_ROW_H = 40
CLIPBOARD_POLL_MS = 350
CHROMA = "#010203"
CARD = "#fffdf8"
INK = "#27261f"
INK2 = "#5d594d"
INK3 = "#857f70"
MUTED = "#908978"
LINE = "#e4dccb"
LINE2 = "#d4c9b5"
ACCENT = "#c6502f"
ACCENT_DARK = "#a44022"
GREEN = "#62826a"
DARK = "#27261f"
TILE_W = 86.0
TILE_H = 86
ICON_PX = 40
HEADER_H = 46
GAP = 18
MARGIN = 20
FALLBACK = {
    "doc": ("#e7eaf4", "#53628f", "文"), "image": ("#f5ead2", "#a0782e", "图"),
    "folder": ("#f6e7c9", "#a57a2c", "夹"), "shortcut": ("#f6e3da", "#b95636", "链"),
    "app": ("#f6e3da", "#b95636", "程"), "archive": ("#efe3f0", "#8b5c86", "包"),
    "file": ("#e8e8e0", "#74736a", "档"),
}
SCALE = 1.0
ICON_DIAG = []


def _tw(font, text):
    """把字体的物理像素宽度换算为逻辑布局宽度。"""
    return font.measure(text) / max(0.01, SCALE)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                       wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_size_t
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_longlong
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_longlong]
user32.SetWindowLongPtrW.restype = ctypes.c_longlong
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL,
                                           wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
                                           ctypes.c_void_p]
kernel32.ReadDirectoryChangesW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.CancelIoEx.restype = wintypes.BOOL

SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x1, 0x2, 0x10, 0x200
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_APPWINDOW = 0x80, 0x08000000, 0x40000


def rounded_points(x1, y1, x2, y2, r, steps=6):
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    pts = []
    for cx, cy, start in [(x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0), (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)]:
        for i in range(steps + 1):
            ang = math.radians(start + 90.0 * i / steps)
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def ellipsize(text, font, max_width):
    if _tw(font, text) <= max_width:
        return text
    out = text
    while out and _tw(font, out + "…") > max_width:
        out = out[:-1]
    return (out.rstrip() + "…") if out else "…"


class ScaledCanvas(tk.Canvas):
    """画布内部仍按逻辑坐标绘制，自动乘上 DPI 缩放，得到物理像素级清晰度。"""

    @staticmethod
    def _s(v):
        return float(v) * SCALE

    @classmethod
    def _coords(cls, args):
        flat = []
        for a in args:
            if isinstance(a, (list, tuple)):
                flat.extend(a)
            else:
                flat.append(a)
        return [cls._s(v) for v in flat]

    @staticmethod
    def _kw(kw):
        kw = dict(kw)
        if kw.get("width") not in (None, ""):
            try:
                kw["width"] = max(1.0, float(kw["width"]) * SCALE)
            except (TypeError, ValueError):
                pass
        return kw

    def create_polygon(self, *args, **kw):
        return super().create_polygon(*self._coords(args), **self._kw(kw))

    def create_line(self, *args, **kw):
        return super().create_line(*self._coords(args), **self._kw(kw))

    def create_oval(self, *args, **kw):
        return super().create_oval(*self._coords(args), **self._kw(kw))

    def create_rectangle(self, *args, **kw):
        return super().create_rectangle(*self._coords(args), **self._kw(kw))

    def create_text(self, x, y, **kw):
        kw = dict(kw)
        if kw.get("width") not in (None, ""):
            try:
                kw["width"] = float(kw["width"]) * SCALE
            except (TypeError, ValueError):
                pass
        return super().create_text(self._s(x), self._s(y), **kw)

    def create_image(self, x, y, **kw):
        return super().create_image(self._s(x), self._s(y), **kw)

    def find_overlapping(self, x1, y1, x2, y2):
        return super().find_overlapping(self._s(x1), self._s(y1), self._s(x2), self._s(y2))

    def move(self, tagOrId, *args):
        return super().move(tagOrId, *[self._s(a) for a in args])


def work_area():
    class R(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]
    r = R()
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
    return int(r.l), int(r.t), max(400, int(r.r - r.l)), max(300, int(r.b - r.t))


def window_hwnd(win):
    try:
        hwnd = user32.GetAncestor(wintypes.HWND(win.winfo_id()), 2)
        if hwnd:
            return hwnd
    except Exception:
        pass
    return wintypes.HWND(win.winfo_id())


def apply_tool_style(win):
    try:
        hwnd = window_hwnd(win)
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        ex = (ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)
        return hwnd
    except Exception:
        return None


def to_bottom(hwnd):
    if hwnd:
        try:
            user32.SetWindowPos(hwnd, wintypes.HWND(1), 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)
        except Exception:
            pass


def icons_hidden():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as k:
            v, _ = winreg.QueryValueEx(k, "HideIcons")
            return int(v) != 0
    except (FileNotFoundError, PermissionError, OSError, ValueError, TypeError):
        return False


def process_integrity_rid():
    """返回当前进程令牌完整性 RID：0x1000=低（沙箱），0x2000=普通用户，0x3000=管理员。"""
    try:
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        h = wintypes.HANDLE()
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        adv.OpenProcessToken.restype = wintypes.BOOL
        adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD)]
        adv.GetTokenInformation.restype = wintypes.BOOL
        adv.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        adv.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        adv.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        adv.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        if not adv.OpenProcessToken(kernel32.GetCurrentProcess(), 8, ctypes.byref(h)):
            return None
        size = wintypes.DWORD()
        adv.GetTokenInformation(h, 25, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(h, 25, buf, size.value, ctypes.byref(size)):
            return None
        sid = ctypes.c_void_p.from_buffer(buf).value
        cnt = adv.GetSidSubAuthorityCount(sid).contents.value
        return int(adv.GetSidSubAuthority(sid, cnt - 1).contents.value)
    except Exception:
        return None


def _desktop_defview():
    """找到真正承载桌面图标视图的 SHELLDLL_DefView（可能在 Progman 或 WorkerW 下）。"""
    prog = user32.FindWindowW("Progman", None)
    if prog:
        dv = user32.FindWindowExW(wintypes.HWND(prog), None, "SHELLDLL_DefView", None)
        if dv:
            return dv
    found = []

    def each(hwnd, lparam):
        v = user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
        if v:
            found.append(v)
            return False
        return True

    try:
        user32.EnumWindows(_WNDENUMPROC(each), 0)
    except Exception:
        pass
    return found[0] if found else None


def desktop_icons_visible():
    """当前桌面上是否真的显示着图标；找不到视图时返回 None。"""
    dv = _desktop_defview()
    if not dv:
        return None
    if not user32.IsWindowVisible(dv):
        return False
    lv = user32.FindWindowExW(wintypes.HWND(dv), None, "SysListView32", None)
    if lv:
        return bool(user32.IsWindowVisible(lv))
    return True


def set_icons_hidden(hide):
    """临时隐藏/恢复桌面图标视图；退出时按原状态恢复，不改系统文件。

    关键点：0x7402 指令只发给 SHELLDLL_DefView 一次。旧实现同时发给 Progman 和
    DefView，Windows 11 下会连切两次，看起来就像什么都没发生。
    """
    global ICON_DIAG
    ICON_DIAG = []

    def note(msg):
        ICON_DIAG.append(str(msg))

    want_visible = not bool(hide)
    dv = _desktop_defview()
    note("want_visible=%s defview=%s visible=%s reg=%s" % (
        want_visible, hex(dv) if dv else None, desktop_icons_visible(), icons_hidden()))
    if dv:
        dv = wintypes.HWND(dv)
        if desktop_icons_visible() == want_visible:
            return True
        lv = user32.FindWindowExW(dv, None, "SysListView32", None)
        # 方案一：只向 DefView 发一次 WM_COMMAND 0x7402（与右键菜单「显示桌面图标」同一指令）。
        # 注意：不能同时发给 Progman 和 DefView，Win11 会连续切换两次等于没变。
        try:
            out = ctypes.c_size_t()
            ctypes.set_last_error(0)
            ok = user32.SendMessageTimeoutW(dv, 0x111, 0x7402, 0, 0x2, 1500, ctypes.byref(out))
            note("SendMessage dv ok=%s out=%s err=%s" % (ok, out.value, ctypes.get_last_error()))
        except Exception as exc:
            note("SendMessage err=%r" % (exc,))
        if desktop_icons_visible() == want_visible:
            return True
        for _ in range(40):
            time.sleep(0.03)
            if desktop_icons_visible() == want_visible:
                return True
        # 有些环境拦同步消息，再异步 PostMessage 一次（仍只切换一次，状态未变才发）。
        try:
            ctypes.set_last_error(0)
            ok = user32.PostMessageW(dv, 0x111, 0x7402, 0)
            note("PostMessage dv ok=%s err=%s" % (ok, ctypes.get_last_error()))
        except Exception as exc:
            note("PostMessage err=%r" % (exc,))
        if desktop_icons_visible() == want_visible:
            return True
        for _ in range(30):
            time.sleep(0.03)
            if desktop_icons_visible() == want_visible:
                return True
        # 方案二：直接显示/隐藏视图窗口。只改运行时窗口状态，不写注册表。
        try:
            ctypes.set_last_error(0)
            r = user32.ShowWindow(dv, 5 if want_visible else 0)
            note("ShowWindow dv ret=%s err=%s vis=%s" % (r, ctypes.get_last_error(), desktop_icons_visible()))
            if lv and want_visible:
                user32.ShowWindow(wintypes.HWND(lv), 5)
            time.sleep(0.18)
        except Exception as exc:
            note("ShowWindow err=%r" % (exc,))
        if desktop_icons_visible() == want_visible:
            return True
    # 方案三：视图窗口不可用时，才走视图开关 + Shell 刷新作为兜底。
    try:
        import winreg
        keypath = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            keypath,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE,
        ) as k:
            winreg.SetValueEx(k, "HideIcons", 0, winreg.REG_DWORD, 0 if want_visible else 1)
            note("reg written HideIcons=%s" % (winreg.QueryValueEx(k, "HideIcons")[0],))
        try:
            shell32 = ctypes.WinDLL("shell32")
            shell32.SHChangeNotify.argtypes = [ctypes.c_long, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
            shell32.SHChangeNotify.restype = None
            shell32.SHChangeNotify(0x8000000, 0, None, None)
            note("SHChangeNotify called")
        except Exception as exc:
            note("SHChangeNotify err=%r" % (exc,))
        try:
            buf = ctypes.create_unicode_buffer("ShellState")
            out = ctypes.c_size_t()
            user32.SendMessageTimeoutW(wintypes.HWND(0xFFFF), 0x1A, 0, ctypes.addressof(buf), 0x2, 1000, ctypes.byref(out))
            note("broadcast ShellState")
        except Exception as exc:
            note("broadcast err=%r" % (exc,))
        time.sleep(0.5)
    except Exception as exc:
        note("registry fallback err=%r" % (exc,))
    state = desktop_icons_visible()
    note("final visible=%s reg=%s" % (state, icons_hidden()))
    if state is not None:
        return state == want_visible
    return icons_hidden() == (not want_visible)


class DesktopWatcher:
    """用 ReadDirectoryChangesW 等桌面变化通知，避免高频轮询。"""
    FILTER = 0x1 | 0x2 | 0x8 | 0x10 | 0x40

    def __init__(self, paths, events):
        self.paths = [str(p) for p in paths if os.path.isdir(str(p))]
        self.events = events
        self.handles = []
        self.threads = []
        self.stopped = False

    def start(self):
        for path in self.paths:
            h = kernel32.CreateFileW(path, 0x1, 0x7, None, 3, 0x02000000, None)
            if not h or h == wintypes.HANDLE(-1).value:
                continue
            self.handles.append(h)
            t = threading.Thread(target=self._loop, args=(h,), daemon=True)
            self.threads.append(t)
            t.start()

    def _loop(self, handle):
        buf = ctypes.create_string_buffer(8192)
        got = wintypes.DWORD()
        while not self.stopped:
            try:
                ok = kernel32.ReadDirectoryChangesW(handle, ctypes.cast(buf, ctypes.c_void_p), len(buf), False,
                                                     self.FILTER, ctypes.byref(got), None, None)
            except Exception:
                break
            if not ok or self.stopped:
                break
            try:
                self.events.put("fs")
            except Exception:
                break

    def stop(self):
        self.stopped = True
        for h in self.handles:
            try:
                kernel32.CancelIoEx(h, None)
            except Exception:
                pass
        for h in self.handles:
            try:
                kernel32.CloseHandle(h)
            except Exception:
                pass
        self.handles = []
        for t in self.threads:
            try:
                t.join(timeout=1.0)
            except Exception:
                pass
        self.threads = []


class DesktopApp:
    def __init__(self, root, options):
        self.root = root
        self.options = options
        self.data_dir = Path(options["data_dir"])
        self.core = Organizer(self.data_dir, options.get("desktop"))
        self.core.scan()
        self.wx, self.wy, self.Wp, self.Hp = work_area()
        self.layout_file = self.data_dir / "desktop.json"
        self.settings_store = SettingsStore(self.data_dir)
        self.settings = self.settings_store.load()
        clip_cfg = self.settings.get("clipboard") or {}
        clip_backend = options.get("clipboard_backend")
        if clip_backend is None and options.get("win32_backend") is not None:
            clip_backend = MemoryClipboardBackend()
        self.clipboard_store = ClipboardHistoryStore(
            self.data_dir,
            max_history=int(clip_cfg.get("max_history", 60)),
        )
        self.clipboard_monitor = ClipboardMonitor(
            self.clipboard_store,
            backend=clip_backend,
            enabled=bool(clip_cfg.get("enabled", True)),
            ignore_sensitive=bool(clip_cfg.get("ignore_sensitive", True)),
            cache_images=bool(clip_cfg.get("cache_images", True)),
        )
        self.clipboard_collapsed = False
        self.tag_to_clip_item = {}
        self.clip_item_rects = {}
        self._clip_click_candidate = None
        self._clipboard_after = None
        self.startup_manager = self._init_startup_manager(options)
        self.sync_startup_from_system()
        self.pos = {}
        self.scroll = {}
        self.panel_rects = {}
        self.tile_rects = {}
        self.tag_to_item = {}
        self.drag_candidate = None
        self.drag_item = None
        self.drag_offset = (TILE_W / 2, TILE_H / 2)
        self.drag_ghost = None
        self.drop_target = None
        self._last_click = (None, 0.0, 0, 0)
        self.box_candidate = None
        self.moving_box = None
        self._box_drag_last = None
        self._box_drag_origin = None
        self._box_drag_grab = None
        self._box_drag_drawn_pos = None
        self._box_drag_glass_ctx = None
        self._box_drag_glass_after = None
        self._drag_glass_photo = None
        self._layout_priority_key = None
        self._modal = None
        self._menu_open = False
        self._toast = None
        self._toast_after = None
        self._toast_rect = None
        self._icon_thread = None
        self._icon_failed = set()
        self._icon_inflight = set()
        self._photos = {}
        self._style_photos = {}
        self._wheel_states = {}
        self._fan_states = {}
        self._wheel_canvas_items = {}
        self._fan_canvas_items = {}
        self._style_anim_after = None
        self._style_anim_last_ts = 0.0
        self._style_click_candidate = None
        self._last_style_open = (None, 0.0)
        self._wrap_cache = {}
        self._panel_specs = {}
        self._wallpaper_renderer = BoxWallpaperRenderer()
        self._glass_renderer = LiquidGlassRenderer()
        self._last_glass_drag_ts = 0.0
        self._glass_backdrop = None
        self._real_backdrop_panels = {}
        self._last_real_backdrop_ts = 0.0
        self._real_backdrop_after = None
        self._backdrop_pump_after = None
        self._wallpaper_library = None
        self._box_we_player = None
        self._we_power_provider_fn = options.get("power_provider")
        self._we_steam_libs = options.get("steam_libs") if "steam_libs" in options else (
            [] if options.get("win32_backend") is not None else None
        )
        self._we_box_canvas_items = {}
        self._we_anim_after = None
        self._we_paused = False
        self._we_last_on_battery = None
        self._we_battery_tick = 0
        self._motion_animator = BoxMotionAnimator(self.root, self.settings)
        self._box_hit_rects = {}
        self._box_snapshot_epoch = 0
        self._box_snapshot_cache = BoxSnapshotCache()
        self._box_tilt = BoxTiltController()
        self._box_tilt_surface = None
        self._box_tilt_after = None
        self._box_tilt_last_ts = 0.0
        self._box_tilt_hidden_key = None
        self._box_tilt_dirty_border_keys = set()
        self._box_tilt_render_sig = None
        self._suppress_hover_static_repaint_key = None
        self._dwm_flush_fn = None
        self._box_flow_glow = None
        self._last_flow_drag_ts = 0.0
        self._fs_queue = queue.Queue()
        self._scan_after = None
        self._pump_after = None
        self._fallback_after = None
        self._keep_bottom_after = None
        self._quitting = False
        self.watcher = None
        self._win32_backend = options.get("win32_backend")
        icon_state = desktop_icons_visible()
        self.original_icons_visible = (icon_state is True) if icon_state is not None else (not icons_hidden())
        self.did_hide_icons = False
        self._overlay_hwnd = None
        self._overlay_controller = None
        self.floating_orb = None
        self._orb_hwnd = 0
        self._orb_vis_ctrl = None
        self._orb_vis_after = None
        self._orb_user_hidden = False
        self._orb_suppressed_by_settings = False
        self._orb_wake_grace_until = 0.0
        self._wake_event_handle = options.get("wake_event_handle")
        self._restricted_hint = False
        self.desktop_pet = None
        self.pet_plugin = None
        self._init_fonts()
        self.W = max(400, int(round(self.Wp / SCALE)))
        self.H = max(300, int(round(self.Hp / SCALE)))
        self.layout_config = self._build_layout_config()
        self._load_layout()
        self.max_rows = max(3, (self.H - 80) // TILE_H)
        self._build_overlay()
        self._build_floating_orb()
        self.root.protocol("WM_DELETE_WINDOW", self.quit_app)
        self.render_all()
        try:
            self.root.update_idletasks()
        except Exception:
            pass
        want_hide_icons = bool(self.settings["interaction"].get("auto_hide_desktop_icons", True))
        if want_hide_icons and not options.get("no_hide_icons") and not os.environ.get("GUIWEI_NO_HIDE_ICONS"):
            if self.original_icons_visible and set_icons_hidden(True):
                self.did_hide_icons = True
            elif self.original_icons_visible:
                rid = process_integrity_rid()
                if rid is not None and rid < 0x2000:
                    self._restricted_hint = True
                    self.core.log_error("检测到应用在受限终端/沙箱中启动（低完整性），无法隐藏桌面图标。"
                                        "请退出后从资源管理器双击「启动归位.lnk」，或在 Win+R 中直接运行 pythonw。"
                                        "诊断：" + " | ".join(ICON_DIAG[-12:]))
                else:
                    self.core.log_error("未能自动隐藏系统桌面图标；可右键桌面 → 查看 → 取消勾选「显示桌面图标」。诊断："
                                        + " | ".join(ICON_DIAG[-12:]))
        self._ensure_icons()
        self._start_watchers()
        self._pump_after = self.root.after(200, self._pump_queue)
        self._fallback_after = self.root.after(30000, self._fallback_scan)
        self._keep_bottom_after = self.root.after(250, self._keep_bottom)
        self._clipboard_after = self.root.after(CLIPBOARD_POLL_MS, self._poll_clipboard)
        self._restore_box_we_wallpaper_on_start()
        self.sync_desktop_pet()
        if self._restricted_hint:
            self.root.after(500, lambda: self.show_toast(
                "检测到在受限终端中启动，无法隐藏桌面图标。请退出后从资源管理器双击「启动归位.lnk」，或用 Win+R 启动。",
                error=True, duration=14000))
        open_sec = options.get("open_settings")
        if open_sec:
            self.root.after(260, lambda sec=str(open_sec): self.open_settings_dialog(sec))

    # ---------- 加载与工具 ----------

    def _load_ui_module(self):
        spec = importlib.util.spec_from_file_location("guiwei_window_ui", str(BUNDLE_DIR / "app.pyw"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.ui = mod

    def _init_fonts(self):
        global SCALE
        SCALE = max(1.0, min(4.0, float(self.root.winfo_fpixels("1i")) / 96.0))
        fams = set(tkfont.families(self.root))
        serif = next((f for f in ("STZhongsong", "华文中宋", "STSong", "华文宋体", "SimSun", "宋体") if f in fams), "SimSun")
        sans = next((f for f in ("Microsoft YaHei UI", "Microsoft YaHei", "DengXian", "Segoe UI") if f in fams), "Segoe UI")
        num = "Georgia" if "Georgia" in fams else sans
        mono = "Consolas" if "Consolas" in fams else sans
        self.family = {"serif": serif, "sans": sans, "num": num, "mono": mono}

        def f(family, px, bold=False):
            return tkfont.Font(root=self.root, family=family, size=-max(1, int(round(px * SCALE))),
                               weight="bold" if bold else "normal")

        self.fonts = {
            "seal": f(serif, 26), "brand": f(serif, 25), "brand_sub": f(sans, 9),
            "btn_dark": f(sans, 12, True), "btn_small": f(sans, 11, True), "btn_normal": f(sans, 12, True),
            "help_q": f(num, 17, True), "input": f(sans, 12), "mono": f(mono, 9, True), "date": f(sans, 10),
            "h1": f(serif, 36), "lede": f(sans, 12), "progress": f(sans, 11), "pct": f(num, 13, True),
            "inbox_h2": f(serif, 21), "small": f(sans, 10), "tiny": f(sans, 9), "count": f(num, 11, True),
            "mini_btn": f(sans, 11, True), "tile": f(sans, 11), "fb": f(sans, 16, True),
            "box_name": f(serif, 18), "box_count": f(sans, 10), "index": f(num, 12, True),
            "section": f(sans, 15, True), "text_btn": f(sans, 11), "onboard_title": f(serif, 29),
            "onboard_body": f(sans, 12), "kicker": f(mono, 9, True), "dialog_title": f(serif, 25),
            "dialog_kicker": f(mono, 9, True), "field_label": f(sans, 11, True), "field_error": f(sans, 11),
            "swatch": f(sans, 11), "row": f(sans, 12, True), "row_small": f(sans, 10),
            "toast": f(sans, 11), "foot": f(sans, 9), "placeholder_title": f(sans, 13, True),
            "placeholder_body": f(sans, 10), "empty_title": f(serif, 22),
        }

    def _rr(self, c, x1, y1, x2, y2, r, *, fill, outline="", width=1, tags=()):
        return c.create_polygon(rounded_points(x1, y1, x2, y2, r), fill=fill, outline=outline or "",
                                width=width if outline else 0, tags=tags)

    def _tags_at(self, x, y):
        ans = self.canvas.find_overlapping(x - 1, y - 1, x + 1, y + 1)
        for item in reversed(ans):
            tags = self.canvas.gettags(item)
            if any(t.startswith("bx_border_") for t in tags):
                continue
            return tags
        return self.canvas.gettags(ans[-1]) if ans else ()

    def _logical_event(self, e):
        return SimpleNamespace(x=e.x / SCALE, y=e.y / SCALE, x_root=e.x_root, y_root=e.y_root, delta=e.delta)

    def _load_layout(self):
        try:
            data = json.loads(self.layout_file.read_text(encoding="utf-8"))
            for key, val in (data.get("positions") or {}).items():
                if isinstance(val, (list, tuple)) and len(val) == 2:
                    self.pos[key] = [float(val[0]), float(val[1])]
        except Exception:
            self.pos = {}

    def _save_layout(self):
        try:
            data = {"version": 1, "positions": {k: [round(v[0], 6), round(v[1], 6)] for k, v in self.pos.items()}}
            tmp = self.layout_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.layout_file)
        except Exception as exc:
            self.core.log_error(f"保存桌面布局失败：{exc}")

    def _pos_px(self, key, w, h):
        val = self.pos.get(key)
        if val is None:
            return None
        x, y = ratio_to_px(val[0], val[1], w, h, self.W, self.H, config=self.layout_config)
        return [x, y]

    def _set_pos_px(self, key, x, y, w, h):
        cx, cy = clamp_position(x, y, w, h, self.W, self.H, config=self.layout_config)
        rx, ry = px_to_ratio(cx, cy, self.W, self.H)
        self.pos[key] = [rx, ry]

    # ---------- 窗口 ----------

    def _build_overlay(self):
        self.root.title(APP_TITLE)
        self.root.overrideredirect(True)
        self.root.geometry(f"{self.Wp}x{self.Hp}+{self.wx}+{self.wy}")
        self.root.configure(bg=CHROMA)
        try:
            self.root.attributes("-transparentcolor", CHROMA)
        except Exception:
            pass
        self.canvas = ScaledCanvas(self.root, width=self.Wp, height=self.Hp, bg=CHROMA, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.root.update_idletasks()
        self._overlay_hwnd = win32_window_hwnd(self.root, backend=self._win32_backend)
        if self._win32_backend is None:
            apply_tool_style(self.root)
        self.canvas.bind("<ButtonPress-1>", lambda e: self._on_press(self._logical_event(e)))
        self.canvas.bind("<B1-Motion>", lambda e: self._on_motion(self._logical_event(e)))
        self.canvas.bind("<ButtonRelease-1>", lambda e: self._on_release(self._logical_event(e)))
        self.canvas.bind("<Button-3>", lambda e: self._on_context(self._logical_event(e)))
        self.canvas.bind("<MouseWheel>", lambda e: self._on_wheel(self._logical_event(e)))
        self.canvas.bind("<Motion>", lambda e: self._on_cursor(self._logical_event(e)))
        self.canvas.bind("<Leave>", lambda e: self._on_canvas_leave(e))
        self.root.deiconify()
        self.root.update_idletasks()
        self._overlay_controller = attach_overlay(self._overlay_hwnd, backend=self._win32_backend)
        injected_tilt = self.options.get("box_tilt_surface")
        if injected_tilt is not None:
            self._box_tilt_surface = injected_tilt
        else:
            try:
                self._box_tilt_surface = BoxTiltOverlaySurface(
                    owner_hwnd=self._overlay_hwnd or 0,
                    headless=(os.name != "nt" or self._win32_backend is not None),
                )
            except Exception as exc:
                self._box_tilt_surface = None
                try:
                    self.core.log_error(f"初始化收纳盒 3D 下沉浮层失败（已降级）：{exc!r}")
                except Exception:
                    pass
        try:
            self._box_flow_glow = BoxFlowGlowManager(
                self,
                surface=self.options.get("box_flow_glow_surface"),
            )
        except Exception as exc:
            self._box_flow_glow = None
            try:
                self.core.log_error(f"初始化收纳盒流光边框管理器失败（已降级）：{exc!r}")
            except Exception:
                pass
        injected_backdrop = self.options.get("glass_backdrop_surface")
        if injected_backdrop is not None:
            self._glass_backdrop = injected_backdrop
        elif os.name == "nt" and self._win32_backend is None:
            try:
                self._glass_backdrop = GlassBackdropSurface(
                    self.wx,
                    self.wy,
                    self.Wp,
                    self.Hp,
                )
                if self._overlay_hwnd:
                    try:
                        self._glass_backdrop.sync_zorder(
                            self._overlay_hwnd,
                            desktop_host=getattr(self._overlay_controller, "desktop_host", 0),
                        )
                    except Exception:
                        pass
            except Exception as exc:
                self._glass_backdrop = None
                try:
                    self.core.log_error(f"初始化真半透明玻璃底窗失败（已降级）：{exc!r}")
                except Exception:
                    pass
        self._start_backdrop_pump()

    def _build_layout_config(self):
        density = self.settings["appearance"].get("spacing_density", "standard")
        margin, gap = SPACING_MAP.get(density, (MARGIN, GAP))
        snap = int(self.settings["interaction"].get("snap_threshold", DEFAULT_SNAP_THRESHOLD))
        return LayoutConfig(
            margin=margin,
            gap=gap,
            snap_threshold=snap,
            scale=1.0,
        )

    def _theme_palette(self):
        return resolve_appearance_palette(self.settings)

    def _corner_radius(self):
        key = self.settings["appearance"].get("corner_style", "soft")
        return CORNER_RADIUS_MAP.get(key, 22)

    def _default_orb_center(self, orb_scale: float) -> tuple[float, float]:
        """对齐《星月夜》设置面板居中时的初始芒星位置，实现原地绽放衔接。"""
        starry_w = int(round(STARRY_CANVAS_LOGICAL_W * orb_scale))
        starry_h = int(round(STARRY_CANVAS_LOGICAL_H * orb_scale))
        starry_x = self.wx + max(16, (self.Wp - starry_w) // 2)
        starry_y = self.wy + max(16, (self.Hp - starry_h) // 2)
        return (
            starry_x + ORB_DEFAULT_LOGICAL_X * orb_scale,
            starry_y + ORB_DEFAULT_LOGICAL_Y * orb_scale,
        )

    def _save_floating_orb_pos(self) -> None:
        orb = getattr(self, "floating_orb", None)
        if orb is None:
            return
        cx, cy = orb.center_screen()
        rx = max(0.0, min(1.0, (cx - self.wx) / max(1.0, float(self.Wp))))
        ry = max(0.0, min(1.0, (cy - self.wy) / max(1.0, float(self.Hp))))
        self.pos[STAR_ORB_POS_KEY] = [round(rx, 6), round(ry, 6)]
        self._save_layout()

    def _should_floating_orb_render(self) -> bool:
        if self._quitting or self._orb_user_hidden or self._orb_suppressed_by_settings:
            return False
        if self._orb_vis_ctrl is not None and not self._orb_vis_ctrl.visible:
            return False
        return True

    def _build_floating_orb(self):
        FloatingStarOrb, compute_orb_box_px, compute_orb_scale = _get_floating_orb_cls()
        orb_scale = compute_orb_scale(self.Wp)
        box_px = compute_orb_box_px(orb_scale)
        saved = self.pos.get(STAR_ORB_POS_KEY)
        if isinstance(saved, (list, tuple)) and len(saved) == 2:
            try:
                rx = max(0.0, min(1.0, float(saved[0])))
                ry = max(0.0, min(1.0, float(saved[1])))
                cx = self.wx + rx * self.Wp
                cy = self.wy + ry * self.Hp
            except (TypeError, ValueError):
                cx, cy = self._default_orb_center(orb_scale)
        else:
            cx, cy = self._default_orb_center(orb_scale)
        tx = int(round(cx - box_px * 0.5))
        ty = int(round(cy - box_px * 0.5))

        self.floating_orb = FloatingStarOrb(
            self.root,
            x=tx,
            y=ty,
            size_px=box_px,
            orb_scale=orb_scale,
            work_rect=(self.wx, self.wy, self.Wp, self.Hp),
            use_win32_layered=(os.name == "nt" and self._win32_backend is None),
            on_click=lambda ev=None: self._on_floating_orb_click(ev),
            on_right_click=lambda ev=None: self._show_menu(ev),
            on_drag_end=lambda nx, ny: self._on_floating_orb_drag_end(nx, ny),
            on_hover_change=lambda h: self._set_floating_orb_hover(h),
            is_visible_fn=self._should_floating_orb_render,
        )
        self.floating_orb.update_idletasks()
        native_h = getattr(self.floating_orb, "native_hwnd", 0)
        self._orb_hwnd = int(native_h) if native_h else win32_window_hwnd(self.floating_orb, backend=self._win32_backend)
        if self._win32_backend is not None and self._orb_hwnd:
            self._win32_backend.apply_tool_style(self._orb_hwnd)
        self._orb_vis_ctrl = ToolbarVisibilityController(
            toolbar_hwnd=self._orb_hwnd,
            backend=self._win32_backend,
        )
        self._sync_orb_visibility(force=True)

    def _set_floating_orb_hover(self, hovering):
        orb = getattr(self, "floating_orb", None)
        if orb is not None and hasattr(orb, "set_hover"):
            try:
                orb.set_hover(bool(hovering))
            except Exception:
                pass

    def _on_floating_orb_click(self, event=None):  # noqa: ARG002
        if self._quitting:
            return
        self.open_settings_dialog()

    def _on_floating_orb_drag_end(self, x: int, y: int) -> None:  # noqa: ARG002
        if self._quitting:
            return
        self._save_floating_orb_pos()

    def _on_settings_collapsed_to_orb(self, center_xy: tuple[float, float]) -> None:
        if self._quitting:
            return
        self._orb_suppressed_by_settings = False
        self._orb_user_hidden = False
        orb = getattr(self, "floating_orb", None)
        if orb is not None:
            orb.move_center_to(center_xy[0], center_xy[1])
            self._save_floating_orb_pos()
            orb.show()
            orb.step(now=time.monotonic())
        self._sync_orb_visibility(force=True)

    def hide_floating_orb(self) -> None:
        self._orb_user_hidden = True
        self._orb_wake_grace_until = 0.0
        self._sync_orb_visibility(force=True)
        self.show_toast("已隐藏桌面芒星，双击「启动归位.lnk」可重新唤出。")

    def wake_floating_orb(self) -> bool:
        if self._quitting:
            return False
        if self._modal is not None:
            try:
                if self._modal.winfo_exists() and self._is_settings_dialog(self._modal):
                    try:
                        self._modal.deiconify()
                    except Exception:
                        pass
                    self._modal.lift()
                    try:
                        self._modal.focus_force()
                    except Exception:
                        pass
                    return True
            except Exception:
                pass
        self._orb_user_hidden = False
        self._orb_suppressed_by_settings = False
        self._orb_wake_grace_until = time.monotonic() + 6.0
        orb = getattr(self, "floating_orb", None)
        if orb is not None:
            orb.move_to(orb.x, orb.y)
            orb.show()
            orb.pulse_highlight()
        self._sync_orb_visibility(force=True)
        return True

    def _poll_wake_orb_signal(self) -> bool:
        if self._quitting:
            return False
        triggered = False
        if self._wake_event_handle:
            try:
                kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                kernel32.WaitForSingleObject.restype = wintypes.DWORD
                if kernel32.WaitForSingleObject(self._wake_event_handle, 0) == WAIT_OBJECT_0:
                    triggered = True
            except Exception:
                pass
        wake_flag = self.data_dir / ".wake_orb"
        try:
            if wake_flag.is_file():
                try:
                    wake_flag.unlink(missing_ok=True)
                except Exception:
                    pass
                triggered = True
        except Exception:
            pass
        if triggered:
            self.wake_floating_orb()
        return triggered

    def _own_hwnds(self):
        hwnds = []
        for h in (self._overlay_hwnd, self._orb_hwnd):
            if h:
                hwnds.append(int(h))
        backdrop_hwnd = getattr(self._glass_backdrop, "hwnd", None)
        if backdrop_hwnd:
            hwnds.append(int(backdrop_hwnd))
        tilt_hwnd = getattr(self._box_tilt_surface, "hwnd", None)
        if tilt_hwnd:
            hwnds.append(int(tilt_hwnd))
        tilt_hit_hwnd = getattr(self._box_tilt_surface, "hit_hwnd", None)
        if tilt_hit_hwnd:
            hwnds.append(int(tilt_hit_hwnd))
        flow_hwnd = getattr(getattr(self._box_flow_glow, "surface", None), "hwnd", None)
        if flow_hwnd:
            hwnds.append(int(flow_hwnd))
        ripple_hwnd = getattr(getattr(getattr(self, "ripple_plugin", None), "surface", None), "hwnd", None)
        if ripple_hwnd:
            hwnds.append(int(ripple_hwnd))
        pet_hwnd = getattr(self.desktop_pet, "hwnd", None)
        if pet_hwnd:
            hwnds.append(int(pet_hwnd))
        sub_popup = getattr(self._modal, "active_sub_popup", None) if self._modal is not None else None
        for win in (self._modal, sub_popup, self._toast, self.drag_ghost):
            if win is not None:
                try:
                    if win.winfo_exists():
                        nh = getattr(win, "native_hwnd", 0)
                        h = int(nh) if nh else win32_window_hwnd(win, backend=self._win32_backend)
                        if h:
                            hwnds.append(int(h))
                except Exception:
                    pass
        return hwnds

    def _schedule_orb_visibility_sync(self, delay_ms=80):
        tok = getattr(self, "_orb_vis_after", None)
        if tok is not None:
            try:
                self.root.after_cancel(tok)
            except Exception:
                pass
            self._orb_vis_after = None
        if self._quitting:
            return
        try:
            self._orb_vis_after = self.root.after(max(16, int(delay_ms)), self._run_scheduled_orb_sync)
        except Exception:
            self._orb_vis_after = None

    def _run_scheduled_orb_sync(self):
        self._orb_vis_after = None
        if not self._quitting:
            self._sync_orb_visibility()

    def _on_orb_ctrl_show(self):
        if self.floating_orb is not None:
            self.floating_orb.show()
        if self._win32_backend is not None and self._orb_hwnd:
            self._win32_backend.show_window(self._orb_hwnd, 4)
            self._win32_backend.set_window_pos(
                self._orb_hwnd, -1, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010 | 0x0040
            )
        elif os.name == "nt" and self._win32_backend is None and self._orb_hwnd:
            try:
                user32.SetWindowPos(
                    wintypes.HWND(self._orb_hwnd),
                    wintypes.HWND(-1),
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | 0x0040,
                )
            except Exception:
                pass

    def _on_orb_ctrl_hide(self):
        if self.floating_orb is not None:
            self.floating_orb.hide()
        if self._win32_backend is not None and self._orb_hwnd:
            self._win32_backend.show_window(self._orb_hwnd, 0)

    def _sync_orb_visibility(self, force=False):
        if self._quitting or self._orb_vis_ctrl is None:
            return False
        if self._orb_user_hidden or self._orb_suppressed_by_settings:
            actual_vis = False
            if self._win32_backend is not None and self._orb_hwnd and self._win32_backend.is_window(self._orb_hwnd):
                actual_vis = bool(self._win32_backend.is_window_visible(self._orb_hwnd))
            elif self.floating_orb is not None:
                actual_vis = not getattr(self.floating_orb, "_hidden", False)
            if force or self._orb_vis_ctrl.visible or actual_vis:
                self._on_orb_ctrl_hide()
                self._orb_vis_ctrl.visible = False
                self._orb_vis_ctrl.last_reason = (
                    "suppressed_by_settings" if self._orb_suppressed_by_settings else "user_hidden"
                )
            return False

        if self._modal is not None:
            modal_open = self._is_modal_visible()
        else:
            modal_open = bool(self._orb_vis_ctrl.modal_open)
        menu_open = bool(self._menu_open or self._orb_vis_ctrl.menu_open)
        desktop_only = bool(self.settings["appearance"].get("toolbar_desktop_only", True))
        if not desktop_only or time.monotonic() < self._orb_wake_grace_until:
            modal_open = True
        work_rect = (self.wx, self.wy, self.wx + self.Wp, self.wy + self.Hp)
        orb_rect = self.floating_orb.rect if self.floating_orb is not None else None
        try:
            return self._orb_vis_ctrl.sync(
                own_hwnds=self._own_hwnds(),
                toolbar_rect=orb_rect,
                work_area_rect=work_rect,
                menu_open=menu_open,
                modal_open=modal_open,
                on_show=self._on_orb_ctrl_show,
                on_hide=self._on_orb_ctrl_hide,
                force=force,
            )
        except Exception:
            return self._orb_vis_ctrl.visible

    def _is_modal_visible(self):
        if self._quitting or self._modal is None:
            return False
        try:
            if not self._modal.winfo_exists():
                return False
            return self._modal.state() not in ("iconic", "withdrawn")
        except Exception:
            return False

    def _is_modal_focused(self):
        if self._quitting or self._modal is None:
            return False
        try:
            if not self._modal.winfo_exists():
                return False
        except Exception:
            return False
        backend = self._win32_backend
        if backend is None:
            try:
                from win32_desktop import _get_default_backend
                backend = _get_default_backend()
            except Exception:
                return False
        try:
            fg = backend.get_foreground_window()
            if not fg:
                return False
            return int(fg) in set(self._own_hwnds())
        except Exception:
            return False

    def _focused_modal_hwnd(self) -> int:
        if self._quitting or self._modal is None:
            return 0
        try:
            if not self._modal.winfo_exists():
                return 0
        except Exception:
            return 0
        backend = self._win32_backend
        if backend is None:
            try:
                from win32_desktop import _get_default_backend
                backend = _get_default_backend()
            except Exception:
                return 0
        if backend is None:
            return 0
        try:
            fg = int(backend.get_foreground_window() or 0)
        except Exception:
            return 0
        if not fg:
            return 0
        nh = getattr(self._modal, "native_hwnd", 0)
        modal_hwnd = int(nh) if nh else int(win32_window_hwnd(self._modal, backend=self._win32_backend) or 0)
        sub_popup = getattr(self._modal, "active_sub_popup", None)
        sub_hwnd = 0
        if sub_popup is not None:
            try:
                if sub_popup.winfo_exists():
                    sub_hwnd = int(win32_window_hwnd(sub_popup, backend=self._win32_backend) or 0)
            except Exception:
                sub_hwnd = 0
        modal_visible = self._is_modal_visible()
        if sub_hwnd and fg == sub_hwnd:
            return modal_hwnd if (modal_hwnd and modal_visible) else sub_hwnd
        if modal_hwnd and fg == modal_hwnd:
            return modal_hwnd
        if fg in set(self._own_hwnds()):
            if modal_hwnd and modal_visible:
                return modal_hwnd
            return sub_hwnd or modal_hwnd or 0
        return 0

    def _desktop_sub_hwnds(self):
        """返回应当合法停留在主画布与桌面宿主之间的自有底层同伴窗口句柄。"""
        subs = []
        backdrop_hwnd = getattr(self._glass_backdrop, "hwnd", None)
        if backdrop_hwnd:
            subs.append(int(backdrop_hwnd))
        tilt_hit_hwnd = getattr(self._box_tilt_surface, "hit_hwnd", None)
        if tilt_hit_hwnd:
            subs.append(int(tilt_hit_hwnd))
        return tuple(subs)

    def _non_desktop_ceiling_hwnds(self):
        """返回应始终浮在桌面层（含附属浮层）之上的自有设置面板与弹窗句柄。"""
        if self._quitting or self._modal is None:
            return ()
        try:
            if not self._modal.winfo_exists():
                return ()
        except Exception:
            return ()
        ceilings = []
        nh = getattr(self._modal, "native_hwnd", 0)
        mh = int(nh) if nh else int(win32_window_hwnd(self._modal, backend=self._win32_backend) or 0)
        if mh:
            ceilings.append(mh)
        sub_popup = getattr(self._modal, "active_sub_popup", None)
        if sub_popup is not None:
            try:
                if sub_popup.winfo_exists():
                    sh = int(win32_window_hwnd(sub_popup, backend=self._win32_backend) or 0)
                    if sh and sh not in ceilings:
                        ceilings.append(sh)
            except Exception:
                pass
        return tuple(ceilings)

    def _keep_bottom(self):
        if self._quitting:
            return
        if self.moving_box is not None:
            self._keep_bottom_after = self.root.after(250, self._keep_bottom)
            return
        try:
            ensure_overlay_visible(
                self._overlay_controller,
                raise_to_top=False,
                anchor_below_hwnd=0,
                desktop_sub_hwnds=self._desktop_sub_hwnds(),
            )
            host = getattr(self._overlay_controller, "desktop_host", 0)
            ceilings = self._non_desktop_ceiling_hwnds()
            if self._glass_backdrop is not None and getattr(self._glass_backdrop, "visible", False):
                self._glass_backdrop.sync_zorder(self._overlay_hwnd, desktop_host=host)
            if self._box_tilt_surface is not None and getattr(self._box_tilt_surface, "visible", False):
                try:
                    self._box_tilt_surface.sync_zorder(
                        self._overlay_hwnd,
                        desktop_host=host,
                        ceiling_hwnds=ceilings,
                    )
                except TypeError:
                    self._box_tilt_surface.sync_zorder(self._overlay_hwnd, desktop_host=host)
            if self._box_flow_glow is not None:
                try:
                    self._box_flow_glow.sync_zorder(ceiling_hwnds=ceilings)
                except TypeError:
                    self._box_flow_glow.sync_zorder()
            ripple_surf = getattr(getattr(self, "ripple_plugin", None), "surface", None)
            if ripple_surf is not None and getattr(ripple_surf, "visible", False):
                try:
                    ripple_surf.keep_above_owner(ceiling_hwnds=ceilings)
                except TypeError:
                    ripple_surf.keep_above_owner()
            if self.desktop_pet is not None:
                self.desktop_pet.sync_desktop_layer(
                    overlay_hwnd=self._overlay_hwnd,
                    desktop_host=host,
                )
        except Exception:
            pass
        try:
            self._sync_orb_visibility()
            self._poll_wake_orb_signal()
        except Exception:
            pass
        self._we_battery_tick += 1
        if self._we_battery_tick >= 40:
            self._we_battery_tick = 0
            self._poll_wallpaper_battery_state()
        self._keep_bottom_after = self.root.after(250, self._keep_bottom)

    def _show_menu(self, event=None):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="＋ 新建收纳盒…", command=lambda: self.open_box_dialog(None))
        m.add_command(label="按类型归位…", command=self.open_organize_dialog)
        m.add_separator()
        boxes = self.core.state["boxes"]
        all_col = bool(boxes) and all(b["collapsed"] for b in boxes)
        m.add_command(label="全部展开" if all_col else "全部折叠", command=self.toggle_fold_all)
        m.add_command(label="重新排列桌面盒子", command=self.relayout)
        m.add_separator()
        m.add_command(label="设置…", command=self.open_settings_dialog)
        m.add_command(label="隐藏芒星", command=self.hide_floating_orb)
        m.add_command(label="使用说明", command=lambda: os.startfile(str(BUNDLE_DIR / "README.md")))
        quit_label = "退出归位（恢复桌面图标）" if (self.original_icons_visible or self.did_hide_icons) else "退出归位（保留桌面图标隐藏）"
        m.add_command(label=quit_label, command=self.quit_app)
        self._menu = m
        self._menu_open = True
        if self._orb_vis_ctrl is not None:
            self._orb_vis_ctrl.set_menu_open(True)
        self._sync_orb_visibility()
        try:
            menu_w = int(round(190 * SCALE))
            menu_h = int(round(220 * SCALE))
            pad = int(round(8 * SCALE))
            if event is not None and hasattr(event, "x_root") and hasattr(event, "y_root"):
                raw_x = int(event.x_root)
                raw_y = int(event.y_root)
            elif self.floating_orb is not None:
                raw_x = int(self.floating_orb.winfo_rootx())
                raw_y = int(self.floating_orb.winfo_rooty() + self.floating_orb.winfo_height() * 0.65)
            else:
                raw_x = self.wx + self.Wp - menu_w - pad
                raw_y = self.wy + pad * 4
            px = max(self.wx + pad, min(self.wx + self.Wp - menu_w - pad, raw_x))
            py = max(self.wy + pad, min(self.wy + self.Hp - menu_h - pad, raw_y))
            m.tk_popup(px, py)
        finally:
            m.grab_release()
            self._menu_open = False
            if self._orb_vis_ctrl is not None:
                self._orb_vis_ctrl.set_menu_open(False)
            if not self._quitting:
                self._schedule_orb_visibility_sync(80)

    # ---------- 尺寸与面板 ----------

    def _box_style(self):
        return normalize_box_style((self.settings.get("interaction") or {}).get("box_style", "normal"))

    def _get_user_box(self, bid):
        if not bid or bid in ("_inbox", CLIPBOARD_BOX_KEY):
            return None
        return next((b for b in self.core.state["boxes"] if b["id"] == bid), None)

    def _is_expanded_fan_box(self, bid):
        if self._box_style() != "fan":
            return False
        box = self._get_user_box(bid)
        return box is not None and not box.get("collapsed", False)

    def _get_wheel_state(self, bid, count=None):
        st = self._wheel_states.get(bid)
        if st is None:
            st = WheelBoxState()
            self._wheel_states[bid] = st
        if count is not None:
            st.clamp_count(count)
        return st

    def _get_fan_state(self, bid):
        st = self._fan_states.get(bid)
        if st is None:
            st = FanBoxState()
            self._fan_states[bid] = st
        return st

    def _box_width(self, box):
        style = self._box_style()
        if style == "wheel":
            return WHEEL_BOX_W
        if style == "fan":
            return FAN_COLLAPSED_W if box.get("collapsed") else FAN_BOX_W
        return 430 if len(box["items"]) >= 12 else 360

    def _box_metrics(self, box, width):
        style = self._box_style()
        if style == "wheel":
            if box.get("collapsed"):
                return {"w": WHEEL_BOX_W, "cols": 1, "tile_w": WHEEL_BOX_W - 24, "rows": 0, "view_rows": 0, "h": 56}
            if len(box["items"]) == 0:
                return {"w": WHEEL_BOX_W, "cols": 1, "tile_w": WHEEL_BOX_W - 24, "rows": 0, "view_rows": 0, "h": WHEEL_EMPTY_H}
            return {"w": WHEEL_BOX_W, "cols": 1, "tile_w": WHEEL_BOX_W - 24, "rows": len(box["items"]), "view_rows": 1, "h": WHEEL_BOX_H}
        if style == "fan":
            if box.get("collapsed"):
                return {"w": FAN_COLLAPSED_W, "cols": 1, "tile_w": FAN_COLLAPSED_W, "rows": 0, "view_rows": 0, "h": FAN_COLLAPSED_H}
            return {"w": FAN_BOX_W, "cols": 6, "tile_w": 68, "rows": 1, "view_rows": 1, "h": FAN_BOX_H}
        if box["collapsed"]:
            return {"w": width, "cols": 1, "tile_w": width - 24, "rows": 0, "view_rows": 0, "h": 56}
        n = len(box["items"])
        if n == 0:
            return {"w": width, "cols": 1, "tile_w": width - 24, "rows": 0, "view_rows": 0, "h": HEADER_H + 74}
        cols = max(1, int((width - 24) // 78))
        rows = (n + cols - 1) // cols
        view = min(rows, self.max_rows)
        return {"w": width, "cols": cols, "tile_w": (width - 24) / cols, "rows": rows, "view_rows": view,
                "h": HEADER_H + view * TILE_H + 10}

    def _inbox_items(self):
        free = self.core.state.get("free", {})
        assigned = set()
        for b in self.core.state["boxes"]:
            assigned.update(b["items"])
        return [it for it in self.core.items if it.id not in assigned and it.id not in free]

    def _inbox_width(self):
        return 430 if len(self._inbox_items()) >= 12 else 360

    def _inbox_metrics(self, width):
        n = len(self._inbox_items())
        if n == 0:
            return {"w": width, "cols": 1, "tile_w": width - 24, "rows": 0, "view_rows": 0, "h": HEADER_H + 66}
        cols = max(1, int((width - 24) // 78))
        rows = (n + cols - 1) // cols
        view = min(rows, self.max_rows)
        return {"w": width, "cols": cols, "tile_w": (width - 24) / cols, "rows": rows, "view_rows": view,
                "h": HEADER_H + view * TILE_H + 10}

    def _is_clipboard_box_visible(self):
        clip_cfg = self.settings.get("clipboard") or {}
        return bool(clip_cfg.get("enabled", True)) and bool(clip_cfg.get("desktop_box_enabled", True))

    def _clipboard_metrics(self):
        if self.clipboard_collapsed:
            return {"w": CLIPBOARD_W, "h": 56, "rows": 0, "view_rows": 0, "row_h": CLIPBOARD_ROW_H}
        entries = self.clipboard_store.list_entries()
        n = len(entries)
        if n == 0:
            return {"w": CLIPBOARD_W, "h": HEADER_H + 74, "rows": 0, "view_rows": 0, "row_h": CLIPBOARD_ROW_H}
        max_clip_rows = max(3, min(6, (self.H - 120) // CLIPBOARD_ROW_H))
        view = min(n, max_clip_rows)
        return {
            "w": CLIPBOARD_W,
            "h": HEADER_H + view * CLIPBOARD_ROW_H + 10,
            "rows": n,
            "view_rows": view,
            "row_h": CLIPBOARD_ROW_H,
        }

    def _panels(self):
        res = []
        for b in self.core.state["boxes"]:
            m = self._box_metrics(b, self._box_width(b))
            res.append((b["id"], m["w"], m["h"]))
        iw = self._inbox_width()
        im = self._inbox_metrics(iw)
        res.append(("_inbox", iw, im["h"]))
        if self._is_clipboard_box_visible():
            cm = self._clipboard_metrics()
            res.append((CLIPBOARD_BOX_KEY, cm["w"], cm["h"]))
        return res

    def _ensure_layout(self, priority_key=None):
        panels = self._panels()
        if not panels:
            return
        desired = {}
        for key, w, h in panels:
            p = self._pos_px(key, w, h)
            if p is not None:
                desired[key] = (p[0], p[1])
        effective_priority = priority_key if priority_key is not None else self._layout_priority_key
        self._layout_priority_key = None
        resolved = resolve_layout(
            panels,
            desired,
            self.W,
            self.H,
            config=self.layout_config,
            priority_key=effective_priority,
        )
        changed = False
        for key, w, h in panels:
            nx, ny = resolved[key]
            old = desired.get(key)
            if old is None or abs(old[0] - nx) > 0.5 or abs(old[1] - ny) > 0.5:
                changed = True
            self._set_pos_px(key, nx, ny, w, h)
        if changed:
            self._save_layout()

    def relayout(self):
        panels = self._panels()
        resolved = relayout_panels(panels, self.W, self.H, config=self.layout_config)
        self.pos = {}
        for key, w, h in panels:
            nx, ny = resolved[key]
            self._set_pos_px(key, nx, ny, w, h)
        self._save_layout()
        self.scroll = {}
        self.render_all()
        self.show_toast("已经重新排列桌面盒子；它们都可以拖动。")

    # ---------- 绘制 ----------

    def _wrap_two(self, text, font, max_width, w):
        key = (text, w)
        got = self._wrap_cache.get(key)
        if got is not None:
            return got
        lines = [""]
        overflow = False
        for ch in text.strip():
            if _tw(font, lines[-1] + ch) <= max_width:
                lines[-1] += ch
            else:
                if len(lines) == 2:
                    overflow = True
                    break
                lines.append(ch)
        if overflow and len(lines) == 2:
            second = lines[1]
            while second and _tw(font, second + "…") > max_width:
                second = second[:-1]
            lines[1] = second.rstrip() + "…"
        wrapped = "\n".join(lines)[:200]
        if len(self._wrap_cache) > 4000:
            self._wrap_cache.clear()
        self._wrap_cache[key] = wrapped
        return wrapped

    def _photo(self, item):
        path = self.core.icon_path_for(item)
        if not path.is_file():
            return None
        px = max(1, int(round(ICON_PX * SCALE)))
        key = (str(path), px)
        ph = self._photos.get(key)
        if ph is not None:
            return ph
        try:
            img = Image.open(path).convert("RGBA").resize((px, px), Image.LANCZOS)
            ph = ImageTk.PhotoImage(img)
            self._photos[key] = ph
            return ph
        except Exception:
            return None

    def _draw_text_readable(self, c, x, y, *, text, font, fill, shadow=None, **kwargs):
        if shadow:
            tags = kwargs.get("tags")
            sh_kwargs = {k: v for k, v in kwargs.items() if k != "tags"}
            if tags is not None:
                sh_kwargs["tags"] = tags
            c.create_text(x, y + 1, text=text, font=font, fill=shadow, **sh_kwargs)
        return c.create_text(x, y, text=text, font=font, fill=fill, **kwargs)

    def _glass_wallpaper_override(self):
        wp = self.settings.get("wallpaper") or {}
        if wp.get("enabled") and wp.get("image_path"):
            p = str(wp.get("image_path")).strip()
            if p and Path(p).is_file():
                return p
        return None

    def _glass_screen_size(self):
        try:
            sw = int(self.root.winfo_screenwidth())
            sh = int(self.root.winfo_screenheight())
            if sw > 0 and sh > 0:
                return (sw, sh)
        except Exception:
            pass
        return (max(1, int(self.wx + self.Wp)), max(1, int(self.wy + self.Hp)))

    def _draw_tile(self, c, item, x, y, w, h, bg, outline="", text_fg=INK, text_shadow=None):
        tag = "it_" + hashlib.md5(item.id.encode("utf-8")).hexdigest()[:12]
        self.tag_to_item[tag] = item.id
        tags = (tag,)
        if bg or outline:
            self._rr(c, x + 1, y + 1, x + w - 1, y + h - 1, 14, fill=bg, outline=outline, width=1, tags=tags)
        cx, iy = x + w / 2, y + 4
        photo = self._photo(item)
        if photo is not None:
            c.create_image(cx, iy + ICON_PX / 2, image=photo, tags=tags)
        else:
            fb = FALLBACK.get(item.kind, FALLBACK["file"])
            self._rr(c, cx - ICON_PX / 2, iy, cx + ICON_PX / 2, iy + ICON_PX, 11, fill=fb[0], tags=tags)
            c.create_text(cx, iy + ICON_PX / 2, text=fb[2], font=self.fonts["fb"], fill=fb[1], tags=tags)
        wrapped = self._wrap_two(item.title, self.fonts["tile"], int(w) - 8, int(w))
        self._draw_text_readable(c, cx, iy + ICON_PX + 5, text=wrapped, font=self.fonts["tile"], fill=text_fg,
                                 shadow=text_shadow, anchor="n", justify="center", tags=tags, width=int(w) - 4)

    def _render_panel_backdrop(self, c, key, x, y, w, h, base_spec, *, hovered=False, hot=False):
        """统一渲染收纳盒背景层（Wallpaper Engine / 本地壁纸 / 真半透明底窗 / 液态玻璃 / 纯色圆角底）。"""
        radius = base_spec.corner_radius
        glass_photo = None
        glass_lum = None
        wp = None
        we_lum = None
        use_real_bg = False
        we_wp_active = (
            self.settings.get("wallpaper", {}).get("source_mode") == "wallpaper_engine"
            and self._box_we_player is not None
            and self._box_we_player.has_frames
        )
        if we_wp_active:
            wp_cfg = self.settings.get("wallpaper", {})
            we_photo, we_lum = self.box_we_player.get_box_frame(
                w,
                h,
                scale=SCALE,
                radius=radius,
                fit_mode=str(wp_cfg.get("fit_mode") or "cover"),
                dim_percent=int(wp_cfg.get("dim_percent", 15)),
                blur_level=str(wp_cfg.get("blur_level") or "none"),
                base_bg=base_spec.fill_bg,
                master=c,
            )
            if we_photo is not None:
                self._rr(c, x, y, x + w, y + h, radius, fill=base_spec.fill_bg, outline="")
                wp = we_photo
                wp_item_id = c.create_image(x, y, image=we_photo, anchor="nw", tags=("bx_wp_" + key,))
                self._we_box_canvas_items[key] = {
                    "item_id": wp_item_id,
                    "w": w,
                    "h": h,
                    "radius": radius,
                    "base_bg": base_spec.fill_bg,
                }
        if wp is None and base_spec.use_real_transparency:
            # 先确认是否启用了不透明的盒内局部壁纸；未启用时直接透出下层真半透明底窗
            wp_check = self._wallpaper_renderer.render_for_box(
                self.settings,
                w,
                h,
                scale=SCALE,
                radius=radius,
                base_bg=base_spec.fill_bg,
                master=c,
            )
            if wp_check is not None:
                self._rr(c, x, y, x + w, y + h, radius, fill=base_spec.fill_bg, outline="")
                self._wallpaper_renderer.pin(wp_check)
                c.create_image(x, y, image=wp_check, anchor="nw", tags=("bx_wp_" + key,))
                wp = wp_check
            else:
                use_real_bg = True
                self._real_backdrop_panels[key] = self._panel_backdrop_entry(
                    key, x, y, w, h, base_spec, hovered=hovered, hot=hot
                )
        else:
            if wp is None and base_spec.is_liquid_glass:
                sx = self.wx + int(round(x * SCALE))
                sy = self.wy + int(round(y * SCALE))
                glass_photo, glass_lum, _dark = self._glass_renderer.render(
                    sx,
                    sy,
                    w,
                    h,
                    scale=SCALE,
                    radius=radius,
                    screen_size=self._glass_screen_size(),
                    badge_tone=base_spec.badge_tone,
                    hovered=hovered,
                    hot=hot,
                    wallpaper_path_override=self._glass_wallpaper_override(),
                    is_inbox=False,
                    master=c,
                )
            if wp is None:
                if glass_photo is not None:
                    self._glass_renderer.pin(glass_photo)
                    c.create_image(x, y, image=glass_photo, anchor="nw", tags=("bx_glass_" + key,))
                else:
                    self._rr(c, x, y, x + w, y + h, radius, fill=base_spec.fill_bg, outline="")
                    wp = self._wallpaper_renderer.render_for_box(
                        self.settings,
                        w,
                        h,
                        scale=SCALE,
                        radius=radius,
                        base_bg=base_spec.fill_bg,
                        master=c,
                    )
                    if wp is not None:
                        self._wallpaper_renderer.pin(wp)
                        c.create_image(x, y, image=wp, anchor="nw", tags=("bx_wp_" + key,))
        return wp, glass_photo, glass_lum, we_lum, use_real_bg

    def _draw_box(self, c, box, metrics):
        style = self._box_style()
        if style == "wheel":
            return self._draw_wheel_box(c, box, metrics)
        if style == "fan":
            return self._draw_fan_box(c, box, metrics)
        bid = box["id"]
        anim_h = self._motion_animator.active_height(bid)
        w = metrics["w"]
        h = max(56, int(round(anim_h))) if anim_h is not None else metrics["h"]
        anim_pos = self._motion_animator.active_position(bid)
        if anim_pos is not None:
            x, y = anim_pos
        else:
            x, y = self._pos_px(bid, w, metrics["h"]) or [MARGIN, MARGIN]
        hot = self.drag_item is not None and self.drop_target == bid
        hovered = bid == self._motion_animator.hovered_key
        real_avail = self._can_use_real_backdrop()
        base_spec = resolve_box_style(
            self.settings,
            box=box,
            hot=hot,
            hovered=hovered,
            real_transparency_available=real_avail,
        )
        radius = base_spec.corner_radius
        before = len(c.find_all())
        wp, glass_photo, glass_lum, we_lum, use_real_bg = self._render_panel_backdrop(
            c, bid, x, y, w, h, base_spec, hovered=hovered, hot=hot
        )
        spec = resolve_box_style(
            self.settings,
            box=box,
            hot=hot,
            hovered=hovered,
            wallpaper_active=(wp is not None),
            surface_luminance=(we_lum if we_lum is not None else glass_lum),
            real_transparency_available=use_real_bg,
        )
        fill = spec.fill_bg
        is_translucent = (wp is not None) or (glass_photo is not None) or use_real_bg
        ct, et = "collapse:" + bid, "edit:" + bid
        header_fill = "" if is_translucent else fill
        if header_fill:
            self._rr(c, x + 4, y + 4, x + w - 78, y + HEADER_H - 2, 12, fill=header_fill, outline="", tags=(ct,))
        edit_cx, chev_cx = x + w - 52, x + w - 22
        if glass_photo is not None or use_real_bg:
            # 液态玻璃/真半透明右上角按钮保留透明点击热区（不遮挡背后透视）
            self._rr(c, edit_cx - 14, y + 8, edit_cx + 14, y + 38, 8, fill="", outline="", tags=(et,))
            self._rr(c, chev_cx - 13, y + 8, chev_cx + 13, y + 38, 8, fill="", outline="", tags=(ct,))
        else:
            btn_fill = spec.pill_bg if wp is not None else fill
            self._rr(c, edit_cx - 14, y + 8, edit_cx + 14, y + 38, 8, fill=btn_fill, outline="", tags=(et,))
            self._rr(c, chev_cx - 13, y + 8, chev_cx + 13, y + 38, 8, fill=btn_fill, outline="", tags=(ct,))
        if spec.show_box_index:
            self._rr(c, x + 12, y + 8, x + 42, y + 38, 9, fill=spec.badge_tone, tags=(ct,))
            c.create_text(x + 27, y + 23, text=f"{self.core.state['boxes'].index(box) + 1:02d}",
                          font=self.fonts["index"], fill=spec.badge_fg, tags=(ct,))
            name_x = x + 52
            maxw = w - 14 - 54 - 78 - 46
        else:
            name_x = x + 16
            maxw = w - 14 - 18 - 78 - 46
        name = ellipsize(box["name"], self.fonts["box_name"], max(40, maxw))
        self._draw_text_readable(c, name_x, y + 23, text=name, font=self.fonts["box_name"], fill=spec.text_color,
                                 shadow=spec.text_shadow_color, anchor="w", tags=(ct,))
        nw = _tw(self.fonts["box_name"], name)
        cx = name_x + nw + 8
        cnt = f"{len(box['items'])} 项"
        pw = _tw(self.fonts["box_count"], cnt) + 14
        if cx + pw < x + w - 72:
            self._rr(c, cx, y + 14, cx + pw, y + 34, 10, fill="" if (glass_photo is not None or use_real_bg) else spec.pill_bg,
                     outline=spec.pill_outline, width=1, tags=(ct,))
            self._draw_text_readable(c, cx + pw / 2, y + 24, text=cnt, font=self.fonts["box_count"],
                                     fill=spec.subtext_color, shadow=spec.text_shadow_color, tags=(ct,))
        cy = y + 23
        for dx in (-7, 0, 7):
            c.create_oval(edit_cx + dx - 1.6, cy - 1.6, edit_cx + dx + 1.6, cy + 1.6, fill=spec.muted_color, outline="", tags=(et,))
        if box["collapsed"]:
            pts = [chev_cx - 3, cy - 5, chev_cx + 3, cy, chev_cx - 3, cy + 5]
        else:
            pts = [chev_cx - 5, cy - 3, chev_cx, cy + 3, chev_cx + 5, cy - 3]
        c.create_line(*pts, fill=spec.muted_color, width=1.9, capstyle="round", joinstyle="round", tags=(ct,))
        if not box["collapsed"] and h >= HEADER_H + 36:
            items = [self.core.by_id[i] for i in box["items"] if i in self.core.by_id]
            if not items:
                if h >= HEADER_H + 56:
                    self._rr(c, x + 12, y + 50, x + w - 12, y + h - 10, 13,
                             fill="" if (glass_photo is not None or use_real_bg) else spec.empty_fill, outline=spec.empty_outline)
                    my = y + 50 + (h - 60) / 2
                    self._draw_text_readable(c, x + w / 2, my - 9, text="空盒子", font=self.fonts["placeholder_title"],
                                             fill=spec.subtext_color, shadow=spec.text_shadow_color)
                    self._draw_text_readable(c, x + w / 2, my + 11, text="把桌面图标拖到这里", font=self.fonts["placeholder_body"],
                                             fill=spec.muted_color, shadow=spec.text_shadow_color)
            else:
                rows, ncols = metrics["rows"], metrics["cols"]
                view = metrics["view_rows"]
                start = max(0, min(self.scroll.get(bid, 0), max(0, rows - view)))
                self.scroll[bid] = start
                tile_bg = "" if is_translucent else fill
                for r in range(start, min(rows, start + view)):
                    ty = y + HEADER_H + (r - start) * TILE_H
                    if ty + TILE_H > y + h + 2:
                        break
                    for col in range(ncols):
                        idx = r * ncols + col
                        if idx >= len(items):
                            break
                        tx = x + 12 + col * metrics["tile_w"]
                        self.tile_rects[items[idx].id] = (tx, ty, metrics["tile_w"] - 2, TILE_H)
                        self._draw_tile(c, items[idx], tx, ty, metrics["tile_w"] - 2, TILE_H, tile_bg,
                                        text_fg=spec.text_color, text_shadow=spec.text_shadow_color)
                if rows > view and h >= HEADER_H + 40:
                    track_x = x + w - 8
                    th = max(24.0, (h - HEADER_H - 14) * view / rows)
                    top = y + HEADER_H + (self.scroll.get(bid, 0) / max(1, rows - view)) * max(1, h - HEADER_H - 14 - th)
                    self._rr(c, track_x, top, track_x + 4, top + th, 2, fill=spec.scrollbar_color)
        draw_box_border(
            c,
            self._rr,
            x,
            y,
            w,
            h,
            radius,
            spec,
            tags=("bx_" + bid, "bx_border_" + bid),
            hovered=hovered,
            hot=hot,
            scale=SCALE,
        )
        self.panel_rects[bid] = (x, y, w, h)
        self._panel_specs[bid] = (x, y, w, h, spec, hot)
        self._box_hit_rects[bid] = {
            "rect": (x, y, w, h),
            "edit_rect": (edit_cx - 14, y + 8, 28, 30),
            "collapse_rects": [
                (chev_cx - 13, y + 8, 26, 30),
                (x + 4, y + 4, max(0, w - 82), HEADER_H - 6),
            ],
        }
        for i in c.find_all()[before:]:
            c.addtag_withtag("bx_" + bid, i)

    def _draw_wheel_box(self, c, box, metrics):
        bid = box["id"]
        anim_h = self._motion_animator.active_height(bid)
        w = metrics["w"]
        h = max(56, int(round(anim_h))) if anim_h is not None else metrics["h"]
        anim_pos = self._motion_animator.active_position(bid)
        if anim_pos is not None:
            x, y = anim_pos
        else:
            x, y = self._pos_px(bid, w, metrics["h"]) or [MARGIN, MARGIN]
        hot = self.drag_item is not None and self.drop_target == bid
        hovered = bid == self._motion_animator.hovered_key
        real_avail = self._can_use_real_backdrop()
        base_spec = resolve_box_style(
            self.settings,
            box=box,
            hot=hot,
            hovered=hovered,
            real_transparency_available=real_avail,
        )
        radius = base_spec.corner_radius
        before = len(c.find_all())
        wp, glass_photo, glass_lum, we_lum, use_real_bg = self._render_panel_backdrop(
            c, bid, x, y, w, h, base_spec, hovered=hovered, hot=hot
        )
        spec = resolve_box_style(
            self.settings,
            box=box,
            hot=hot,
            hovered=hovered,
            wallpaper_active=(wp is not None),
            surface_luminance=(we_lum if we_lum is not None else glass_lum),
            real_transparency_available=use_real_bg,
        )
        fill = spec.fill_bg
        is_translucent = (wp is not None) or (glass_photo is not None) or use_real_bg
        ct, et = "collapse:" + bid, "edit:" + bid
        if not is_translucent:
            self._rr(c, x + 4, y + 4, x + w - 74, y + HEADER_H - 2, 12, fill=fill, outline="", tags=(ct,))
        edit_cx, chev_cx = x + w - 50, x + w - 22
        if glass_photo is not None or use_real_bg:
            self._rr(c, edit_cx - 13, y + 8, edit_cx + 13, y + 38, 8, fill="", outline="", tags=(et,))
            self._rr(c, chev_cx - 13, y + 8, chev_cx + 13, y + 38, 8, fill="", outline="", tags=(ct,))
        else:
            btn_fill = spec.pill_bg if wp is not None else fill
            self._rr(c, edit_cx - 13, y + 8, edit_cx + 13, y + 38, 8, fill=btn_fill, outline="", tags=(et,))
            self._rr(c, chev_cx - 13, y + 8, chev_cx + 13, y + 38, 8, fill=btn_fill, outline="", tags=(ct,))
        if spec.show_box_index:
            self._rr(c, x + 12, y + 8, x + 40, y + 38, 9, fill=spec.badge_tone, tags=(ct,))
            c.create_text(x + 26, y + 23, text=f"{self.core.state['boxes'].index(box) + 1:02d}",
                          font=self.fonts["index"], fill=spec.badge_fg, tags=(ct,))
            name_x = x + 48
            maxw = w - 48 - 112
        else:
            name_x = x + 16
            maxw = w - 16 - 112
        name = ellipsize(box["name"], self.fonts["box_name"], max(36, maxw))
        self._draw_text_readable(c, name_x, y + 23, text=name, font=self.fonts["box_name"], fill=spec.text_color,
                                 shadow=spec.text_shadow_color, anchor="w", tags=(ct,))
        items = [self.core.by_id[i] for i in box["items"] if i in self.core.by_id]
        wst = self._get_wheel_state(bid, len(items))
        cnt_txt_ids = []
        nw = _tw(self.fonts["box_name"], name)
        cx_pill = name_x + nw + 6
        if items:
            cur_idx = wst.focused_index(len(items)) + 1
            cnt = f"{cur_idx}/{len(items)}"
            sample_cnt = f"{len(items)}/{len(items)}"
            pw_pill = max(_tw(self.fonts["box_count"], cnt), _tw(self.fonts["box_count"], sample_cnt)) + 12
        else:
            cnt = "0项"
            pw_pill = _tw(self.fonts["box_count"], cnt) + 12
        if cx_pill + pw_pill < edit_cx - 16:
            self._rr(
                c,
                cx_pill,
                y + 14,
                cx_pill + pw_pill,
                y + 34,
                10,
                fill="" if (glass_photo is not None or use_real_bg) else spec.pill_bg,
                outline=spec.pill_outline,
                width=1,
                tags=(ct,),
            )
            if spec.text_shadow_color:
                sh_id = c.create_text(
                    cx_pill + pw_pill / 2,
                    y + 25,
                    text=cnt,
                    font=self.fonts["box_count"],
                    fill=spec.text_shadow_color,
                    tags=(ct,),
                )
                cnt_txt_ids.append(sh_id)
            fg_id = c.create_text(
                cx_pill + pw_pill / 2,
                y + 24,
                text=cnt,
                font=self.fonts["box_count"],
                fill=spec.subtext_color,
                tags=(ct,),
            )
            cnt_txt_ids.append(fg_id)

        cy_hdr = y + 23
        for dx in (-6.5, 0, 6.5):
            c.create_oval(edit_cx + dx - 1.5, cy_hdr - 1.5, edit_cx + dx + 1.5, cy_hdr + 1.5, fill=spec.muted_color, outline="", tags=(et,))
        if box["collapsed"]:
            pts = [chev_cx - 3, cy_hdr - 5, chev_cx + 3, cy_hdr, chev_cx - 3, cy_hdr + 5]
        else:
            pts = [chev_cx - 5, cy_hdr - 3, chev_cx, cy_hdr + 3, chev_cx + 5, cy_hdr - 3]
        c.create_line(*pts, fill=spec.muted_color, width=1.9, capstyle="round", joinstyle="round", tags=(ct,))

        body_img_id = None
        body_h = max(48, h - HEADER_H)
        if not box["collapsed"] and h >= HEADER_H + 36:
            pil_body = render_wheel_body_pil(self, items, wst.cur_pos, w, body_h, spec, scale=SCALE)
            photo = ImageTk.PhotoImage(pil_body, master=c)
            self._style_photos[f"wheel:{bid}"] = photo
            body_img_id = c.create_image(x, y + HEADER_H, image=photo, anchor="nw", tags=("bx_wheel_" + bid,))

        self._wheel_canvas_items[bid] = {
            "item_id": body_img_id,
            "cnt_txt_ids": cnt_txt_ids,
            "w": w,
            "body_h": body_h,
            "spec": spec,
        }
        draw_box_border(
            c,
            self._rr,
            x,
            y,
            w,
            h,
            radius,
            spec,
            tags=("bx_" + bid, "bx_border_" + bid),
            hovered=hovered,
            hot=hot,
            scale=SCALE,
        )
        self.panel_rects[bid] = (x, y, w, h)
        self._panel_specs[bid] = (x, y, w, h, spec, hot)
        self._box_hit_rects[bid] = {
            "style": "wheel",
            "rect": (x, y, w, h),
            "edit_rect": (edit_cx - 13, y + 8, 26, 30),
            "collapse_rects": [
                (chev_cx - 13, y + 8, 26, 30),
                (x + 4, y + 4, max(0, w - 76), HEADER_H - 6),
            ],
        }
        for i in c.find_all()[before:]:
            c.addtag_withtag("bx_" + bid, i)

    def _draw_fan_box(self, c, box, metrics):
        bid = box["id"]
        w = metrics["w"]
        h = metrics["h"]
        anim_pos = self._motion_animator.active_position(bid)
        if anim_pos is not None:
            x, y = anim_pos
        else:
            x, y = self._pos_px(bid, w, h) or [MARGIN, MARGIN]
        hot = self.drag_item is not None and self.drop_target == bid
        hovered = bid == self._motion_animator.hovered_key
        real_avail = self._can_use_real_backdrop()
        spec = resolve_box_style(
            self.settings,
            box=box,
            hot=hot,
            hovered=hovered,
            real_transparency_available=real_avail,
        )
        items = [self.core.by_id[i] for i in box["items"] if i in self.core.by_id]
        fst = self._get_fan_state(bid)
        box_meta = dict(box)
        box_meta["index_num"] = self.core.state["boxes"].index(box) + 1
        pil_img = render_fan_box_pil(self, box_meta, items, fst, spec, scale=SCALE, hot=hot)

        if real_avail:
            self._real_backdrop_panels[bid] = {
                "id": bid,
                "x": float(x) * SCALE,
                "y": float(y) * SCALE,
                "w": float(w) * SCALE,
                "h": float(h) * SCALE,
                "custom_bgra": (rgba_to_premul_bgra(pil_img), pil_img.width, pil_img.height),
            }
            self._fan_canvas_items[bid] = {
                "mode": "backdrop",
                "item_id": None,
                "box_meta": box_meta,
                "spec": spec,
                "hot": hot,
            }
        else:
            photo = ImageTk.PhotoImage(pil_img, master=c)
            self._style_photos[f"fan:{bid}"] = photo
            img_id = c.create_image(x, y, image=photo, anchor="nw", tags=("bx_" + bid, "bx_fan_" + bid))
            self._fan_canvas_items[bid] = {
                "mode": "canvas",
                "item_id": img_id,
                "box_meta": box_meta,
                "spec": spec,
                "hot": hot,
            }

        self.panel_rects[bid] = (x, y, w, h)
        self._panel_specs[bid] = (x, y, w, h, spec, hot)
        self._box_hit_rects[bid] = {
            "style": "fan",
            "collapsed": bool(box.get("collapsed", False)),
            "rect": (x, y, w, h),
            "edit_rect": None,
            "collapse_rects": [(x, y, w, h)] if box.get("collapsed") else [],
        }

    def _refresh_wheel_box_visual(self, bid):
        ctx = self._wheel_canvas_items.get(bid)
        box = self._get_user_box(bid)
        if ctx is None or box is None or box.get("collapsed"):
            return
        items = [self.core.by_id[i] for i in box["items"] if i in self.core.by_id]
        wst = self._get_wheel_state(bid, len(items))
        item_id = ctx.get("item_id")
        if item_id is not None:
            pil_body = render_wheel_body_pil(self, items, wst.cur_pos, ctx["w"], ctx["body_h"], ctx["spec"], scale=SCALE)
            photo = ImageTk.PhotoImage(pil_body, master=self.canvas)
            self._style_photos[f"wheel:{bid}"] = photo
            try:
                self.canvas.itemconfigure(item_id, image=photo)
            except Exception:
                pass
        cnt_text = f"{wst.focused_index(len(items)) + 1}/{len(items)}" if items else "0项"
        for tid in ctx.get("cnt_txt_ids") or ():
            try:
                self.canvas.itemconfigure(tid, text=cnt_text)
            except Exception:
                pass
        if self._box_tilt.is_tilted() and self._box_tilt.active_key == bid:
            self._box_tilt_render_sig = None
            self._sync_box_tilt_visual()

    def _refresh_fan_box_visual(self, bid):
        ctx = self._fan_canvas_items.get(bid)
        box = self._get_user_box(bid)
        if ctx is None or box is None:
            return False
        items = [self.core.by_id[i] for i in box["items"] if i in self.core.by_id]
        fst = self._get_fan_state(bid)
        box_meta = ctx.get("box_meta") or dict(box)
        pil_img = render_fan_box_pil(self, box_meta, items, fst, ctx["spec"], scale=SCALE, hot=bool(ctx.get("hot")))
        if ctx.get("mode") == "backdrop" and bid in self._real_backdrop_panels:
            self._real_backdrop_panels[bid]["custom_bgra"] = (rgba_to_premul_bgra(pil_img), pil_img.width, pil_img.height)
            return True
        item_id = ctx.get("item_id")
        if item_id is not None:
            photo = ImageTk.PhotoImage(pil_img, master=self.canvas)
            self._style_photos[f"fan:{bid}"] = photo
            try:
                self.canvas.itemconfigure(item_id, image=photo)
            except Exception:
                pass
        return False

    def _clear_all_fan_hover(self, *, active_bid=None):
        changed = False
        for bid, fst in list(self._fan_states.items()):
            if active_bid is not None and bid == active_bid:
                continue
            if fst.hover_leaf >= 0:
                if fst.set_hover_leaf(-1):
                    changed = True
        if changed:
            self._ensure_style_anim_timer()

    def _cancel_style_anim_timer(self):
        tok = getattr(self, "_style_anim_after", None)
        if tok is not None:
            try:
                self.root.after_cancel(tok)
            except Exception:
                pass
            self._style_anim_after = None

    def _ensure_style_anim_timer(self):
        if self._quitting or self._style_anim_after is not None:
            return
        self._style_anim_last_ts = time.monotonic()
        self._style_anim_after = self.root.after(16, self._style_anim_tick)

    def _style_anim_tick(self):
        self._style_anim_after = None
        if self._quitting:
            return
        now = time.monotonic()
        dt = min(0.05, max(0.004, now - self._style_anim_last_ts)) if self._style_anim_last_ts > 0.0 else 0.016
        self._style_anim_last_ts = now
        keep_running = False
        touched_backdrop = False

        style = self._box_style()
        if style == "wheel":
            for bid, wst in list(self._wheel_states.items()):
                if not wst.animating:
                    continue
                box = self._get_user_box(bid)
                cnt = sum(1 for i in box["items"] if i in self.core.by_id) if box is not None else 0
                still = wst.tick(dt, cnt)
                self._refresh_wheel_box_visual(bid)
                if still:
                    keep_running = True
        elif style == "fan":
            for bid, fst in list(self._fan_states.items()):
                if not (fst.is_animating() or bid in self._fan_canvas_items and fst.is_elevated()):
                    continue
                still = fst.tick(dt)
                if self._refresh_fan_box_visual(bid):
                    touched_backdrop = True
                if still:
                    keep_running = True

        if touched_backdrop:
            self._sync_glass_backdrop(sync_z=False)
        if keep_running:
            self._style_anim_after = self.root.after(16, self._style_anim_tick)

    def _draw_inbox(self, c):
        w = self._inbox_width()
        m = self._inbox_metrics(w)
        h = m["h"]
        anim_pos = self._motion_animator.active_position("_inbox")
        if anim_pos is not None:
            x, y = anim_pos
        else:
            x, y = self._pos_px("_inbox", w, h) or [MARGIN, MARGIN]
        hot = self.drag_item is not None and self.drop_target == "_inbox"
        hovered = "_inbox" == self._motion_animator.hovered_key
        real_avail = self._can_use_real_backdrop()
        base_spec = resolve_box_style(
            self.settings,
            is_inbox=True,
            hot=hot,
            hovered=hovered,
            wallpaper_active=False,
            real_transparency_available=real_avail,
        )
        radius = base_spec.corner_radius
        before = len(c.find_all())
        glass_photo = None
        glass_lum = None
        use_real_bg = bool(base_spec.use_real_transparency)
        if use_real_bg:
            self._real_backdrop_panels["_inbox"] = self._panel_backdrop_entry(
                "_inbox", x, y, w, h, base_spec, hovered=hovered, hot=hot
            )
        elif base_spec.is_liquid_glass:
            sx = self.wx + int(round(x * SCALE))
            sy = self.wy + int(round(y * SCALE))
            glass_photo, glass_lum, _dark = self._glass_renderer.render(
                sx,
                sy,
                w,
                h,
                scale=SCALE,
                radius=radius,
                screen_size=self._glass_screen_size(),
                badge_tone=None,
                hovered=hovered,
                hot=hot,
                wallpaper_path_override=self._glass_wallpaper_override(),
                is_inbox=True,
                master=c,
            )
        spec = resolve_box_style(
            self.settings,
            is_inbox=True,
            hot=hot,
            hovered=hovered,
            wallpaper_active=False,
            surface_luminance=glass_lum,
            real_transparency_available=use_real_bg,
        )
        fill = spec.fill_bg
        is_translucent = (glass_photo is not None) or use_real_bg
        if use_real_bg:
            pass
        elif glass_photo is not None:
            self._glass_renderer.pin(glass_photo)
            c.create_image(x, y, image=glass_photo, anchor="nw", tags=("bx_glass__inbox",))
        else:
            self._rr(c, x, y, x + w, y + h, radius, fill=fill, outline="")
        ct = "collapse:_inbox"
        if not is_translucent:
            self._rr(c, x + 4, y + 4, x + w - 12, y + HEADER_H - 2, 12, fill=fill, outline="", tags=(ct,))
        self._draw_text_readable(c, x + 18, y + 23, text="待归位", font=self.fonts["inbox_h2"], fill=spec.text_color,
                                 shadow=spec.text_shadow_color, anchor="w", tags=(ct,))
        tw = _tw(self.fonts["inbox_h2"], "待归位")
        items = self._inbox_items()
        lab = str(len(items))
        pw = max(24, _tw(self.fonts["count"], lab) + 14)
        px = x + 18 + tw + 9
        self._rr(c, px, y + 12, px + pw, y + 34, 11, fill="" if is_translucent else spec.pill_bg,
                 outline=spec.pill_outline if is_translucent else "", width=1 if is_translucent else 0, tags=(ct,))
        self._draw_text_readable(c, px + pw / 2, y + 23, text=lab, font=self.fonts["count"],
                                 fill=spec.subtext_color, shadow=spec.text_shadow_color, tags=(ct,))
        if not items:
            self._draw_text_readable(c, x + w / 2, y + HEADER_H + 27, text="清空了 · 新项目会自动出现在这里",
                                     font=self.fonts["small"], fill=spec.muted_color, shadow=spec.text_shadow_color, tags=(ct,))
        else:
            rows, ncols = m["rows"], m["cols"]
            view = m["view_rows"]
            start = max(0, min(self.scroll.get("_inbox", 0), max(0, rows - view)))
            self.scroll["_inbox"] = start
            tile_bg = "" if is_translucent else fill
            for r in range(start, min(rows, start + view)):
                ty = y + HEADER_H + (r - start) * TILE_H
                for col in range(ncols):
                    idx = r * ncols + col
                    if idx >= len(items):
                        break
                    tx = x + 12 + col * m["tile_w"]
                    self.tile_rects[items[idx].id] = (tx, ty, m["tile_w"] - 2, TILE_H)
                    self._draw_tile(c, items[idx], tx, ty, m["tile_w"] - 2, TILE_H, tile_bg,
                                    text_fg=spec.text_color, text_shadow=spec.text_shadow_color)
            if rows > view:
                th = max(24.0, (h - HEADER_H - 14) * view / rows)
                top = y + HEADER_H + (self.scroll.get("_inbox", 0) / max(1, rows - view)) * max(1, h - HEADER_H - 14 - th)
                self._rr(c, x + w - 8, top, x + w - 4, top + th, 2, fill=spec.scrollbar_color)
        draw_box_border(
            c,
            self._rr,
            x,
            y,
            w,
            h,
            radius,
            spec,
            tags=("bx__inbox", "bx_border__inbox"),
            hovered=hovered,
            hot=hot,
            scale=SCALE,
        )
        self.panel_rects["_inbox"] = (x, y, w, h)
        self._panel_specs["_inbox"] = (x, y, w, h, spec, hot)
        self._box_hit_rects["_inbox"] = {
            "rect": (x, y, w, h),
            "edit_rect": None,
            "collapse_rects": [
                (x + 4, y + 4, max(0, w - 16), HEADER_H - 6),
            ],
        }
        for i in c.find_all()[before:]:
            c.addtag_withtag("bx__inbox", i)

    @staticmethod
    def _clip_entry_badge(entry):
        if entry.kind == "image":
            return ("图", "#f5ead2", "#a0782e")
        if entry.kind == "files":
            return ("档", "#e8e8e0", "#5d594d")
        if (entry.text or "").strip().lower().startswith(("http://", "https://")):
            return ("链", "#f6e3da", "#b95636")
        return ("文", "#e7eaf4", "#53628f")

    @staticmethod
    def _clip_entry_meta(entry):
        if entry.use_count > 0:
            return f"已贴{entry.use_count}次"
        try:
            return datetime.fromtimestamp(float(entry.last_used_at)).strftime("%H:%M")
        except Exception:
            return ""

    def _draw_clipboard_box(self, c):
        m = self._clipboard_metrics()
        w = m["w"]
        anim_h = self._motion_animator.active_height(CLIPBOARD_BOX_KEY)
        h = max(56, int(round(anim_h))) if anim_h is not None else m["h"]
        anim_pos = self._motion_animator.active_position(CLIPBOARD_BOX_KEY)
        if anim_pos is not None:
            x, y = anim_pos
        else:
            x, y = self._pos_px(CLIPBOARD_BOX_KEY, w, m["h"]) or [MARGIN, MARGIN]
        hovered = CLIPBOARD_BOX_KEY == self._motion_animator.hovered_key
        real_avail = self._can_use_real_backdrop()
        clip_box_meta = {
            "id": CLIPBOARD_BOX_KEY,
            "name": "剪切板",
            "color": "teal",
            "collapsed": self.clipboard_collapsed,
        }
        base_spec = resolve_box_style(
            self.settings,
            box=clip_box_meta,
            hot=False,
            hovered=hovered,
            real_transparency_available=real_avail,
        )
        radius = base_spec.corner_radius
        before = len(c.find_all())
        wp, glass_photo, glass_lum, we_lum, use_real_bg = self._render_panel_backdrop(
            c, CLIPBOARD_BOX_KEY, x, y, w, h, base_spec, hovered=hovered, hot=False
        )
        spec = resolve_box_style(
            self.settings,
            box=clip_box_meta,
            hot=False,
            hovered=hovered,
            wallpaper_active=(wp is not None),
            surface_luminance=(we_lum if we_lum is not None else glass_lum),
            real_transparency_available=use_real_bg,
        )
        fill = spec.fill_bg
        is_translucent = (wp is not None) or (glass_photo is not None) or use_real_bg
        ct = "collapse:" + CLIPBOARD_BOX_KEY
        clear_tag = "clip_clear"
        entries = self.clipboard_store.list_entries()

        if not is_translucent:
            self._rr(c, x + 4, y + 4, x + w - 92, y + HEADER_H - 2, 12, fill=fill, outline="", tags=(ct,))

        # 顶部徽章「剪」+ 标题「剪切板」+ 条数胶囊
        self._rr(c, x + 12, y + 8, x + 42, y + 38, 9, fill=spec.badge_tone, tags=(ct,))
        c.create_text(x + 27, y + 23, text="剪", font=self.fonts["index"], fill=spec.badge_fg, tags=(ct,))
        name_x = x + 52
        self._draw_text_readable(
            c, name_x, y + 23, text="剪切板", font=self.fonts["box_name"],
            fill=spec.text_color, shadow=spec.text_shadow_color, anchor="w", tags=(ct,),
        )
        nw = _tw(self.fonts["box_name"], "剪切板")
        cx = name_x + nw + 8
        cnt = f"{len(entries)} 条"
        pw = _tw(self.fonts["box_count"], cnt) + 14
        clr_x1, clr_x2 = x + w - 86, x + w - 40
        if cx + pw < clr_x1 - 6:
            self._rr(
                c, cx, y + 14, cx + pw, y + 34, 10,
                fill="" if (glass_photo is not None or use_real_bg) else spec.pill_bg,
                outline=spec.pill_outline, width=1, tags=(ct,),
            )
            self._draw_text_readable(
                c, cx + pw / 2, y + 24, text=cnt, font=self.fonts["box_count"],
                fill=spec.subtext_color, shadow=spec.text_shadow_color, tags=(ct,),
            )

        # 右上角清空按钮 + 折叠按钮
        clr_fill = "" if (glass_photo is not None or use_real_bg) else (spec.pill_bg if entries else fill)
        self._rr(
            c, clr_x1, y + 11, clr_x2, y + 35, 9,
            fill=clr_fill, outline=(spec.pill_outline if entries else ""), width=1, tags=(clear_tag,),
        )
        self._draw_text_readable(
            c, (clr_x1 + clr_x2) / 2, y + 23, text="清空", font=self.fonts["box_count"],
            fill=(spec.subtext_color if entries else spec.muted_color),
            shadow=spec.text_shadow_color, tags=(clear_tag,),
        )

        chev_cx = x + w - 22
        if glass_photo is not None or use_real_bg:
            self._rr(c, chev_cx - 13, y + 8, chev_cx + 13, y + 38, 8, fill="", outline="", tags=(ct,))
        else:
            btn_fill = spec.pill_bg if wp is not None else fill
            self._rr(c, chev_cx - 13, y + 8, chev_cx + 13, y + 38, 8, fill=btn_fill, outline="", tags=(ct,))
        cy = y + 23
        if self.clipboard_collapsed:
            pts = [chev_cx - 3, cy - 5, chev_cx + 3, cy, chev_cx - 3, cy + 5]
        else:
            pts = [chev_cx - 5, cy - 3, chev_cx, cy + 3, chev_cx + 5, cy - 3]
        c.create_line(*pts, fill=spec.muted_color, width=1.9, capstyle="round", joinstyle="round", tags=(ct,))

        if not self.clipboard_collapsed and h >= HEADER_H + 36:
            if not entries:
                if h >= HEADER_H + 56:
                    self._rr(
                        c, x + 12, y + 50, x + w - 12, y + h - 10, 13,
                        fill="" if (glass_photo is not None or use_real_bg) else spec.empty_fill,
                        outline=spec.empty_outline,
                    )
                    my = y + 50 + (h - 60) / 2
                    self._draw_text_readable(
                        c, x + w / 2, my - 9, text="暂无剪切板历史",
                        font=self.fonts["placeholder_title"], fill=spec.subtext_color, shadow=spec.text_shadow_color,
                    )
                    self._draw_text_readable(
                        c, x + w / 2, my + 11, text="复制文字或文件后自动收纳于此",
                        font=self.fonts["placeholder_body"], fill=spec.muted_color, shadow=spec.text_shadow_color,
                    )
            else:
                rows, view = m["rows"], m["view_rows"]
                row_h = m["row_h"]
                start = max(0, min(self.scroll.get(CLIPBOARD_BOX_KEY, 0), max(0, rows - view)))
                self.scroll[CLIPBOARD_BOX_KEY] = start
                for idx_offset, entry in enumerate(entries[start:start + view]):
                    ry = y + HEADER_H + idx_offset * row_h
                    if ry + row_h > y + h + 2:
                        break
                    rx1, ry1, rx2, ry2 = x + 12, ry + 2, x + w - 14, ry + row_h - 3
                    row_tag = f"clip_item:{entry.id}"
                    self.tag_to_clip_item[row_tag] = entry.id
                    self.clip_item_rects[entry.id] = (rx1, ry1, rx2 - rx1, ry2 - ry1)
                    if glass_photo is not None or use_real_bg:
                        row_fill = ""
                        row_outline = blend(spec.accent_color, spec.pill_outline, 0.45) if entry.pinned else spec.pill_outline
                    else:
                        row_fill = blend(spec.badge_tint, spec.fill_bg, 0.55) if entry.pinned else spec.empty_fill
                        row_outline = blend(spec.accent_color, spec.pill_outline, 0.40) if entry.pinned else spec.pill_outline
                    self._rr(c, rx1, ry1, rx2, ry2, 10, fill=row_fill, outline=row_outline, width=1, tags=(row_tag,))

                    k_char, k_bg, k_fg = self._clip_entry_badge(entry)
                    self._rr(c, rx1 + 7, ry1 + 7, rx1 + 29, ry2 - 7, 6, fill=k_bg, outline="", tags=(row_tag,))
                    c.create_text(rx1 + 18, (ry1 + ry2) / 2, text=k_char, font=self.fonts["tiny"], fill=k_fg, tags=(row_tag,))

                    text_left = rx1 + 35
                    if entry.pinned:
                        self._rr(c, rx1 + 33, ry1 + 7, rx1 + 52, ry2 - 7, 6, fill=spec.accent_color, outline="", tags=(row_tag,))
                        c.create_text(rx1 + 42.5, (ry1 + ry2) / 2, text="顶", font=self.fonts["tiny"], fill="#fff8ea", tags=(row_tag,))
                        text_left = rx1 + 57

                    meta_text = self._clip_entry_meta(entry)
                    meta_w = _tw(self.fonts["tiny"], meta_text) if meta_text else 0.0
                    if meta_text:
                        self._draw_text_readable(
                            c, rx2 - 8, (ry1 + ry2) / 2, text=meta_text, font=self.fonts["tiny"],
                            fill=spec.muted_color, shadow=spec.text_shadow_color, anchor="e", tags=(row_tag,),
                        )

                    max_sum_w = max(40.0, (rx2 - 14 - meta_w) - text_left)
                    summary_raw = entry.preview or entry.text or ""
                    summary = ellipsize(summary_raw, self.fonts["small"], max_sum_w)
                    self._draw_text_readable(
                        c, text_left, (ry1 + ry2) / 2, text=summary, font=self.fonts["small"],
                        fill=spec.text_color, shadow=spec.text_shadow_color, anchor="w", tags=(row_tag,),
                    )

                if rows > view and h >= HEADER_H + 40:
                    track_x = x + w - 8
                    th = max(24.0, (h - HEADER_H - 14) * view / rows)
                    top = y + HEADER_H + (self.scroll.get(CLIPBOARD_BOX_KEY, 0) / max(1, rows - view)) * max(1, h - HEADER_H - 14 - th)
                    self._rr(c, track_x, top, track_x + 4, top + th, 2, fill=spec.scrollbar_color)

        draw_box_border(
            c,
            self._rr,
            x,
            y,
            w,
            h,
            radius,
            spec,
            tags=("bx_" + CLIPBOARD_BOX_KEY, "bx_border_" + CLIPBOARD_BOX_KEY),
            hovered=hovered,
            hot=False,
            scale=SCALE,
        )
        self.panel_rects[CLIPBOARD_BOX_KEY] = (x, y, w, h)
        self._panel_specs[CLIPBOARD_BOX_KEY] = (x, y, w, h, spec, False)
        self._box_hit_rects[CLIPBOARD_BOX_KEY] = {
            "rect": (x, y, w, h),
            "edit_rect": None,
            "clip_clear_rect": (clr_x1, y + 11, clr_x2 - clr_x1, 24),
            "collapse_rects": [
                (chev_cx - 13, y + 8, 26, 30),
                (x + 4, y + 4, max(0, w - 96), HEADER_H - 6),
            ],
        }
        for i in c.find_all()[before:]:
            c.addtag_withtag("bx_" + CLIPBOARD_BOX_KEY, i)

    def _can_use_real_backdrop(self):
        return self._glass_backdrop is not None

    def _panel_backdrop_entry(self, bid, x, y, w, h, spec, *, hovered=False, hot=False):
        return {
            "id": bid,
            "x": float(x) * SCALE,
            "y": float(y) * SCALE,
            "w": float(w) * SCALE,
            "h": float(h) * SCALE,
            "radius": float(spec.corner_radius) * SCALE,
            "opacity_percent": int(getattr(spec, "opacity_percent", 100)),
            "is_liquid_glass": bool(spec.is_liquid_glass),
            "is_inbox": bid == "_inbox",
            "hovered": bool(hovered),
            "hot": bool(hot),
            "fill_rgb": hex_to_rgb(spec.fill_bg, "#eef5fb"),
            "accent_rgb": hex_to_rgb(spec.accent_color, "#2d6a8e"),
            "border_rgb": hex_to_rgb(spec.border_color, "#c8dae8"),
            "badge_rgb": None if bid == "_inbox" else hex_to_rgb(spec.badge_tone, "#4a6585"),
        }

    def _dwm_flush(self):
        """对齐 DWM 桌面合成 VSync 边界，消除多窗口显隐交棒撕裂。"""
        if os.name != "nt" or self._win32_backend is not None:
            return
        fn = self._dwm_flush_fn
        if fn is None:
            try:
                dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
                dwm.DwmFlush.argtypes = []
                dwm.DwmFlush.restype = ctypes.c_long
                fn = dwm.DwmFlush
            except Exception:
                fn = False
            self._dwm_flush_fn = fn
        if fn:
            try:
                fn()
            except Exception:
                pass

    def _collect_visible_backdrop_panels(self, *, exclude_key=None, exclude_hidden=True):
        excluded = exclude_key if exclude_key is not None else (self._box_tilt_hidden_key if exclude_hidden else None)
        panels = [p for p in self._real_backdrop_panels.values() if p.get("id") != excluded]
        moving = self.moving_box
        if moving and moving in self._real_backdrop_panels:
            panels = [p for p in panels if p.get("id") != moving] + [self._real_backdrop_panels[moving]]
        return panels

    def _prepare_glass_backdrop_transition(self, *, exclude_key=None, exclude_hidden=True):
        bd = self._glass_backdrop
        if bd is None:
            return False
        prep = getattr(bd, "prepare_panels", None)
        pres = getattr(bd, "present_prepared", None)
        if not (callable(prep) and callable(pres)):
            return False
        panels = self._collect_visible_backdrop_panels(exclude_key=exclude_key, exclude_hidden=exclude_hidden)
        prep(panels, scale=SCALE)
        return True

    def _sync_glass_backdrop(self, *, sync_z=True, use_prepared=False):
        bd = self._glass_backdrop
        if bd is None:
            return
        if use_prepared and callable(getattr(bd, "present_prepared", None)):
            bd.present_prepared()
            if sync_z and getattr(bd, "visible", False):
                bd.sync_zorder(
                    self._overlay_hwnd,
                    desktop_host=getattr(self._overlay_controller, "desktop_host", 0),
                )
            return
        panels = self._collect_visible_backdrop_panels()
        if not panels:
            bd.hide()
            return
        bd.render(panels, scale=SCALE)
        if sync_z:
            bd.sync_zorder(
                self._overlay_hwnd,
                desktop_host=getattr(self._overlay_controller, "desktop_host", 0),
            )

    def _start_backdrop_pump(self):
        if self._quitting or self._glass_backdrop is None:
            return
        if not callable(getattr(self._glass_backdrop, "drain_events", None)):
            return
        if self._backdrop_pump_after is None:
            self._backdrop_pump_after = self.root.after(16, self._pump_backdrop_events)

    def _pump_backdrop_events(self):
        self._backdrop_pump_after = None
        if self._quitting or self._glass_backdrop is None:
            return
        had_events = False
        try:
            events = self._glass_backdrop.drain_events()
            had_events = bool(events)
            for kind, px, py, delta in events:
                self._on_backdrop_mouse(kind, px, py, delta)
            setter = getattr(self._glass_backdrop, "set_dragging", None)
            if callable(setter):
                setter(self.moving_box is not None)
        except Exception:
            pass
        if not self._quitting:
            delay = 8 if (had_events or self.moving_box is not None) else 16
            self._backdrop_pump_after = self.root.after(delay, self._pump_backdrop_events)

    def _cancel_real_backdrop_timer(self):
        tok = getattr(self, "_real_backdrop_after", None)
        if tok is not None:
            try:
                self.root.after_cancel(tok)
            except Exception:
                pass
            self._real_backdrop_after = None

    def _on_real_backdrop_timer(self):
        self._real_backdrop_after = None
        if self._quitting or self._glass_backdrop is None:
            return
        self._sync_glass_backdrop(sync_z=False)
        self._last_real_backdrop_ts = time.monotonic()

    def _schedule_real_backdrop_sync(self):
        if self._glass_backdrop is None or not self._real_backdrop_panels:
            return
        now = time.monotonic()
        if (now - self._last_real_backdrop_ts) >= 0.016:
            self._cancel_real_backdrop_timer()
            self._sync_glass_backdrop(sync_z=False)
            self._last_real_backdrop_ts = now
            return
        if self._real_backdrop_after is None:
            self._real_backdrop_after = self.root.after(16, self._on_real_backdrop_timer)

    def _on_backdrop_mouse(self, kind, px, py, delta=0):
        if self._quitting:
            return
        sc = max(0.01, float(SCALE))
        ev = SimpleNamespace(
            x=float(px) / sc,
            y=float(py) / sc,
            x_root=self.wx + int(px),
            y_root=self.wy + int(py),
            delta=int(delta),
        )
        if kind == "press":
            self._on_press(ev)
        elif kind == "motion":
            self._on_motion(ev)
        elif kind == "release":
            self._on_release(ev)
        elif kind == "cancel_capture":
            if self.moving_box is not None and self._box_drag_last is not None:
                lx, ly = self._box_drag_last
                self._on_release(SimpleNamespace(x=lx, y=ly, x_root=self.wx + int(lx * sc), y_root=self.wy + int(ly * sc), delta=0))
            else:
                self.box_candidate = None
        elif kind == "wheel":
            self._on_wheel(ev)
        elif kind == "cursor":
            self._on_cursor(ev)
        elif kind == "context":
            self._on_context(ev)
        elif kind == "leave":
            self._clear_all_fan_hover()
            self._on_canvas_leave(from_hit=True)

    def _on_hover_change(self, prev_key, curr_key):
        if self._quitting:
            return
        touched_backdrop = False
        for key in (prev_key, curr_key):
            if not key or key not in self._panel_specs:
                continue
            suppress_repaint = (key == self._box_tilt_hidden_key) or (key == self._suppress_hover_static_repaint_key)
            if key in self._real_backdrop_panels:
                self._real_backdrop_panels[key]["hovered"] = (key == curr_key)
                if not suppress_repaint:
                    touched_backdrop = True
            if suppress_repaint:
                # 倾斜期间或即将切入倾斜态时，绝不提前重绘静态边框，以免切换前闪烁；
                # 记录到脏边框集合，待未进倾斜或退出倾斜恢复 normal 时统一同步。
                self._box_tilt_dirty_border_keys.add(key)
                continue
            if self._box_style() == "fan" and self._get_user_box(key) is not None:
                continue
            x, y, w, h, spec, hot = self._panel_specs[key]
            try:
                self.canvas.delete("bx_border_" + key)
                draw_box_border(
                    self.canvas,
                    self._rr,
                    x,
                    y,
                    w,
                    h,
                    spec.corner_radius,
                    spec,
                    tags=("bx_" + key, "bx_border_" + key),
                    hovered=(key == curr_key),
                    hot=hot,
                    scale=SCALE,
                )
            except Exception:
                pass
        if touched_backdrop:
            self._sync_glass_backdrop(sync_z=False)
        if self._box_tilt.is_tilted() and self._box_tilt.active_key in (prev_key, curr_key):
            self._box_tilt_render_sig = None
            self._sync_box_tilt_visual()

    def render_all(self):
        if self._quitting:
            return
        self._reset_box_tilt(keep_hit_if_captured=(self.moving_box is not None or self.drag_item is not None))
        self._box_tilt_dirty_border_keys.clear()
        self._box_snapshot_epoch += 1
        self._box_snapshot_cache.clear()
        c = self.canvas
        c.delete("all")
        self._wallpaper_renderer.unpin_all()
        self._glass_renderer.unpin_all()
        self._cancel_box_we_anim()
        self._cancel_real_backdrop_timer()
        self._cancel_style_anim_timer()
        self._we_box_canvas_items = {}
        self._wheel_canvas_items = {}
        self._fan_canvas_items = {}
        self._style_photos.clear()
        self._style_click_candidate = None
        self._real_backdrop_panels = {}
        self._box_hit_rects = {}
        self.tag_to_item = {}
        self.tag_to_clip_item = {}
        self.tile_rects = {}
        self.clip_item_rects = {}
        self.panel_rects = {}
        self._panel_specs = {}
        self.max_rows = max(3, (self.H - 80) // TILE_H)
        self._ensure_layout()
        free_bg = self._theme_palette()["card"]
        for item_id, val in list(self.core.state.get("free", {}).items()):
            item = self.core.by_id.get(item_id)
            if item is None:
                continue
            fx = round(float(val[0]) * (self.W - TILE_W))
            fy = round(float(val[1]) * (self.H - TILE_H))
            fx = min(max(0, fx), self.W - int(TILE_W))
            fy = min(max(0, fy), self.H - TILE_H)
            self.tile_rects[item_id] = (fx, fy, TILE_W, TILE_H)
            self._draw_tile(c, item, fx, fy, TILE_W, TILE_H, free_bg, LINE2)
        for box in self.core.state["boxes"]:
            self._draw_box(c, box, self._box_metrics(box, self._box_width(box)))
        self._draw_inbox(c)
        if self._is_clipboard_box_visible():
            self._draw_clipboard_box(c)
        self._sync_glass_backdrop(sync_z=True)
        self._position_toast()
        self._schedule_box_we_anim()
        if self._box_flow_glow is not None:
            self._box_flow_glow.notify_layout_changed(immediate=True)
            self._box_flow_glow.sync_settings()

    # ---------- 收纳盒 3D 下沉控制 ----------

    def _can_activate_box_tilt(self, hovered_key=None):
        if hovered_key is not None and self._is_expanded_fan_box(hovered_key):
            return False
        return (
            not self._quitting
            and self._motion_animator.hover_enabled
            and self.moving_box is None
            and self.drag_item is None
            and not self._motion_animator.is_animating()
        )

    def _cancel_box_tilt_timer(self):
        tok = getattr(self, "_box_tilt_after", None)
        if tok is not None:
            try:
                self.root.after_cancel(tok)
            except Exception:
                pass
            self._box_tilt_after = None

    def _flush_canvas_paint(self):
        """立即冲洗 Canvas 脏区并同步触发 Win32 WM_PAINT，避免隐藏/恢复静态盒延迟导致重影。"""
        if self._quitting:
            return
        try:
            self.canvas.update_idletasks()
        except Exception:
            pass
        if os.name == "nt" and self._win32_backend is None:
            try:
                canvas_hwnd = int(self.canvas.winfo_id() or 0)
            except Exception:
                canvas_hwnd = 0
            if canvas_hwnd:
                try:
                    user32.UpdateWindow(wintypes.HWND(canvas_hwnd))
                except Exception:
                    pass
            if self._overlay_hwnd:
                try:
                    # RDW_UPDATENOW(0x0100) | RDW_ALLCHILDREN(0x0080) 确保递归刷净 Tk 子窗口
                    user32.RedrawWindow(wintypes.HWND(self._overlay_hwnd), None, None, 0x0100 | 0x0080)
                except Exception:
                    pass

    def _restore_tilted_static_box(self, key, *, flush=True, use_prepared_backdrop=False):
        """恢复之前隐藏的静态收纳盒，并在需要时补齐倾斜期间延后的静态边框。"""
        if key == self._box_tilt_hidden_key:
            self._box_tilt_hidden_key = None
        if key in self._box_tilt_dirty_border_keys:
            self._box_tilt_dirty_border_keys.discard(key)
            if key in self._panel_specs:
                x, y, w, h, spec, hot = self._panel_specs[key]
                hovered_now = (key == self._motion_animator.hovered_key)
                try:
                    self.canvas.delete("bx_border_" + key)
                    draw_box_border(
                        self.canvas,
                        self._rr,
                        x,
                        y,
                        w,
                        h,
                        spec.corner_radius,
                        spec,
                        tags=("bx_" + key, "bx_border_" + key),
                        hovered=hovered_now,
                        hot=hot,
                        scale=SCALE,
                    )
                except Exception:
                    pass
        try:
            self.canvas.itemconfigure("bx_" + key, state="normal")
        except Exception:
            pass
        if key in self._real_backdrop_panels:
            self._sync_glass_backdrop(sync_z=False, use_prepared=use_prepared_backdrop)
        if flush:
            self._flush_canvas_paint()

    def _reset_box_tilt(self, *, keep_hit_if_captured=False):
        self._cancel_box_tilt_timer()
        self._box_tilt.reset()
        self._box_tilt_render_sig = None
        old_k = self._box_tilt_hidden_key
        if old_k is not None:
            self._restore_tilted_static_box(old_k, flush=True)
        if self._box_tilt_surface is not None:
            try:
                self._box_tilt_surface.hide(keep_hit_if_captured=keep_hit_if_captured)
            except Exception:
                pass
        if old_k is not None and self._box_flow_glow is not None and self._box_flow_glow.is_enabled():
            self._box_flow_glow.notify_layout_changed(immediate=True)

    def _map_tilted_point(self, x, y):
        """若当前有活跃倾斜盒且 (x, y) 落在其透视区域内，逆映射回未倾斜逻辑坐标 (lx, ly, bid)。"""
        if not self._box_tilt.is_tilted():
            return x, y, None
        bid = self._box_tilt.active_key
        if not bid or bid not in self.panel_rects:
            return x, y, None
        bx, by, bw, bh = self.panel_rects[bid]
        lx, ly = apply_homography(self._box_tilt.inv_coeffs, float(x) - bx, float(y) - by)
        if -2.0 <= lx <= bw + 2.0 and -2.0 <= ly <= bh + 2.0:
            return bx + lx, by + ly, bid
        return x, y, None

    @staticmethod
    def _rect_contains(rect, x, y, pad=1.0):
        if rect is None:
            return False
        rx, ry, rw, rh = rect
        return (rx - pad) <= x <= (rx + rw + pad) and (ry - pad) <= y <= (ry + rh + pad)

    def _hit_box_tags(self, bid, lx, ly):
        """当静态盒隐藏期间无法通过 Canvas find_overlapping 获取 tag 时，按盒内热区生成对应虚拟 tag。"""
        info = self._box_hit_rects.get(bid)
        box_rect = info["rect"] if info is not None else self.panel_rects.get(bid)
        if not self._rect_contains(box_rect, lx, ly, pad=2.0):
            return ()

        for iid, rect in self.tile_rects.items():
            cx = rect[0] + rect[2] * 0.5
            cy = rect[1] + rect[3] * 0.5
            if self._rect_contains(box_rect, cx, cy, pad=2.0) and self._rect_contains(rect, lx, ly, pad=1.0):
                tag = "it_" + hashlib.md5(iid.encode("utf-8")).hexdigest()[:12]
                return (tag,)

        if bid == CLIPBOARD_BOX_KEY and info is not None:
            if self._rect_contains(info.get("clip_clear_rect"), lx, ly, pad=1.0):
                return ("clip_clear",)
            for eid, rect in self.clip_item_rects.items():
                if self._rect_contains(rect, lx, ly, pad=1.0):
                    return (f"clip_item:{eid}",)

        if info is not None:
            if self._rect_contains(info.get("edit_rect"), lx, ly, pad=1.0):
                return (f"edit:{bid}",)
            for crect in info.get("collapse_rects") or ():
                if self._rect_contains(crect, lx, ly, pad=1.0):
                    return (f"collapse:{bid}",)

        return ("bx_" + bid,)

    def _sync_box_tilt_visual(self):
        want_key = self._box_tilt.active_key if self._box_tilt.is_tilted() else None
        old_k = self._box_tilt_hidden_key
        if want_key is None:
            if old_k is not None:
                prepared_bd = (
                    (old_k in self._real_backdrop_panels)
                    and self._prepare_glass_backdrop_transition(exclude_hidden=False)
                )
                self._dwm_flush()
                self._restore_tilted_static_box(old_k, flush=True, use_prepared_backdrop=prepared_bd)
            self._box_tilt_render_sig = None
            if self._box_tilt_surface is not None:
                self._box_tilt_surface.hide(
                    keep_hit_if_captured=(self.moving_box is not None or self.drag_item is not None)
                )
            if old_k is not None and self._box_flow_glow is not None and self._box_flow_glow.is_enabled():
                self._box_flow_glow.notify_layout_changed(immediate=True)
            return

        if old_k is not None and old_k != want_key:
            self._restore_tilted_static_box(old_k, flush=False)

        rect = self.panel_rects.get(want_key)
        if rect is None or self._box_tilt_surface is None:
            self._reset_box_tilt()
            return

        hovered = want_key == self._motion_animator.hovered_key
        hot = self.drag_item is not None and self.drop_target == want_key
        ptr = self._box_tilt.pointer_local
        ptr_sig = (round(ptr[0], 1), round(ptr[1], 1)) if ptr is not None else None
        we_idx = 0
        if self._box_we_player is not None and getattr(self._box_we_player, "has_frames", False):
            we_idx = int(getattr(self._box_we_player, "current_index", 0))
        sig = (
            want_key,
            round(self._box_tilt.cur_rx, 2),
            round(self._box_tilt.cur_ry, 2),
            ptr_sig,
            hovered,
            hot,
            self._box_snapshot_epoch,
            we_idx,
        )
        if (
            self._box_tilt_hidden_key == want_key
            and sig == self._box_tilt_render_sig
            and getattr(self._box_tilt_surface, "visible", False)
        ):
            return

        # 1. 静态盒尚在屏幕时先完成离屏快照、3D 变形和 DIB 拷贝（零空白帧）
        snap = render_box_snapshot_rgba(
            self,
            want_key,
            scale=SCALE,
            hovered=hovered,
            hot=hot,
            cache=self._box_snapshot_cache,
        )
        if snap is None:
            self._reset_box_tilt()
            return

        pad_px = max(12, int(round(BOX_TILT_PAD_PX * SCALE)))
        ptr_phys = (ptr[0] * SCALE, ptr[1] * SCALE) if ptr is not None else None
        warped, _ = warp_box_snapshot_3d(
            snap,
            self._box_tilt.cur_rx,
            self._box_tilt.cur_ry,
            pad=pad_px,
            pointer_local=ptr_phys,
            scale=SCALE,
        )
        bx, by, _bw, _bh = rect
        sx = self.wx + int(round(bx * SCALE)) - pad_px
        sy = self.wy + int(round(by * SCALE)) - pad_px
        base_rect_local = (pad_px, pad_px, pad_px + snap.width, pad_px + snap.height)
        prep_tilt = getattr(self._box_tilt_surface, "prepare_frame", None)
        if callable(prep_tilt):
            try:
                prep_tilt(sx, sy, warped, base_rect_local=base_rect_local)
            except TypeError:
                prep_tilt(sx, sy, warped)

        # 2. VSync 对齐并亚毫秒交棒：先抹净静态原盒再立刻提交预备好的 3D 浮层
        ceilings = self._non_desktop_ceiling_hwnds()
        if self._box_tilt_hidden_key != want_key:
            if ceilings:
                try:
                    ensure_overlay_visible(
                        self._overlay_controller,
                        raise_to_top=False,
                        anchor_below_hwnd=0,
                        desktop_sub_hwnds=self._desktop_sub_hwnds(),
                    )
                except Exception:
                    pass
            prepared_bd = (
                (want_key in self._real_backdrop_panels)
                and self._prepare_glass_backdrop_transition(exclude_key=want_key)
            )
            self._dwm_flush()
            self._box_tilt_hidden_key = want_key
            try:
                self.canvas.itemconfigure("bx_" + want_key, state="hidden")
            except Exception:
                pass
            if want_key in self._real_backdrop_panels:
                self._sync_glass_backdrop(sync_z=False, use_prepared=prepared_bd)
            # 先强制把静态原盒从主画布擦除上屏，再展示 3D 倾斜层，根除双影叠加
            self._flush_canvas_paint()

        try:
            self._box_tilt_surface.render(
                sx,
                sy,
                warped,
                overlay_hwnd=self._overlay_hwnd or 0,
                desktop_host=getattr(self._overlay_controller, "desktop_host", 0),
                ceiling_hwnds=ceilings,
                base_rect_local=base_rect_local,
            )
        except TypeError:
            try:
                self._box_tilt_surface.render(
                    sx,
                    sy,
                    warped,
                    overlay_hwnd=self._overlay_hwnd or 0,
                    desktop_host=getattr(self._overlay_controller, "desktop_host", 0),
                    ceiling_hwnds=ceilings,
                )
            except TypeError:
                self._box_tilt_surface.render(
                    sx,
                    sy,
                    warped,
                    overlay_hwnd=self._overlay_hwnd or 0,
                    desktop_host=getattr(self._overlay_controller, "desktop_host", 0),
                )
        self._box_tilt_render_sig = sig
        if self._box_flow_glow is not None and self._box_flow_glow.is_enabled():
            self._box_flow_glow.notify_layout_changed(immediate=True)

    def _pump_tilt_events(self):
        surf = self._box_tilt_surface
        if surf is None or not callable(getattr(surf, "drain_events", None)):
            return
        events = surf.drain_events()
        if not events:
            return
        sc = max(0.01, float(SCALE))
        for kind, sx, sy, delta in events:
            if kind == "leave":
                self._on_canvas_leave(from_hit=True)
                continue
            ev = SimpleNamespace(
                x=float(sx - self.wx) / sc,
                y=float(sy - self.wy) / sc,
                x_root=int(sx),
                y_root=int(sy),
                delta=int(delta),
            )
            if kind == "cursor":
                self._on_cursor(ev)
            elif kind == "press":
                self._on_press(ev)
            elif kind == "motion":
                self._on_motion(ev)
            elif kind == "release":
                self._on_release(ev)
            elif kind == "context":
                self._reset_box_tilt()
                self._on_context(ev)
            elif kind == "wheel":
                self._on_wheel(ev)
            elif kind == "cancel_capture":
                if self.moving_box is not None and self._box_drag_last is not None:
                    lx, ly = self._box_drag_last
                    self._on_release(SimpleNamespace(x=lx, y=ly, x_root=self.wx + int(lx * sc), y_root=self.wy + int(ly * sc), delta=0))
                else:
                    self.box_candidate = None

    def _step_box_tilt(self, dt=0.016):
        self._box_tilt.step(dt)
        self._sync_box_tilt_visual()
        self._box_tilt_last_ts = time.monotonic()

    def _ensure_box_tilt_timer(self):
        if self._quitting or self._box_tilt_after is not None:
            return
        if self._box_tilt.active_key is None and not (
            self._box_tilt_surface is not None and getattr(self._box_tilt_surface, "is_captured", False)
        ):
            return
        self._box_tilt_after = self.root.after(16, self._box_tilt_tick)

    def _box_tilt_tick(self):
        self._box_tilt_after = None
        if self._quitting:
            return
        self._pump_tilt_events()
        keep_cap = self.moving_box is not None or self.drag_item is not None
        if not self._can_activate_box_tilt():
            self._reset_box_tilt(keep_hit_if_captured=keep_cap)
            if self._box_tilt_surface is not None and getattr(self._box_tilt_surface, "is_captured", False):
                self._box_tilt_after = self.root.after(16, self._box_tilt_tick)
            return
        now = time.monotonic()
        dt = min(0.05, max(0.004, now - self._box_tilt_last_ts)) if self._box_tilt_last_ts > 0.0 else 0.016
        self._box_tilt_last_ts = now
        animating = self._box_tilt.step(dt)
        self._sync_box_tilt_visual()
        if animating or self._box_tilt.is_tilted() or (
            self._box_tilt_surface is not None and getattr(self._box_tilt_surface, "is_captured", False)
        ):
            self._box_tilt_after = self.root.after(16, self._box_tilt_tick)

    def _drive_box_tilt(self, mx, my, hovered_key):
        if hovered_key is not None and self._is_expanded_fan_box(hovered_key):
            if self._box_tilt.is_tilted():
                self._reset_box_tilt()
            else:
                self._box_tilt.set_hover(None, None)
            return
        if not self._can_activate_box_tilt(hovered_key):
            if self._box_tilt.is_tilted():
                self._reset_box_tilt()
            return
        if self.box_candidate is not None or self.drag_candidate is not None or self._clip_click_candidate is not None or self._style_click_candidate is not None:
            return
        if hovered_key is not None and hovered_key in self.panel_rects:
            self._box_tilt.set_hover(hovered_key, self.panel_rects[hovered_key], mx, my)
        else:
            self._box_tilt.set_hover(None, None)
        if self._box_tilt.active_key is not None:
            now = time.monotonic()
            if self._box_tilt_last_ts <= 0.0:
                self._box_tilt_last_ts = now - 0.016
            if (now - self._box_tilt_last_ts) >= 0.014:
                dt = min(0.05, max(0.004, now - self._box_tilt_last_ts))
                self._step_box_tilt(dt)
            self._ensure_box_tilt_timer()

    def _on_canvas_leave(self, event=None, *, from_hit=False):
        if self._quitting:
            return
        if self._box_tilt_surface is not None and getattr(self._box_tilt_surface, "is_captured", False):
            return
        if not from_hit and event is not None and self._box_tilt_hidden_key is not None:
            hidden_rect = self.panel_rects.get(self._box_tilt_hidden_key)
            sc = max(0.01, float(SCALE))
            xr = getattr(event, "x_root", None)
            yr = getattr(event, "y_root", None)
            if hidden_rect is not None and xr is not None and yr is not None:
                lx = (float(xr) - float(self.wx)) / sc
                ly = (float(yr) - float(self.wy)) / sc
                if self._rect_contains(hidden_rect, lx, ly, pad=12.0):
                    return
                surf_rect = getattr(self._box_tilt_surface, "rect", None)
                if surf_rect and surf_rect[2] > 0 and surf_rect[3] > 0:
                    sx0, sy0, sw0, sh0 = surf_rect
                    if sx0 <= float(xr) <= sx0 + sw0 and sy0 <= float(yr) <= sy0 + sh0:
                        return
        elif from_hit and os.name == "nt" and self._win32_backend is None and self._box_tilt_hidden_key is not None:
            hidden_rect = self.panel_rects.get(self._box_tilt_hidden_key)
            if hidden_rect is not None:
                pt = wintypes.POINT()
                if user32.GetCursorPos(ctypes.byref(pt)):
                    sc = max(0.01, float(SCALE))
                    lx = (float(pt.x) - float(self.wx)) / sc
                    ly = (float(pt.y) - float(self.wy)) / sc
                    if self._rect_contains(hidden_rect, lx, ly, pad=0.0):
                        desktop_hwnds = {
                            int(h)
                            for h in (
                                self._overlay_hwnd,
                                getattr(self._box_tilt_surface, "hwnd", 0),
                                getattr(self._box_tilt_surface, "hit_hwnd", 0),
                                getattr(self._glass_backdrop, "hwnd", 0),
                                getattr(getattr(self._box_flow_glow, "surface", None), "hwnd", 0),
                                getattr(getattr(getattr(self, "ripple_plugin", None), "surface", None), "hwnd", 0),
                                getattr(self._overlay_controller, "desktop_host", 0),
                            )
                            if h
                        }
                        w_pt = user32.WindowFromPoint(wintypes.POINT(pt.x, pt.y))
                        root_w = int((user32.GetAncestor(w_pt, 2) if w_pt else 0) or w_pt or 0)
                        if root_w in desktop_hwnds:
                            return
        self._box_tilt.set_hover(None, None)
        self._clear_all_fan_hover()
        self._motion_animator.set_hovered(None, on_change=self._on_hover_change)
        if self._box_tilt.active_key is not None:
            self._ensure_box_tilt_timer()

    # ---------- 鼠标 ----------

    def _on_cursor(self, e):
        if self.drag_item is not None or self.moving_box is not None:
            return
        lx, ly, tilted_bid = self._map_tilted_point(e.x, e.y)
        if tilted_bid is not None:
            px, py = lx, ly
            tags = self._hit_box_tags(tilted_bid, px, py)
            hovered_key = tilted_bid
        else:
            px, py = e.x, e.y
            tags = self._tags_at(px, py)
            hovered_key = self._target_at(px, py)
        over_item = any(t in self.tag_to_item for t in tags)
        over_edit = any(t.startswith("edit:") for t in tags)
        over_clip = ("clip_clear" in tags) or any(t.startswith("clip_item:") for t in tags)

        style = self._box_style()
        hovered_user_box = self._get_user_box(hovered_key)
        if style == "fan":
            if hovered_user_box is not None and not hovered_user_box.get("collapsed") and hovered_key in self.panel_rects:
                bx, by, _bw, _bh = self.panel_rects[hovered_key]
                fhit = fan_hit_test(px - bx, py - by, collapsed=False)
                fst = self._get_fan_state(hovered_key)
                self._clear_all_fan_hover(active_bid=hovered_key)
                if fhit is not None:
                    if fst.set_hover_leaf(fhit["leaf_idx"]):
                        self._ensure_style_anim_timer()
                    if fhit["zone"] == "leaf_icon":
                        items = [self.core.by_id[i] for i in hovered_user_box["items"] if i in self.core.by_id]
                        vis = fst.visible_indices(len(items))
                        if 0 <= fhit["leaf_idx"] < len(vis) and vis[fhit["leaf_idx"]] is not None:
                            over_item = True
                else:
                    if fst.set_hover_leaf(-1):
                        self._ensure_style_anim_timer()
            else:
                self._clear_all_fan_hover()
                if hovered_user_box is not None and hovered_user_box.get("collapsed"):
                    over_item = True
        else:
            self._clear_all_fan_hover()
            if style == "wheel" and hovered_user_box is not None and not hovered_user_box.get("collapsed") and hovered_key in self.panel_rects and not over_edit:
                bx, by, bw, bh = self.panel_rects[hovered_key]
                items = [self.core.by_id[i] for i in hovered_user_box["items"] if i in self.core.by_id]
                wst = self._get_wheel_state(hovered_key, len(items))
                whit = wheel_hit_test(px - bx, py - by, wst.cur_pos, len(items), w=bw, h=bh)
                if whit is not None and whit["zone"] in ("slot", "tick"):
                    over_item = True

        will_tilt_enter = (
            hovered_key is not None
            and hovered_key != self._box_tilt_hidden_key
            and hovered_key in self.panel_rects
            and self._can_activate_box_tilt(hovered_key)
            and self._box_tilt_surface is not None
            and self.box_candidate is None
            and self.drag_candidate is None
            and self._clip_click_candidate is None
            and self._style_click_candidate is None
        )
        self._suppress_hover_static_repaint_key = hovered_key if will_tilt_enter else None
        try:
            self._motion_animator.set_hovered(hovered_key, on_change=self._on_hover_change)
        finally:
            self._suppress_hover_static_repaint_key = None
        over_box = self.moving_box is None and hovered_key is not None
        want = "hand2" if (over_item or over_edit or over_clip) else ("fleur" if over_box else "")
        try:
            if self.canvas.cget("cursor") != want:
                self.canvas.configure(cursor=want)
        except Exception:
            pass
        if self._box_tilt_surface is not None:
            self._box_tilt_surface.set_cursor_kind(want)
        self._drive_box_tilt(e.x, e.y, hovered_key)
        if will_tilt_enter and self._box_tilt_hidden_key != hovered_key and hovered_key in self._box_tilt_dirty_border_keys:
            self._box_tilt_dirty_border_keys.discard(hovered_key)
            if hovered_key in self._panel_specs and not (style == "fan" and hovered_user_box is not None):
                x, y, w, h, spec, hot = self._panel_specs[hovered_key]
                try:
                    self.canvas.delete("bx_border_" + hovered_key)
                    draw_box_border(
                        self.canvas,
                        self._rr,
                        x,
                        y,
                        w,
                        h,
                        spec.corner_radius,
                        spec,
                        tags=("bx_" + hovered_key, "bx_border_" + hovered_key),
                        hovered=(hovered_key == self._motion_animator.hovered_key),
                        hot=hot,
                        scale=SCALE,
                    )
                except Exception:
                    pass
            if hovered_key in self._real_backdrop_panels:
                self._sync_glass_backdrop(sync_z=False)

    def _tile_at(self, x, y):
        for iid, (tx, ty, tw, th) in self.tile_rects.items():
            if tx <= x <= tx + tw and ty <= y <= ty + th:
                return iid
        return None

    def _clip_item_at(self, x, y):
        for eid, (rx, ry, rw, rh) in self.clip_item_rects.items():
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                return eid
        return None

    def _on_press(self, e):
        lx, ly, tilted_bid = self._map_tilted_point(e.x, e.y)
        if tilted_bid is not None:
            px, py = lx, ly
            tags = self._hit_box_tags(tilted_bid, px, py)
            target_key = tilted_bid
        else:
            px, py = e.x, e.y
            tags = self._tags_at(px, py)
            target_key = self._target_at(px, py)

        item_id = None
        for t in tags:
            if t in self.tag_to_item:
                item_id = self.tag_to_item[t]
                break
        if item_id is None:
            item_id = self._tile_at(px, py)
        if item_id is not None:
            now = time.monotonic()
            last_id, last_t, last_x, last_y = self._last_click
            if last_id == item_id and (now - last_t) < 0.45 and abs(px - last_x) < 7 and abs(py - last_y) < 7:
                self._last_click = (None, 0.0, 0, 0)
                self.drag_candidate = None
                self._reset_box_tilt()
                self.open_item(item_id)
                return
            self._last_click = (item_id, now, px, py)
            rx, ry, rw, rh = self.tile_rects.get(item_id, (px - TILE_W / 2, py - TILE_H / 2, TILE_W, TILE_H))
            self.drag_candidate = (item_id, e.x, e.y, px - rx, py - ry)
            return
        if "clip_clear" in tags:
            self._clip_click_candidate = ("clear", None, e.x, e.y)
            return
        clip_id = None
        for t in tags:
            if t.startswith("clip_item:"):
                clip_id = t.split(":", 1)[1]
                break
        if clip_id is None:
            clip_id = self._clip_item_at(px, py)
        if clip_id is not None:
            self._clip_click_candidate = ("item", clip_id, e.x, e.y)
            return
        if not tags and target_key is None:
            return
        for t in tags:
            if t.startswith("edit:"):
                bid = t.split(":", 1)[1]
                box = next((b for b in self.core.state["boxes"] if b["id"] == bid), None)
                if box is not None:
                    self._reset_box_tilt()
                    self.open_box_dialog(box)
                return
        for t in tags:
            if t.startswith("collapse:"):
                bid = t.split(":", 1)[1]
                self._motion_animator.cancel_slide(bid)
                self.box_candidate = (bid, e.x, e.y, True)
                return
        key = target_key
        user_box = self._get_user_box(key)
        style = self._box_style()
        if user_box is not None and style == "wheel" and not user_box.get("collapsed") and key in self.panel_rects:
            bx, by, bw, bh = self.panel_rects[key]
            items = [self.core.by_id[i] for i in user_box["items"] if i in self.core.by_id]
            wst = self._get_wheel_state(key, len(items))
            whit = wheel_hit_test(px - bx, py - by, wst.cur_pos, len(items), w=bw, h=bh)
            if whit is not None:
                if whit["zone"] == "tick" and 0 <= whit["index"] < len(items):
                    self._style_click_candidate = ("wheel_tick", key, None, whit["index"], False, e.x, e.y)
                    return
                if whit["zone"] == "slot" and 0 <= whit["index"] < len(items):
                    item_obj = items[whit["index"]]
                    self._style_click_candidate = ("wheel_slot", key, item_obj.id, whit["index"], bool(whit["is_center"]), e.x, e.y)
                    self.drag_candidate = (item_obj.id, e.x, e.y, 24.0, 24.0)
                    return
        elif user_box is not None and style == "fan" and key in self.panel_rects:
            bx, by, _bw, _bh = self.panel_rects[key]
            fhit = fan_hit_test(px - bx, py - by, collapsed=bool(user_box.get("collapsed")))
            if fhit is None:
                return
            if fhit["zone"] == "collapsed":
                self._motion_animator.cancel_slide(key)
                self._style_click_candidate = ("fan_collapsed", key, None, -1, False, e.x, e.y)
                self.box_candidate = (key, e.x, e.y, False)
                return
            if fhit["zone"] == "leaf_icon":
                items = [self.core.by_id[i] for i in user_box["items"] if i in self.core.by_id]
                fst = self._get_fan_state(key)
                vis = fst.visible_indices(len(items))
                lidx = fhit["leaf_idx"]
                it_idx = vis[lidx] if 0 <= lidx < len(vis) else None
                if it_idx is not None:
                    item_obj = items[it_idx]
                    self._style_click_candidate = ("fan_leaf", key, item_obj.id, lidx, True, e.x, e.y)
                    self.drag_candidate = (item_obj.id, e.x, e.y, 24.0, 24.0)
                    return
        # 点在盒子的留白、边框等无标签区域也能拖：否则只有标题栏窄条可抓，手感很差。
        if key is not None:
            self._motion_animator.cancel_slide(key)
            rect = self.panel_rects[key]
            in_header = (style != "fan") and (py <= rect[1] + HEADER_H)
            self.box_candidate = (key, e.x, e.y, in_header)

    def _cancel_box_drag_timers(self):
        tok = getattr(self, "_box_drag_glass_after", None)
        if tok is not None:
            try:
                self.root.after_cancel(tok)
            except Exception:
                pass
            self._box_drag_glass_after = None

    def _capture_box_glass_ctx(self, bid):
        if bid in self._real_backdrop_panels:
            return None
        if self.settings.get("appearance", {}).get("box_color", {}).get("preset") != "liquid_glass":
            return None
        rect = self.panel_rects.get(bid)
        if rect is None:
            return None
        glass_items = self.canvas.find_withtag("bx_glass_" + bid)
        if not glass_items:
            return None
        spec_info = self._panel_specs.get(bid)
        spec = spec_info[4] if spec_info is not None else None
        is_inbox = bid == "_inbox"
        rad = spec.corner_radius if spec is not None else self._corner_radius()
        dark_ink = (spec.text_color == "#1b2430") if spec is not None else False
        return {
            "bid": bid,
            "item_id": glass_items[0],
            "w": rect[2],
            "h": rect[3],
            "radius": rad,
            "is_inbox": is_inbox,
            "dark_ink": dark_ink,
            "screen_size": self._glass_screen_size(),
            "wp_override": self._glass_wallpaper_override(),
        }

    def _refresh_drag_glass_now(self, bid, nx, ny, ctx=None):
        eff_ctx = ctx if ctx is not None else self._box_drag_glass_ctx
        if eff_ctx is None:
            return False
        photo = self._glass_renderer.render_fast(
            self.wx + int(round(nx * SCALE)),
            self.wy + int(round(ny * SCALE)),
            eff_ctx["w"],
            eff_ctx["h"],
            scale=SCALE,
            radius=eff_ctx["radius"],
            screen_size=eff_ctx["screen_size"],
            dark_ink=eff_ctx["dark_ink"],
            wallpaper_path_override=eff_ctx["wp_override"],
            is_inbox=eff_ctx["is_inbox"],
            master=self.canvas,
        )
        if photo is None:
            return False
        self._drag_glass_photo = photo
        try:
            self.canvas.itemconfigure(eff_ctx["item_id"], image=photo)
        except Exception:
            return False
        return True

    def _on_drag_glass_timer(self):
        self._box_drag_glass_after = None
        if self._quitting or self.moving_box is None:
            return
        bid = self.moving_box
        rect = self.panel_rects.get(bid)
        if rect is None or self._box_drag_glass_ctx is None:
            return
        if self._refresh_drag_glass_now(bid, rect[0], rect[1]):
            self._last_glass_drag_ts = time.monotonic()

    def _schedule_drag_glass_refresh(self):
        if self._box_drag_glass_ctx is None:
            return
        now = time.monotonic()
        if (now - self._last_glass_drag_ts) >= 0.016:
            self._cancel_box_drag_timers()
            bid = self.moving_box
            rect = self.panel_rects.get(bid) if bid is not None else None
            if rect is not None and self._refresh_drag_glass_now(bid, rect[0], rect[1]):
                self._last_glass_drag_ts = now
            return
        if self._box_drag_glass_after is None:
            self._box_drag_glass_after = self.root.after(16, self._on_drag_glass_timer)

    def _on_motion(self, e):
        if self._clip_click_candidate is not None:
            _kind, _eid, sx, sy = self._clip_click_candidate
            if abs(e.x - sx) > 6 or abs(e.y - sy) > 6:
                self._clip_click_candidate = None
            return
        if self._style_click_candidate is not None:
            sx, sy = self._style_click_candidate[5], self._style_click_candidate[6]
            if abs(e.x - sx) > 5 or abs(e.y - sy) > 5:
                self._style_click_candidate = None
        if self.box_candidate is not None:
            bid, sx, sy = self.box_candidate[0], self.box_candidate[1], self.box_candidate[2]
            if self.moving_box is None and (abs(e.x - sx) > 3 or abs(e.y - sy) > 3):
                self._style_click_candidate = None
                self._motion_animator.cancel_slide(bid)
                self._cancel_box_drag_timers()
                self.moving_box = bid
                self._reset_box_tilt(keep_hit_if_captured=True)
                self._box_drag_last = (sx, sy)
                if bid in self.panel_rects:
                    bx0, by0 = self.panel_rects[bid][0], self.panel_rects[bid][1]
                    self._box_drag_origin = (bx0, by0)
                    self._box_drag_grab = (sx - bx0, sy - by0)
                    self._box_drag_drawn_pos = (bx0, by0)
                else:
                    self._box_drag_origin = None
                    self._box_drag_grab = None
                    self._box_drag_drawn_pos = None
                self._box_drag_glass_ctx = self._capture_box_glass_ctx(bid)
                self._last_glass_drag_ts = 0.0
                self.box_candidate = None
                self.hide_toast()
                try:
                    self.canvas.configure(cursor="fleur")
                except Exception:
                    pass
        # 长按拖动状态独立于首次候选：之后每一次 B1-Motion 都要继续搬运，
        # 使用绝对抓握偏移对齐位置消除增量漂移；液态玻璃刷图节流合并至极速通道。
        if self.moving_box is not None:
            bid = self.moving_box
            if bid in self.panel_rects:
                x, y, w, h = self.panel_rects[bid]
                if self._box_drag_grab is not None and self._box_drag_drawn_pos is not None:
                    nx = e.x - self._box_drag_grab[0]
                    ny = e.y - self._box_drag_grab[1]
                    dx = nx - self._box_drag_drawn_pos[0]
                    dy = ny - self._box_drag_drawn_pos[1]
                elif self._box_drag_last is not None:
                    dx = e.x - self._box_drag_last[0]
                    dy = e.y - self._box_drag_last[1]
                    nx, ny = x + dx, y + dy
                else:
                    dx = dy = 0.0
                    nx, ny = x, y
                self._box_drag_last = (e.x, e.y)
                if dx or dy:
                    self.canvas.move("bx_" + bid, dx, dy)
                    self._box_drag_drawn_pos = (nx, ny)
                    self.panel_rects[bid] = (nx, ny, w, h)
                    if bid in self._real_backdrop_panels:
                        self._real_backdrop_panels[bid]["x"] = float(nx) * SCALE
                        self._real_backdrop_panels[bid]["y"] = float(ny) * SCALE
                        self._schedule_real_backdrop_sync()
                    else:
                        self._schedule_drag_glass_refresh()
                    if self._box_flow_glow is not None and self._box_flow_glow.is_enabled():
                        now_f = time.monotonic()
                        if (now_f - self._last_flow_drag_ts) >= 0.032:
                            self._last_flow_drag_ts = now_f
                            self._box_flow_glow.notify_layout_changed(immediate=True)
                        else:
                            self._box_flow_glow.notify_layout_changed(immediate=False)
            return
        if self.drag_candidate is not None and self.drag_item is None:
            iid, sx, sy, ox, oy = self.drag_candidate
            if abs(e.x - sx) > 5 or abs(e.y - sy) > 5:
                self._style_click_candidate = None
                self.drag_item = iid
                self.drag_offset = (ox, oy)
                self.drag_candidate = None
                self._last_click = (None, 0.0, 0, 0)
                self._reset_box_tilt(keep_hit_if_captured=True)
                self._make_ghost(iid, e.x, e.y)
                self._set_drop_target(self._target_at(e.x, e.y, pad=6.0))
                return
        if self.drag_item is not None:
            self._move_ghost(e.x, e.y)
            self._set_drop_target(self._target_at(e.x, e.y, pad=6.0))

    def _make_ghost(self, item_id, x, y):
        it = self.core.by_id.get(item_id)
        if it is None:
            return
        g = tk.Toplevel(self.root)
        g.overrideredirect(True)
        g.attributes("-topmost", True)
        g.configure(bg=DARK)
        label = ellipsize(it.title, self.fonts["btn_small"], 190)
        tw = _tw(self.fonts["btn_small"], label)
        gw, gh = int(tw + 32), 34
        cv = ScaledCanvas(g, width=int(round(gw * SCALE)), height=int(round(gh * SCALE)),
                          bg=DARK, highlightthickness=0, bd=0)
        cv.pack()
        self._rr(cv, 0, 0, gw - 1, gh - 1, 12, fill=DARK)
        cv.create_text(gw / 2, gh / 2, text=label, font=self.fonts["btn_small"], fill="#fff7ea")
        g.geometry(f"{int(round(gw * SCALE))}x{int(round(gh * SCALE))}+"
                   f"{int(round(self.wx + (x + 16) * SCALE))}+{int(round(self.wy + (y + 14) * SCALE))}")
        self.drag_ghost = g

    def _move_ghost(self, x, y):
        if self.drag_ghost is not None:
            try:
                self.drag_ghost.geometry(f"+{int(round(self.wx + (x + 16) * SCALE))}+"
                                         f"{int(round(self.wy + (y + 14) * SCALE))}")
            except Exception:
                pass

    def _target_at(self, x, y, *, pad=0.0):
        for key, (px, py, pw, ph) in self.panel_rects.items():
            if (px - pad) <= x <= (px + pw + pad) and (py - pad) <= y <= (py + ph + pad):
                if self._is_expanded_fan_box(key):
                    if fan_hit_test(x - px, y - py, collapsed=False, pad=pad) is None:
                        continue
                return key
        return None

    def _set_drop_target(self, target):
        if target == self.drop_target:
            return
        self.drop_target = target
        self.render_all()

    def _open_item_from_style(self, iid):
        now = time.monotonic()
        last_id, last_t = self._last_style_open
        if last_id == iid and (now - last_t) < 0.35:
            return
        self._last_style_open = (iid, now)
        self._reset_box_tilt()
        self.open_item(iid)

    def _on_release(self, e):
        if self._clip_click_candidate is not None:
            kind, eid, sx, sy = self._clip_click_candidate
            self._clip_click_candidate = None
            if abs(e.x - sx) <= 6 and abs(e.y - sy) <= 6:
                if kind == "clear":
                    self.clear_clipboard_history()
                elif kind == "item" and eid:
                    self.copy_clipboard_entry(eid)
            if self._box_tilt_surface is not None and not self._box_tilt.is_tilted():
                self._box_tilt_surface.hide_hit()
            return
        if self.moving_box is not None:
            self._style_click_candidate = None
            bid = self.moving_box
            self._cancel_box_drag_timers()
            glass_ctx = self._box_drag_glass_ctx
            w = h = 0
            for key, ww, hh in self._panels():
                if key == bid:
                    w, h = ww, hh
                    break
            x, y, _, _ = self.panel_rects.get(bid, (MARGIN, MARGIN, w, h))
            origin = self._box_drag_origin
            self.moving_box = None
            self._box_drag_last = None
            self._box_drag_origin = None
            self._box_drag_grab = None
            self._box_drag_drawn_pos = None
            self._box_drag_glass_ctx = None
            placed = place_panel(
                x,
                y,
                w,
                h,
                self.panel_rects,
                self.W,
                self.H,
                config=self.layout_config,
                fallback_pos=origin,
                enable_corner_snap=bool(self.settings["interaction"].get("corner_snap", True)),
                ignore_key=bid,
            )
            self._set_pos_px(bid, placed.x, placed.y, w, h)
            self._layout_priority_key = bid
            self._save_layout()
            try:
                self.canvas.configure(cursor="")
            except Exception:
                pass
            if math.hypot(placed.x - x, placed.y - y) >= 1.0 and self._motion_animator.snap_enabled:
                slide_pos = [float(x), float(y)]

                def _on_slide_frame(cx, cy):
                    dx = cx - slide_pos[0]
                    dy = cy - slide_pos[1]
                    if dx or dy:
                        self.canvas.move("bx_" + bid, dx, dy)
                        slide_pos[0] = cx
                        slide_pos[1] = cy
                        if bid in self.panel_rects:
                            _, _, pw, ph = self.panel_rects[bid]
                            self.panel_rects[bid] = (cx, cy, pw, ph)
                    if bid in self._real_backdrop_panels:
                        self._real_backdrop_panels[bid]["x"] = float(cx) * SCALE
                        self._real_backdrop_panels[bid]["y"] = float(cy) * SCALE
                        self._sync_glass_backdrop(sync_z=False)
                    elif glass_ctx is not None:
                        self._refresh_drag_glass_now(bid, cx, cy, ctx=glass_ctx)
                    if self._box_flow_glow is not None and self._box_flow_glow.is_enabled():
                        self._box_flow_glow.notify_layout_changed()

                def _on_slide_done():
                    self._drag_glass_photo = None
                    self.render_all()

                self._motion_animator.animate_slide(
                    bid,
                    (x, y),
                    (placed.x, placed.y),
                    on_frame=_on_slide_frame,
                    on_complete=_on_slide_done,
                )
            else:
                self._motion_animator.cancel_slide(bid)
                self._drag_glass_photo = None
                self.render_all()
            if self._box_tilt_surface is not None and not self._box_tilt.is_tilted():
                self._box_tilt_surface.hide_hit()
            return
        if self._style_click_candidate is not None:
            kind, bid, item_id, idx, is_center, sx, sy = self._style_click_candidate
            self._style_click_candidate = None
            self.box_candidate = None
            self.drag_candidate = None
            if abs(e.x - sx) <= 6 and abs(e.y - sy) <= 6:
                if kind == "fan_collapsed":
                    self.toggle_box(bid)
                    return
                box = self._get_user_box(bid)
                if box is not None:
                    items = [self.core.by_id[i] for i in box["items"] if i in self.core.by_id]
                    if kind == "wheel_tick":
                        wst = self._get_wheel_state(bid, len(items))
                        wst.animate_to(idx, len(items))
                        self._ensure_style_anim_timer()
                    elif kind == "wheel_slot":
                        if is_center and item_id:
                            self._open_item_from_style(item_id)
                        else:
                            wst = self._get_wheel_state(bid, len(items))
                            wst.animate_to(idx, len(items))
                            self._ensure_style_anim_timer()
                    elif kind == "fan_leaf" and item_id:
                        self._open_item_from_style(item_id)
            if self._box_tilt_surface is not None and not self._box_tilt.is_tilted():
                self._box_tilt_surface.hide_hit()
            return
        if self.box_candidate is not None:
            bid = self.box_candidate[0]
            toggle = bool(self.box_candidate[3]) if len(self.box_candidate) > 3 else True
            self.box_candidate = None
            if bid == "_inbox" or not toggle:
                if self._box_tilt_surface is not None and not self._box_tilt.is_tilted():
                    self._box_tilt_surface.hide_hit()
                return
            if bid == CLIPBOARD_BOX_KEY:
                self.toggle_clipboard_box()
                return
            box = next((b for b in self.core.state["boxes"] if b["id"] == bid), None)
            if box is not None:
                self.toggle_box(bid)
            return
        self.drag_candidate = None
        if self.drag_item is None:
            if self._box_tilt_surface is not None and not self._box_tilt.is_tilted():
                self._box_tilt_surface.hide_hit()
            return
        iid = self.drag_item
        target = self._target_at(e.x, e.y, pad=6.0)
        offset = self.drag_offset
        self._end_drag()
        if target is None:
            tx = e.x - offset[0]
            ty = e.y - offset[1]
            tx = min(max(0, tx), self.W - TILE_W)
            ty = min(max(0, ty), self.H - TILE_H)
            xn = tx / max(1, self.W - int(TILE_W))
            yn = ty / max(1, self.H - TILE_H)
            was_free = iid in self.core.state.get("free", {})
            try:
                token = self.core.float_item(iid, xn, yn)
            except OrganizerError as exc:
                self.show_toast(str(exc), error=True)
                self.render_all()
                return
            self.render_all()
            if not was_free:
                item = self.core.by_id.get(iid)
                self.show_toast(f"已把「{item.title if item else '项目'}」放到桌面，可随意拖动。", undo_token=token)
            else:
                self.hide_toast()
        else:
            box_id = None if target == "_inbox" else target
            item = self.core.by_id.get(iid)
            try:
                token = self.core.move_item(iid, box_id)
            except OrganizerError as exc:
                self.show_toast(str(exc), error=True)
                self.render_all()
                return
            self.render_all()
            if token:
                if box_id is None:
                    label = f"把「{item.title}」移回待归位。"
                else:
                    box = next((b for b in self.core.state["boxes"] if b["id"] == box_id), None)
                    label = f"把「{item.title}」放进「{box['name'] if box else '收纳盒'}」。"
                self.show_toast(label, undo_token=token)

    def _end_drag(self):
        if self.drag_ghost is not None:
            try:
                self.drag_ghost.destroy()
            except Exception:
                pass
            self.drag_ghost = None
        self.drag_item = None
        self.drag_candidate = None
        self.drop_target = None
        try:
            self.canvas.configure(cursor="")
        except Exception:
            pass

    def _on_wheel(self, e):
        if not e.delta:
            return
        lx, ly, tilted_bid = self._map_tilted_point(e.x, e.y)
        target = tilted_bid or self._target_at(lx, ly)
        if target is None:
            return
        steps = int(e.delta / 120) or (1 if e.delta > 0 else -1)
        wheel_step = max(1, int(self.settings["interaction"].get("wheel_step", 1)))
        style = self._box_style()
        user_box = self._get_user_box(target)
        if user_box is not None and style == "wheel" and not user_box.get("collapsed"):
            self._reset_box_tilt()
            items = [self.core.by_id[i] for i in user_box["items"] if i in self.core.by_id]
            wst = self._get_wheel_state(target, len(items))
            wst.step_delta(-steps * wheel_step, len(items))
            self._ensure_style_anim_timer()
            return
        if user_box is not None and style == "fan" and not user_box.get("collapsed"):
            items = [self.core.by_id[i] for i in user_box["items"] if i in self.core.by_id]
            if len(items) > 6:
                fst = self._get_fan_state(target)
                fst.step_page(-steps * wheel_step, len(items))
                if self._refresh_fan_box_visual(target):
                    self._sync_glass_backdrop(sync_z=False)
            return
        self._reset_box_tilt()
        cur = self.scroll.get(target, 0)
        self.scroll[target] = max(0, cur - steps * wheel_step)
        self.render_all()

    def _popup_context_menu(self, menu, x_root, y_root):
        self._context_menu = menu
        self._menu_open = True
        if self._orb_vis_ctrl is not None:
            self._orb_vis_ctrl.set_menu_open(True)
        self._sync_orb_visibility()
        try:
            menu.tk_popup(x_root, y_root)
        finally:
            menu.grab_release()
            self._menu_open = False
            if self._orb_vis_ctrl is not None:
                self._orb_vis_ctrl.set_menu_open(False)
            if not self._quitting:
                self._schedule_orb_visibility_sync(80)

    def _on_context(self, e):
        lx, ly, tilted_bid = self._map_tilted_point(e.x, e.y)
        if tilted_bid is not None:
            px, py = lx, ly
            tags = self._hit_box_tags(tilted_bid, px, py)
            target_key = tilted_bid
        else:
            px, py = e.x, e.y
            tags = self._tags_at(px, py)
            target_key = self._target_at(px, py)
        iid = None
        for t in tags:
            if t in self.tag_to_item:
                iid = self.tag_to_item[t]
                break
        if iid is None:
            iid = self._tile_at(px, py)
        style = self._box_style()
        context_user_box = self._get_user_box(target_key)
        if iid is None and context_user_box is not None and target_key in self.panel_rects and not context_user_box.get("collapsed"):
            bx, by, bw, bh = self.panel_rects[target_key]
            items = [self.core.by_id[i] for i in context_user_box["items"] if i in self.core.by_id]
            if style == "wheel":
                wst = self._get_wheel_state(target_key, len(items))
                whit = wheel_hit_test(px - bx, py - by, wst.cur_pos, len(items), w=bw, h=bh)
                if whit is not None and whit["zone"] == "slot" and 0 <= whit["index"] < len(items):
                    iid = items[whit["index"]].id
            elif style == "fan":
                fhit = fan_hit_test(px - bx, py - by, collapsed=False)
                if fhit is not None and 0 <= fhit["leaf_idx"]:
                    fst = self._get_fan_state(target_key)
                    vis = fst.visible_indices(len(items))
                    it_idx = vis[fhit["leaf_idx"]] if fhit["leaf_idx"] < len(vis) else None
                    if it_idx is not None:
                        iid = items[it_idx].id
        if iid is None:
            clip_id = None
            for t in tags:
                if t.startswith("clip_item:"):
                    clip_id = t.split(":", 1)[1]
                    break
            if clip_id is None:
                clip_id = self._clip_item_at(px, py)
            if clip_id is not None or target_key == CLIPBOARD_BOX_KEY:
                self._reset_box_tilt()
                entry = self.clipboard_store.get(clip_id) if clip_id else None
                menu = tk.Menu(self.root, tearoff=0)
                if entry is not None:
                    menu.add_command(label="复制到剪切板", command=lambda eid=clip_id: self.copy_clipboard_entry(eid))
                    menu.add_command(
                        label=("取消置顶" if entry.pinned else "置顶此条"),
                        command=lambda eid=clip_id: self.toggle_pin_clipboard_entry(eid),
                    )
                    menu.add_command(label="删除此条", command=lambda eid=clip_id: self.remove_clipboard_entry(eid))
                    menu.add_separator()
                menu.add_command(label="清空全部历史", command=lambda: self.clear_clipboard_history(keep_pinned=False))
                menu.add_command(label="剪切板设置…", command=lambda: self.open_settings_dialog("clipboard"))
                menu.add_command(label="隐藏桌面剪切板盒", command=self.hide_clipboard_box)
                self._popup_context_menu(menu, e.x_root, e.y_root)
            elif context_user_box is not None:
                self._popup_box_context_menu(context_user_box, e.x_root, e.y_root)
            return
        item = self.core.by_id.get(iid)
        if item is None:
            return
        self._reset_box_tilt()
        owner = self.core.owner_of(iid)
        free = iid in self.core.state.get("free", {})
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="打开", command=lambda: self.open_item(iid))
        menu.add_command(label="打开所在位置", command=lambda: self.reveal_item(iid))
        menu.add_separator()
        sub = tk.Menu(menu, tearoff=0)
        boxes = self.core.state["boxes"]
        if not boxes:
            sub.add_command(label="还没有收纳盒", state="disabled")
        for b in boxes:
            sub.add_command(label=b["name"] + ("（已在此）" if b["id"] == owner else ""),
                            command=lambda bid=b["id"], iid=iid: self.perform_move(iid, bid))
        menu.add_cascade(label="移至收纳盒", menu=sub)
        if owner is not None or free:
            menu.add_command(label="移回待归位", command=lambda: self.perform_move(iid, None))
        if context_user_box is not None:
            bid_ctx = context_user_box["id"]
            menu.add_separator()
            menu.add_command(label="编辑收纳盒…", command=lambda b=context_user_box: self.open_box_dialog(b))
            menu.add_command(
                label="展开收纳盒" if context_user_box.get("collapsed") else "折叠收纳盒",
                command=lambda b_id=bid_ctx: self.toggle_box(b_id),
            )
        self._popup_context_menu(menu, e.x_root, e.y_root)

    def _popup_box_context_menu(self, box, x_root, y_root):
        self._reset_box_tilt()
        bid = box["id"]
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="编辑收纳盒…", command=lambda b=box: self.open_box_dialog(b))
        menu.add_command(
            label="展开收纳盒" if box.get("collapsed") else "折叠收纳盒",
            command=lambda b_id=bid: self.toggle_box(b_id),
        )
        menu.add_separator()
        menu.add_command(label="按类型归位…", command=self.open_organize_dialog)
        menu.add_command(label="重新排列桌面盒子", command=self.relayout)
        self._popup_context_menu(menu, x_root, y_root)

    # ---------- 剪切板收纳盒 ----------

    def clipboard_history_count(self):
        return len(self.clipboard_store.entries)

    def clear_clipboard_history(self, *, keep_pinned=False, notify=True):
        removed = self.clipboard_store.clear(keep_pinned=keep_pinned)
        self.scroll[CLIPBOARD_BOX_KEY] = 0
        self.render_all()
        if notify:
            self.show_toast(f"已清空 {removed} 条剪切板历史。" if removed else "剪切板历史已经是空的。")
        return removed

    def copy_clipboard_entry(self, entry_id, *, notify=True):
        entry = self.clipboard_monitor.copy_entry(entry_id)
        if entry is None:
            if notify:
                self.show_toast("该剪切板条目已失效或不存在。", error=True)
            return None
        self.render_all()
        if notify:
            self.show_toast("已复制到剪切板，可直接 Ctrl+V 粘贴")
        return entry

    def toggle_pin_clipboard_entry(self, entry_id, *, notify=True):
        ok = self.clipboard_store.toggle_pin(entry_id)
        if not ok:
            return False
        self.render_all()
        if notify:
            entry = self.clipboard_store.get(entry_id)
            self.show_toast("已置顶该条剪切板记录。" if (entry and entry.pinned) else "已取消置顶。")
        return True

    def remove_clipboard_entry(self, entry_id, *, notify=True):
        ok = self.clipboard_store.remove(entry_id)
        if not ok:
            return False
        self.render_all()
        if notify:
            self.show_toast("已删除该条剪切板记录。")
        return True

    def hide_clipboard_box(self):
        updated = json.loads(json.dumps(self.settings, ensure_ascii=False))
        updated.setdefault("clipboard", {})["desktop_box_enabled"] = False
        self.apply_settings(
            updated,
            persist=True,
            notify=True,
            toast_text="已隐藏桌面剪切板盒，可在「设置 → 剪切板」重新开启。",
        )

    def toggle_clipboard_box(self):
        self._reset_box_tilt()
        old_h = (
            self.panel_rects[CLIPBOARD_BOX_KEY][3]
            if CLIPBOARD_BOX_KEY in self.panel_rects
            else self._clipboard_metrics()["h"]
        )
        self.clipboard_collapsed = not self.clipboard_collapsed
        new_h = self._clipboard_metrics()["h"]
        self._layout_priority_key = CLIPBOARD_BOX_KEY
        if self._motion_animator.fold_enabled and abs(new_h - old_h) >= 1.0:
            self._motion_animator.animate_fold(
                CLIPBOARD_BOX_KEY,
                old_h,
                new_h,
                on_frame=lambda _h: self.render_all(),
                on_complete=self.render_all,
            )
        else:
            self._motion_animator.cancel_fold(CLIPBOARD_BOX_KEY)
            self.render_all()

    def _poll_clipboard(self):
        self._clipboard_after = None
        if self._quitting:
            return
        try:
            if self.clipboard_monitor is not None:
                added = self.clipboard_monitor.poll()
                if added is not None and self._is_clipboard_box_visible():
                    self.render_all()
        except Exception as exc:
            try:
                self.core.log_error(f"轮询剪切板失败：{exc}")
            except Exception:
                pass
        if not self._quitting:
            self._clipboard_after = self.root.after(CLIPBOARD_POLL_MS, self._poll_clipboard)

    # ---------- 动作 ----------

    def open_item(self, iid):
        try:
            os.startfile(self.core.item_of(iid).full_path)
        except Exception as exc:
            self.show_toast(f"打不开这个项目：{exc}", error=True)

    def reveal_item(self, iid):
        try:
            subprocess.Popen(["explorer.exe", "/select," + self.core.item_of(iid).full_path])
        except Exception as exc:
            self.show_toast(f"打不开所在位置：{exc}", error=True)

    def perform_move(self, iid, box_id):
        item = self.core.by_id.get(iid)
        if item is None:
            return
        try:
            token = self.core.move_item(iid, box_id)
        except OrganizerError as exc:
            self.show_toast(str(exc), error=True)
            return
        self.render_all()
        if token:
            if box_id is None:
                self.show_toast(f"把「{item.title}」移回待归位。", undo_token=token)
            else:
                box = next((b for b in self.core.state["boxes"] if b["id"] == box_id), None)
                self.show_toast(f"把「{item.title}」放进「{box['name'] if box else '收纳盒'}」。", undo_token=token)

    def toggle_box(self, bid):
        if bid == "_inbox":
            return
        self._reset_box_tilt()
        box = next((b for b in self.core.state["boxes"] if b["id"] == bid), None)
        if box is None:
            return
        old_h = self.panel_rects[bid][3] if bid in self.panel_rects else self._box_metrics(box, self._box_width(box))["h"]
        try:
            self.core.update_box(bid, collapsed=not box["collapsed"])
        except OrganizerError as exc:
            self.show_toast(str(exc), error=True)
        new_box = next((b for b in self.core.state["boxes"] if b["id"] == bid), box)
        new_h = self._box_metrics(new_box, self._box_width(new_box))["h"]
        self._layout_priority_key = bid
        if self._motion_animator.fold_enabled and abs(new_h - old_h) >= 1.0:
            self._motion_animator.animate_fold(
                bid,
                old_h,
                new_h,
                on_frame=lambda _h: self.render_all(),
                on_complete=self.render_all,
            )
        else:
            self._motion_animator.cancel_fold(bid)
            self.render_all()

    def toggle_fold_all(self):
        boxes = self.core.state["boxes"]
        if not boxes:
            return
        want = not all(b["collapsed"] for b in boxes)
        for b in boxes:
            if b["collapsed"] != want:
                self.core.update_box(b["id"], collapsed=want)
        self.render_all()

    def undo_current(self, token):
        try:
            self.core.undo(token)
        except OrganizerError as exc:
            self.show_toast(str(exc), error=True)
            return
        self.hide_toast()
        self.render_all()
        self.show_toast("已撤销上一步。")

    def _begin_modal(self, dlg):
        self._modal = dlg
        if self._orb_vis_ctrl is not None:
            self._orb_vis_ctrl.set_modal_open(True)
        self._sync_orb_visibility()
        is_settings = self._is_settings_dialog(dlg)
        if not is_settings:
            try:
                dlg.attributes("-topmost", True)
                dlg.lift()
                dlg.focus_force()
            except Exception:
                pass
        try:
            ensure_overlay_visible(
                self._overlay_controller,
                raise_to_top=False,
                anchor_below_hwnd=0,
                desktop_sub_hwnds=self._desktop_sub_hwnds(),
            )
        except Exception:
            pass

    def _clear_modal(self, dlg):
        if self._modal is dlg:
            self._modal = None
        if self._orb_vis_ctrl is not None:
            self._orb_vis_ctrl.set_modal_open(False)
        if self._orb_suppressed_by_settings and not self._quitting:
            self._orb_suppressed_by_settings = False
            self._sync_orb_visibility(force=True)
        try:
            ensure_overlay_visible(
                self._overlay_controller,
                raise_to_top=False,
                anchor_below_hwnd=0,
                desktop_sub_hwnds=self._desktop_sub_hwnds(),
            )
        except Exception:
            pass
        try:
            self.root.focus_set()
        except Exception:
            pass
        if not self._quitting:
            self._schedule_orb_visibility_sync(80)

    def open_box_dialog(self, box=None):
        if self._modal is not None and self._modal.winfo_exists():
            self._modal.lift()
            return
        BoxEditor(self, box)

    def open_organize_dialog(self):
        if self._modal is not None and self._modal.winfo_exists():
            self._modal.lift()
            return
        preview = self.core.organize_preview()
        if preview["total"] == 0:
            self.show_toast("待归位里没有可以按类型整理的项目。")
            return
        OrganizePicker(self, preview)

    def _cancel_box_we_anim(self):
        tok = getattr(self, "_we_anim_after", None)
        if tok is not None:
            try:
                self.root.after_cancel(tok)
            except Exception:
                pass
            self._we_anim_after = None

    @property
    def wallpaper_library(self):
        if self._wallpaper_library is None:
            from wallpaper_engine import WallpaperLibraryStore
            self._wallpaper_library = WallpaperLibraryStore(self.data_dir)
        return self._wallpaper_library

    @wallpaper_library.setter
    def wallpaper_library(self, value):
        self._wallpaper_library = value

    @property
    def box_we_player(self):
        if self._box_we_player is None:
            from wallpaper_engine import BoxWallpaperPlayer
            self._box_we_player = BoxWallpaperPlayer()
        return self._box_we_player

    @box_we_player.setter
    def box_we_player(self, value):
        self._box_we_player = value

    def _we_power_provider(self):
        if self._we_power_provider_fn is None:
            if self.options.get("win32_backend") is not None:
                self._we_power_provider_fn = lambda: None
            else:
                from wallpaper_engine import default_is_on_battery
                self._we_power_provider_fn = default_is_on_battery
        return self._we_power_provider_fn()

    def _schedule_box_we_anim(self):
        self._cancel_box_we_anim()
        if self._quitting or self._we_paused:
            return
        if self.settings.get("wallpaper", {}).get("source_mode") != "wallpaper_engine":
            return
        if self._box_we_player is None or not self._box_we_player.is_animated or not self._we_box_canvas_items:
            return
        delay = self._box_we_player.current_delay_ms()
        self._we_anim_after = self.root.after(delay, self._tick_box_we_anim)

    def _tick_box_we_anim(self):
        self._we_anim_after = None
        if self._quitting or self._we_paused:
            return
        if self.settings.get("wallpaper", {}).get("source_mode") != "wallpaper_engine":
            return
        if self._box_we_player is None or not self._box_we_player.is_animated or not self._we_box_canvas_items:
            return
        if self.moving_box is not None:
            self._we_anim_after = self.root.after(60, self._tick_box_we_anim)
            return
        delay = self.box_we_player.advance_frame()
        wp_cfg = self.settings.get("wallpaper", {})
        fit_mode = str(wp_cfg.get("fit_mode") or "cover")
        dim_percent = int(wp_cfg.get("dim_percent", 15))
        blur_level = str(wp_cfg.get("blur_level") or "none")
        for _bid, info in list(self._we_box_canvas_items.items()):
            photo, _lum = self.box_we_player.get_box_frame(
                info["w"],
                info["h"],
                scale=SCALE,
                radius=info["radius"],
                fit_mode=fit_mode,
                dim_percent=dim_percent,
                blur_level=blur_level,
                base_bg=info["base_bg"],
                master=self.canvas,
            )
            if photo is not None:
                try:
                    self.canvas.itemconfigure(info["item_id"], image=photo)
                except Exception:
                    pass
        if self._box_tilt.is_tilted() and self._box_tilt.active_key in self._we_box_canvas_items:
            self._sync_box_tilt_visual()
        if not self._quitting and not self._we_paused:
            self._we_anim_after = self.root.after(delay, self._tick_box_we_anim)

    def _restore_box_we_wallpaper_on_start(self):
        wp_cfg = self.settings.get("wallpaper", {})
        if wp_cfg.get("source_mode") != "wallpaper_engine":
            return
        proj = str(wp_cfg.get("active_project_json") or "").strip()
        if not proj or not Path(proj).is_file():
            return
        self.box_we_player.load_wallpaper(proj, title=str(wp_cfg.get("active_title") or ""))
        self.render_all()

    def _poll_wallpaper_battery_state(self):
        if self._quitting:
            return
        wp_cfg = self.settings.get("wallpaper", {})
        if not wp_cfg.get("pause_on_battery", True) or wp_cfg.get("source_mode") != "wallpaper_engine":
            self._we_last_on_battery = None
            return
        if self._box_we_player is None or not self._box_we_player.is_animated:
            return
        on_bat = self._we_power_provider()
        if on_bat is None:
            return
        prev = self._we_last_on_battery
        self._we_last_on_battery = bool(on_bat)
        if prev is None or prev == bool(on_bat):
            return
        if on_bat:
            self._we_paused = True
            self._cancel_box_we_anim()
        else:
            self._we_paused = False
            self._schedule_box_we_anim()

    def scan_wallpaper_engine_library(self, *, extra_dirs=None):
        """扫描并合并 Wallpaper Engine 壁纸库；测试隔离模式下不扫真实 Steam 目录。"""
        from wallpaper_engine import scan_wallpaper_directories
        steam_libs = self._we_steam_libs
        found = scan_wallpaper_directories(steam_libs=steam_libs, extra_dirs=extra_dirs)
        return self.wallpaper_library.merge_entries(found)

    def import_wallpaper_engine_path(self, target_path):
        return self.wallpaper_library.import_path(target_path)

    def remove_wallpaper_engine_entry(self, entry_id):
        return self.wallpaper_library.remove(entry_id)

    def apply_wallpaper_engine_to_boxes(self, entry_or_path, *, title="", notify=True):
        """将导入的 Wallpaper Engine 壁纸直接渲染并应用到桌面收纳盒内（不改动电脑壁纸）。"""
        from wallpaper_engine import WallpaperEntry
        if isinstance(entry_or_path, WallpaperEntry):
            proj_path = entry_or_path.project_json
            eff_title = title or entry_or_path.title
        else:
            proj_path = str(entry_or_path or "").strip()
            eff_title = title or Path(proj_path).parent.name

        res = self.box_we_player.load_wallpaper(entry_or_path, title=eff_title)
        if not res.get("ok"):
            err_msg = str(res.get("error") or "加载收纳盒壁纸失败。")
            try:
                self.core.log_error(f"加载收纳盒壁纸失败：{err_msg}")
            except Exception:
                pass
            if notify:
                self.show_toast(err_msg, error=True)
            return res

        self._we_paused = False
        updated = normalize_settings(self.settings)
        updated["wallpaper"]["source_mode"] = "wallpaper_engine"
        updated["wallpaper"]["active_project_json"] = str(Path(proj_path).resolve()) if Path(proj_path).exists() else proj_path
        updated["wallpaper"]["active_title"] = res.get("title") or eff_title
        self.settings = self.settings_store.save(updated)
        self.render_all()
        if notify:
            kind_note = "（动态）" if res.get("animated") else ""
            self.show_toast(f"收纳盒已应用壁纸：{updated['wallpaper']['active_title']}{kind_note}")
        return res

    # 向后兼容别名
    run_wallpaper_engine_item = apply_wallpaper_engine_to_boxes

    def control_wallpaper_engine(self, action, *, notify=True):
        """仅控制收纳盒内壁纸（pause / play / clear / stop），绝不改动电脑壁纸。"""
        act = str(action or "").strip().lower()
        if act == "pause":
            self._we_paused = True
            self._cancel_box_we_anim()
            if notify:
                self.show_toast("已暂停收纳盒动态壁纸")
            return {"ok": True, "error": None}
        if act == "play":
            self._we_paused = False
            self._schedule_box_we_anim()
            if notify:
                self.show_toast("已恢复收纳盒动态壁纸")
            return {"ok": True, "error": None}
        if act in ("clear", "stop"):
            self._we_paused = False
            self._cancel_box_we_anim()
            self.box_we_player.clear()
            updated = normalize_settings(self.settings)
            updated["wallpaper"]["source_mode"] = "image"
            updated["wallpaper"]["active_project_json"] = ""
            updated["wallpaper"]["active_title"] = ""
            self.settings = self.settings_store.save(updated)
            self.render_all()
            if notify:
                self.show_toast("已清除收纳盒壁纸，恢复默认样式")
            return {"ok": True, "error": None}
        return {"ok": False, "error": f"不支持的操作：{act}"}

    def _init_startup_manager(self, options):
        if options.get("startup_manager") is not None:
            return options["startup_manager"]
        if options.get("registry_backend") is not None:
            return StartupManager(
                APP_DIR,
                registry_backend=options["registry_backend"],
                scheduler_backend=options.get("scheduler_backend", None),
            )
        # 自动化测试注入 FakeWin32Backend 时默认隔离真实注册表与真实计划任务
        if options.get("win32_backend") is not None and not options.get("allow_real_registry"):
            return StartupManager(
                APP_DIR,
                registry_backend=MemoryRegistryBackend(),
                scheduler_backend=options.get("scheduler_backend") or MemoryTaskSchedulerBackend(),
            )
        return StartupManager(APP_DIR)

    @staticmethod
    def _is_settings_dialog(win):
        return win is not None and any(cls.__name__ == "StarrySettingsDialog" for cls in type(win).__mro__)

    def sync_startup_from_system(self, *, include_scheduler=False):
        """从系统注册表同步真实开机自启状态到内存设置（默认跳过耗时的 schtasks 查询）。"""
        mgr = getattr(self, "startup_manager", None)
        if mgr is None:
            return None
        status = mgr.get_status(include_scheduler=include_scheduler)
        if status.get("error") is None:
            self.settings["general"]["launch_at_startup"] = bool(status["enabled"])
        return status

    def open_settings_dialog(self, initial_section=None, *, animate=None):
        _ = animate
        self.sync_startup_from_system(include_scheduler=False)
        if self._modal is not None and self._modal.winfo_exists():
            if self._is_settings_dialog(self._modal):
                self._modal.sync_external_startup_state(
                    bool(self.settings["general"].get("launch_at_startup", False))
                )
                if initial_section is not None:
                    self._modal.select_section(initial_section)
            try:
                self._modal.deiconify()
            except Exception:
                pass
            self._modal.lift()
            try:
                self._modal.focus_force()
            except Exception:
                pass
            return

        sec = initial_section or "appearance"
        ready_fired = False

        def _hide_orb_on_panel_ready():
            nonlocal ready_fired
            ready_fired = True
            self._orb_suppressed_by_settings = True
            self._sync_orb_visibility(force=True)

        try:
            StarrySettingsDialog = _get_starry_settings_dialog_cls()
            orb_center = self.floating_orb.center_screen() if self.floating_orb is not None else None
            kwargs = {}
            try:
                sig_params = inspect.signature(StarrySettingsDialog.__init__).parameters
                if "orb_screen_center" in sig_params and orb_center is not None:
                    kwargs["orb_screen_center"] = orb_center
                if "on_collapsed_to_orb" in sig_params:
                    kwargs["on_collapsed_to_orb"] = self._on_settings_collapsed_to_orb
                if "collapse_on_close" in sig_params:
                    kwargs["collapse_on_close"] = True
                if "on_ready_to_show" in sig_params:
                    kwargs["on_ready_to_show"] = _hide_orb_on_panel_ready
            except Exception:
                kwargs = {}
            dlg = StarrySettingsDialog(self, sec, **kwargs)
            if getattr(dlg, "_closed", False):
                self._orb_suppressed_by_settings = False
                self._sync_orb_visibility(force=True)
            elif not ready_fired:
                _hide_orb_on_panel_ready()
        except Exception as exc:
            self._orb_suppressed_by_settings = False
            self._sync_orb_visibility(force=True)
            try:
                self.core.log_error(f"打开《星月夜》设置面板失败：{exc!r}")
            except Exception:
                pass

    def apply_settings(self, new_settings, *, persist=True, notify=True, toast_text=None):
        clean = normalize_settings(new_settings)
        effective_toast = toast_text
        if persist:
            mgr = getattr(self, "startup_manager", None)
            if mgr is not None:
                prev_startup = bool(self.settings["general"].get("launch_at_startup", False))
                want_startup = bool(clean["general"].get("launch_at_startup", False))
                cur_status = mgr.get_status()
                if cur_status.get("error") is None:
                    cur_enabled = bool(cur_status.get("enabled"))
                    need_sync = (
                        want_startup != cur_enabled
                        or (want_startup and not cur_status.get("path_matches"))
                    )
                else:
                    need_sync = want_startup != prev_startup
                if need_sync:
                    res = mgr.set_enabled(want_startup)
                    if not res.get("ok"):
                        actual = bool(mgr.is_enabled())
                        clean["general"]["launch_at_startup"] = actual
                        self.core.log_error(f"更新开机自动启动失败：{res.get('error')}")
                        if effective_toast is None:
                            effective_toast = "设置已保存，但开机自动启动写入失败，请查看 data\\error.log。"
            clean = self.settings_store.save(clean)
        prev_style = self._box_style()
        self.settings = clean
        new_style = self._box_style()
        if new_style != prev_style:
            self._cancel_style_anim_timer()
            self._clear_all_fan_hover()
            self._reset_box_tilt()
            self._motion_animator.cancel_all()
        if clean.get("wallpaper", {}).get("source_mode") != "wallpaper_engine":
            self._cancel_box_we_anim()
            if self._box_we_player is not None:
                self._box_we_player.clear()
        elif self._box_we_player is not None:
            self._box_we_player.clear_rendered_cache()
        self.layout_config = self._build_layout_config()
        self._motion_animator.update_settings(clean)
        if not self._motion_animator.hover_enabled:
            self._reset_box_tilt()
        clip_cfg = clean.get("clipboard") or {}
        if self.clipboard_monitor is not None:
            self.clipboard_monitor.update_config(
                enabled=bool(clip_cfg.get("enabled", True)),
                max_history=int(clip_cfg.get("max_history", 60)),
                ignore_sensitive=bool(clip_cfg.get("ignore_sensitive", True)),
                cache_images=bool(clip_cfg.get("cache_images", True)),
            )
        if not self._is_clipboard_box_visible():
            self._motion_animator.cancel_fold(CLIPBOARD_BOX_KEY)
            self._motion_animator.cancel_slide(CLIPBOARD_BOX_KEY)
        self._wallpaper_renderer.clear()
        self._glass_renderer.clear()
        self.render_all()
        self.sync_desktop_pet()
        plugin = getattr(self, "ripple_plugin", None)
        if plugin is not None and hasattr(plugin, "sync_settings"):
            plugin.sync_settings()
        if self._box_flow_glow is not None:
            self._box_flow_glow.sync_settings()
        self._sync_orb_visibility(force=True)
        if notify:
            self.show_toast(effective_toast or "设置已保存并生效。")

    def sync_desktop_pet(self):
        """根据当前 settings['pet'] 启停或热更新桌面宠物实例。"""
        pet_cfg = self.settings.get("pet") or {}
        want = (not self._quitting) and bool(pet_cfg.get("enabled", False))
        cur = self.desktop_pet
        if want:
            alive = False
            if cur is not None:
                try:
                    alive = bool(cur.win.winfo_exists() and not cur._closed)
                except Exception:
                    alive = False
            if alive:
                cur.apply_settings(pet_cfg)
            else:
                if cur is not None:
                    try:
                        cur.close()
                    except Exception:
                        pass
                try:
                    from desktop_pet import DesktopPet
                    self.desktop_pet = DesktopPet(self, pet_cfg)
                except Exception as exc:
                    self.desktop_pet = None
                    try:
                        self.core.log_error(f"初始化桌面宠物失败：{exc!r}")
                    except Exception:
                        pass
            if self.desktop_pet is not None:
                try:
                    self.desktop_pet.sync_desktop_layer(
                        overlay_hwnd=self._overlay_hwnd,
                        desktop_host=getattr(self._overlay_controller, "desktop_host", 0),
                    )
                except Exception:
                    pass
        else:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
                self.desktop_pet = None
        self.pet_plugin = self.desktop_pet
        return self.desktop_pet

    def set_desktop_pet_field(self, field, value):
        """从桌宠右键菜单直接更新并持久化单个 pet 配置项。"""
        updated = json.loads(json.dumps(self.settings, ensure_ascii=False))
        updated.setdefault("pet", {})[field] = value
        self.apply_settings(updated, persist=True, notify=False)
        if self._is_settings_dialog(self._modal):
            try:
                if self._modal.winfo_exists():
                    self._modal.sync_external_pet_field(field, self.settings["pet"].get(field))
            except Exception:
                pass

    # ---------- 提示 ----------

    def _toast_origin(self, wpx, hpx):
        pos = self.settings["popup"].get("toast_position", "bottom_center")
        pad = int(round(16 * SCALE))
        if pos == "bottom_right":
            gx = self.wx + max(pad, self.Wp - wpx - pad)
            gy = self.wy + self.Hp - int(round(66 * SCALE))
        elif pos == "top_center":
            gx = self.wx + max(int(round(8 * SCALE)), (self.Wp - wpx) // 2)
            gy = self.wy + int(round(20 * SCALE))
        else:
            gx = self.wx + max(int(round(8 * SCALE)), (self.Wp - wpx) // 2)
            gy = self.wy + self.Hp - int(round(66 * SCALE))
        return gx, gy

    def _is_desktop_visible_for_popup(self):
        if self._orb_vis_ctrl is None:
            return True
        work_rect = (self.wx, self.wy, self.wx + self.Wp, self.wy + self.Hp)
        orb_rect = self.floating_orb.rect if self.floating_orb is not None else None
        try:
            visible, _ = self._orb_vis_ctrl.evaluate(
                own_hwnds=self._own_hwnds(),
                toolbar_rect=orb_rect,
                work_area_rect=work_rect,
                menu_open=False,
                modal_open=False,
            )
            return bool(visible)
        except Exception:
            return True

    def show_toast(self, text, undo_token=None, error=False, duration=None):
        if not error and not self.settings["popup"].get("toast_enabled", True):
            return
        if not error and self.settings["popup"].get("desktop_only_popup", True):
            if not self._is_desktop_visible_for_popup():
                return
        if duration is None:
            duration = int(self.settings["popup"].get("toast_duration_ms", 6800))
        self.hide_toast()
        tw = _tw(self.fonts["toast"], text)
        has_undo = undo_token is not None
        w = int(18 + tw + (12 + 54 if has_undo else 0) + 18)
        h = 42
        g = tk.Toplevel(self.root)
        g.overrideredirect(True)
        g.attributes("-topmost", True)
        g.configure(bg=CHROMA)
        try:
            g.attributes("-transparentcolor", CHROMA)
        except Exception:
            pass
        cv = ScaledCanvas(g, width=int(round(w * SCALE)), height=int(round(h * SCALE)),
                          bg=CHROMA, highlightthickness=0, bd=0)
        cv.pack()
        self._rr(cv, 0, 0, w - 1, h - 1, 21, fill=("#8f3523" if error else DARK))
        cv.create_text(18, h / 2, text=text, font=self.fonts["toast"], fill="#fbf6ea", anchor="w")
        self._toast_rect = None
        if has_undo:
            bx = 18 + tw + 12
            self._rr(cv, bx, 7, bx + 54, h - 7, 14, fill="#413e35")
            cv.create_text(bx + 27, h / 2, text="撤销", font=self.fonts["btn_small"], fill="#ffd9b3")
            self._toast_rect = (bx, 7, bx + 54, h - 7)
        wpx, hpx = int(round(w * SCALE)), int(round(h * SCALE))
        gx, gy = self._toast_origin(wpx, hpx)
        g.geometry(f"{wpx}x{hpx}+{gx}+{gy}")
        cv.bind("<Button-1>", lambda ev: self._toast_click(ev, undo_token))
        self._toast = g
        self._toast_after = self.root.after(duration, self.hide_toast)

    def _position_toast(self):
        if self._toast is not None and self._toast.winfo_exists():
            try:
                wpx = self._toast.winfo_width()
                hpx = self._toast.winfo_height()
                gx, gy = self._toast_origin(wpx, hpx)
                self._toast.geometry(f"+{gx}+{gy}")
            except Exception:
                pass

    def _toast_click(self, ev, token):
        if token and self._toast_rect:
            x1, y1, x2, y2 = self._toast_rect
            ex, ey = ev.x / SCALE, ev.y / SCALE
            if x1 <= ex <= x2 and y1 <= ey <= y2:
                self.undo_current(token)

    def hide_toast(self):
        if self._toast_after is not None:
            try:
                self.root.after_cancel(self._toast_after)
            except Exception:
                pass
            self._toast_after = None
        if self._toast is not None:
            try:
                self._toast.destroy()
            except Exception:
                pass
            self._toast = None
        self._toast_rect = None

    # ---------- 桌面变更（省电） ----------

    def _start_watchers(self):
        self.watcher = DesktopWatcher([s["path"] for s in desktop_sources(self.options.get("desktop"))], self._fs_queue)
        self.watcher.start()

    def _pump_queue(self):
        if self._quitting:
            return
        got = False
        try:
            while True:
                self._fs_queue.get_nowait()
                got = True
        except queue.Empty:
            pass
        if got:
            self._schedule_scan(160)
        try:
            self._poll_wake_orb_signal()
        except Exception:
            pass
        self._pump_after = self.root.after(280, self._pump_queue)

    def _schedule_scan(self, delay):
        if self._scan_after is not None:
            try:
                self.root.after_cancel(self._scan_after)
            except Exception:
                pass
        self._scan_after = self.root.after(delay, self._scan_now)

    def _scan_now(self):
        self._scan_after = None
        if self._quitting:
            return
        try:
            changed = self.core.scan()
            if changed:
                self.render_all()
                self._ensure_icons()
        except Exception as exc:
            self.core.log_error(f"扫描桌面失败：{exc}")

    def _fallback_scan(self):
        if self._quitting:
            return
        self._scan_now()
        self._fallback_after = self.root.after(30000, self._fallback_scan)

    def _ensure_icons(self):
        if self._icon_thread is not None:
            return
        missing = [it for it in self.core.items if not self.core.icon_path_for(it).is_file()
                   and it.icon_key not in self._icon_failed and it.icon_key not in self._icon_inflight]
        if not missing:
            return
        self._icon_inflight.update(it.icon_key for it in missing)
        t = threading.Thread(target=self._icon_worker, args=(missing,), daemon=True)
        self._icon_thread = t
        t.start()

    def _icon_worker(self, missing):
        mp = None
        try:
            manifest = {"items": [{"key": it.icon_key, "path": it.full_path, "kind": it.kind,
                                    "out": str(self.core.icon_path_for(it))} for it in missing]}
            mp = self.core.cache_dir / f"manifest-{os.getpid()}-{int(time.time() * 1000)}.json"
            mp.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell",
                              "v1.0", "powershell.exe")
            subprocess.run([ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                            str(BUNDLE_DIR / "tools" / "extract_icons.ps1"), "-Manifest", str(mp)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=120, check=False)
        except Exception as exc:
            self.core.log_error(f"图标提取失败：{exc}")
        finally:
            if mp is not None:
                try:
                    mp.unlink(missing_ok=True)
                except Exception:
                    pass
        for it in missing:
            self._icon_inflight.discard(it.icon_key)
            if not self.core.icon_path_for(it).is_file():
                self._icon_failed.add(it.icon_key)
        self._icon_thread = None
        try:
            self.root.after(0, self._icons_ready)
        except Exception:
            pass

    def _icons_ready(self):
        if self._quitting:
            return
        self.render_all()
        self._ensure_icons()

    # ---------- 退出 ----------

    def quit_app(self):
        if self._quitting:
            return
        self._quitting = True
        if self._modal is not None:
            try:
                if self._modal.winfo_exists():
                    if hasattr(self._modal, "_close"):
                        self._modal._close()
                    else:
                        self._modal.destroy()
            except Exception:
                pass
            self._modal = None
        self._cancel_box_drag_timers()
        self._cancel_real_backdrop_timer()
        self._cancel_style_anim_timer()
        self._style_photos.clear()
        self._cancel_box_tilt_timer()
        self._box_tilt.reset()
        if self._box_tilt_surface is not None:
            try:
                self._box_tilt_surface.close()
            except Exception:
                pass
            self._box_tilt_surface = None
        if getattr(self, "_box_snapshot_cache", None) is not None:
            self._box_snapshot_cache.clear()
        if getattr(self, "_box_flow_glow", None) is not None:
            try:
                self._box_flow_glow.close()
            except Exception:
                pass
            self._box_flow_glow = None
        if getattr(self, "floating_orb", None) is not None:
            try:
                self.floating_orb.destroy()
            except Exception:
                pass
            self.floating_orb = None
        self._orb_hwnd = 0
        tok_bp = getattr(self, "_backdrop_pump_after", None)
        if tok_bp is not None:
            try:
                self.root.after_cancel(tok_bp)
            except Exception:
                pass
            self._backdrop_pump_after = None
        self._drag_glass_photo = None
        if self._glass_backdrop is not None:
            try:
                self._glass_backdrop.close()
            except Exception:
                pass
            self._glass_backdrop = None
        try:
            self._motion_animator.cancel_all()
        except Exception:
            pass
        try:
            self._wallpaper_renderer.clear()
        except Exception:
            pass
        try:
            self._cancel_box_we_anim()
            if self._box_we_player is not None:
                self._box_we_player.clear()
        except Exception:
            pass
        try:
            self._glass_renderer.clear()
        except Exception:
            pass
        try:
            plugin = getattr(self, "ripple_plugin", None)
            if plugin is not None:
                plugin.close()
        except Exception:
            pass
        try:
            pet = getattr(self, "desktop_pet", None)
            if pet is not None:
                pet.close()
        except Exception:
            pass
        self.desktop_pet = None
        self.pet_plugin = None
        for attr in ("_orb_vis_after", "_keep_bottom_after", "_pump_after", "_fallback_after", "_scan_after", "_we_anim_after", "_clipboard_after"):
            tok = getattr(self, attr, None)
            if tok is not None:
                try:
                    self.root.after_cancel(tok)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            self._save_layout()
        except Exception:
            pass
        try:
            detach_overlay(self._overlay_controller)
            self._overlay_controller = None
        except Exception:
            pass
        try:
            if self.watcher is not None:
                self.watcher.stop()
        except Exception:
            pass
        try:
            self.hide_toast()
        except Exception:
            pass
        try:
            if self.did_hide_icons:
                set_icons_hidden(False)
                self.did_hide_icons = False
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


class _ScaledDialog(tk.Toplevel):
    """原生控件弹窗：字体与留白按 DPI 缩放，由 Tk 自动布局，保证清晰且不溢出。"""

    def _init_dialog(self, app, title):
        self.app = app
        self.title(title)
        self.configure(bg=CARD)
        self.resizable(False, False)
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda e: self._close())

    def _present(self, focus=None):
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = self.app.wx + max(0, (self.app.Wp - w) // 2)
        y = self.app.wy + max(0, (self.app.Hp - h) // 2)
        self.geometry(f"+{int(x)}+{int(y)}")
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.grab_set()
        self.focus_force()
        if focus is not None:
            focus.focus_set()

    def _close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.app._clear_modal(self)
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


class BoxEditor(_ScaledDialog):
    def __init__(self, app, box=None):
        super().__init__(app.root)
        app._begin_modal(self)
        self._init_dialog(app, "编辑收纳盒" if box else "新建收纳盒")
        self.box = box
        self.color = box["color"] if box else "coral"
        pad = int(round(26 * SCALE))
        body = tk.Frame(self, bg=CARD)
        body.pack(padx=pad, pady=int(round(22 * SCALE)), fill="both", expand=True)
        tk.Label(body, text="EDIT BOX" if box else "NEW BOX", font=app.fonts["dialog_kicker"],
                 bg=CARD, fg=ACCENT, anchor="w").pack(fill="x")
        tk.Label(body, text="编辑收纳盒" if box else "新建收纳盒", font=app.fonts["dialog_title"],
                 bg=CARD, fg=INK, anchor="w").pack(fill="x", pady=(int(round(2 * SCALE)), 0))
        tk.Label(body, text="起个短名字，再挑一个颜色。", font=app.fonts["small"],
                 bg=CARD, fg=INK2, anchor="w").pack(fill="x", pady=(int(round(2 * SCALE)), int(round(14 * SCALE))))
        tk.Label(body, text="名字", font=app.fonts["field_label"], bg=CARD, fg=INK2, anchor="w").pack(fill="x")
        self.name_var = tk.StringVar(value=box["name"] if box else "")
        self.name_entry = tk.Entry(body, textvariable=self.name_var, font=app.fonts["input"], bg="#fffaf0",
                                   fg=INK, relief="flat", highlightthickness=1, highlightbackground=LINE2,
                                   highlightcolor=ACCENT, insertbackground=INK)
        self.name_entry.pack(fill="x", ipady=int(round(7 * SCALE)), pady=(int(round(4 * SCALE)), 0))
        self.error_var = tk.StringVar(value="")
        tk.Label(body, textvariable=self.error_var, font=app.fonts["field_error"], bg=CARD, fg=ACCENT_DARK,
                 anchor="w").pack(fill="x", pady=(int(round(2 * SCALE)), int(round(8 * SCALE))))
        tk.Label(body, text="颜色", font=app.fonts["field_label"], bg=CARD, fg=INK2, anchor="w").pack(fill="x")
        row = tk.Frame(body, bg=CARD)
        row.pack(anchor="w", pady=(int(round(6 * SCALE)), 0))
        self.swatches = {}
        for key in COLOR_KEYS:
            info = COLORS[key]
            b = tk.Button(row, text=info["label"], font=app.fonts["swatch"], bg=info["tint"], fg=INK,
                          activebackground=info["tone"], activeforeground="#fff8ea", relief="flat", bd=2,
                          padx=int(round(9 * SCALE)), pady=int(round(5 * SCALE)),
                          command=lambda k=key: self._pick(k))
            b.pack(side="left", padx=(0, int(round(6 * SCALE))))
            self.swatches[key] = b
        self._pick(self.color)
        btns = tk.Frame(body, bg=CARD)
        btns.pack(fill="x", pady=(int(round(20 * SCALE)), 0))
        if box is not None:
            tk.Button(btns, text="删除盒子", command=self._delete, font=app.fonts["btn_small"], bg="#f3e7df",
                      fg=ACCENT_DARK, activebackground="#ecd8ce", relief="flat", padx=int(round(10 * SCALE)),
                      pady=int(round(7 * SCALE))).pack(side="left")
        tk.Button(btns, text="取消", command=self._close, font=app.fonts["btn_small"], bg="#ece4d4",
                  fg=INK2, activebackground="#e2d8c4", relief="flat", padx=int(round(12 * SCALE)),
                  pady=int(round(7 * SCALE))).pack(side="right", padx=(int(round(8 * SCALE)), 0))
        tk.Button(btns, text="保存" if box else "创建", command=self._save, font=app.fonts["btn_normal"],
                  bg=DARK, fg="#fff7ea", activebackground=ACCENT, activeforeground="#fff7ea", relief="flat",
                  padx=int(round(16 * SCALE)), pady=int(round(7 * SCALE))).pack(side="right")
        self.bind("<Return>", lambda e: self._save())
        self._present(focus=self.name_entry)
        self.name_entry.selection_range(0, "end")

    def _pick(self, key):
        self.color = key
        for k, b in self.swatches.items():
            b.configure(relief=("sunken" if k == key else "flat"), bd=(3 if k == key else 2))

    def _save(self):
        name = self.name_var.get().strip()
        if not name:
            self.error_var.set("名字不能为空。")
            return
        app = self.app
        try:
            if self.box is None:
                created = app.core.add_box(name, self.color)
                label = created["name"]
            else:
                app.core.update_box(self.box["id"], name=name, color=self.color)
                label = app.core._box(self.box["id"])["name"]
        except OrganizerError as exc:
            self.error_var.set(str(exc))
            return
        self._close()
        app.render_all()
        app.show_toast("已新建「%s」，按住标题栏或留白即可拖动。" % label if self.box is None else "已更新「%s」。" % label)

    def _delete(self):
        app = self.app
        box = self.box
        if box is None:
            return
        if app.settings["popup"].get("confirm_delete_box", True):
            if not messagebox.askokcancel("删除收纳盒", "删除「%s」只会解散盒子，不会删除或移动任何文件。\n\n盒子里的项目会回到「待归位」。" % box["name"], parent=self):
                return
        try:
            token = app.core.delete_box(box["id"])
        except OrganizerError as exc:
            self.error_var.set(str(exc))
            return
        self._close()
        app.render_all()
        app.show_toast("已删除「%s」，文件都还在待归位。" % box["name"], undo_token=token)


class OrganizePicker(_ScaledDialog):
    def __init__(self, app, preview):
        super().__init__(app.root)
        app._begin_modal(self)
        self._init_dialog(app, "按类型归位")
        self.vars = {}
        pad = int(round(26 * SCALE))
        body = tk.Frame(self, bg=CARD)
        body.pack(padx=pad, pady=int(round(22 * SCALE)), fill="both", expand=True)
        tk.Label(body, text="SMART SORT", font=app.fonts["dialog_kicker"], bg=CARD, fg=ACCENT,
                 anchor="w").pack(fill="x")
        tk.Label(body, text="按类型，各归其位。", font=app.fonts["dialog_title"], bg=CARD, fg=INK,
                 anchor="w").pack(fill="x", pady=(int(round(2 * SCALE)), 0))
        tk.Label(body, text="勾选想自动归位的类别；同名的已有盒子会被并入，不会新建重复盒子。",
                 font=app.fonts["small"], bg=CARD, fg=INK2, anchor="w").pack(fill="x", pady=(int(round(2 * SCALE)), int(round(10 * SCALE))))
        for g in preview["groups"]:
            var = tk.BooleanVar(value=True)
            self.vars[g["key"]] = var
            card = tk.Frame(body, bg=blend(COLORS[g["color"]]["tint"], CARD, 0.55), highlightthickness=1,
                            highlightbackground=LINE)
            card.pack(fill="x", pady=(0, int(round(6 * SCALE))))
            cb = tk.Checkbutton(card, text="%s   %d 项" % (g["name"], g["count"]), variable=var,
                                font=app.fonts["row"], bg=blend(COLORS[g["color"]]["tint"], CARD, 0.55), fg=INK,
                                activebackground=CARD, activeforeground=INK, selectcolor=COLORS[g["color"]]["tint"],
                                anchor="w", highlightthickness=0, bd=0, padx=int(round(10 * SCALE)),
                                pady=int(round(4 * SCALE)))
            cb.pack(fill="x", anchor="w")
            note = ("并入已有的「%s」" % g["name"]) if g["existing_box_id"] else "新建「%s」" % g["name"]
            sample = "、".join(g["samples"][:5])
            if g["count"] > 5:
                sample += " 等"
            tk.Label(card, text="%s · %s" % (note, sample), font=app.fonts["row_small"], bg=blend(COLORS[g["color"]]["tint"], CARD, 0.55),
                     fg=INK2, anchor="w", justify="left", wraplength=int(round(440 * SCALE))).pack(
                         fill="x", padx=int(round(32 * SCALE)), pady=(0, int(round(5 * SCALE))))
        self.error_var = tk.StringVar(value="")
        tk.Label(body, textvariable=self.error_var, font=app.fonts["field_error"], bg=CARD, fg=ACCENT_DARK,
                 anchor="w").pack(fill="x", pady=(int(round(2 * SCALE)), int(round(6 * SCALE))))
        btns = tk.Frame(body, bg=CARD)
        btns.pack(fill="x")
        tk.Button(btns, text="取消", command=self._close, font=app.fonts["btn_small"], bg="#ece4d4", fg=INK2,
                  activebackground="#e2d8c4", relief="flat", padx=int(round(12 * SCALE)),
                  pady=int(round(7 * SCALE))).pack(side="right", padx=(int(round(8 * SCALE)), 0))
        self.confirm_btn = tk.Button(btns, text="归位所选", command=self._confirm, font=app.fonts["btn_normal"],
                                     bg=DARK, fg="#fff7ea", activebackground=ACCENT, activeforeground="#fff7ea",
                                     relief="flat", padx=int(round(16 * SCALE)), pady=int(round(7 * SCALE)))
        self.confirm_btn.pack(side="right")
        self.bind("<Return>", lambda e: self._confirm())
        self._present(focus=self.confirm_btn)

    def _confirm(self):
        keys = [k for k, v in self.vars.items() if v.get()]
        if not keys:
            self.error_var.set("至少选择一组。")
            return
        app = self.app
        try:
            summary = app.core.organize(keys)
        except OrganizerError as exc:
            self.error_var.set(str(exc))
            return
        if not summary:
            self.error_var.set("没有可以归位的项目。")
            return
        token = app.core.last_undo["token"] if app.core.last_undo else None
        self._close()
        app.render_all()
        app.show_toast("已把 %d 项按类型归位。" % summary["total"], undo_token=token)


STARTUP_LOG_MAX_BYTES = 256 * 1024
DEFAULT_MUTEX_NAME = "Local\\GuiweiDesktopOverlay"


def log_startup(data_dir, message):
    """极早期诊断日志（data/startup.log），永不因日志 I/O 失败而中断启动。"""
    try:
        target_dir = Path(data_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        log_path = target_dir / "startup.log"
        if log_path.exists() and log_path.stat().st_size > STARTUP_LOG_MAX_BYTES:
            try:
                raw_tail = log_path.read_bytes()[-STARTUP_LOG_MAX_BYTES // 2:]
                tail = raw_tail.decode("utf-8", errors="ignore")
                nl = tail.find("\n")
                if nl != -1 and nl + 1 < len(tail):
                    tail = tail[nl + 1:]
                log_path.write_text(tail, encoding="utf-8")
            except Exception:
                pass
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{stamp}] [pid={os.getpid()}] {message}\n"
        with log_path.open("a", encoding="utf-8") as fp:
            fp.write(line)
    except Exception:
        pass


def _raw_work_area_rect():
    """读取系统原始工作区矩形，判断桌面壳是否已建立有效屏幕尺寸。"""
    class R(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]
    r = R()
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    ok = bool(user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0))
    return ok, (int(r.l), int(r.t), int(r.r - r.l), int(r.b - r.t))


def _check_desktop_shell_ready():
    """检查 explorer 桌面壳（Progman/SHELLDLL_DefView）与有效工作区是否就绪。"""
    progman = user32.FindWindowW("Progman", None)
    defview = _desktop_defview()
    ok, rect = _raw_work_area_rect()
    work_ok = ok and rect[2] >= 400 and rect[3] >= 300
    ready = bool((progman or defview) and defview and work_ok)
    return ready, {
        "progman": int(progman or 0),
        "defview": int(defview or 0),
        "work_area": rect,
        "work_ok": work_ok,
    }


def wait_for_desktop_ready(
    timeout=15.0,
    poll_interval=0.08,
    *,
    check_fn=None,
    sleep_fn=time.sleep,
    clock_fn=time.monotonic,
):
    """开机自启时轮询等待桌面壳与有效工作区就绪，最多等待 timeout 秒。"""
    checker = check_fn or _check_desktop_shell_ready
    max_wait = max(0.0, float(timeout))
    interval = max(0.01, float(poll_interval))
    start = clock_fn()
    attempts = 0
    last_info = {}
    while True:
        attempts += 1
        try:
            ready, info = checker()
            last_info = info if isinstance(info, dict) else {}
        except Exception as exc:
            ready = False
            last_info = {"error": str(exc)}
        elapsed = max(0.0, clock_fn() - start)
        if ready:
            return {
                "ready": True,
                "elapsed": round(elapsed, 3),
                "attempts": attempts,
                **last_info,
            }
        if elapsed >= max_wait:
            return {
                "ready": False,
                "elapsed": round(elapsed, 3),
                "attempts": attempts,
                **last_info,
            }
        remain = max_wait - elapsed
        sleep_fn(min(interval, max(0.0, remain)))


def parse_args(argv):
    options = {
        "data_dir": None,
        "desktop": None,
        "no_hide_icons": False,
        "startup": False,
        "startup_timeout": 15.0,
        "startup_poll": 0.08,
        "mutex_name": DEFAULT_MUTEX_NAME,
        "open_settings": None,
    }
    i = 0
    while i < len(argv):
        if argv[i] == "--data-dir" and i + 1 < len(argv):
            options["data_dir"] = argv[i + 1]
            i += 2
        elif argv[i] == "--desktop" and i + 1 < len(argv):
            options["desktop"] = argv[i + 1]
            i += 2
        elif argv[i] == "--no-hide-icons":
            options["no_hide_icons"] = True
            i += 1
        elif argv[i] == "--startup":
            options["startup"] = True
            i += 1
        elif argv[i] == "--startup-timeout" and i + 1 < len(argv):
            try:
                options["startup_timeout"] = max(0.0, float(argv[i + 1]))
            except (TypeError, ValueError):
                pass
            i += 2
        elif argv[i] == "--startup-poll" and i + 1 < len(argv):
            try:
                options["startup_poll"] = max(0.01, float(argv[i + 1]))
            except (TypeError, ValueError):
                pass
            i += 2
        elif argv[i] == "--mutex-name" and i + 1 < len(argv):
            if argv[i + 1].strip():
                options["mutex_name"] = argv[i + 1].strip()
            i += 2
        elif argv[i] == "--open-settings":
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                options["open_settings"] = argv[i + 1].strip() or "appearance"
                i += 2
            else:
                options["open_settings"] = "appearance"
                i += 1
        else:
            i += 1
    if not options["data_dir"]:
        options["data_dir"] = os.environ.get("GUIWEI_DATA_DIR") or str(APP_DIR / "data")
    if not options["desktop"]:
        options["desktop"] = os.environ.get("GUIWEI_DESKTOP") or None
    return options


def enable_dpi_awareness():
    """必须在创建任何 Tk 窗口前调用，否则 Windows 会把整窗位图拉伸，字和图标都会糊。"""
    try:
        u = ctypes.WinDLL("user32", use_last_error=True)
        fn = u.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        if fn(ctypes.c_void_p(-4)):   # PER_MONITOR_AWARE_V2
            return
    except Exception:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def wake_event_name_for_mutex(mutex_name: str) -> str:
    """根据单实例互斥体名派生对应的可拖动芒星唤醒事件名。"""
    return f"{str(mutex_name or DEFAULT_MUTEX_NAME)}_WakeOrb"


def signal_existing_instance_wake_orb(mutex_name: str, data_dir: Path) -> str:
    """向已运行的归位实例发送重新唤出桌面可拖动芒星信号（事件为主、文件兜底）。"""
    ev_name = wake_event_name_for_mutex(mutex_name)
    try:
        kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.OpenEventW.restype = wintypes.HANDLE
        kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        kernel32.SetEvent.restype = wintypes.BOOL
        h_ev = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, ev_name)
        if h_ev:
            try:
                if kernel32.SetEvent(h_ev):
                    return "win32_event"
            finally:
                kernel32.CloseHandle(h_ev)
    except Exception:
        pass
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / ".wake_orb").write_text(str(time.time()), encoding="utf-8")
        return "wake_file"
    except Exception:
        return "none"


def main(argv=None):
    t_entry = time.monotonic()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    options = parse_args(raw_argv)
    data_dir = Path(options["data_dir"])
    mutex = None
    wake_event = None
    root = None
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        log_startup(
            data_dir,
            f"启动入口：argv={raw_argv!r} startup={options['startup']} app_dir={APP_DIR} data_dir={data_dir}",
        )
        try:
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            ctypes.set_last_error(0)
            mutex = kernel32.CreateMutexW(None, False, options["mutex_name"])
            last_err = ctypes.get_last_error()
            if last_err == 183:
                via = signal_existing_instance_wake_orb(options["mutex_name"], data_dir)
                log_startup(
                    data_dir,
                    f"检测到已有归位实例运行（mutex={options['mutex_name']}），已通过 {via} 通知唤出桌面可移动芒星。",
                )
                return 0
        except Exception as exc:
            mutex = None
            log_startup(data_dir, f"创建单实例互斥体异常（继续启动）：{exc!r}")

        try:
            kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateEventW.restype = wintypes.HANDLE
            wake_event = kernel32.CreateEventW(
                None,
                False,
                False,
                wake_event_name_for_mutex(options["mutex_name"]),
            )
        except Exception:
            wake_event = None
        if wake_event:
            options["wake_event_handle"] = wake_event

        if options["startup"]:
            wait_res = wait_for_desktop_ready(
                timeout=options["startup_timeout"],
                poll_interval=options["startup_poll"],
            )
            log_startup(data_dir, f"开机桌面就绪等待结果：{wait_res}")

        if not os.environ.get("GUIWEI_SKIP_STARTUP_HEAL"):
            try:
                heal_res = StartupManager(APP_DIR).heal_path_if_needed()
                if heal_res.get("healed"):
                    log_startup(
                        data_dir,
                        f"开机自启路径已自愈：{heal_res.get('old_command')} -> {heal_res.get('new_command')}",
                    )
                elif heal_res.get("error"):
                    log_startup(data_dir, f"开机自启路径检查异常：{heal_res.get('error')}")
            except Exception as exc:
                log_startup(data_dir, f"开机自启路径自愈异常：{exc!r}")

        enable_dpi_awareness()
        root = tk.Tk()
        app = DesktopApp(root, options)

        def _attach_ripple_plugin():
            if getattr(app, "_quitting", False):
                return
            try:
                import ripple_plugin
                ripple_plugin.attach(app)
            except Exception:
                app.core.log_error("波纹插件加载失败：\n" + traceback.format_exc())

        root.after(600, _attach_ripple_plugin)
        elapsed_ms = int(round((time.monotonic() - t_entry) * 1000))
        log_startup(data_dir, f"桌面悬浮层初始化完成（耗时 {elapsed_ms} ms），进入主事件循环。")
        root.mainloop()
        log_startup(data_dir, "桌面悬浮层正常退出。")
        return 0
    except Exception:
        tb = traceback.format_exc()
        log_startup(data_dir, f"桌面层启动未捕获异常：\n{tb}")
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            with (data_dir / "error.log").open("a", encoding="utf-8") as fp:
                fp.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] 桌面层启动失败：\n{tb}\n")
        except Exception:
            pass
        if not options.get("startup"):
            try:
                messagebox.showerror("归位", "桌面悬浮层启动失败，详情已写入 data\\error.log。")
            except Exception:
                pass
        return 1
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        if wake_event:
            try:
                kernel32.CloseHandle(wake_event)
            except Exception:
                pass
        if mutex:
            try:
                kernel32.CloseHandle(mutex)
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
