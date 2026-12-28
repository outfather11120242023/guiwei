# -*- coding: utf-8 -*-
"""归位 · 桌面宠物模块（融合原「小露」水滴桌宠与东方美学 4 套像素伴侣）。"""

from __future__ import annotations

import ctypes
import os
import random
import time
import tkinter as tk
import traceback
from ctypes import wintypes as wt
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageTk

KEY = (1, 2, 3)  # 桌面透明色抠图键

GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
GW_HWNDPREV = 3
HWND_TOP = 0
HWND_BOTTOM = 1
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
WS_EX_TOPMOST = 0x00000008
SW_SHOWNOACTIVATE = 4
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_NOOWNERZORDER = 0x0200

PET_STYLE_ORDER = ("xiaolu", "cinnabar_cat", "ink_mochi", "paper_crane")

PET_STYLE_META: dict[str, dict[str, Any]] = {
    "xiaolu": {
        "key": "xiaolu",
        "label": "小露",
        "subtitle": "水滴精灵",
        "description": "原版清透水滴伴侣，可在收纳盒顶部与任务栏上沿漫步、随音乐轻快蹦跳。",
        "art": (
            ".........oo.........",
            "........obbo........",
            "........obbo........",
            ".......obbbbo.......",
            "......obbbbbbo......",
            ".....obwwbbbbbo.....",
            "....obwwbbbbbbbo....",
            "...obwwbbbbbbbbbo...",
            "...obwbbbbbbbbbbo...",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbdo..",
            "..obbbbbbbbbbbbddo..",
            "...obbbbbbbbbbddo...",
            "....oddbbbbbbddo....",
            ".....ooddddddoo.....",
            ".......oooooo.......",
        ),
        "colors": {
            "o": (34, 92, 134),
            "b": (116, 205, 238),
            "w": (232, 251, 255),
            "d": (74, 164, 214),
        },
        "eye": (20, 40, 64),
        "eye_shine": (255, 255, 255),
        "cheek": (246, 152, 176),
        "mouth": (20, 40, 64),
        "z_color": (126, 198, 235),
        "eye_y": 10,
        "cheek_y": 13,
        "mouth_y": 14,
    },
    "cinnabar_cat": {
        "key": "cinnabar_cat",
        "label": "朱砂灵猫",
        "subtitle": "案头瑞猫",
        "description": "宣纸暖白配朱砂耳饰的像素灵猫，灵动俏皮，契合归位印章红调。",
        "art": (
            "....oo........oo....",
            "...orro......orro...",
            "...obro......orbo...",
            "..obbbboooooobbbbo..",
            "..obwwwbbbbbbbbwbo..",
            "..obwbbbbbbbbbbwbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "...obbbbbbbbbbbbo...",
            "...orrrrrrrrrrrro...",
            "...obrrbbbbbbbrbo...",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbdo..",
            "...obbbbbbbbbbddo...",
            "....oddbbbbbbddo....",
            ".....ooddddddoo.....",
            ".......oooooo.......",
        ),
        "colors": {
            "o": (74, 37, 28),
            "b": (248, 241, 228),
            "w": (255, 253, 248),
            "d": (223, 208, 184),
            "r": (198, 80, 47),
        },
        "eye": (43, 30, 26),
        "eye_shine": (255, 253, 248),
        "cheek": (238, 148, 148),
        "mouth": (120, 48, 34),
        "z_color": (198, 80, 47),
        "eye_y": 6,
        "cheek_y": 9,
        "mouth_y": 9,
    },
    "ink_mochi": {
        "key": "ink_mochi",
        "label": "墨玉团子",
        "subtitle": "松烟青团",
        "description": "圆润温软的墨玉青团配头顶嫩芽，安静蹲守桌面陪伴整理。",
        "art": (
            "........g..g........",
            ".......ggooog.......",
            "........goo.........",
            "......oooooooo......",
            "....oobbbbbbbboo....",
            "...obwwbbbbbbbbbo...",
            "..obwwbbbbbbbbbbbo..",
            "..obwbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbbo..",
            "..obbbbbbbbbbbbbdo..",
            "..obbbbbbbbbbbbddo..",
            "..obbbbbbbbbbbbddo..",
            "...obbbbbbbbbbddo...",
            "....oddbbbbbbddo....",
            ".....ooddddddoo.....",
            ".......oooooo.......",
        ),
        "colors": {
            "o": (28, 34, 32),
            "b": (64, 78, 74),
            "w": (216, 230, 226),
            "d": (42, 52, 49),
            "g": (109, 163, 123),
        },
        "eye": (247, 243, 232),
        "eye_shine": (255, 255, 255),
        "cheek": (226, 134, 126),
        "mouth": (232, 225, 212),
        "z_color": (109, 163, 123),
        "eye_y": 9,
        "cheek_y": 12,
        "mouth_y": 13,
    },
    "paper_crane": {
        "key": "paper_crane",
        "label": "纸鹤书童",
        "subtitle": "折纸仙鹤",
        "description": "素白折纸翼配朱砂翼尖的像素纸鹤，轻盈停驻于各收纳盒上方。",
        "art": (
            ".........oo.........",
            "........orro........",
            ".......orbbro.......",
            "......obwwwwbo......",
            ".ooo..obbbbbbo..ooo.",
            "orrbo.obbbbbbo.obrro",
            ".obbboobbbbbboobbbo.",
            "..obbbbbbbbbbbbbbo..",
            "..obwwbbbbbbbbddbo..",
            "...obbbbbbbbbddbo...",
            "...obbbbbbbbbddo....",
            "....obbbbbbbbdo.....",
            "....obbbbbbbddo.....",
            ".....obbbbbddo......",
            ".....obbbbbddo......",
            "......obbbddo.......",
            "......oddbddo.......",
            ".......ooddo........",
            "........ooo.........",
        ),
        "colors": {
            "o": (59, 73, 88),
            "b": (251, 247, 238),
            "w": (255, 255, 255),
            "d": (204, 214, 222),
            "r": (198, 80, 47),
        },
        "eye": (38, 46, 56),
        "eye_shine": (255, 255, 255),
        "cheek": (238, 168, 158),
        "mouth": (198, 80, 47),
        "z_color": (92, 118, 146),
        "eye_y": 6,
        "cheek_y": 9,
        "mouth_y": 10,
    },
}


