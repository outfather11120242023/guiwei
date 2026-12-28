# -*- coding: utf-8 -*-
"""原生 Win32 OpenGL 1.1 硬件 3D 合成器（零新依赖，供《星月夜》设置面板 60~90fps 加速渲染）。

全部纹理以预乘 RGBA（PIL RGBa）直传 GPU，使用 GL_ONE / GL_ONE_MINUS_SRC_ALPHA
混合，零黑边、零额外图像拷贝，并通过 glReadPixels 直接写入 Windows bottom-up DIB。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import math
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from flow_glow import FLOW_STRIP_W, build_flow_sparks, prepare_flow_paths

_P = ctypes.c_void_p
_I = ctypes.c_int
_U32 = ctypes.c_uint32
_F = ctypes.c_float
_D = ctypes.c_double
_HWND = wt.HWND

GL_COLOR_BUFFER_BIT = 0x00004000
GL_BLEND = 0x0BE2
GL_TEXTURE_2D = 0x0DE1
GL_ONE = 1
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_QUADS = 0x0007
GL_QUAD_STRIP = 0x0008
GL_PROJECTION = 0x1701
GL_MODELVIEW = 0x1700
GL_RGBA = 0x1908
GL_BGRA = 0x80E1
GL_UNSIGNED_BYTE = 0x1401
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_LINEAR = 0x2601
GL_LINEAR_MIPMAP_LINEAR = 0x2703
GL_CLAMP_TO_EDGE = 0x812F
GL_REPEAT = 0x2901
GL_BACK = 0x0405
GL_RENDERER = 0x1F01
GL_PERSPECTIVE_CORRECTION_HINT = 0x0C50
GL_NICEST = 0x1102


class _PFD(ctypes.Structure):
    _fields_ = [
        ("nSize", wt.WORD),
        ("nVersion", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("iPixelType", ctypes.c_byte),
        ("cColorBits", ctypes.c_byte),
        ("cRedBits", ctypes.c_byte),
        ("cRedShift", ctypes.c_byte),
        ("cGreenBits", ctypes.c_byte),
        ("cGreenShift", ctypes.c_byte),
        ("cBlueBits", ctypes.c_byte),
        ("cBlueShift", ctypes.c_byte),
        ("cAlphaBits", ctypes.c_byte),
        ("cAlphaShift", ctypes.c_byte),
        ("cAccumBits", ctypes.c_byte),
        ("cAccumRedBits", ctypes.c_byte),
        ("cAccumGreenBits", ctypes.c_byte),
        ("cAccumBlueBits", ctypes.c_byte),
        ("cAccumAlphaBits", ctypes.c_byte),
        ("cDepthBits", ctypes.c_byte),
        ("cStencilBits", ctypes.c_byte),
        ("cAuxBuffers", ctypes.c_byte),
        ("iLayerType", ctypes.c_byte),
        ("bReserved", ctypes.c_byte),
        ("dwLayerMask", wt.DWORD),
        ("dwVisibleMask", wt.DWORD),
        ("dwDamageMask", wt.DWORD),
    ]


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def _ease_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _img_to_premul_rgba(img: Image.Image) -> bytes:
    """Pillow C 原生预乘 RGBA 字节流（直出 OpenGL GL_RGBA，零通道交换拷贝）。"""
    return img.convert("RGBa").tobytes()


def _make_glow_sprite(size: int = 96) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    c = size * 0.5
    steps = 20
    for i in range(steps):
        t = 1.0 - i / float(steps - 1)
        r = c * (0.08 + 0.92 * (1.0 - t))
        a = int(round(180 * (t ** 2.2)))
        d.ellipse([c - r, c - r, c + r, c + r], fill=(255, 255, 255, a))
    return img


def _make_nav_ring_sprite(size: int = 96) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    c = size * 0.5
    for r_g, a_g in ((36, 38), (28, 72), (22, 110)):
        d.ellipse([c - r_g, c - r_g, c + r_g, c + r_g], fill=(248, 194, 82, a_g))
    d.arc([c - 22, c - 22, c + 22, c + 22], start=-30, end=270, fill=(252, 206, 98, 245), width=3)
    d.arc([c - 17, c - 17, c + 17, c + 17], start=110, end=355, fill=(255, 246, 196, 225), width=2)
    return img


def _make_ripple_ring_sprite(size: int = 384) -> Image.Image:
    """预生成连续高斯柔化的昼夜涟漪环纹理（单峰柔光带，无硬环台阶）。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    c = size * 0.5
    rr = c * 0.72
    d.ellipse([c - rr, c - rr, c + rr, c + rr], outline=(255, 228, 142, 240), width=max(8, int(round(size * 0.055))))
    rr2 = c * 0.64
    layer2 = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(layer2, "RGBA").ellipse(
        [c - rr2, c - rr2, c + rr2, c + rr2],
        outline=(192, 210, 255, 180),
        width=max(6, int(round(size * 0.042))),
    )
    img.alpha_composite(layer2)
    blurred = img.convert("RGBa").filter(ImageFilter.GaussianBlur(radius=size * 0.032)).convert("RGBA")
    a_ch = blurred.getchannel("A")
    mx = max(1, a_ch.getextrema()[1])
    gain = 195.0 / float(mx)
    blurred.putalpha(a_ch.point(lambda v: min(220, int(round(v * gain)))))
    return blurred


def _make_orb_sprite(size: int = 128) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    cx = cy = size * 0.5
    r = 22.0
    for mult, base_a, col in (
        (2.5, 28, (255, 200, 74)),
        (1.8, 66, (255, 214, 96)),
        (1.35, 128, (255, 232, 144)),
    ):
        rr = r * mult
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(*col, base_a))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(240, 178, 54, 248), outline=(255, 240, 178, 245), width=2)
    r_in = r * 0.66
    d.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=(255, 232, 138, 250))
    r_core = r * 0.34
    d.ellipse([cx - r_core - 2.6, cy - r_core - 2.6, cx + r_core - 2.6, cy + r_core - 2.6], fill=(255, 253, 240, 255))
    return img


