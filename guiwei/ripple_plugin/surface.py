# -*- coding: utf-8 -*-
"""鼠标穿透的逐像素透明窗口 + GDI+ 波纹绘制（坐标一律为物理像素）。"""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes as wt

from win32_desktop import resolve_desktop_layer_insert_after

_P = ctypes.c_void_p
_F = ctypes.c_float
_I = ctypes.c_int
_U32 = ctypes.c_uint32
REPLACE, INTERSECT, EXCLUDE = 0, 1, 4

_POINTS = 121
# 上半圆（两端略过地平线，避免底边露出断口）
_ANGLES = [math.pi - 0.04 + (math.pi + 0.08) * i / (_POINTS - 1) for i in range(_POINTS)]
_COS = [math.cos(a) for a in _ANGLES]
_SIN = [math.sin(a) for a in _ANGLES]


class _PointF(ctypes.Structure):
    _fields_ = [("x", _F), ("y", _F)]


class _BitmapHeader(ctypes.Structure):
    _fields_ = [("size", _U32), ("width", wt.LONG), ("height", wt.LONG), ("planes", wt.WORD),
                ("bits", wt.WORD), ("compression", _U32), ("image_size", _U32),
                ("xppm", wt.LONG), ("yppm", wt.LONG), ("used", _U32), ("important", _U32),
                ("colors", _U32 * 3)]


class _StartupInput(ctypes.Structure):
    _fields_ = [("version", _U32), ("callback", _P), ("no_thread", wt.BOOL), ("no_codecs", wt.BOOL)]


class _Blend(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte),
                ("alpha", ctypes.c_ubyte), ("format", ctypes.c_ubyte)]


