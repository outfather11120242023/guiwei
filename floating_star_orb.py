# -*- coding: utf-8 -*-
"""归位 · 桌面可自由拖动金色芒星入口（与《星月夜》最小化芒星同源）。"""

from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes as wt
import math
import time
import tkinter as tk
from typing import Any, Callable
import weakref

from PIL import Image, ImageTk

STARRY_ART_W = 1080
STARRY_CANVAS_W = 1220
ORB_BASE_RADIUS_LOGICAL = 22.0
ORB_BOX_LOGICAL = 136
ORB_HIT_RADIUS_LOGICAL = 40.0
ORB_DRAG_THRESHOLD_PX = 6
ORB_HOVER_SCALE = 1.06
ORB_IDLE_INTENSITY = 0.94
ORB_HOVER_INTENSITY = 1.0
ORB_FPS = 30
CHROMA = "#010203"

_P = ctypes.c_void_p
_I = ctypes.c_int
_U32 = ctypes.c_uint32
_LRESULT = ctypes.c_ssize_t
_WPARAM = ctypes.c_size_t
_LPARAM = ctypes.c_ssize_t
_HWND = wt.HWND

SW_HIDE = 0
SW_SHOWNA = 8
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_CAPTURECHANGED = 0x0215
WM_MOUSELEAVE = 0x02A3
MA_NOACTIVATE = 3
TME_LEAVE = 0x00000002
IDC_HAND = 32649

_ORB_CLASS = "GuiweiFloatingStarOrbWnd"
_WNDPROCTYPE = ctypes.WINFUNCTYPE(_LRESULT, _HWND, wt.UINT, _WPARAM, _LPARAM)
_ORB_REGISTERED = False
_ORB_WNDPROC_REF = None
_ORB_INSTANCES: dict[int, weakref.ref[FloatingStarOrb]] = {}
_RENDER_GOLDEN_ORB: Callable[..., Image.Image] | None = None


def compute_orb_scale(work_w: int) -> float:
    """与 StarrySettingsDialog 对齐缩放比例，保证最小化交棒时芒星尺寸一致。"""
    w = max(400.0, float(work_w or 1920))
    return max(1.0, min(1.42, (w * 0.56) / float(STARRY_ART_W), (w - 80.0) / float(STARRY_CANVAS_W)))


def compute_orb_box_px(orb_scale: float) -> int:
    """计算足以容纳完整旋转光晕的外包框像素尺寸。"""
    sc = max(0.5, min(4.0, float(orb_scale)))
    return max(48, int(round(ORB_BOX_LOGICAL * sc)))


def _unpack_lparam_xy(lp: int) -> tuple[int, int]:
    x = ctypes.c_short(lp & 0xFFFF).value
    y = ctypes.c_short((lp >> 16) & 0xFFFF).value
    return int(x), int(y)


def _orb_wndproc(hwnd, msg, wp, lp):
    ref = _ORB_INSTANCES.get(int(hwnd or 0))
    inst = ref() if ref is not None else None
    if inst is not None:
        handled, res = inst._handle_win32_message(msg, wp, lp)
        if handled:
            return res
    return _DEF_WNDPROC(hwnd, msg, wp, lp)


try:
    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
    _DEF_WNDPROC = _USER32.DefWindowProcW
    _DEF_WNDPROC.argtypes = [_HWND, wt.UINT, _WPARAM, _LPARAM]
    _DEF_WNDPROC.restype = _LRESULT
except Exception:
    _USER32 = None  # type: ignore[assignment]
    _DEF_WNDPROC = None  # type: ignore[assignment]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", _WNDPROCTYPE),
        ("cbClsExtra", _I),
        ("cbWndExtra", _I),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class _TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", _U32),
        ("dwFlags", _U32),
        ("hwndTrack", _HWND),
        ("dwHoverTime", _U32),
    ]