def _make_orb_rings_sprite(size: int = 128) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    cx = cy = size * 0.5
    r = 22.0
    r1 = r * 1.44
    d.arc([cx - r1, cy - r1, cx + r1, cy + r1], start=0, end=230, fill=(255, 238, 172, 210), width=2)
    r2 = r * 1.18
    d.arc([cx - r2, cy - r2, cx + r2, cy + r2], start=45, end=220, fill=(255, 250, 214, 190), width=2)
    ray_len = r * 1.85
    for k in range(4):
        rad = math.radians(k * 90.0)
        d.line([(cx, cy), (cx + ray_len * math.cos(rad), cy + ray_len * math.sin(rad))], fill=(255, 245, 200, 138), width=2)
    return img


class OpenGLHardwareCompositor:
    """使用不可见离屏 WGL + OpenGL 1.1 渲染并直接回写 bottom-up DIB。"""

    def __init__(self, win_w: int, win_h: int, canvas_w: int, canvas_h: int, focal_ratio: float):
        self.win_w = int(win_w)
        self.win_h = int(win_h)
        self.canvas_w = float(canvas_w)
        self.canvas_h = float(canvas_h)
        self.focal = self.canvas_w * float(focal_ratio)
        self.available = False
        self.renderer_name = ""

        self._u32 = ctypes.WinDLL("user32", use_last_error=True)
        self._g32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self._gl = ctypes.WinDLL("opengl32", use_last_error=True)
        self._hwnd = None
        self._dc = None
        self._rc = None
        self._textures: dict[str, int] = {}
        self._tex_sizes: dict[str, tuple[int, int]] = {}
        self._reveal_grid: list[list[float]] = []
        self._flow_paths: list[dict[str, Any]] = []
        self._flow_sparks: list[dict[str, Any]] = []

        self._init_gl()

    def _bind_gl(self) -> None:
        u, g, gl = self._u32, self._g32, self._gl
        u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, _I, _I, _I, _I, _HWND, _P, _P, _P]
        u.CreateWindowExW.restype = _HWND
        u.GetDC.argtypes = [_HWND]
        u.GetDC.restype = _P
        u.ReleaseDC.argtypes = [_HWND, _P]
        u.ReleaseDC.restype = _I
        u.DestroyWindow.argtypes = [_HWND]
        u.DestroyWindow.restype = wt.BOOL

        g.ChoosePixelFormat.argtypes = [_P, ctypes.POINTER(_PFD)]
        g.ChoosePixelFormat.restype = _I
        g.SetPixelFormat.argtypes = [_P, _I, ctypes.POINTER(_PFD)]
        g.SetPixelFormat.restype = wt.BOOL

        gl.wglCreateContext.argtypes = [_P]
        gl.wglCreateContext.restype = _P
        gl.wglMakeCurrent.argtypes = [_P, _P]
        gl.wglMakeCurrent.restype = wt.BOOL
        gl.wglDeleteContext.argtypes = [_P]
        gl.wglDeleteContext.restype = wt.BOOL
        gl.glGetString.argtypes = [wt.UINT]
        gl.glGetString.restype = ctypes.c_char_p
        gl.glViewport.argtypes = [_I, _I, _I, _I]
        gl.glClearColor.argtypes = [_F, _F, _F, _F]
        gl.glClear.argtypes = [wt.UINT]
        gl.glEnable.argtypes = [wt.UINT]
        gl.glDisable.argtypes = [wt.UINT]
        gl.glBlendFunc.argtypes = [wt.UINT, wt.UINT]
        gl.glHint.argtypes = [wt.UINT, wt.UINT]
        gl.glDrawBuffer.argtypes = [wt.UINT]
        gl.glReadBuffer.argtypes = [wt.UINT]
        gl.glMatrixMode.argtypes = [wt.UINT]
        gl.glLoadIdentity.argtypes = []
        gl.glLoadMatrixd.argtypes = [ctypes.POINTER(_D)]
        gl.glPushMatrix.argtypes = []
        gl.glPopMatrix.argtypes = []
        gl.glTranslatef.argtypes = [_F, _F, _F]
        gl.glRotatef.argtypes = [_F, _F, _F, _F]
        gl.glScalef.argtypes = [_F, _F, _F]
        gl.glGenTextures.argtypes = [_I, ctypes.POINTER(wt.UINT)]
        gl.glDeleteTextures.argtypes = [_I, ctypes.POINTER(wt.UINT)]
        gl.glBindTexture.argtypes = [wt.UINT, wt.UINT]
        gl.glTexParameteri.argtypes = [wt.UINT, wt.UINT, _I]
        gl.glTexImage2D.argtypes = [wt.UINT, _I, _I, _I, _I, _I, wt.UINT, wt.UINT, _P]
        gl.glTexSubImage2D.argtypes = [wt.UINT, _I, _I, _I, _I, _I, wt.UINT, wt.UINT, _P]
        gl.glBegin.argtypes = [wt.UINT]
        gl.glEnd.argtypes = []
        gl.glColor4f.argtypes = [_F, _F, _F, _F]
        gl.glTexCoord2f.argtypes = [_F, _F]
        gl.glVertex3f.argtypes = [_F, _F, _F]
        gl.glReadPixels.argtypes = [_I, _I, _I, _I, wt.UINT, wt.UINT, _P]

    def _init_gl(self) -> None:
        self._bind_gl()
        hwnd = self._u32.CreateWindowExW(
            0, "STATIC", "guiwei_gl_offscreen", 0x80000000,
            -4000, -4000, self.win_w, self.win_h, None, None, None, None,
        )
        if not hwnd:
            raise RuntimeError("CreateWindowExW offscreen GL failed")
        self._hwnd = hwnd
        self._dc = self._u32.GetDC(hwnd)

        pfd = _PFD()
        pfd.nSize = ctypes.sizeof(_PFD)
        pfd.nVersion = 1
        pfd.dwFlags = 0x20 | 0x04 | 0x01  # SUPPORT_OPENGL | DRAW_TO_WINDOW | DOUBLEBUFFER
        pfd.iPixelType = 0
        pfd.cColorBits = 32
        pfd.cAlphaBits = 8
        pfd.cDepthBits = 0
        pf = self._g32.ChoosePixelFormat(self._dc, ctypes.byref(pfd))
        if not pf or not self._g32.SetPixelFormat(self._dc, pf, ctypes.byref(pfd)):
            raise RuntimeError("SetPixelFormat failed")

        rc = self._gl.wglCreateContext(self._dc)
        if not rc or not self._gl.wglMakeCurrent(self._dc, rc):
            raise RuntimeError("wglCreateContext/MakeCurrent failed")
        self._rc = rc

        raw_name = self._gl.glGetString(GL_RENDERER)
        self.renderer_name = raw_name.decode("utf-8", "ignore") if raw_name else "OpenGL"

        gl = self._gl
        gl.glViewport(0, 0, self.win_w, self.win_h)
        gl.glDrawBuffer(GL_BACK)
        gl.glReadBuffer(GL_BACK)
        gl.glEnable(GL_TEXTURE_2D)
        gl.glEnable(GL_BLEND)
        gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
        gl.glHint(GL_PERSPECTIVE_CORRECTION_HINT, GL_NICEST)

        self._upload_tex_img("orb_base", _make_orb_sprite(128))
        self._upload_tex_img("orb_rings", _make_orb_rings_sprite(128))
        self._upload_tex_img("glow", _make_glow_sprite(96))
        self._upload_tex_img("nav_ring", _make_nav_ring_sprite(96))
        self._upload_tex_img("ripple", _make_ripple_ring_sprite(384))

        # 预生成 24x12 挥毫舒展网格阈值（与 get_reveal_field 同一低频曲线）
        cols, rows = 24, 12
        sx, sy = 310.0, 278.0
        max_dx = self.canvas_w - sx
        self._reveal_grid = []
        for iy in range(rows + 1):
            py = (iy / rows) * self.canvas_h
            ny_norm = (py - self.canvas_h * 0.5) / (self.canvas_h * 0.5)
            row_vals: list[float] = []
            for ix in range(cols + 1):
                px = (ix / cols) * self.canvas_w
                dx = px - sx
                dy = py - sy
                dist = math.hypot(dx * 0.92, dy * 1.12)
                radial = min(1.0, dist / 256.0) * 0.34
                wave_dx = max(0.0, dx) / max(1.0, max_dx)
                swirl_wave = 0.08 * math.sin(ny_norm * 2.6 + wave_dx * 1.8) + 0.045 * (ny_norm ** 2)
                if dx < 0:
                    val = radial + min(0.55, abs(dx) / 280.0) * 0.45 + swirl_wave * 0.35
                else:
                    val = max(radial, 0.16 + wave_dx * 0.74 + swirl_wave)
                row_vals.append(_clamp01(val))
            self._reveal_grid.append(row_vals)

        self.available = True

    def _upload_tex_img(self, key: str, img: Image.Image) -> int:
        gl = self._gl
        w, h = img.size
        raw = _img_to_premul_rgba(img)

        tid = self._textures.get(key)
        prev_sz = self._tex_sizes.get(key)
        if tid is None:
            out_id = wt.UINT()
            gl.glGenTextures(1, ctypes.byref(out_id))
            tid = int(out_id.value)
            self._textures[key] = tid
            gl.glBindTexture(GL_TEXTURE_2D, tid)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
            gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
            gl.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, raw)
            self._tex_sizes[key] = (w, h)
        elif prev_sz != (w, h):
            gl.glBindTexture(GL_TEXTURE_2D, tid)
            gl.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, raw)
            self._tex_sizes[key] = (w, h)
        else:
            gl.glBindTexture(GL_TEXTURE_2D, tid)
            gl.glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, raw)
        return tid

    def upload_static_art(self, mode: str, cresc_rgba: Image.Image, panel_rgba: Image.Image) -> None:
        self._upload_tex_img(f"cresc_art_{mode}", cresc_rgba)
        self._upload_tex_img(f"panel_art_{mode}", panel_rgba)

    def upload_flow_strip(self, mode: str, layer: str, img: Image.Image) -> None:
        gl = self._gl
        key = f"flow_{mode}_{layer}"
        tid = self._textures.get(key)
        if tid is None:
            out_id = wt.UINT()
            gl.glGenTextures(1, ctypes.byref(out_id))
            tid = int(out_id.value)
            self._textures[key] = tid

        gl.glBindTexture(GL_TEXTURE_2D, tid)
        gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
        gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT)
        gl.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)

        # OpenGL 1.1 完整 2 的幂 Mipmap 链（在 RGBa 预乘空间逐级重采样直至 1x1）
        lw, lh = FLOW_STRIP_W, 64
        lvl_img = img.convert("RGBa").resize((lw, lh), Image.Resampling.LANCZOS)
        self._tex_sizes[key] = (lw, lh)
        level = 0
        while True:
            gl.glTexImage2D(GL_TEXTURE_2D, level, GL_RGBA, lw, lh, 0, GL_RGBA, GL_UNSIGNED_BYTE, lvl_img.tobytes())
            if lw == 1 and lh == 1:
                break
            lw = max(1, lw // 2)
            lh = max(1, lh // 2)
            lvl_img = lvl_img.resize((lw, lh), Image.Resampling.LANCZOS)
            level += 1

    def set_flow_paths(self, paths: list[dict[str, Any]], *, spark_min_x: float | None = None) -> None:
        prepared = prepare_flow_paths(paths, resample_step=6.0)
        self._flow_paths = prepared
        self._flow_sparks = build_flow_sparks(prepared, count=36, min_x=spark_min_x, seed=2027)

    def _draw_flow_band(self, tex_key: str, path: dict[str, Any], now: float, alpha_mult: float) -> None:
        tid = self._textures.get(tex_key)
        if not tid or alpha_mult <= 0.002:
            return
        gl = self._gl
        speed = path["speed"]
        amp = path["amp"]
        phase = path["phase"]
        z = path["z"]
        now_t = now * 2.6 - phase
        now_spd = now * speed
        inv_strip = 1.0 / float(FLOW_STRIP_W)
        gl_color = gl.glColor4f
        gl_tex = gl.glTexCoord2f
        gl_vert = gl.glVertex3f
        sin_fn = math.sin
        gl.glBindTexture(GL_TEXTURE_2D, tid)
        gl.glBegin(GL_QUAD_STRIP)
        for px, py, nx, ny, s_i, half_w, base_a in path["verts"]:
            a = base_a * alpha_mult
            wob = amp * sin_fn(s_i * 0.032 - now_t)
            u = s_i * inv_strip - now_spd
            off_in = wob - half_w
            off_out = wob + half_w
            gl_color(a, a, a, a)
            gl_tex(u, 0.0)
            gl_vert(px + nx * off_in, py + ny * off_in, z)
            gl_tex(u, 1.0)
            gl_vert(px + nx * off_out, py + ny * off_out, z)
        gl.glEnd()

    def _draw_flow_sparks(self, now: float, alpha_mult: float, mode: str, z: float = -14.0) -> None:
        tid = self._textures.get("glow")
        if not tid or alpha_mult <= 0.01 or not self._flow_sparks:
            return
        gl = self._gl
        gl.glBindTexture(GL_TEXTURE_2D, tid)
        gold_col = (1.0, 0.86, 0.48) if mode == "night" else (1.0, 0.90, 0.58)
        ice_col = (0.82, 0.94, 1.0) if mode == "night" else (0.94, 0.97, 1.0)
        gl_color = gl.glColor4f
        gl_push = gl.glPushMatrix
        gl_pop = gl.glPopMatrix
        gl_trans = gl.glTranslatef
        gl_rot = gl.glRotatef
        gl_scale = gl.glScalef
        gl_begin = gl.glBegin
        gl_end = gl.glEnd
        gl_tex = gl.glTexCoord2f
        gl_vert = gl.glVertex3f
        sin_fn = math.sin
        hypot_fn = math.hypot
        atan2_deg = math.degrees
        atan2_fn = math.atan2
        pi_val = math.pi
        for sp in self._flow_sparks:
            pts = sp["pts"]
            n = len(pts)
            if n < 2:
                continue
            t = (sp["t0"] + now * sp["spd"]) % 1.0
            vis_t = _clamp01((t - 0.18) / 0.82)
            env = sin_fn(vis_t * pi_val)
            twinkle = 0.65 + 0.35 * sin_fn(now * 5.2 + sp["phase"])
            a = alpha_mult * env * twinkle * 0.68
            if a <= 0.02:
                continue
            pos = t * (n - 1)
            i0 = min(n - 2, int(pos))
            frac = pos - i0
            x0, y0 = pts[i0]
            x1, y1 = pts[i0 + 1]
            px = x0 + (x1 - x0) * frac
            py = y0 + (y1 - y0) * frac
            tx, ty = x1 - x0, y1 - y0
            ln = hypot_fn(tx, ty)
            if ln > 1e-5:
                nx, ny = -ty / ln, tx / ln
                px += nx * sp["off_n"]
                py += ny * sp["off_n"]
            ang_deg = atan2_deg(atan2_fn(ty, tx))
            col = gold_col if sp["gold"] else ice_col
            half = sp["size"] * 0.5
            gl_color(col[0] * a, col[1] * a, col[2] * a, a)
            gl_push()
            gl_trans(float(px), float(py), float(z))
            gl_rot(float(ang_deg), 0.0, 0.0, 1.0)
            gl_scale(2.6, 0.45, 1.0)
            gl_begin(GL_QUADS)
            gl_tex(0.0, 0.0); gl_vert(-half, -half, 0.0)
            gl_tex(1.0, 0.0); gl_vert(half, -half, 0.0)
            gl_tex(1.0, 1.0); gl_vert(half, half, 0.0)
            gl_tex(0.0, 1.0); gl_vert(-half, half, 0.0)
            gl_end()
            gl_pop()

    def upload_tooltip(self, tip_img: Image.Image | None) -> None:
        if tip_img is not None:
            self._upload_tex_img("tooltip", tip_img)

    def _draw_hover_highlight(self, rect: tuple[float, float, float, float, str], par_x: float, par_y: float, z: float) -> None:
        x1, y1, x2, y2, kind = rect
        cx = (x1 + x2) * 0.5 + par_x
        cy = (y1 + y2) * 0.5 + par_y
        if kind in ("nav", "hdr"):
            self._draw_sprite_rot("glow", cx, cy, 56.0, 0.0, z=z, alpha=0.28, color=(1.0, 0.88, 0.54))
            return
        gl = self._gl
        x1p, y1p, x2p, y2p = x1 + par_x, y1 + par_y, x2 + par_x, y2 + par_y
        gl.glDisable(GL_TEXTURE_2D)
        try:
            gl.glBegin(GL_QUADS)
            gl.glColor4f(0.14, 0.11, 0.05, 0.14)
            gl.glVertex3f(x1p, y1p, z)
            gl.glVertex3f(x2p, y1p, z)
            gl.glVertex3f(x2p, y2p, z)
            gl.glVertex3f(x1p, y2p, z)
            gl.glColor4f(0.32, 0.25, 0.10, 0.32)
            gl.glVertex3f(x1p, y1p, z)
            gl.glVertex3f(x2p, y1p, z)
            gl.glVertex3f(x2p, y1p + 1.5, z)
            gl.glVertex3f(x1p, y1p + 1.5, z)
            gl.glVertex3f(x1p, y2p - 1.5, z)
            gl.glVertex3f(x2p, y2p - 1.5, z)
            gl.glVertex3f(x2p, y2p, z)
            gl.glVertex3f(x1p, y2p, z)
            gl.glEnd()
        finally:
            gl.glEnable(GL_TEXTURE_2D)

    def upload_ui_layers(
        self,
        cresc_ui: Image.Image | None,
        panel_ui: Image.Image | None,
        cresc_shadow: Image.Image | None = None,
        panel_shadow: Image.Image | None = None,
    ) -> None:
        if cresc_ui is not None:
            self._upload_tex_img("cresc_ui", cresc_ui)
        if panel_ui is not None:
            self._upload_tex_img("panel_ui", panel_ui)
        if cresc_shadow is not None:
            self._upload_tex_img("cresc_shadow", cresc_shadow)
        if panel_shadow is not None:
            self._upload_tex_img("panel_shadow", panel_shadow)

    def snapshot_prev_ui(
        self,
        cresc_ui: Image.Image,
        panel_ui: Image.Image,
        cresc_shadow: Image.Image | None = None,
        panel_shadow: Image.Image | None = None,
    ) -> None:
        self._upload_tex_img("cresc_ui_prev", cresc_ui)
        self._upload_tex_img("panel_ui_prev", panel_ui)
        if cresc_shadow is not None:
            self._upload_tex_img("cresc_shadow_prev", cresc_shadow)
        if panel_shadow is not None:
            self._upload_tex_img("panel_shadow_prev", panel_shadow)

    def _set_3d_camera(self, rx_deg: float, ry_deg: float) -> None:
        gl = self._gl
        cx = self.canvas_w * 0.5
        cy = self.canvas_h * 0.5
        focal = self.focal
        # 与 project_corners_3d 完全等价的列主序 OpenGL 投影矩阵
        proj = (
            1.0 / cx, 0.0, 0.0, 0.0,
            0.0, -1.0 / cy, 0.0, 0.0,
            0.0, 0.0, 1.0 / focal, 1.0 / focal,
            0.0, 0.0, 0.0, 1.0,
        )
        mat = (_D * 16)(*proj)
        gl.glMatrixMode(GL_PROJECTION)
        gl.glLoadMatrixd(mat)
        gl.glMatrixMode(GL_MODELVIEW)
        gl.glLoadIdentity()
        gl.glRotatef(float(ry_deg), 0.0, 1.0, 0.0)
        gl.glRotatef(float(-rx_deg), 1.0, 0.0, 0.0)
        gl.glTranslatef(float(-cx), float(-cy), 0.0)

    def _draw_quad(self, tex_key: str, x: float, y: float, w: float, h: float, *, z: float = 0.0, alpha: float = 1.0, color: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> None:
        tid = self._textures.get(tex_key)
        if not tid or alpha <= 0.002:
            return
        gl = self._gl
        a = _clamp01(alpha)
        gl.glBindTexture(GL_TEXTURE_2D, tid)
        gl.glColor4f(color[0] * a, color[1] * a, color[2] * a, a)
        gl.glBegin(GL_QUADS)
        gl.glTexCoord2f(0.0, 0.0); gl.glVertex3f(x, y, z)
        gl.glTexCoord2f(1.0, 0.0); gl.glVertex3f(x + w, y, z)
        gl.glTexCoord2f(1.0, 1.0); gl.glVertex3f(x + w, y + h, z)
        gl.glTexCoord2f(0.0, 1.0); gl.glVertex3f(x, y + h, z)
        gl.glEnd()

    def _draw_sprite_rot(self, tex_key: str, cx: float, cy: float, size: float, rot_deg: float, *, z: float = 0.0, alpha: float = 1.0, color: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> None:
        tid = self._textures.get(tex_key)
        if not tid or alpha <= 0.002:
            return
        gl = self._gl
        a = _clamp01(alpha)
        half = size * 0.5
        gl.glBindTexture(GL_TEXTURE_2D, tid)
        gl.glColor4f(color[0] * a, color[1] * a, color[2] * a, a)
        gl.glPushMatrix()
        gl.glTranslatef(float(cx), float(cy), float(z))
        if abs(rot_deg) > 0.01:
            gl.glRotatef(float(rot_deg), 0.0, 0.0, 1.0)
        gl.glBegin(GL_QUADS)
        gl.glTexCoord2f(0.0, 0.0); gl.glVertex3f(-half, -half, 0.0)
        gl.glTexCoord2f(1.0, 0.0); gl.glVertex3f(half, -half, 0.0)
        gl.glTexCoord2f(1.0, 1.0); gl.glVertex3f(half, half, 0.0)
        gl.glTexCoord2f(0.0, 1.0); gl.glVertex3f(-half, half, 0.0)
        gl.glEnd()
        gl.glPopMatrix()

    def _draw_reveal_panel(self, tex_key: str, expand_p: float, alpha_mult: float = 1.0) -> None:
        tid = self._textures.get(tex_key)
        if not tid:
            return
        gl = self._gl
        rows = len(self._reveal_grid) - 1
        cols = len(self._reveal_grid[0]) - 1
        thresh = _clamp01(expand_p) * 1.12
        soft = 0.24
        cw, ch = self.canvas_w, self.canvas_h

        gl.glBindTexture(GL_TEXTURE_2D, tid)
        gl.glBegin(GL_QUADS)
        for iy in range(rows):
            v0, v1 = iy / rows, (iy + 1) / rows
            y0, y1 = v0 * ch, v1 * ch
            r0, r1 = self._reveal_grid[iy], self._reveal_grid[iy + 1]
            for ix in range(cols):
                u0, u1 = ix / cols, (ix + 1) / cols
                x0, x1 = u0 * cw, u1 * cw
                a00 = _clamp01((thresh - r0[ix] + soft) / soft) * alpha_mult
                a10 = _clamp01((thresh - r0[ix + 1] + soft) / soft) * alpha_mult
                a11 = _clamp01((thresh - r1[ix + 1] + soft) / soft) * alpha_mult
                a01 = _clamp01((thresh - r1[ix] + soft) / soft) * alpha_mult
                if a00 <= 0.002 and a10 <= 0.002 and a11 <= 0.002 and a01 <= 0.002:
                    continue
                gl.glColor4f(a00, a00, a00, a00); gl.glTexCoord2f(u0, v0); gl.glVertex3f(x0, y0, 0.0)
                gl.glColor4f(a10, a10, a10, a10); gl.glTexCoord2f(u1, v0); gl.glVertex3f(x1, y0, 0.0)
                gl.glColor4f(a11, a11, a11, a11); gl.glTexCoord2f(u1, v1); gl.glVertex3f(x1, y1, 0.0)
                gl.glColor4f(a01, a01, a01, a01); gl.glTexCoord2f(u0, v1); gl.glVertex3f(x0, y1, 0.0)
        gl.glEnd()

    def _draw_comet_mesh(self, tex_key: str, collapse_p: float, ox: float, oy: float, alpha_mult: float = 1.0) -> None:
        tid = self._textures.get(tex_key)
        if not tid or alpha_mult <= 0.002:
            return
        gl = self._gl
        cp = _clamp01(collapse_p)
        cols, rows = 16, 8
        cw, ch = self.canvas_w, self.canvas_h
        panel_fade = (1.0 - _clamp01((cp - 0.56) / 0.30)) * alpha_mult
        if panel_fade <= 0.002:
            return

        def _warp_pt(u: float, v: float) -> tuple[float, float, float]:
            px, py = u * cw, v * ch
            # 越靠左侧拖尾滞后越多，形成弯曲的斜飞金色丝绸彗星带
            delay = (1.0 - u) * 0.24
            loc_t = _ease_in_out_cubic(_clamp01((cp - delay) / 0.62))
            squeeze = 1.0 - loc_t * 0.92
            tx = ox - (1.0 - u) * 210.0 * (1.0 - loc_t * 0.72)
            ty = oy + (1.0 - u) * 115.0 * (1.0 - loc_t * 0.72)
            wx = px + (tx - px) * loc_t
            wy = ty + (py - ty) * squeeze + math.sin(u * math.pi + cp * 4.0) * 16.0 * math.sin(loc_t * math.pi)
            return wx, wy, panel_fade

        gl.glBindTexture(GL_TEXTURE_2D, tid)
        gl.glBegin(GL_QUADS)
        for iy in range(rows):
            v0, v1 = iy / rows, (iy + 1) / rows
            for ix in range(cols):
                u0, u1 = ix / cols, (ix + 1) / cols
                for (u, v) in ((u0, v0), (u1, v0), (u1, v1), (u0, v1)):
                    wx, wy, a = _warp_pt(u, v)
                    gl.glColor4f(a, a, a, a)
                    gl.glTexCoord2f(u, v)
                    gl.glVertex3f(wx, wy, 0.0)
        gl.glEnd()

    def _draw_orb(self, ox: float, oy: float, radius: float, now: float, intensity: float) -> None:
        if intensity <= 0.01:
            return
        pulse = 1.0 + 0.07 * math.sin(now * 3.8)
        sz = 128.0 * (radius / 22.0) * pulse
        self._draw_sprite_rot("orb_base", ox, oy, sz, 0.0, z=0.0, alpha=intensity)
        self._draw_sprite_rot("orb_rings", ox, oy, sz, (now * 46.0) % 360.0, z=0.0, alpha=intensity)

    def render_frame_to_ptr(
        self,
        dst_ptr: int,
        now: float,
        *,
        mode: str,
        prev_mode: str | None = None,
        theme_t: float = 1.0,
        expand_p: float = 1.0,
        collapse_p: float = 0.0,
        orb_pos: tuple[float, float] = (860.0, 108.0),
        rx_deg: float = 0.0,
        ry_deg: float = 0.0,
        parallax: tuple[int, int] = (0, 0),
        pointer_xy: tuple[float, float] | None = None,
        nav_ring_xy: tuple[float, float] | None = None,
        stars: list[dict[str, Any]] = (),
        panel_fade: float = 1.0,
        hover_rect: tuple[float, float, float, float, str] | None = None,
        tooltip_box: tuple[float, float, float, float] | None = None,
    ) -> None:
        gl = self._gl
        ox, oy = orb_pos
        cw, ch = self.canvas_w, self.canvas_h

        gl.glEnable(GL_TEXTURE_2D)
        gl.glEnable(GL_BLEND)
        gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
        gl.glClearColor(0.0, 0.0, 0.0, 0.0)
        gl.glClear(GL_COLOR_BUFFER_BIT)
        self._set_3d_camera(rx_deg if collapse_p <= 0.001 else 0.0, ry_deg if collapse_p <= 0.001 else 0.0)

        # 纯悬浮金星珠态
        if collapse_p >= 0.999:
            self._draw_orb(ox, oy, 22.0, now, 1.0)
            gl.glReadPixels(0, 0, self.win_w, self.win_h, GL_BGRA, GL_UNSIGNED_BYTE, ctypes.c_void_p(dst_ptr))
            return

        # 最小化丝绸彗星卷收态
        if collapse_p > 0.001:
            self._draw_comet_mesh(f"panel_art_{mode}", collapse_p, ox, oy, 1.0)
            self._draw_comet_mesh(f"cresc_art_{mode}", collapse_p, ox, oy, 1.0)
            self._draw_comet_mesh("panel_ui", collapse_p, ox, oy, 1.0)
            self._draw_comet_mesh("cresc_ui", collapse_p, ox, oy, 1.0)
            tail_t = _ease_in_out_cubic(max(0.0, (collapse_p - 0.16) / 0.66))
            comet_a = 0.72 * math.sin(min(1.0, collapse_p / 0.88) * math.pi)
            if comet_a > 0.02:
                self._draw_sprite_rot(
                    "glow",
                    ox - 95.0 * (1.0 - tail_t * 0.75),
                    oy + 50.0 * (1.0 - tail_t * 0.75),
                    170.0 * (1.0 - tail_t * 0.4),
                    0.0,
                    alpha=comet_a,
                    color=(1.0, 0.88, 0.52),
                )
            orb_in = _ease_out_cubic((collapse_p - 0.30) / 0.46)
            if orb_in > 0.01:
                self._draw_orb(ox, oy, 28.0 - 6.0 * orb_in, now, orb_in)
            gl.glReadPixels(0, 0, self.win_w, self.win_h, GL_BGRA, GL_UNSIGNED_BYTE, ctypes.c_void_p(dst_ptr))
            return

        par_x, par_y = parallax
        ui_a = _clamp01((expand_p - 0.55) / 0.38) if expand_p < 1.0 else 1.0
        SHADOW_Z = -2.0
        STAR_Z = -18.0
        UI_FLOAT_Z = -44.0
        POINTER_Z = -46.0

        def _render_scene_for_mode(m_key: str, m_alpha: float, *, use_prev_ui: bool = False) -> None:
            if m_alpha <= 0.002:
                return

            flow_a = _clamp01((expand_p - 0.88) / 0.12) * m_alpha if (expand_p >= 0.88 and self._flow_paths) else 0.0

            # 1. 深层暗蓝背浪（z = +8.0，位于画板微微后方衬出立体厚度）
            if flow_a > 0.002:
                for fp in self._flow_paths:
                    if fp["layer"] == "deep":
                        self._draw_flow_band(f"flow_{m_key}_deep", fp, now, flow_a)

            # 2. 面板底板 & 新月底板（z = 0.0）
            if expand_p < 0.999:
                self._draw_reveal_panel(f"panel_art_{m_key}", expand_p, alpha_mult=m_alpha)
                cp_c = _ease_out_cubic((expand_p - 0.24) / 0.62)
                if cp_c > 0.02:
                    slide_dx = (1.0 - cp_c) * 95.0
                    self._draw_quad(f"cresc_art_{m_key}", slide_dx, 0.0, cw, ch, alpha=cp_c * m_alpha)
            else:
                self._draw_quad(f"panel_art_{m_key}", 0.0, 0.0, cw, ch, alpha=m_alpha)
                self._draw_quad(f"cresc_art_{m_key}", 0.0, 0.0, cw, ch, alpha=m_alpha)

            # 3. 主体油画流云（z = 0.0）+ 凌厉浪脊亮丝（z = -10.0）+ 飞扬星屑（z = -14.0）
            if flow_a > 0.002:
                for fp in self._flow_paths:
                    if fp["layer"] != "deep":
                        self._draw_flow_band(f"flow_{m_key}_{fp['layer']}", fp, now, flow_a)
                self._draw_flow_sparks(now, flow_a, m_key, z=-14.0)

            # 4. 呼吸星尘穿行于中间层（z = STAR_Z）
            star_op = min(1.0, expand_p * 1.25) * m_alpha
            if star_op > 0.02:
                for st in stars:
                    sx_p = 216.0 + ((st["x"] - 216.0 + st["vx"] * now) % 704.0)
                    sy_p = 114.0 + ((st["y"] - 114.0 + st["vy"] * now) % 324.0)
                    b = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(now * st["speed"] + st["phase"]))
                    col = (1.0, 0.88, 0.53) if st["gold"] else (0.82, 0.90, 1.0)
                    self._draw_sprite_rot("glow", sx_p, sy_p, st["r"] * 7.5 * (0.85 + 0.35 * b), 0.0, z=STAR_Z, alpha=0.82 * b * star_op, color=col)

            # 5. 贴画板的清晰投射落影（z = SHADOW_Z，反方向微移）+ 真 3D 浮空前景文字控件层（z = UI_FLOAT_Z）
            p_key = "panel_ui_prev" if use_prev_ui else "panel_ui"
            c_key = "cresc_ui_prev" if use_prev_ui else "cresc_ui"
            p_sh_key = "panel_shadow_prev" if use_prev_ui else "panel_shadow"
            c_sh_key = "cresc_shadow_prev" if use_prev_ui else "cresc_shadow"
            sh_x = float(int(round(-par_x * 0.45)))
            sh_y = float(int(round(-par_y * 0.45)))
            p_fade = 1.0 if use_prev_ui else _clamp01(panel_fade)
            if p_sh_key in self._textures:
                self._draw_quad(p_sh_key, sh_x, sh_y, cw, ch, z=SHADOW_Z, alpha=ui_a * m_alpha * p_fade)
            self._draw_quad(p_key, float(par_x), float(par_y), cw, ch, z=UI_FLOAT_Z, alpha=ui_a * m_alpha * p_fade)
            if expand_p >= 0.999:
                if c_sh_key in self._textures:
                    self._draw_quad(c_sh_key, sh_x, sh_y, cw, ch, z=SHADOW_Z, alpha=ui_a * m_alpha)
                self._draw_quad(c_key, float(par_x), float(par_y), cw, ch, z=UI_FLOAT_Z, alpha=ui_a * m_alpha)
            elif expand_p > 0.28:
                cp_c = _ease_out_cubic((expand_p - 0.24) / 0.62)
                slide_dx = (1.0 - cp_c) * 95.0
                if c_sh_key in self._textures:
                    self._draw_quad(c_sh_key, slide_dx + sh_x, sh_y, cw, ch, z=SHADOW_Z, alpha=ui_a * cp_c * m_alpha)
                self._draw_quad(c_key, slide_dx, 0.0, cw, ch, z=UI_FLOAT_Z, alpha=ui_a * cp_c * m_alpha)

        if prev_mode and theme_t < 0.999:
            _render_scene_for_mode(prev_mode, 1.0 - theme_t, use_prev_ui=("cresc_ui_prev" in self._textures))
            _render_scene_for_mode(mode, theme_t, use_prev_ui=False)
            ring_sz = 48.0 + theme_t * 1720.0
            ring_a = 0.72 * math.sin(theme_t * math.pi)
            if ring_a > 0.02:
                self._draw_sprite_rot("ripple", 764.0, 96.0, ring_sz, 0.0, alpha=ring_a)
        else:
            _render_scene_for_mode(mode, 1.0, use_prev_ui=False)

        if nav_ring_xy is not None:
            ring_a = _ease_out_cubic((expand_p - 0.26) / 0.58) if expand_p < 1.0 else 1.0
            if ring_a > 0.02:
                self._draw_sprite_rot(
                    "nav_ring",
                    nav_ring_xy[0] + par_x,
                    nav_ring_xy[1] + par_y,
                    96.0,
                    (now * 42.0) % 360.0,
                    z=UI_FLOAT_Z,
                    alpha=ring_a,
                )

        if expand_p >= 0.98:
            if hover_rect is not None:
                self._draw_hover_highlight(hover_rect, float(par_x), float(par_y), UI_FLOAT_Z - 1.0)
            if tooltip_box is not None and "tooltip" in self._textures:
                tx, ty, tw, th = tooltip_box
                self._draw_quad("tooltip", tx + par_x, ty + par_y, tw, th, z=UI_FLOAT_Z - 2.0, alpha=1.0)

        if expand_p < 0.999:
            orb_fade = 1.0 - _ease_in_out_cubic((expand_p - 0.12) / 0.36)
            if orb_fade > 0.01:
                orb_r = 22.0 + expand_p * 32.0
                move_t = _ease_out_cubic(min(1.0, expand_p / 0.28))
                ocx = ox + (310.0 - ox) * move_t
                ocy = oy + (278.0 - oy) * move_t
                self._draw_orb(ocx, ocy, orb_r, now, orb_fade)

        if pointer_xy is not None and expand_p >= 0.98:
            px, py = pointer_xy
            if 55 <= px <= cw - 55 and 55 <= py <= ch - 55:
                self._draw_sprite_rot("glow", px, py, 165.0, 0.0, z=POINTER_Z, alpha=0.14, color=(1.0, 0.89, 0.59))

        gl.glReadPixels(0, 0, self.win_w, self.win_h, GL_BGRA, GL_UNSIGNED_BYTE, ctypes.c_void_p(dst_ptr))

    def render_flow_only_to_ptr(self, dst_ptr: int, now: float, *, mode: str = "night") -> None:
        """仅绘制流光层（供视觉/占比验证直接观测流光）。"""
        gl = self._gl
        gl.glEnable(GL_TEXTURE_2D)
        gl.glEnable(GL_BLEND)
        gl.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
        gl.glClearColor(0.0, 0.0, 0.0, 0.0)
        gl.glClear(GL_COLOR_BUFFER_BIT)
        self._set_3d_camera(0.0, 0.0)
        for fp in self._flow_paths:
            self._draw_flow_band(f"flow_{mode}_{fp['layer']}", fp, now, 1.0)
        self._draw_flow_sparks(now, 1.0, mode, z=-14.0)
        gl.glReadPixels(0, 0, self.win_w, self.win_h, GL_BGRA, GL_UNSIGNED_BYTE, ctypes.c_void_p(dst_ptr))

    def close(self) -> None:
        gl = self._gl
        if self._textures:
            try:
                ids = list(self._textures.values())
                arr = (wt.UINT * len(ids))(*ids)
                gl.glDeleteTextures(len(ids), arr)
            except Exception:
                pass
            self._textures.clear()
        if self._rc:
            try:
                gl.wglMakeCurrent(None, None)
                gl.wglDeleteContext(self._rc)
            except Exception:
                pass
            self._rc = None
        if self._dc and self._hwnd:
            try:
                self._u32.ReleaseDC(self._hwnd, self._dc)
            except Exception:
                pass
            self._dc = None
        if self._hwnd:
            try:
                self._u32.DestroyWindow(self._hwnd)
            except Exception:
                pass
            self._hwnd = None
        self.available = False
