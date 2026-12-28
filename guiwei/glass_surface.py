# -*- coding: utf-8 -*-
"""归位 · 真半透明玻璃底窗（纯 ctypes Win32 UpdateLayeredWindow + 预乘 BGRA 液态外壳）。

置于主透明画布（desktop.pyw 的 Tkinter -transparentcolor 窗口）正下方一层，
负责绘制带有真 Alpha 通道的青音 3.0 液态水晶玻璃外壳或半透明圆角底板，使底层桌面
壁纸及 Wallpaper Engine 动态壁纸得以实时透出；上层 Tkinter 画布负责绘制 100% 清晰
不发淡的图标与文字。

线程与防重入设计：
- WndProc 在 root.mainloop() 释放 GIL 期间由 Win32 分发，因此内部绝不调用任何
  外部 Python 回调或 Tkinter/Tcl API，仅向线程安全 deque 入队，由主线程定时泵消费；
- 盒外区域 Alpha=0，Windows 自动将鼠标点击完全穿透到真实桌面；
- 盒内区域 Alpha>=14，本窗口捕获鼠标按压/拖动/滚轮并安全投递给主画布逻辑。
"""

from __future__ import annotations

from collections import OrderedDict, deque
import ctypes
import weakref
from ctypes import wintypes as wt
from typing import Any

from liquid_glass import build_transparent_glass_shell_bgra

_P = ctypes.c_void_p
_I = ctypes.c_int
_U32 = ctypes.c_uint32
_LRESULT = ctypes.c_ssize_t
_WPARAM = ctypes.c_size_t
_LPARAM = ctypes.c_ssize_t
_HWND = wt.HWND

GWLP_HWNDPARENT = -8
GW_HWNDPREV = 3
SW_HIDE = 0
SW_SHOWNA = 8
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_NOOWNERZORDER = 0x0200

WS_POPUP = 0x80000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_CAPTURECHANGED = 0x0215
WM_MOUSELEAVE = 0x02A3
TME_LEAVE = 0x00000002
MA_NOACTIVATE = 3
MK_LBUTTON = 0x0001
IDC_ARROW = 32512
IDC_SIZEALL = 32646

_CLASS_NAME = "GuiweiGlassBackdropWnd"
_WNDPROCTYPE = ctypes.WINFUNCTYPE(_LRESULT, _HWND, wt.UINT, _WPARAM, _LPARAM)

_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_DEF_WNDPROC = _USER32.DefWindowProcW
_DEF_WNDPROC.argtypes = [_HWND, wt.UINT, _WPARAM, _LPARAM]
_DEF_WNDPROC.restype = _LRESULT

_REGISTERED = False
_WNDPROC_REF = None
_INSTANCES: dict[int, weakref.ref[GlassBackdropSurface]] = {}


def _unpack_lparam_xy(lp: int) -> tuple[int, int]:
    """按有符号 16 位解包 Win32 鼠标坐标，兼容多显示器负坐标与拖出窗口边缘。"""
    x = ctypes.c_short(lp & 0xFFFF).value
    y = ctypes.c_short((lp >> 16) & 0xFFFF).value
    return int(x), int(y)