class _BitmapHeader(ctypes.Structure):
    _fields_ = [
        ("size", _U32),
        ("width", wt.LONG),
        ("height", wt.LONG),
        ("planes", wt.WORD),
        ("bits", wt.WORD),
        ("compression", _U32),
        ("image_size", _U32),
        ("xppm", wt.LONG),
        ("yppm", wt.LONG),
        ("used", _U32),
        ("important", _U32),
        ("colors", _U32 * 3),
    ]


class _Blend(ctypes.Structure):
    _fields_ = [
        ("op", ctypes.c_ubyte),
        ("flags", ctypes.c_ubyte),
        ("alpha", ctypes.c_ubyte),
        ("format", ctypes.c_ubyte),
    ]


def _bind(dll: Any, name: str, restype: Any, *argtypes: Any) -> Any:
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


def _get_render_golden_orb() -> Callable[..., Image.Image]:
    """延迟加载 render_golden_orb，避免 desktop.pyw 冷启动提前拉入重型模块。"""
    global _RENDER_GOLDEN_ORB
    if _RENDER_GOLDEN_ORB is None:
        from starry_settings import render_golden_orb
        _RENDER_GOLDEN_ORB = render_golden_orb
    return _RENDER_GOLDEN_ORB


def render_floating_orb_frame(
    size_px: int,
    now: float,
    *,
    orb_scale: float = 1.0,
    hovering: bool = False,
    pulse_boost: float = 0.0,
) -> Image.Image:
    """复用 starry_settings.render_golden_orb 生成同款旋转发光金色芒星 RGBA 图像。"""
    sz = max(48, int(round(size_px)))
    sc = max(0.5, min(4.0, float(orb_scale)))
    pb = max(0.0, min(1.0, float(pulse_boost)))
    base_r = ORB_BASE_RADIUS_LOGICAL * sc
    scale_mul = (ORB_HOVER_SCALE if hovering else 1.0) * (1.0 + 0.14 * pb)
    inten = min(1.0, (ORB_HOVER_INTENSITY if hovering else ORB_IDLE_INTENSITY) + 0.20 * pb)
    return _get_render_golden_orb()(sz, (sz * 0.5, sz * 0.5), base_r * scale_mul, float(now), intensity=inten)