def _bind(dll, name, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = restype, argtypes
    return fn


class RippleSurface:
    def __init__(self, owner_hwnd, x, y, width, height):
        self.owner = int(owner_hwnd)
        self.x, self.y, self.w, self.h = int(x), int(y), int(width), int(height)
        self.visible = False
        self._dirty_top = 0
        self._load_api()

        # 所有者设为收纳盒画布：Windows 保证它永远在画布之上、随画布一起移动层级
        ex = 0x80000 | 0x20 | 0x80 | 0x08000000   # LAYERED|TRANSPARENT|TOOLWINDOW|NOACTIVATE
        self.hwnd = self.CreateWindowExW(ex, "STATIC", "guiwei-ripple", 0x80000000,
                                         self.x, self.y, self.w, self.h, self.owner, None, None, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

        info = _BitmapHeader(size=40, width=self.w, height=-self.h, planes=1, bits=32)
        self.dc = self.CreateCompatibleDC(None)
        self.bits = _P()
        self.dib = self.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(self.bits), None, 0)
        if not self.dib:
            raise OSError("无法创建波纹画布")
        self.old = self.SelectObject(self.dc, self.dib)

        self.token = ctypes.c_size_t()
        self.GdiplusStartup(ctypes.byref(self.token), ctypes.byref(_StartupInput(1, None, 0, 0)), None)
        self.image, self.g = _P(), _P()
        # 直接在 DIB 内存上画，PARGB 预乘格式正好是分层窗口要的
        self.GdipCreateBitmapFromScan0(self.w, self.h, self.w * 4, 0x000E200B, self.bits, ctypes.byref(self.image))
        self.GdipGetImageGraphicsContext(self.image, ctypes.byref(self.g))
        self.GdipSetSmoothingMode(self.g, 4)
        self.pen = _P()
        self.GdipCreatePen1(0xFFFFFFFF, 1.0, 2, ctypes.byref(self.pen))
        self.GdipSetPenLineJoin(self.pen, 2)
        self.path = _P()
        self.GdipCreatePath(0, ctypes.byref(self.path))
        self.points = (_PointF * _POINTS)()

    def _load_api(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        plus = ctypes.WinDLL("gdiplus")
        B = wt.BOOL
        for name, res, *args in (
            ("CreateWindowExW", _P, _U32, wt.LPCWSTR, wt.LPCWSTR, _U32, _I, _I, _I, _I, _P, _P, _P, _P),
            ("DestroyWindow", B, _P), ("ShowWindow", B, _P, _I), ("IsWindow", B, _P),
            ("IsWindowVisible", B, _P), ("GetWindow", _P, _P, _U32),
            ("SetWindowPos", B, _P, _P, _I, _I, _I, _I, _U32), ("GetWindowLongW", wt.LONG, _P, _I),
            ("UpdateLayeredWindow", B, _P, _P, _P, _P, _P, _P, _U32, _P, _U32),
        ):
            setattr(self, name, _bind(user, name, res, *args))
        for name, res, *args in (
            ("CreateCompatibleDC", _P, _P), ("CreateDIBSection", _P, _P, _P, _U32, _P, _P, _U32),
            ("SelectObject", _P, _P, _P), ("DeleteObject", B, _P), ("DeleteDC", B, _P),
        ):
            setattr(self, name, _bind(gdi, name, res, *args))
        for name, *args in (
            ("GdiplusStartup", _P, _P, _P), ("GdipCreateBitmapFromScan0", _I, _I, _I, _I, _P, _P),
            ("GdipGetImageGraphicsContext", _P, _P), ("GdipSetSmoothingMode", _P, _I),
            ("GdipCreatePen1", _U32, _F, _I, _P), ("GdipSetPenColor", _P, _U32),
            ("GdipSetPenWidth", _P, _F), ("GdipSetPenLineJoin", _P, _I),
            ("GdipDrawCurve", _P, _P, _P, _I), ("GdipDrawPath", _P, _P, _P),
            ("GdipCreatePath", _I, _P), ("GdipResetPath", _P), ("GdipClosePathFigure", _P),
            ("GdipAddPathArc", _P, _F, _F, _F, _F, _F, _F), ("GdipAddPathEllipse", _P, _F, _F, _F, _F),
            ("GdipSetClipPath", _P, _P, _I), ("GdipSetClipRect", _P, _F, _F, _F, _F, _I),
            ("GdipResetClip", _P), ("GdipFlush", _P, _I), ("GdipDeletePath", _P),
            ("GdipDeletePen", _P), ("GdipDeleteGraphics", _P), ("GdipDisposeImage", _P),
        ):
            setattr(self, name, _bind(plus, name, _I, *args))
        self.GdiplusShutdown = _bind(plus, "GdiplusShutdown", None, ctypes.c_size_t)

    # ---------- 窗口 ----------

    def keep_above_owner(self, ceiling_hwnds=(), skip_hwnds=(), *, show=False):
        """紧贴在收纳盒画布上一层：盖住盒子（透光效果），但永远在普通软件与设置面板之下。"""
        if not self.hwnd or not self.owner:
            return
        insert_after = resolve_desktop_layer_insert_after(
            self.owner,
            self.hwnd,
            get_window=lambda h, cmd: int(self.GetWindow(_P(h), cmd) or 0),
            get_exstyle=lambda h: int(self.GetWindowLongW(_P(h), -20) or 0),
            skip_hwnds=skip_hwnds,
            ceiling_hwnds=ceiling_hwnds,
            is_window=lambda h: bool(self.IsWindow(_P(h))),
        )
        above_self = int(self.GetWindow(_P(self.hwnd), 3) or 0)
        is_vis = bool(self.IsWindowVisible(self.hwnd))
        need_move = (insert_after is not None and above_self != insert_after) or (
            insert_after is None
            and above_self != 0
            and not (self.GetWindowLongW(_P(above_self), -20) & 0x8)
        )
        need_show = bool(show and not is_vis)
        if not need_move and not need_show:
            return
        flags = 0x1 | 0x2 | 0x10 | 0x200 | (0x40 if need_show else 0)
        if not need_move and insert_after is None:
            flags |= 0x4
        self.SetWindowPos(self.hwnd, insert_after, 0, 0, 0, 0, flags)

    def hide(self):
        if self.visible:
            self.ShowWindow(self.hwnd, 0)
            self.visible = False

    # ---------- 绘制 ----------

    def _rounded_path(self, x, y, w, h, r):
        d = max(2.0, min(r * 2.0, w, h))
        self.GdipResetPath(self.path)
        for px, py, start in ((x, y, 180), (x + w - d, y, 270), (x + w - d, y + h - d, 0), (x, y + h - d, 90)):
            self.GdipAddPathArc(self.path, px, py, d, d, start, 90)
        self.GdipClosePathFigure(self.path)

    def _stroke(self, color, alpha, width):
        a = max(0, min(255, int(alpha * 255)))
        self.GdipSetPenColor(self.pen, (a << 24) | (color[0] << 16) | (color[1] << 8) | color[2])
        self.GdipSetPenWidth(self.pen, width)

    def _ring(self, ring, scale, gain, shift, tint):
        cx, cy = self.w / 2.0, float(self.h)
        radius, alpha = ring["r"] + shift, ring["a"] * gain
        # 从外到内：暗波谷、柔光晕、水体、亮波峰
        for offset, width, color, strength in (
            (-13, 16, (6, 16, 34), 0.20), (0, 40, tint, 0.11), (0, 16, tint, 0.20), (2, 2.6, (255, 255, 255), 0.82),
        ):
            r = radius + offset * scale
            if r <= 2:
                continue
            for i, wobble in enumerate(ring["wobble"]):
                rr = r + wobble
                self.points[i].x = cx + rr * _COS[i]
                self.points[i].y = cy + rr * _SIN[i]
            self._stroke(color, alpha * strength, width * scale)
            self.GdipDrawCurve(self.g, self.pen, self.points, _POINTS)

    def _exclude(self, icons):
        for x, y, w, h in icons:
            self.GdipSetClipRect(self.g, x, y, w, h, EXCLUDE)

    def render(self, rings, panels, icons, scale, through, tint, *, ceiling_hwnds=()):
        """panels: [(x, y, w, h, 圆角)]；icons: 图标矩形（不让波纹盖住图标）。"""
        reach = max((r["r"] for r in rings), default=0) + 60 * scale
        top = max(0, int(self.h - reach))
        clear_from = min(top, self._dirty_top) if self.visible else 0
        ctypes.memset(self.bits.value + clear_from * self.w * 4, 0, (self.h - clear_from) * self.w * 4)
        self._dirty_top = top
        g, cx, cy = self.g, self.w / 2.0, float(self.h)

        # 1) 壁纸部分：挖掉玻璃盒子和图标
        self.GdipResetClip(g)
        for x, y, w, h, radius in panels:
            self._rounded_path(x, y, w, h, radius)
            self.GdipSetClipPath(g, self.path, EXCLUDE)
        self._exclude(icons)
        for ring in rings:
            self._ring(ring, scale, 1.0, 0.0, tint)

        # 2) 玻璃内部：波纹减淡并错位，像光线穿过曲面被折射
        for x, y, w, h, radius in panels:
            near = math.hypot(max(x - cx, 0, cx - x - w), max(cy - y - h, 0))
            far = math.hypot(max(abs(x - cx), abs(x + w - cx)), cy - y)
            margin = 45 * scale
            hit = [r for r in rings if near - margin <= r["r"] <= far + margin]
            if not hit or through <= 0:
                continue
            self._rounded_path(x, y, w, h, radius)
            self.GdipSetClipPath(g, self.path, REPLACE)
            self._exclude(icons)
            for ring in hit:
                self._ring(ring, scale, through, 11 * scale, tint)
            # 3) 波峰经过时，玻璃边缘被点亮
            for ring in hit:
                # 两档环带叠加，光点两端自然淡出；与盒子求交，不会露到玻璃外
                for half, width, strength in ((34, 4.0, 0.22), (22, 2.6, 0.28), (11, 1.8, 0.45)):
                    self.GdipResetPath(self.path)
                    for r in (ring["r"] + half * scale, max(1.0, ring["r"] - half * scale)):
                        self.GdipAddPathEllipse(self.path, cx - r, cy - r, r * 2, r * 2)
                    self.GdipSetClipPath(g, self.path, REPLACE)
                    self._rounded_path(x, y, w, h, radius)
                    self.GdipSetClipPath(g, self.path, INTERSECT)
                    inset = width * scale / 2
                    self._rounded_path(x + inset, y + inset, w - 2 * inset, h - 2 * inset, radius - inset)
                    self._stroke((255, 255, 255), ring["a"] * strength * min(1.0, through * 2), width * scale)
                    self.GdipDrawPath(g, self.pen, self.path)

        self.GdipFlush(g, 1)
        pos, size, src = wt.POINT(self.x, self.y), wt.SIZE(self.w, self.h), wt.POINT(0, 0)
        blend = _Blend(0, 0, 255, 1)
        self.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(pos), ctypes.byref(size), self.dc,
                                 ctypes.byref(src), 0, ctypes.byref(blend), 2)
        if not self.visible:
            self.keep_above_owner(ceiling_hwnds=ceiling_hwnds, show=True)
            self.visible = True

    def close(self):
        if not self.hwnd:
            return
        self.DestroyWindow(self.hwnd)
        self.hwnd = None
        self.GdipDeletePath(self.path)
        self.GdipDeletePen(self.pen)
        self.GdipDeleteGraphics(self.g)
        self.GdipDisposeImage(self.image)
        self.GdiplusShutdown(self.token)
        self.SelectObject(self.dc, self.old)
        self.DeleteObject(self.dib)
        self.DeleteDC(self.dc)