def get_pet_style_meta(style: str | None) -> dict[str, Any]:
    """返回桌宠形象元信息，未知样式回退小露。"""
    key = style if style in PET_STYLE_META else "xiaolu"
    return PET_STYLE_META[key]


def render_pet_frame_rgba(
    style: str = "xiaolu",
    face: str = "open",
    squash: int = 0,
    look: int = 0,
    mark: str | None = None,
    pixel_scale: int = 1,
) -> Image.Image:
    """绘制单帧桌宠透明 RGBA 图像（24x28 逻辑像素矩阵再按最近邻放大）。"""
    meta = get_pet_frame_meta = get_pet_style_meta(style)
    art = meta["art"]
    colors = meta["colors"]
    eye_color = meta["eye"]
    eye_shine = meta["eye_shine"]
    cheek_color = meta["cheek"]
    mouth_color = meta["mouth"]
    z_color = meta["z_color"]
    eye_y = int(meta["eye_y"])
    cheek_y = int(meta["cheek_y"])
    mouth_y = int(meta["mouth_y"])

    body = Image.new("RGBA", (20, 19), (0, 0, 0, 0))
    for y, row in enumerate(art):
        for x, ch in enumerate(row):
            rgb = colors.get(ch)
            if rgb is not None:
                body.putpixel((x, y), rgb + (255,))

    d = ImageDraw.Draw(body)
    look_dx = max(-1, min(1, int(look)))
    for base_x in (6 + look_dx, 12 + look_dx):
        if face == "open":
            d.rectangle((base_x, eye_y, base_x + 1, eye_y + 2), fill=eye_color + (255,))
            d.point((base_x, eye_y), fill=eye_shine + (255,))
        elif face == "closed":
            d.line((base_x, eye_y + 1, base_x + 1, eye_y + 1), fill=eye_color + (255,))
        else:
            d.point(
                [(base_x - 1, eye_y + 2), (base_x, eye_y + 1), (base_x + 1, eye_y + 1), (base_x + 2, eye_y + 2)],
                fill=eye_color + (255,),
            )

    d.point([(cx + look_dx, cheek_y) for cx in (4, 5, 14, 15)], fill=cheek_color + (255,))
    my_top = max(0, mouth_y - 1) if face == "happy" else mouth_y
    d.rectangle((9 + look_dx, my_top, 10 + look_dx, mouth_y), fill=mouth_color + (255,))

    sq = max(-1, min(1, int(squash)))
    bw = max(12, 20 + 2 * sq)
    bh = max(12, 19 - 2 * sq)
    body = body.resize((bw, bh), Image.NEAREST)

    canvas = Image.new("RGBA", (24, 28), (0, 0, 0, 0))
    canvas.paste(body, ((24 - bw) // 2, 28 - bh), body)

    md = ImageDraw.Draw(canvas)
    if mark == "heart":
        md.point(
            [
                (10, 1), (12, 1),
                (9, 2), (10, 2), (11, 2), (12, 2), (13, 2),
                (10, 3), (11, 3), (12, 3),
                (11, 4),
            ],
            fill=(240, 96, 128, 255),
        )
    elif mark and len(mark) >= 2 and mark[0] == "z":
        try:
            offset = int(mark[1:]) % 2
        except ValueError:
            offset = 0
        t = 2 + offset
        zc = z_color + (255,)
        md.line([(16, t), (19, t)], fill=zc)
        md.point([(18, t + 1), (17, t + 2)], fill=zc)
        md.line([(16, t + 3), (19, t + 3)], fill=zc)

    scale = max(1, int(pixel_scale))
    if scale > 1:
        canvas = canvas.resize((24 * scale, 28 * scale), Image.NEAREST)
    return canvas


def render_pet_frame_rgb(
    style: str = "xiaolu",
    face: str = "open",
    squash: int = 0,
    look: int = 0,
    mark: str | None = None,
    pixel_scale: int = 1,
    key: tuple[int, int, int] = KEY,
) -> Image.Image:
    """将桌宠 RGBA 帧合成为带色键背景的 RGB 图像（供 Tk -transparentcolor 使用）。"""
    rgba = render_pet_frame_rgba(
        style=style,
        face=face,
        squash=squash,
        look=look,
        mark=mark,
        pixel_scale=pixel_scale,
    )
    rgb = Image.new("RGB", rgba.size, key)
    rgb.paste(rgba, (0, 0), rgba)
    return rgb


def _bind_user32_signatures(user32: Any) -> Any:
    """显式绑定 64 位安全的 user32 Win32 API 参数与返回类型。"""
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wt.HWND

    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int

    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD

    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetWindowRect.restype = wt.BOOL

    user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
    user32.GetWindow.restype = wt.HWND

    user32.SetWindowPos.argtypes = [
        wt.HWND,
        wt.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wt.UINT,
    ]
    user32.SetWindowPos.restype = wt.BOOL

    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL

    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL

    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsIconic.restype = wt.BOOL

    if hasattr(user32, "GetWindowLongPtrW") and hasattr(user32, "SetWindowLongPtrW"):
        user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
        user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    else:
        user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
    return user32


def _apply_pet_exstyle(user32: Any, child_hwnd: int) -> int:
    """返回顶层 HWND 并附加 WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW。"""
    root_hwnd = int(user32.GetAncestor(wt.HWND(child_hwnd), 2) or child_hwnd)
    gwl_exstyle = -20
    flags = 0x08000000 | 0x00000080  # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    if hasattr(user32, "GetWindowLongPtrW") and hasattr(user32, "SetWindowLongPtrW"):
        cur = int(user32.GetWindowLongPtrW(wt.HWND(root_hwnd), gwl_exstyle))
        user32.SetWindowLongPtrW(wt.HWND(root_hwnd), gwl_exstyle, cur | flags)
    else:
        cur = int(user32.GetWindowLongW(wt.HWND(root_hwnd), gwl_exstyle))
        user32.SetWindowLongW(wt.HWND(root_hwnd), gwl_exstyle, cur | flags)
    return root_hwnd


def plan_pet_zorder_insert_after(
    pet_hwnd: int,
    overlay_hwnd: int,
    z_order_hwnds: list[int] | tuple[int, ...],
) -> tuple[bool, int | None]:
    """计算桌面层模式下桌宠的 SetWindowPos insert_after 目标，返回 (need_reposition, insert_after)。

    目标是让桌宠严格位于收纳盒画布 overlay_hwnd 的正上方一层（不被收纳盒挡住），
    同时位于一切普通应用窗口之下（不遮挡浏览器、编辑器、游戏等软件）。
    """
    ov = int(overlay_hwnd or 0)
    pet = int(pet_hwnd or 0)
    if not ov:
        return True, HWND_BOTTOM

    zlist = [int(h) for h in z_order_hwnds if h]
    if ov not in zlist:
        return True, HWND_TOP

    idx_ov = zlist.index(ov)
    if pet and idx_ov > 0 and zlist[idx_ov - 1] == pet:
        return False, None

    for idx in range(idx_ov - 1, -1, -1):
        cand = zlist[idx]
        if cand and cand != pet:
            return True, cand
    return True, HWND_TOP


class DesktopPet:
    """归位桌面宠物控制器：支持多形象切换、收纳盒顶边漫步、音乐律动与全屏避让。"""

    def __init__(
        self,
        app: Any,
        config: dict[str, Any] | None = None,
        *,
        fullscreen_provider: Callable[[], bool] | None = None,
    ):
        self.app = app
        self._fullscreen_provider = fullscreen_provider
        self._headless = getattr(app, "_win32_backend", None) is not None
        self.s = max(1.0, min(4.0, float(app.root.winfo_fpixels("1i")) / 96.0))

        cfg = config if isinstance(config, dict) else (app.settings.get("pet") if isinstance(getattr(app, "settings", None), dict) else {})
        self.style = self._clean_style(cfg.get("style"))
        self.scale_percent = self._clean_scale_percent(cfg.get("scale_percent", 100))
        self.dock_position = self._clean_dock_position(cfg.get("dock_position", "bottom_right"))
        self.hide_on_fullscreen = bool(cfg.get("hide_on_fullscreen", True))
        self.interactive = bool(cfg.get("interactive", True))
        self.always_on_top = bool(cfg.get("always_on_top", False))
        self.music_reactive = bool(cfg.get("music_reactive", True))
        self._desktop_host = 0
        self._zorder_backend = getattr(app, "_win32_backend", None)
        self._need_notopmost_reset = True

        self.k = 3
        self.W = 72
        self.H = 84
        self._recompute_size()

        key_hex = "#%02x%02x%02x" % KEY
        self.win = tk.Toplevel(app.root)
        self.win.overrideredirect(True)
        self.win.configure(bg=key_hex)
        try:
            self.win.attributes("-transparentcolor", key_hex)
        except Exception:
            pass
        try:
            self.win.attributes("-topmost", self.always_on_top)
        except Exception:
            pass

        self.top = tk.BooleanVar(self.win, self.always_on_top)
        self.label = tk.Label(self.win, bg=key_hex, bd=0, cursor=("hand2" if self.interactive else "arrow"))
        self.label.pack()

        self.user32 = None
        self.hwnd: int | None = None
        self.win.update_idletasks()
        if self._headless:
            self.hwnd = int(self.win.winfo_id())
            try:
                self.win.withdraw()
            except Exception:
                pass
        elif os.name == "nt":
            try:
                self.user32 = _bind_user32_signatures(ctypes.WinDLL("user32", use_last_error=True))
                self.hwnd = _apply_pet_exstyle(self.user32, int(self.win.winfo_id()))
            except Exception:
                self.hwnd = int(self.win.winfo_id())
        else:
            self.hwnd = int(self.win.winfo_id())

        self.x = float(app.wx + app.Wp * 0.82)
        self.y = float(app.wy + app.Hp)
        self.state = "idle"
        self.dir = 1
        self.vy = 0.0
        now = time.monotonic()
        self.last = now
        self.touched = now
        self.until = now + 2.0
        self.happy = 0.0
        self.landed = 0.0
        self.checked = 0.0
        self.hidden = False
        self.pos = ""
        self.press: tuple[float, float, float, float] | None = None
        self.photos: dict[tuple[Any, ...], ImageTk.PhotoImage] = {}
        self._closed = False
        self._tick_after: str | None = None

        self.reset_dock(jump=False)
        self.label.bind("<ButtonPress-1>", self.on_press)
        self.label.bind("<B1-Motion>", self.on_drag)
        self.label.bind("<ButtonRelease-1>", self.on_release)
        self.label.bind("<Button-3>", self.on_menu)
        self.sync_desktop_layer()
        self.tick()

    @staticmethod
    def _clean_style(value: Any) -> str:
        return value if value in PET_STYLE_META else "xiaolu"

    @staticmethod
    def _clean_scale_percent(value: Any) -> int:
        try:
            iv = int(round(float(value)))
        except (TypeError, ValueError):
            return 100
        return max(80, min(150, iv))

    @staticmethod
    def _clean_dock_position(value: Any) -> str:
        return value if value in ("bottom_right", "bottom_left", "free") else "bottom_right"

    def _recompute_size(self) -> None:
        base_k = max(3.0, 3.5 * self.s)
        self.k = max(2, int(round(base_k * (self.scale_percent / 100.0))))
        self.W = 24 * self.k
        self.H = 28 * self.k

    def _walk_bounds(self) -> tuple[float, float]:
        a = self.app
        half = 10.0 * self.k
        min_x = float(a.wx) + half
        max_x = max(min_x, float(a.wx + a.Wp) - half)
        if self.dock_position == "bottom_right":
            left = max(min_x, float(a.wx) + float(a.Wp) * 0.55)
            return (min(left, max_x), max_x)
        if self.dock_position == "bottom_left":
            right = min(max_x, float(a.wx) + float(a.Wp) * 0.45)
            return (min_x, max(min_x, right))
        return (min_x, max_x)

    def _dock_origin_x(self) -> float:
        a = self.app
        half = 10.0 * self.k
        min_x = float(a.wx) + half
        max_x = max(min_x, float(a.wx + a.Wp) - half)
        if self.dock_position == "bottom_left":
            target = float(a.wx) + float(a.Wp) * 0.18
        elif self.dock_position == "free":
            target = float(a.wx) + float(a.Wp) * 0.70
        else:
            target = float(a.wx) + float(a.Wp) * 0.82
        return min(max(target, min_x), max_x)

    def _sync_geometry_now(self) -> None:
        if self._closed:
            return
        try:
            if not self.win.winfo_exists():
                return
        except Exception:
            return
        x = -32000 if (self.hidden and self.hide_on_fullscreen) else int(round(self.x - self.W / 2))
        y = int(round(self.y - self.H))
        pos = f"+{x}+{y}"
        if pos != self.pos:
            self.pos = pos
            if not self._headless:
                self.win.geometry(pos)

    def surfaces(self) -> list[tuple[float, float, float]]:
        """能站的地方：任务栏上沿和各收纳盒顶边，(高度, 左, 右)。"""
        a, s = self.app, self.s
        out: list[tuple[float, float, float]] = [(float(a.wy + a.Hp), float(a.wx), float(a.wx + a.Wp))]
        panel_rects = getattr(a, "panel_rects", None) or {}
        for x, y, w, _h in panel_rects.values():
            if y * s >= self.H * 0.7:
                out.append((float(a.wy + y * s), float(a.wx + x * s), float(a.wx + (x + w) * s)))
        return out

    def step(self, t: float, dt: float, music: bool) -> None:
        a = self.app
        if self.state == "drag":
            return
        if self.state == "fall":
            self.vy += 2200.0 * self.s * dt
            new_y = self.y + self.vy * dt
            hits = [top for top, left, right in self.surfaces() if left <= self.x <= right and self.y - 1.0 <= top <= new_y]
            if self.vy > 0 and hits:
                self.y = min(hits)
                self.state = "idle"
                self.vy = 0.0
                self.landed = t + 0.2
                self.until = t + 1.5
            else:
                self.y = min(new_y, float(a.wy + a.Hp))
            return

        if not any(abs(top - self.y) < 2.0 and left <= self.x <= right for top, left, right in self.surfaces()):
            self.state = "fall"
            self.vy = 0.0
            return

        if music:
            self.touched = t
            if self.state == "sleep":
                self.state = "idle"

        if self.state == "walk":
            lo, hi = self._walk_bounds()
            nx = self.x + self.dir * 45.0 * self.s * dt
            if lo <= nx <= hi:
                self.x = nx
            elif self.x < lo and nx > self.x:
                self.x = nx
            elif self.x > hi and nx < self.x:
                self.x = nx
            else:
                min_edge = float(a.wx) + 10.0 * self.k
                max_edge = max(min_edge, float(a.wx + a.Wp) - 10.0 * self.k)
                self.x = min(max(self.x, min_edge), max_edge)
                self.dir = -self.dir

        if self.state != "sleep" and t >= self.until:
            if t - self.touched > 90.0:
                self.state = "sleep"
            else:
                self.state = "walk" if random.random() < 0.45 else "idle"
                lo, hi = self._walk_bounds()
                if self.x < lo:
                    self.dir = 1
                elif self.x > hi:
                    self.dir = -1
                else:
                    self.dir = random.choice((-1, 1))
                self.until = t + random.uniform(1.5, 4.5)

    def pose(self, t: float, music: bool) -> tuple[str, int, int, str | None]:
        face = "closed" if t % 3.7 < 0.15 else "open"
        squash = int(t * 1.2) % 2
        look = 0
        mark: str | None = None
        if self.state == "walk":
            squash = int(t * 6) % 2
            look = self.dir
        elif self.state in ("fall", "drag"):
            squash = -1
        elif self.state == "sleep":
            face = "closed"
            mark = f"z{int(t * 1.5) % 2}"
        if music and self.state in ("idle", "walk"):
            face = "happy"
            squash = 1 if int(t * 4) % 2 else -1
        if t < self.landed:
            squash = 1
        if t < self.happy:
            face = "happy"
            mark = "heart"
        return face, squash, look, mark

    def fullscreen(self) -> bool:
        if not self.hide_on_fullscreen:
            return False
        if self._fullscreen_provider is not None:
            try:
                return bool(self._fullscreen_provider())
            except Exception:
                return False
        if self._headless or self.user32 is None or os.name != "nt":
            return False
        try:
            u = self.user32
            hwnd = u.GetForegroundWindow()
            if not hwnd:
                return False
            name = ctypes.create_unicode_buffer(64)
            pid = wt.DWORD()
            rect = wt.RECT()
            u.GetClassNameW(hwnd, name, 64)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid() or name.value in ("Progman", "WorkerW", "#32769"):
                return False
            u.GetWindowRect(hwnd, ctypes.byref(rect))
            return (
                rect.left <= 0
                and rect.top <= 0
                and rect.right >= self.win.winfo_screenwidth()
                and rect.bottom >= self.win.winfo_screenheight()
            )
        except Exception:
            return False

    def _is_music_playing(self) -> bool:
        if not self.music_reactive:
            return False
        cap = getattr(getattr(self.app, "ripple_plugin", None), "capture", None)
        if cap is None:
            return False
        thread = getattr(cap, "_thread", None)
        if thread is not None:
            try:
                if not thread.is_alive():
                    return False
            except Exception:
                return False
        return bool(getattr(cap, "playing", False))

    def tick(self) -> None:
        self._tick_after = None
        if self._closed or getattr(self.app, "_quitting", False):
            return
        try:
            if not self.win.winfo_exists():
                return
        except Exception:
            return

        try:
            t = time.monotonic()
            dt = min(0.1, max(0.0, t - self.last))
            self.last = t
            if t >= self.checked:
                self.checked = t + 1.0
                self.hidden = self.fullscreen()

            music = self._is_music_playing()
            self.step(t, dt, music)
            frame_key = (self.style, self.k) + self.pose(t, music)
            if frame_key not in self.photos:
                face, squash, look, mark = frame_key[2:]
                rgb = render_pet_frame_rgb(
                    style=self.style,
                    face=face,
                    squash=squash,
                    look=look,
                    mark=mark,
                    pixel_scale=self.k,
                    key=KEY,
                )
                self.photos[frame_key] = ImageTk.PhotoImage(rgb, master=self.win)
            self.label.configure(image=self.photos[frame_key])
            self._sync_geometry_now()
        except Exception:
            core = getattr(self.app, "core", None)
            if core is not None and hasattr(core, "log_error"):
                try:
                    core.log_error("桌宠出错：\n" + traceback.format_exc())
                except Exception:
                    pass
            self.close()
            return

        if not self._closed and not getattr(self.app, "_quitting", False):
            delay_ms = 250 if (self.hidden and self.hide_on_fullscreen) or self._is_desktop_occluded_background() else 50
            self._tick_after = self.app.root.after(delay_ms, self.tick)

    def _is_desktop_occluded_background(self) -> bool:
        """非置顶桌面层模式下，若可见性控制器已确认外部应用覆盖桌面，则放宽重绘节拍省 CPU。"""
        if self.always_on_top:
            return False
        ctrl = getattr(self.app, "_orb_vis_ctrl", None) or getattr(self.app, "_toolbar_ctrl", None)
        if ctrl is not None and hasattr(ctrl, "visible") and not getattr(ctrl, "visible", True):
            if getattr(ctrl, "last_reason", "") in ("user_hidden", "suppressed_by_settings"):
                return False
            return not getattr(ctrl, "modal_open", False)
        return False

    def _set_win32_owner(self, host_hwnd: int) -> None:
        if not self.hwnd:
            return
        target = int(host_hwnd or 0)
        if target == self.hwnd or target == self._desktop_host:
            return
        if self._zorder_backend is not None:
            self._zorder_backend.set_window_long(self.hwnd, GWLP_HWNDPARENT, target)
            self._desktop_host = target
            return
        if self.user32 is None or os.name != "nt":
            return
        try:
            if hasattr(self.user32, "SetWindowLongPtrW"):
                self.user32.SetWindowLongPtrW(wt.HWND(self.hwnd), GWLP_HWNDPARENT, target)
            else:
                self.user32.SetWindowLongW(wt.HWND(self.hwnd), GWLP_HWNDPARENT, target)
            self._desktop_host = target
        except Exception:
            pass

    def _find_prev_window_win32(self, overlay_hwnd: int) -> int | None:
        if self.user32 is None or not overlay_hwnd:
            return None
        cur = int(overlay_hwnd)
        seen = {cur}
        for _ in range(12):
            prev = int(self.user32.GetWindow(wt.HWND(cur), GW_HWNDPREV) or 0)
            if not prev:
                return HWND_TOP
            if prev == self.hwnd:
                if prev in seen:
                    break
                seen.add(prev)
                cur = prev
                continue
            return prev
        return HWND_TOP

    def _has_topmost_exstyle(self) -> bool:
        """检查当前桌宠窗口是否仍带有 Win32 WS_EX_TOPMOST 扩展样式。"""
        if not self.hwnd:
            return False
        if self._zorder_backend is not None:
            if hasattr(self._zorder_backend, "get_window_long"):
                try:
                    return bool(int(self._zorder_backend.get_window_long(self.hwnd, GWL_EXSTYLE)) & WS_EX_TOPMOST)
                except Exception:
                    return False
            return False
        if self.user32 is not None and os.name == "nt":
            try:
                if hasattr(self.user32, "GetWindowLongPtrW"):
                    ex = int(self.user32.GetWindowLongPtrW(wt.HWND(self.hwnd), GWL_EXSTYLE))
                else:
                    ex = int(self.user32.GetWindowLongW(wt.HWND(self.hwnd), GWL_EXSTYLE))
                return bool(ex & WS_EX_TOPMOST)
            except Exception:
                return False
        return False

    def sync_desktop_layer(self, overlay_hwnd: int = 0, desktop_host: int = 0) -> dict[str, Any]:
        """将桌宠严格锚定在桌面层面（overlay_hwnd 正上方、所有普通应用窗口下方）或置顶模式。"""
        if self._closed or not self.hwnd:
            return {"mode": "closed", "desktop_host": 0, "insert_after": None}

        ov = int(overlay_hwnd or getattr(self.app, "_overlay_hwnd", 0) or 0)
        ctrl_host = getattr(getattr(self.app, "_overlay_controller", None), "desktop_host", 0)
        host = int(desktop_host or ctrl_host or 0)

        if self.always_on_top:
            if self._desktop_host:
                self._set_win32_owner(0)
            self._need_notopmost_reset = True
            try:
                self.win.attributes("-topmost", True)
            except Exception:
                pass
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
            if self._zorder_backend is not None:
                self._zorder_backend.set_window_pos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
            elif self.user32 is not None and os.name == "nt":
                try:
                    self.user32.SetWindowPos(wt.HWND(self.hwnd), wt.HWND(HWND_TOPMOST), 0, 0, 0, 0, flags)
                except Exception:
                    pass
            return {"mode": "topmost", "desktop_host": 0, "insert_after": HWND_TOPMOST}

        # 桌面层模式：仅在需要清除置顶标记时调用 HWND_NOTOPMOST，避免每帧被 Tk/Windows 顶起
        need_clear_topmost = self._need_notopmost_reset or self._has_topmost_exstyle()

        if self._zorder_backend is not None:
            if not host and hasattr(self._zorder_backend, "find_desktop_host"):
                host = int(self._zorder_backend.find_desktop_host() or 0)
            if host:
                self._set_win32_owner(host)
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
            if need_clear_topmost:
                try:
                    self.win.attributes("-topmost", False)
                except Exception:
                    pass
                self._zorder_backend.set_window_pos(self.hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
                self._need_notopmost_reset = False
            z_order = list(self._zorder_backend.enum_top_level_windows())
            need_repo, insert_after = plan_pet_zorder_insert_after(self.hwnd, ov, z_order)
            if need_repo and insert_after is not None:
                self._zorder_backend.set_window_pos(self.hwnd, insert_after, 0, 0, 0, 0, flags)
            return {
                "mode": "desktop_layer",
                "desktop_host": self._desktop_host,
                "insert_after": insert_after,
            }

        if self.user32 is not None and os.name == "nt":
            if not host:
                try:
                    from win32_desktop import _get_default_backend
                    host = int(_get_default_backend().find_desktop_host() or 0)
                except Exception:
                    host = 0
            if host:
                self._set_win32_owner(host)
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
            try:
                if need_clear_topmost:
                    try:
                        self.win.attributes("-topmost", False)
                    except Exception:
                        pass
                    self.user32.SetWindowPos(wt.HWND(self.hwnd), wt.HWND(HWND_NOTOPMOST), 0, 0, 0, 0, flags)
                    self._need_notopmost_reset = False
                if not (self.hidden and self.hide_on_fullscreen):
                    if self.user32.IsIconic(wt.HWND(self.hwnd)) or not self.user32.IsWindowVisible(wt.HWND(self.hwnd)):
                        self.user32.ShowWindow(wt.HWND(self.hwnd), SW_SHOWNOACTIVATE)
                already_above = bool(ov and int(self.user32.GetWindow(wt.HWND(ov), GW_HWNDPREV) or 0) == self.hwnd)
                if ov and (not need_clear_topmost) and already_above:
                    return {"mode": "desktop_layer", "desktop_host": self._desktop_host, "insert_after": None}
                if ov:
                    # 同进程二步定位：先沉到 overlay 正下方确保低于一切外部应用，再把 overlay 放到桌宠正下方
                    self.user32.SetWindowPos(wt.HWND(self.hwnd), wt.HWND(ov), 0, 0, 0, 0, flags)
                    self.user32.SetWindowPos(wt.HWND(ov), wt.HWND(self.hwnd), 0, 0, 0, 0, flags)
                    return {
                        "mode": "desktop_layer",
                        "desktop_host": self._desktop_host,
                        "insert_after": ov,
                    }
                self.user32.SetWindowPos(wt.HWND(self.hwnd), wt.HWND(HWND_BOTTOM), 0, 0, 0, 0, flags)
                return {
                    "mode": "desktop_layer",
                    "desktop_host": self._desktop_host,
                    "insert_after": HWND_BOTTOM,
                }
            except Exception:
                return {"mode": "desktop_layer", "desktop_host": self._desktop_host, "insert_after": None}

        if need_clear_topmost:
            try:
                self.win.attributes("-topmost", False)
            except Exception:
                pass
            self._need_notopmost_reset = False
        return {"mode": "desktop_layer", "desktop_host": 0, "insert_after": None}

    def on_press(self, e: Any) -> None:
        if not self.interactive:
            return
        self.press = (float(e.x_root), float(e.y_root), float(e.x_root) - self.x, float(e.y_root) - self.y)

    def on_drag(self, e: Any) -> None:
        if not self.interactive or self.press is None:
            return
        px, py, ox, oy = self.press
        if self.state != "drag" and abs(float(e.x_root) - px) + abs(float(e.y_root) - py) < 5:
            return
        a = self.app
        half = 10.0 * self.k
        self.state = "drag"
        max_x = max(float(a.wx) + half, float(a.wx + a.Wp) - half)
        max_y = max(float(a.wy) + self.H * 0.7, float(a.wy + a.Hp))
        self.x = min(max(float(e.x_root) - ox, float(a.wx) + half), max_x)
        self.y = min(max(float(e.y_root) - oy, float(a.wy) + self.H * 0.7), max_y)
        self._sync_geometry_now()

    def on_release(self, e: Any) -> None:
        if not self.interactive:
            return
        self.press = None
        self.touched = time.monotonic()
        if self.state == "drag":
            self.vy = 0.0
        else:
            self.happy = self.touched + 1.2
            self.vy = -650.0 * self.s
        self.state = "fall"
        self.sync_desktop_layer()

    def poke(self) -> None:
        """逗一下桌宠：跳起并冒爱心。"""
        now = time.monotonic()
        self.touched = now
        self.until = now + 2.0
        self.happy = now + 1.2
        self.vy = -650.0 * self.s
        self.state = "fall"

    def toggle_sleep(self) -> str:
        """在打盹和清醒状态之间切换并返回新状态。"""
        now = time.monotonic()
        self.touched = now
        self.until = now + 2.0
        self.state = "idle" if self.state == "sleep" else "sleep"
        return self.state

    def reset_dock(self, *, jump: bool = True) -> None:
        """回到当前停靠位。"""
        a = self.app
        self.x = self._dock_origin_x()
        self.y = float(a.wy + a.Hp)
        self.touched = time.monotonic()
        self.until = self.touched + 2.0
        if jump:
            self.vy = -380.0 * self.s
            self.state = "fall"
        else:
            self.vy = 0.0
            self.state = "idle"
        self._sync_geometry_now()

    def apply_settings(self, config: dict[str, Any] | None) -> None:
        """热更新桌宠配置，必要时重建图像缓存并重排停靠。"""
        cfg = config if isinstance(config, dict) else {}
        new_style = self._clean_style(cfg.get("style", self.style))
        new_scale = self._clean_scale_percent(cfg.get("scale_percent", self.scale_percent))
        new_dock = self._clean_dock_position(cfg.get("dock_position", self.dock_position))
        new_hide_fs = bool(cfg.get("hide_on_fullscreen", self.hide_on_fullscreen))
        new_interactive = bool(cfg.get("interactive", self.interactive))
        new_topmost = bool(cfg.get("always_on_top", self.always_on_top))
        new_music = bool(cfg.get("music_reactive", self.music_reactive))

        need_redraw = (new_style != self.style) or (new_scale != self.scale_percent)
        dock_changed = new_dock != self.dock_position

        self.style = new_style
        self.scale_percent = new_scale
        self.dock_position = new_dock
        self.hide_on_fullscreen = new_hide_fs
        self.interactive = new_interactive
        self.always_on_top = new_topmost
        self.music_reactive = new_music

        if not self.hide_on_fullscreen:
            self.hidden = False

        if need_redraw:
            self._recompute_size()
            self.photos.clear()

        try:
            self.top.set(self.always_on_top)
        except Exception:
            pass
        if not self.always_on_top:
            self._need_notopmost_reset = True
        self.sync_desktop_layer()
        try:
            self.label.configure(cursor=("hand2" if self.interactive else "arrow"))
        except Exception:
            pass

        if dock_changed:
            self.reset_dock(jump=True)
        else:
            half = 10.0 * self.k
            a = self.app
            self.x = min(max(self.x, float(a.wx) + half), max(float(a.wx) + half, float(a.wx + a.Wp) - half))
            self._sync_geometry_now()

    def get_status_text(self) -> str:
        """返回供设置页展示的中文运行状态。"""
        prefix = "置顶运行中" if self.always_on_top else "桌面层运行中"
        if self.hidden and self.hide_on_fullscreen:
            return f"{prefix} · 全屏已避让"
        now = time.monotonic()
        if now < self.happy:
            return f"{prefix} · 开心互动中"
        if self.state == "sleep":
            return f"{prefix} · 正在打盹"
        if self.state == "walk":
            return f"{prefix} · 正在漫步"
        if self.state in ("fall", "drag"):
            return f"{prefix} · 移动中"
        return f"{prefix} · 悠闲待机"

    def _menu_toggle_topmost(self) -> None:
        want = bool(self.top.get())
        setter = getattr(self.app, "set_desktop_pet_field", None)
        if callable(setter):
            setter("always_on_top", want)
        else:
            self.always_on_top = want
            try:
                self.win.attributes("-topmost", want)
            except Exception:
                pass

    def _menu_disable_pet(self) -> None:
        setter = getattr(self.app, "set_desktop_pet_field", None)
        if callable(setter):
            setter("enabled", False)
        else:
            self.close()

    def on_menu(self, e: Any) -> None:
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label=("叫醒" if self.state == "sleep" else "睡觉"), command=self.toggle_sleep)
        menu.add_command(label="逗一下", command=self.poke)
        menu.add_command(label="回到停靠位", command=lambda: self.reset_dock(jump=True))
        menu.add_separator()
        menu.add_checkbutton(label="置顶于应用上方（默认仅桌面层）", variable=self.top, command=self._menu_toggle_topmost)
        if hasattr(self.app, "open_settings_dialog"):
            menu.add_command(label="打开桌宠设置...", command=lambda: self.app.open_settings_dialog("pet"))
        menu.add_command(label="关闭桌宠", command=self._menu_disable_pet)
        menu.tk_popup(int(e.x_root), int(e.y_root))

    def close(self) -> None:
        """幂等清理定时器并销毁桌宠窗口。"""
        if self._closed:
            return
        self._closed = True
        if self._tick_after is not None:
            try:
                self.app.root.after_cancel(self._tick_after)
            except Exception:
                pass
            self._tick_after = None
        self.photos.clear()
        if self._desktop_host:
            self._set_win32_owner(0)
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass


def attach(app: Any, config: dict[str, Any] | None = None) -> DesktopPet | None:
    """兼容插件挂载入口：挂载并返回 DesktopPet 实例。"""
    if os.name != "nt" and getattr(app, "_win32_backend", None) is None:
        return None
    existing = getattr(app, "desktop_pet", None) or getattr(app, "pet_plugin", None)
    if existing is not None:
        try:
            if existing.win.winfo_exists() and not existing._closed:
                return existing
        except Exception:
            pass
    pet = DesktopPet(app, config)
    app.desktop_pet = pet
    app.pet_plugin = pet
    return pet