class FloatingStarOrb:
    """桌面可自由拖动旋转金色芒星入口（支持真透明 Win32 分层窗口与 Tk 回退双模式）。"""

    EX_STYLE = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE

    def __init__(
        self,
        root: tk.Misc,
        *,
        x: int,
        y: int,
        size_px: int,
        orb_scale: float = 1.0,
        work_rect: tuple[int, int, int, int] = (0, 0, 1920, 1080),
        use_win32_layered: bool = True,
        on_click: Callable[[Any], Any] | None = None,
        on_right_click: Callable[[Any], Any] | None = None,
        on_drag_end: Callable[[int, int], Any] | None = None,
        on_hover_change: Callable[[bool], Any] | None = None,
        is_visible_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.root = root
        self.size_px = max(48, int(size_px))
        self.orb_scale = max(0.5, min(4.0, float(orb_scale)))
        self.work_rect = (
            int(work_rect[0]),
            int(work_rect[1]),
            max(1, int(work_rect[2])),
            max(1, int(work_rect[3])),
        )
        self.x, self.y = self._clamp_xy(int(x), int(y))
        self._on_click_cb = on_click
        self._on_right_click_cb = on_right_click
        self._on_drag_end_cb = on_drag_end
        self._on_hover_cb = on_hover_change
        self._is_visible_fn = is_visible_fn

        self.use_win32 = bool(use_win32_layered and _USER32 is not None)
        self.native_hwnd: int = 0
        self.hovering = False
        self._closed = False
        self._hidden = False
        self._tracking_leave = False
        self._dragging: tuple[int, int, int, int] | None = None
        self._drag_moved = False
        self._pulse_until = 0.0
        self._events: deque[tuple[str, int, int]] = deque(maxlen=128)
        self._after_id: str | None = None
        self.last_image: Image.Image | None = None

        self._dc = None
        self._bits = _P()
        self._dib = None
        self._old = None

        self._tk_win: tk.Toplevel | None = None
        self.canvas: tk.Canvas | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._canvas_img_id: int | None = None

        if self.use_win32:
            self._init_win32()
        else:
            self._init_tk_fallback()

        self.step(now=time.monotonic())
        self._schedule_tick(int(1000 / ORB_FPS))

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.x + self.size_px, self.y + self.size_px)

    def center_screen(self) -> tuple[float, float]:
        return (self.x + self.size_px * 0.5, self.y + self.size_px * 0.5)

    def _clamp_xy(self, x: int, y: int) -> tuple[int, int]:
        wx, wy, wp, hp = self.work_rect
        max_x = wx + max(0, wp - self.size_px)
        max_y = wy + max(0, hp - self.size_px)
        cx = max(wx, min(max_x, int(round(x))))
        cy = max(wy, min(max_y, int(round(y))))
        return cx, cy

    def _in_hit_circle(self, lx: float, ly: float) -> bool:
        half = self.size_px * 0.5
        hit_r = max(24.0, ORB_HIT_RADIUS_LOGICAL * self.orb_scale)
        return math.hypot(float(lx) - half, float(ly) - half) <= hit_r

    def _init_win32(self) -> None:
        user = _USER32
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        B = wt.BOOL

        self.GetModuleHandleW = _bind(k32, "GetModuleHandleW", _P, wt.LPCWSTR)
        self._hinstance = self.GetModuleHandleW(None)
        self.RegisterClassExW = _bind(user, "RegisterClassExW", wt.ATOM, ctypes.POINTER(_WNDCLASSEXW))
        self.CreateWindowExW = _bind(
            user, "CreateWindowExW", _HWND, _U32, wt.LPCWSTR, wt.LPCWSTR, _U32, _I, _I, _I, _I, _HWND, _P, _P, _P
        )
        self.DestroyWindow = _bind(user, "DestroyWindow", B, _HWND)
        self.ShowWindow = _bind(user, "ShowWindow", B, _HWND, _I)
        self.IsWindowVisible = _bind(user, "IsWindowVisible", B, _HWND)
        self.SetWindowPos = _bind(user, "SetWindowPos", B, _HWND, _HWND, _I, _I, _I, _I, _U32)
        self.UpdateLayeredWindow = _bind(user, "UpdateLayeredWindow", B, _HWND, _P, _P, _P, _P, _P, _U32, _P, _U32)
        self.TrackMouseEvent = _bind(user, "TrackMouseEvent", B, ctypes.POINTER(_TRACKMOUSEEVENT))
        self.GetCursorPos = _bind(user, "GetCursorPos", B, ctypes.POINTER(wt.POINT))
        self.SetCapture = _bind(user, "SetCapture", _HWND, _HWND)
        self.ReleaseCapture = _bind(user, "ReleaseCapture", B)
        self.LoadCursorW = _bind(user, "LoadCursorW", _P, _P, _P)
        self.SetCursor = _bind(user, "SetCursor", _P, _P)
        self._cur_hand = self.LoadCursorW(None, ctypes.c_void_p(IDC_HAND))

        self.CreateCompatibleDC = _bind(gdi, "CreateCompatibleDC", _P, _P)
        self.CreateDIBSection = _bind(gdi, "CreateDIBSection", _P, _P, _P, _U32, _P, _P, _U32)
        self.SelectObject = _bind(gdi, "SelectObject", _P, _P, _P)
        self.DeleteObject = _bind(gdi, "DeleteObject", B, _P)
        self.DeleteDC = _bind(gdi, "DeleteDC", B, _P)

        self._ensure_class()

        hwnd = self.CreateWindowExW(
            self.EX_STYLE,
            _ORB_CLASS,
            "guiwei-floating-star-orb",
            WS_POPUP,
            self.x,
            self.y,
            self.size_px,
            self.size_px,
            None,
            None,
            self._hinstance,
            None,
        )
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.native_hwnd = int(hwnd)
        _ORB_INSTANCES[self.native_hwnd] = weakref.ref(self)

        info = _BitmapHeader(size=40, width=self.size_px, height=-self.size_px, planes=1, bits=32)
        self._dc = self.CreateCompatibleDC(None)
        self._dib = self.CreateDIBSection(self._dc, ctypes.byref(info), 0, ctypes.byref(self._bits), None, 0)
        if not self._dib:
            self.destroy()
            raise OSError("无法创建桌面可拖动芒星画布")
        self._old = self.SelectObject(self._dc, self._dib)
        self.ShowWindow(self.native_hwnd, SW_SHOWNA)

    def _ensure_class(self) -> None:
        global _ORB_REGISTERED, _ORB_WNDPROC_REF
        if _ORB_REGISTERED:
            return
        _ORB_WNDPROC_REF = _WNDPROCTYPE(_orb_wndproc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = _ORB_WNDPROC_REF
        wc.hInstance = self._hinstance
        wc.hCursor = self._cur_hand
        wc.lpszClassName = _ORB_CLASS
        atom = self.RegisterClassExW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:
            raise ctypes.WinError(ctypes.get_last_error())
        _ORB_REGISTERED = True

    def _init_tk_fallback(self) -> None:
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.configure(bg=CHROMA)
        w.attributes("-topmost", True)
        try:
            w.attributes("-transparentcolor", CHROMA)
        except Exception:
            pass
        w.geometry(f"{self.size_px}x{self.size_px}+{self.x}+{self.y}")
        cv = tk.Canvas(
            w,
            width=self.size_px,
            height=self.size_px,
            bg=CHROMA,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        cv.pack()
        cv.bind("<Enter>", lambda _e: self._dispatch_hover(True))
        cv.bind("<Leave>", lambda _e: self._dispatch_hover(False))
        cv.bind("<ButtonPress-1>", self._tk_on_press)
        cv.bind("<B1-Motion>", self._tk_on_motion)
        cv.bind("<ButtonRelease-1>", self._tk_on_release)
        cv.bind("<Button-3>", self._tk_on_right_click)
        w.update_idletasks()
        self._tk_win = w
        self.canvas = cv

    def _tk_on_press(self, ev: Any) -> None:
        lx = int(getattr(ev, "x", 0))
        ly = int(getattr(ev, "y", 0))
        if not self._in_hit_circle(lx, ly):
            return
        sx = int(getattr(ev, "x_root", self.x + lx))
        sy = int(getattr(ev, "y_root", self.y + ly))
        self._dragging = (sx, sy, self.x, self.y)
        self._drag_moved = False

    def _tk_on_motion(self, ev: Any) -> None:
        if self._dragging is None:
            return
        sx0, sy0, wx0, wy0 = self._dragging
        sx = int(getattr(ev, "x_root", sx0))
        sy = int(getattr(ev, "y_root", sy0))
        if abs(sx - sx0) + abs(sy - sy0) > ORB_DRAG_THRESHOLD_PX:
            self._drag_moved = True
        self.move_to(wx0 + (sx - sx0), wy0 + (sy - sy0))

    def _tk_on_release(self, ev: Any) -> None:
        if self._dragging is None:
            return
        sx0, sy0, wx0, wy0 = self._dragging
        sx = int(getattr(ev, "x_root", sx0))
        sy = int(getattr(ev, "y_root", sy0))
        if abs(sx - sx0) + abs(sy - sy0) > ORB_DRAG_THRESHOLD_PX:
            self._drag_moved = True
            self.move_to(wx0 + (sx - sx0), wy0 + (sy - sy0))
        moved = self._drag_moved
        self._dragging = None
        self._drag_moved = False
        if moved:
            self._dispatch_drag_end(self.x, self.y)
        else:
            self._dispatch_click(ev)

    def _tk_on_right_click(self, ev: Any) -> None:
        self._dispatch_right_click(ev)

    def _handle_win32_message(self, msg: int, wp: int, lp: int) -> tuple[bool, int]:
        """Win32 WndProc 仅维护纯 Win32 状态并向 deque 入队，绝不重入 Tk/Tcl。"""
        if self._closed or not self.native_hwnd:
            return False, 0
        if msg == WM_MOUSEACTIVATE:
            return True, MA_NOACTIVATE
        if msg == WM_SETCURSOR:
            self.SetCursor(self._cur_hand)
            return True, 1
        if msg == WM_MOUSEMOVE:
            if self._dragging is not None:
                sx0, sy0, wx0, wy0 = self._dragging
                pt = wt.POINT()
                self.GetCursorPos(ctypes.byref(pt))
                if abs(pt.x - sx0) + abs(pt.y - sy0) > ORB_DRAG_THRESHOLD_PX:
                    self._drag_moved = True
                nx, ny = self._clamp_xy(wx0 + (pt.x - sx0), wy0 + (pt.y - sy0))
                self.x, self.y = nx, ny
                self.SetWindowPos(
                    self.native_hwnd,
                    None,
                    nx,
                    ny,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
                )
                return True, 0
            lx, ly = _unpack_lparam_xy(lp)
            if not self._tracking_leave:
                tme = _TRACKMOUSEEVENT(ctypes.sizeof(_TRACKMOUSEEVENT), TME_LEAVE, self.native_hwnd, 0)
                self.TrackMouseEvent(ctypes.byref(tme))
                self._tracking_leave = True
                self._events.append(("enter", lx, ly))
            return True, 0
        if msg == WM_MOUSELEAVE:
            self._tracking_leave = False
            self._events.append(("leave", 0, 0))
            return True, 0
        if msg == WM_LBUTTONDOWN:
            lx, ly = _unpack_lparam_xy(lp)
            if self._in_hit_circle(lx, ly):
                pt = wt.POINT()
                self.GetCursorPos(ctypes.byref(pt))
                self._dragging = (int(pt.x), int(pt.y), int(self.x), int(self.y))
                self._drag_moved = False
                self.SetCapture(self.native_hwnd)
            return True, 0
        if msg in (WM_LBUTTONUP, WM_CAPTURECHANGED):
            if self._dragging is not None:
                moved = bool(self._drag_moved)
                self._dragging = None
                self._drag_moved = False
                try:
                    self.ReleaseCapture()
                except Exception:
                    pass
                lx, ly = _unpack_lparam_xy(lp) if msg == WM_LBUTTONUP else (self.size_px // 2, self.size_px // 2)
                if moved:
                    self._events.append(("drag_end", int(self.x), int(self.y)))
                elif msg == WM_LBUTTONUP:
                    self._events.append(("click", lx, ly))
            return True, 0
        if msg == WM_RBUTTONDOWN:
            return True, 0
        if msg == WM_RBUTTONUP:
            lx, ly = _unpack_lparam_xy(lp)
            self._events.append(("right_click", lx, ly))
            return True, 0
        return False, 0

    def _dispatch_hover(self, hovering: bool) -> None:
        self.set_hover(hovering)
        if self._on_hover_cb is not None:
            self._on_hover_cb(bool(hovering))

    def _dispatch_click(self, ev: Any) -> None:
        if self._on_click_cb is not None:
            self._on_click_cb(ev)

    def _dispatch_right_click(self, ev: Any) -> None:
        if self._on_right_click_cb is not None:
            self._on_right_click_cb(ev)

    def _dispatch_drag_end(self, x: int, y: int) -> None:
        if self._on_drag_end_cb is not None:
            self._on_drag_end_cb(int(x), int(y))

    def drain_events(self) -> None:
        """在主线程安全消费 Win32 事件队列，绝不在 WndProc 内直接触发回调。"""
        while self._events:
            kind, p1, p2 = self._events.popleft()
            if kind == "enter":
                self._dispatch_hover(True)
            elif kind == "leave":
                self._dispatch_hover(False)
            elif kind == "drag_end":
                self._dispatch_drag_end(p1, p2)
            elif kind == "click":
                ev = type(
                    "_FloatingOrbEvent",
                    (),
                    {"x": p1, "y": p2, "x_root": self.x + p1, "y_root": self.y + p2},
                )()
                self._dispatch_click(ev)
            elif kind == "right_click":
                ev = type(
                    "_FloatingOrbEvent",
                    (),
                    {"x": p1, "y": p2, "x_root": self.x + p1, "y_root": self.y + p2},
                )()
                self._dispatch_right_click(ev)

    def move_to(self, x: int, y: int) -> tuple[int, int]:
        nx, ny = self._clamp_xy(x, y)
        self.x, self.y = nx, ny
        if self._closed:
            return nx, ny
        if self.use_win32 and self.native_hwnd:
            try:
                self.SetWindowPos(
                    self.native_hwnd,
                    None,
                    nx,
                    ny,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
                )
            except Exception:
                pass
        elif self._tk_win is not None:
            try:
                if self._tk_win.winfo_exists():
                    self._tk_win.geometry(f"{self.size_px}x{self.size_px}+{nx}+{ny}")
            except Exception:
                pass
        return nx, ny

    def move_center_to(self, cx: float, cy: float) -> tuple[int, int]:
        return self.move_to(
            int(round(float(cx) - self.size_px * 0.5)),
            int(round(float(cy) - self.size_px * 0.5)),
        )

    def pulse_highlight(self, duration: float = 0.9) -> None:
        self._pulse_until = max(self._pulse_until, time.monotonic() + max(0.1, float(duration)))
        if not self._closed:
            self.step(now=time.monotonic())

    def set_hover(self, hovering: bool) -> None:
        nxt = bool(hovering)
        if nxt == self.hovering:
            return
        self.hovering = nxt
        if not self._closed:
            self.step(now=time.monotonic())

    def show(self) -> None:
        if self._closed:
            return
        self._hidden = False
        if self.use_win32 and self.native_hwnd:
            try:
                self.ShowWindow(self.native_hwnd, SW_SHOWNA)
            except Exception:
                pass
        elif self._tk_win is not None:
            try:
                self._tk_win.deiconify()
            except Exception:
                pass

    def hide(self) -> None:
        if self._closed:
            return
        self._hidden = True
        if self.use_win32 and self.native_hwnd:
            try:
                self.ShowWindow(self.native_hwnd, SW_HIDE)
            except Exception:
                pass
        elif self._tk_win is not None:
            try:
                self._tk_win.withdraw()
            except Exception:
                pass

    withdraw = hide

    def _is_currently_visible(self) -> bool:
        if self._closed or self._hidden:
            return False
        if self._is_visible_fn is not None:
            try:
                if not self._is_visible_fn():
                    return False
            except Exception:
                pass
        if self.use_win32 and self.native_hwnd:
            try:
                return bool(self.IsWindowVisible(self.native_hwnd))
            except Exception:
                return True
        if self._tk_win is not None:
            try:
                return self._tk_win.state() not in ("withdrawn", "iconic")
            except Exception:
                return False
        return True

    def step(self, *, now: float | None = None) -> Image.Image | None:
        """渲染并呈现单帧动态金色芒星图像。"""
        if self._closed:
            return None
        t = time.monotonic() if now is None else float(now)
        pulse_boost = 0.0
        if self._pulse_until > t:
            rem = self._pulse_until - t
            pulse_boost = min(1.0, rem / 0.9)
        img = render_floating_orb_frame(
            self.size_px,
            t,
            orb_scale=self.orb_scale,
            hovering=self.hovering,
            pulse_boost=pulse_boost,
        )
        self.last_image = img

        if self.use_win32 and self.native_hwnd and self._bits:
            bgra = img.tobytes("raw", "BGRa")
            ctypes.memmove(int(self._bits.value), bgra, len(bgra))
            pos = wt.POINT(self.x, self.y)
            size = wt.SIZE(self.size_px, self.size_px)
            src = wt.POINT(0, 0)
            blend_st = _Blend(0, 0, 255, 1)
            self.UpdateLayeredWindow(
                self.native_hwnd,
                None,
                ctypes.byref(pos),
                ctypes.byref(size),
                self._dc,
                ctypes.byref(src),
                0,
                ctypes.byref(blend_st),
                2,
            )
        elif self.canvas is not None and self._tk_win is not None:
            try:
                if self._tk_win.winfo_exists():
                    photo = ImageTk.PhotoImage(img, master=self.canvas)
                    self._photo = photo
                    if self._canvas_img_id is None:
                        self._canvas_img_id = self.canvas.create_image(0, 0, image=photo, anchor="nw")
                    else:
                        self.canvas.itemconfigure(self._canvas_img_id, image=photo)
            except Exception:
                pass
        return img

    def _schedule_tick(self, delay_ms: int) -> None:
        if self._closed or self._after_id is not None:
            return
        try:
            self._after_id = self.root.after(max(16, int(delay_ms)), self._tick)
        except Exception:
            self._after_id = None

    def _tick(self) -> None:
        self._after_id = None
        if self._closed:
            return
        self.drain_events()
        if not self._is_currently_visible():
            self._schedule_tick(120)
            return
        self.step(now=time.monotonic())
        self._schedule_tick(int(1000 / ORB_FPS))

    # ---------- 兼容 tk.Toplevel 代理接口 ----------

    def winfo_id(self) -> int:
        if self.use_win32:
            return int(self.native_hwnd)
        if self._tk_win is not None:
            try:
                return int(self._tk_win.winfo_id())
            except Exception:
                return 0
        return 0

    def winfo_rootx(self) -> int:
        if not self.use_win32 and self._tk_win is not None:
            try:
                return int(self._tk_win.winfo_rootx())
            except Exception:
                pass
        return self.x

    def winfo_rooty(self) -> int:
        if not self.use_win32 and self._tk_win is not None:
            try:
                return int(self._tk_win.winfo_rooty())
            except Exception:
                pass
        return self.y

    def winfo_width(self) -> int:
        return self.size_px

    def winfo_height(self) -> int:
        return self.size_px

    def winfo_exists(self) -> int:
        if self._closed:
            return 0
        if self.use_win32:
            return 1 if self.native_hwnd else 0
        if self._tk_win is not None:
            try:
                return int(self._tk_win.winfo_exists())
            except Exception:
                return 0
        return 0

    def update_idletasks(self) -> None:
        if not self.use_win32 and self._tk_win is not None:
            try:
                self._tk_win.update_idletasks()
            except Exception:
                pass

    def destroy(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._events.clear()
        self._dragging = None
        self._drag_moved = False
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        if self.use_win32:
            hwnd = self.native_hwnd
            self.native_hwnd = 0
            if hwnd:
                _ORB_INSTANCES.pop(hwnd, None)
                try:
                    self.DestroyWindow(hwnd)
                except Exception:
                    pass
            try:
                if self._dib is not None and self._dc is not None:
                    self.SelectObject(self._dc, self._old)
                    self.DeleteObject(self._dib)
                if self._dc is not None:
                    self.DeleteDC(self._dc)
            except Exception:
                pass
            self._dc = self._dib = self._old = None
        elif self._tk_win is not None:
            try:
                self._tk_win.destroy()
            except Exception:
                pass
            self._tk_win = None
        self.canvas = None
        self._photo = None
        self._canvas_img_id = None


__all__ = [
    "FloatingStarOrb",
    "ORB_BASE_RADIUS_LOGICAL",
    "ORB_BOX_LOGICAL",
    "ORB_DRAG_THRESHOLD_PX",
    "ORB_FPS",
    "ORB_HIT_RADIUS_LOGICAL",
    "ORB_HOVER_INTENSITY",
    "ORB_HOVER_SCALE",
    "ORB_IDLE_INTENSITY",
    "compute_orb_box_px",
    "compute_orb_scale",
    "render_floating_orb_frame",
]