def _unpack_wheel_delta(wp: int) -> int:
    return int(ctypes.c_short((wp >> 16) & 0xFFFF).value)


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
        ("cbSize", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("hwndTrack", _HWND),
        ("dwHoverTime", wt.DWORD),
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


def _bind(dll, name: str, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


def _window_proc(hwnd, msg, wp, lp):
    key = int(hwnd or 0)
    ref = _INSTANCES.get(key)
    inst = ref() if ref is not None else None
    if inst is not None:
        handled, res = inst._handle_message(msg, wp, lp)
        if handled:
            return res
    return _DEF_WNDPROC(hwnd, msg, wp, lp)


class GlassBackdropSurface:
    """真半透明液态玻璃底层窗口（独立 32-bit PARGB 分层窗口，零重入 WndProc）。"""

    def __init__(self, x: int, y: int, width: int, height: int):
        self.x = int(x)
        self.y = int(y)
        self.w = max(16, int(width))
        self.h = max(16, int(height))
        self.visible = False
        self.hwnd: int | None = None
        self._overlay_hwnd = 0
        self._desktop_host = 0
        self._captured = False
        self._dragging = False
        self._tracking_leave = False
        self._closed = False
        self._events: deque[tuple[str, int, int, int]] = deque(maxlen=512)
        self._shell_bufs: OrderedDict[int, tuple[Any, int]] = OrderedDict()
        self._prepared_count: int | None = None
        self._load_api()
        self._ensure_class()

        ex_style = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnd = self.CreateWindowExW(
            ex_style,
            _CLASS_NAME,
            "guiwei-glass-backdrop",
            WS_POPUP,
            self.x,
            self.y,
            self.w,
            self.h,
            None,
            None,
            self._hinstance,
            None,
        )
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = int(hwnd)
        _INSTANCES[self.hwnd] = weakref.ref(self)

        info = _BitmapHeader(size=40, width=self.w, height=-self.h, planes=1, bits=32)
        self.dc = self.CreateCompatibleDC(None)
        self.bits = _P()
        self.dib = self.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(self.bits), None, 0)
        if not self.dib:
            self.DeleteDC(self.dc)
            self.DestroyWindow(self.hwnd)
            _INSTANCES.pop(self.hwnd, None)
            self.hwnd = None
            raise OSError("无法创建半透明玻璃画布")
        self.old = self.SelectObject(self.dc, self.dib)

    def _load_api(self) -> None:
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
        self.GetWindow = _bind(user, "GetWindow", _HWND, _HWND, _U32)
        self.SetWindowPos = _bind(user, "SetWindowPos", B, _HWND, _HWND, _I, _I, _I, _I, _U32)
        self.SetWindowLongPtrW = _bind(user, "SetWindowLongPtrW", ctypes.c_ssize_t, _HWND, _I, ctypes.c_ssize_t)
        self.UpdateLayeredWindow = _bind(user, "UpdateLayeredWindow", B, _HWND, _P, _P, _P, _P, _P, _U32, _P, _U32)
        self.SetCapture = _bind(user, "SetCapture", _HWND, _HWND)
        self.ReleaseCapture = _bind(user, "ReleaseCapture", B)
        self.TrackMouseEvent = _bind(user, "TrackMouseEvent", B, ctypes.POINTER(_TRACKMOUSEEVENT))
        self.LoadCursorW = _bind(user, "LoadCursorW", _P, _P, _P)
        self.SetCursor = _bind(user, "SetCursor", _P, _P)
        self._cursor_arrow = self.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        self._cursor_sizeall = self.LoadCursorW(None, ctypes.c_void_p(IDC_SIZEALL))

        self.CreateCompatibleDC = _bind(gdi, "CreateCompatibleDC", _P, _P)
        self.CreateDIBSection = _bind(gdi, "CreateDIBSection", _P, _P, _P, _U32, _P, _P, _U32)
        self.SelectObject = _bind(gdi, "SelectObject", _P, _P, _P)
        self.DeleteObject = _bind(gdi, "DeleteObject", B, _P)
        self.DeleteDC = _bind(gdi, "DeleteDC", B, _P)

    def _ensure_class(self) -> None:
        global _REGISTERED, _WNDPROC_REF
        if _REGISTERED:
            return
        _WNDPROC_REF = _WNDPROCTYPE(_window_proc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = _WNDPROC_REF
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = self._hinstance
        wc.hIcon = None
        wc.hCursor = self._cursor_arrow
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = _CLASS_NAME
        wc.hIconSm = None
        atom = self.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error()
            if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                raise ctypes.WinError(err)
        _REGISTERED = True

    def set_dragging(self, dragging: bool) -> None:
        self._dragging = bool(dragging)

    def drain_events(self) -> list[tuple[str, int, int, int]]:
        """安全消费入队的鼠标事件，并把相邻连续移动事件合并为最新一条。"""
        out: list[tuple[str, int, int, int]] = []
        while self._events:
            ev = self._events.popleft()
            if out and ev[0] in ("motion", "cursor") and out[-1][0] == ev[0]:
                out[-1] = ev
            else:
                out.append(ev)
        return out

    def _handle_message(self, msg: int, wp: int, lp: int) -> tuple[bool, int]:
        # 绝不在此处调用任何 Tkinter / 外部 Python 回调，仅做纯粹队列入队与光标控制
        if self._closed or not self.hwnd:
            return False, 0
        if msg == WM_MOUSEACTIVATE:
            return True, MA_NOACTIVATE
        if msg == WM_SETCURSOR:
            self.SetCursor(self._cursor_sizeall if (self._dragging or self._captured) else self._cursor_arrow)
            return True, 1
        if msg == WM_LBUTTONDOWN:
            px, py = _unpack_lparam_xy(lp)
            self._captured = True
            self.SetCapture(self.hwnd)
            self._events.append(("press", px, py, 0))
            return True, 0
        if msg == WM_MOUSEMOVE:
            if not self._tracking_leave:
                try:
                    tme = _TRACKMOUSEEVENT(ctypes.sizeof(_TRACKMOUSEEVENT), TME_LEAVE, self.hwnd, 0)
                    if self.TrackMouseEvent(ctypes.byref(tme)):
                        self._tracking_leave = True
                except Exception:
                    pass
            px, py = _unpack_lparam_xy(lp)
            kind = "motion" if (self._captured or (wp & MK_LBUTTON)) else "cursor"
            self._events.append((kind, px, py, 0))
            return True, 0
        if msg == WM_MOUSELEAVE:
            self._tracking_leave = False
            self._events.append(("leave", 0, 0, 0))
            return True, 0
        if msg == WM_RBUTTONUP:
            px, py = _unpack_lparam_xy(lp)
            self._events.append(("context", px, py, 0))
            return True, 0
        if msg == WM_LBUTTONUP:
            px, py = _unpack_lparam_xy(lp)
            if self._captured:
                self._captured = False
                self.ReleaseCapture()
            self._events.append(("release", px, py, 0))
            return True, 0
        if msg == WM_CAPTURECHANGED:
            if self._captured:
                self._captured = False
                self._events.append(("cancel_capture", 0, 0, 0))
            return True, 0
        if msg == WM_MOUSEWHEEL:
            sx, sy = _unpack_lparam_xy(lp)
            delta = _unpack_wheel_delta(wp)
            self._events.append(("wheel", sx - self.x, sy - self.y, delta))
            return True, 0
        return False, 0

    def sync_zorder(self, overlay_hwnd: int, desktop_host: int = 0, *, show: bool = False) -> None:
        """使半透明底窗紧贴在 overlay_hwnd 正下方一层，并同步绑定桌面宿主 Owner。"""
        if self._closed or not self.hwnd:
            return
        host = int(desktop_host or 0)
        if host and host != self.hwnd and host != self._desktop_host:
            try:
                self.SetWindowLongPtrW(self.hwnd, GWLP_HWNDPARENT, host)
                self._desktop_host = host
            except Exception:
                pass
        ov = int(overlay_hwnd or 0)
        if ov > 0:
            self._overlay_hwnd = ov
        else:
            ov = self._overlay_hwnd
        if not ov:
            if show and not self.IsWindowVisible(self.hwnd):
                self.SetWindowPos(
                    self.hwnd,
                    None,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_NOZORDER | SWP_SHOWWINDOW,
                )
            return
        above_self = int(self.GetWindow(self.hwnd, GW_HWNDPREV) or 0)
        is_vis = bool(self.IsWindowVisible(self.hwnd))
        need_move = above_self != ov
        need_show = bool(show and not is_vis)
        if need_move or need_show:
            flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
            if need_show:
                flags |= SWP_SHOWWINDOW
            self.SetWindowPos(self.hwnd, ov, 0, 0, 0, 0, flags)

    def hide(self) -> None:
        self._prepared_count = None
        self._events.clear()
        if self.hwnd and self.visible:
            self.ShowWindow(self.hwnd, SW_HIDE)
            self.visible = False

    def _get_shell_buf(self, bgra_bytes: bytes) -> tuple[Any, int]:
        key = id(bgra_bytes)
        entry = self._shell_bufs.get(key)
        if entry is not None:
            self._shell_bufs.move_to_end(key)
            return entry
        arr = (ctypes.c_ubyte * len(bgra_bytes)).from_buffer_copy(bgra_bytes)
        addr = ctypes.addressof(arr)
        entry = (arr, addr)
        self._shell_bufs[key] = entry
        while len(self._shell_bufs) > 64:
            self._shell_bufs.popitem(last=False)
        return entry

    def prepare_panels(self, panels: list[dict[str, Any]], scale: float = 1.0) -> None:
        """在离屏 32-bit DIB 中预先绘制各面板玻璃外壳（零上屏变更，待与画布对齐提交）。"""
        if self._closed or not self.hwnd:
            return
        if not panels:
            self._prepared_count = 0
            return

        sc = max(0.5, min(4.0, float(scale)))
        dst_base = int(self.bits.value)
        dst_stride = self.w * 4
        ctypes.memset(dst_base, 0, self.h * dst_stride)

        for p in panels:
            custom_bgra = p.get("custom_bgra")
            if custom_bgra is not None:
                bgra_bytes, pw, ph = custom_bgra
                pw = max(1, int(pw))
                ph = max(1, int(ph))
                arr = (ctypes.c_ubyte * len(bgra_bytes)).from_buffer_copy(bgra_bytes)
                src_base = ctypes.addressof(arr)
            else:
                pw_req = max(16, int(round(float(p["w"]))))
                ph_req = max(16, int(round(float(p["h"]))))
                rad_px = max(0, int(round(float(p.get("radius", 16.0 * sc)))))
                op = max(10, min(100, int(p.get("opacity_percent", 32))))
                is_glass = bool(p.get("is_liquid_glass", True))
                hovered = bool(p.get("hovered", False))
                hot = bool(p.get("hot", False))
                fill_rgb = tuple(p.get("fill_rgb", (236, 245, 255)))
                accent_rgb = tuple(p.get("accent_rgb", (45, 106, 142)))
                border_rgb = tuple(p.get("border_rgb", (200, 218, 232)))
                badge_rgb = p.get("badge_rgb")

                bgra_bytes, pw, ph = build_transparent_glass_shell_bgra(
                    pw_req,
                    ph_req,
                    rad_px,
                    scale=sc,
                    opacity_percent=op,
                    is_liquid_glass=is_glass,
                    hovered=hovered,
                    hot=hot,
                    fill_rgb=fill_rgb,
                    accent_rgb=accent_rgb,
                    border_rgb=border_rgb,
                    badge_rgb=badge_rgb,
                )
                arr, src_base = self._get_shell_buf(bgra_bytes)

            x0 = int(round(float(p["x"])))
            y0 = int(round(float(p["y"])))
            dx1 = max(0, x0)
            dy1 = max(0, y0)
            dx2 = min(self.w, x0 + pw)
            dy2 = min(self.h, y0 + ph)
            copy_w = dx2 - dx1
            copy_h = dy2 - dy1
            if copy_w <= 0 or copy_h <= 0:
                continue

            sx0 = dx1 - x0
            sy0 = dy1 - y0
            src_stride = pw * 4
            row_bytes = copy_w * 4
            sx_off = sx0 * 4
            dx_off = dx1 * 4
            for r in range(copy_h):
                ctypes.memmove(
                    dst_base + (dy1 + r) * dst_stride + dx_off,
                    src_base + (sy0 + r) * src_stride + sx_off,
                    row_bytes,
                )

        self._prepared_count = len(panels)

    def present_prepared(self) -> None:
        """将 prepare_panels 预置好的 DIB 缓冲立即原子上屏。"""
        cnt = self._prepared_count
        self._prepared_count = None
        if self._closed or not self.hwnd or cnt is None:
            return
        if cnt == 0:
            self.hide()
            return

        pos = wt.POINT(self.x, self.y)
        size = wt.SIZE(self.w, self.h)
        src = wt.POINT(0, 0)
        blend = _Blend(0, 0, 255, 1)
        self.UpdateLayeredWindow(
            self.hwnd,
            None,
            ctypes.byref(pos),
            ctypes.byref(size),
            self.dc,
            ctypes.byref(src),
            0,
            ctypes.byref(blend),
            2,
        )
        if not self.visible:
            if self._overlay_hwnd:
                self.sync_zorder(self._overlay_hwnd, desktop_host=self._desktop_host, show=True)
            else:
                self.SetWindowPos(
                    self.hwnd,
                    None,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_NOZORDER | SWP_SHOWWINDOW,
                )
            self.visible = True

    def render(self, panels: list[dict[str, Any]], scale: float = 1.0) -> None:
        """把缓存的青音 3.0 预乘 BGRA 玻璃外壳按裁剪区域快速 Blit 到 32-bit DIB 上屏。"""
        self.prepare_panels(panels, scale=scale)
        self.present_prepared()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._prepared_count = None
        self._events.clear()
        self._shell_bufs.clear()
        hwnd = self.hwnd
        if not hwnd:
            return
        self.hwnd = None
        _INSTANCES.pop(hwnd, None)
        if self._captured:
            self._captured = False
            try:
                self.ReleaseCapture()
            except Exception:
                pass
        if self._desktop_host:
            try:
                self.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, 0)
            except Exception:
                pass
            self._desktop_host = 0
        try:
            self.DestroyWindow(hwnd)
        except Exception:
            pass
        try:
            self.SelectObject(self.dc, self.old)
            self.DeleteObject(self.dib)
            self.DeleteDC(self.dc)
        except Exception:
            pass


__all__ = ["GlassBackdropSurface"]
