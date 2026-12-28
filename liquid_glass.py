# -*- coding: utf-8 -*-
"""归位 · 液态玻璃（Liquid Glass）光学渲染与桌面壁纸采样引擎。

基于 Qyin Liquid Glass 3.0.1（MIT License）的 GlassSurface 面板光学模型，
采用纯 Python + Pillow 实现，零新增依赖，不执行定时截屏：
1. DesktopBackdropProvider：按真实屏幕物理坐标读取并缓存 Windows 当前壁纸
   （支持 Fill / Fit / Stretch / Center / Tile / Span），无壁纸时降级为系统纯色或
   清透晨光渐变底图，并预生成 1/3 分辨率柔化磨砂图。
2. LiquidGlassRenderer：移植 optics.js 面板卷边透镜折射公式（height / travel /
   arc / roll），通过 Pillow C 级 Image.Transform.MESH 实现中心通透、边缘与圆角
   自然弯折折射，叠加卷边棱镜微色散、色度润泽、方向性菲涅尔双层高光（sun =
   normalize(-0.69, -0.74)）、弯月面环境反光与厚度微暗带，并支持 Windows
   -transparentcolor 窗口专用的零黑边抗锯齿预乘输出。
"""

from __future__ import annotations

from collections import OrderedDict
import math
import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk

_RESAMPLE_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)
_RESAMPLE_BILINEAR = getattr(getattr(Image, "Resampling", Image), "BILINEAR", Image.BILINEAR)
_TRANSFORM_MESH = getattr(getattr(Image, "Transform", Image), "MESH", Image.MESH)

# 对齐 optics.js 的主光源方向 normalize(-0.69, -0.74)
_SUN_LEN = math.hypot(-0.69, -0.74)
_SUN_X = -0.69 / _SUN_LEN
_SUN_Y = -0.74 / _SUN_LEN
_L_R, _L_G, _L_B = 0.2126, 0.7152, 0.0722


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _band(x: float, w: float) -> float:
    if w <= 1e-6:
        return 0.0
    z = x / w
    return math.exp(-(z * z))


def _rounded_rect_sdf_and_normal(
    lx: float,
    ly: float,
    half_w: float,
    half_h: float,
    rad: float,
) -> tuple[float, float, float]:
    """返回到圆角矩形边界的内距 d（内部为正）及外法线 (nx, ny)。"""
    r = max(0.0, min(rad, half_w, half_h))
    gx = half_w - abs(lx)
    gy = half_h - abs(ly)
    qx = lx + half_w
    qy = ly + half_h

    dx = 0.0
    dy = 0.0
    in_corner = False
    if r > 0.0:
        if qx < r and qy < r:
            dx = qx - r
            dy = qy - r
            in_corner = True
        elif 2.0 * half_w - qx < r and qy < r:
            dx = qx - (2.0 * half_w - r)
            dy = qy - r
            in_corner = True
        elif 2.0 * half_w - qx < r and 2.0 * half_h - qy < r:
            dx = qx - (2.0 * half_w - r)
            dy = qy - (2.0 * half_h - r)
            in_corner = True
        elif qx < r and 2.0 * half_h - qy < r:
            dx = qx - r
            dy = qy - (2.0 * half_h - r)
            in_corner = True

    if in_corner:
        dist = math.hypot(dx, dy)
        if dist > 1e-6:
            return r - dist, dx / dist, dy / dist
        return r, 0.0, -1.0

    if gx < gy:
        return gx, (1.0 if lx >= 0.0 else -1.0), 0.0
    return gy, 0.0, (1.0 if ly >= 0.0 else -1.0)


def _mean_luminance(img_rgb: Image.Image) -> float:
    """计算 RGB 图像（可为缩小后的采样图）的平均相对亮度 0..1。"""
    sample = img_rgb.resize((16, 16), _RESAMPLE_BILINEAR) if max(img_rgb.size) > 24 else img_rgb
    raw = sample.tobytes()
    n = len(raw) // 3
    if n <= 0:
        return 0.5
    rs = sum(raw[0::3])
    gs = sum(raw[1::3])
    bs = sum(raw[2::3])
    return (_L_R * rs + _L_G * gs + _L_B * bs) / (255.0 * n)


def _build_rounded_mask(pw: int, ph: int, radius_px: int) -> Image.Image:
    """使用超采样生成抗锯齿圆角 L 蒙版。"""
    r = max(0, min(int(radius_px), pw // 2, ph // 2))
    if r <= 0:
        return Image.new("L", (pw, ph), 255)
    oversample = 4 if max(pw, ph) <= 1600 else 2
    mw, mh = pw * oversample, ph * oversample
    mr = r * oversample
    hi = Image.new("L", (mw, mh), 0)
    ImageDraw.Draw(hi).rounded_rectangle((0, 0, mw - 1, mh - 1), radius=mr, fill=255)
    return hi.resize((pw, ph), _RESAMPLE_LANCZOS)


def _read_windows_wallpaper_info() -> tuple[str | None, str, str, tuple[int, int, int] | None]:
    """读取 Windows 当前壁纸路径、WallpaperStyle、TileWallpaper 与纯色桌面背景。"""
    if os.name != "nt":
        return None, "10", "0", None
    wp_path: str | None = None
    style = "10"
    tile = "0"
    bg_rgb: tuple[int, int, int] | None = None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            try:
                raw_wp, _ = winreg.QueryValueEx(k, "WallPaper")
                if raw_wp and str(raw_wp).strip():
                    wp_path = str(raw_wp).strip()
            except OSError:
                pass
            try:
                style = str(winreg.QueryValueEx(k, "WallpaperStyle")[0]).strip() or "10"
            except OSError:
                pass
            try:
                tile = str(winreg.QueryValueEx(k, "TileWallpaper")[0]).strip() or "0"
            except OSError:
                pass
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Colors") as k:
            try:
                raw_bg, _ = winreg.QueryValueEx(k, "Background")
                parts = str(raw_bg).strip().split()
                if len(parts) == 3:
                    bg_rgb = (
                        max(0, min(255, int(parts[0]))),
                        max(0, min(255, int(parts[1]))),
                        max(0, min(255, int(parts[2]))),
                    )
            except (OSError, ValueError):
                pass
    except Exception:
        pass

    if not wp_path or not Path(wp_path).is_file():
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            transcoded = Path(appdata) / "Microsoft" / "Windows" / "Themes" / "TranscodedWallpaper"
            if transcoded.is_file():
                wp_path = str(transcoded)
            else:
                wp_path = None
        else:
            wp_path = None
    return wp_path, style, tile, bg_rgb


def _adapt_wallpaper(
    src_rgb: Image.Image,
    tw: int,
    th: int,
    style: str,
    tile: str,
    bg_rgb: tuple[int, int, int] = (28, 44, 62),
) -> Image.Image:
    """按 Windows WallpaperStyle / TileWallpaper 将源壁纸适配到屏幕尺寸。"""
    sw, sh = src_rgb.size
    if sw <= 0 or sh <= 0 or tw <= 0 or th <= 0:
        return Image.new("RGB", (max(1, tw), max(1, th)), bg_rgb)

    if tile == "1":
        canvas = Image.new("RGB", (tw, th), bg_rgb)
        for ty in range(0, th, sh):
            for tx in range(0, tw, sw):
                canvas.paste(src_rgb, (tx, ty))
        return canvas

    # 2 = Stretch
    if style == "2":
        return src_rgb.resize((tw, th), _RESAMPLE_LANCZOS)

    # 6 = Fit
    if style == "6":
        scale = min(tw / sw, th / sh)
        nw = max(1, int(round(sw * scale)))
        nh = max(1, int(round(sh * scale)))
        resized = src_rgb.resize((nw, nh), _RESAMPLE_LANCZOS)
        canvas = Image.new("RGB", (tw, th), bg_rgb)
        canvas.paste(resized, ((tw - nw) // 2, (th - nh) // 2))
        return canvas

    # 0 = Center
    if style == "0":
        canvas = Image.new("RGB", (tw, th), bg_rgb)
        left = (tw - sw) // 2
        top = (th - sh) // 2
        canvas.paste(src_rgb, (left, top))
        return canvas

    # 10 = Fill, 22 = Span（及默认兜底）：等比放大居中裁切铺满
    scale = max(tw / sw, th / sh)
    nw = max(tw, int(round(sw * scale)))
    nh = max(th, int(round(sh * scale)))
    resized = src_rgb.resize((nw, nh), _RESAMPLE_LANCZOS)
    left = max(0, (nw - tw) // 2)
    top = max(0, (nh - th) // 2)
    return resized.crop((left, top, left + tw, top + th))


def _build_gradient_backdrop(width: int, height: int, *, rich_preview: bool = False) -> Image.Image:
    """生成柔和清透的蓝绿晨光渐变底图（含柔和色斑与斜光，凸显折射畸变）。"""
    w = max(16, int(width))
    h = max(16, int(height))
    gw, gh = min(w, 240), min(h, 160)
    buf = bytearray(gw * gh * 3)
    idx = 0
    for y in range(gh):
        v = y / max(1, gh - 1)
        for x in range(gw):
            u = x / max(1, gw - 1)
            if rich_preview:
                # 弹窗预览用：更有色彩与斜向光带层次的山岚彩光背景，使边缘弯折一目了然
                r = 46.0 + 135.0 * (1.0 - v) * 0.55 + 95.0 * math.exp(-((u - 0.18) ** 2 / 0.10 + (v - 0.25) ** 2 / 0.14))
                g = 78.0 + 105.0 * (1.0 - v) * 0.60 + 75.0 * math.exp(-((u - 0.56) ** 2 / 0.16 + (v - 0.30) ** 2 / 0.18))
                b = 108.0 + 102.0 * (1.0 - 0.55 * v) + 60.0 * math.exp(-((u - 0.85) ** 2 / 0.12 + (v - 0.68) ** 2 / 0.16))
                # 叠加温暖霞光与斜带纹理
                glow = math.exp(-((u - 0.72) ** 2 / 0.08 + (v - 0.22) ** 2 / 0.09))
                r += 76.0 * glow
                g += 36.0 * glow
                b += 14.0 * glow
                wave = math.sin((u * 3.1 - v * 2.2) * math.pi)
                band_val = max(0.0, wave) * 18.0
                # 下方柔和山影层次
                ridge1 = 0.62 + 0.08 * math.sin(u * 4.6 + 0.5)
                ridge2 = 0.78 + 0.06 * math.cos(u * 6.2 - 0.4)
                if v > ridge1:
                    k = _clamp((v - ridge1) / 0.04, 0.0, 1.0)
                    r = r * (1.0 - 0.36 * k) + 34.0 * 0.36 * k
                    g = g * (1.0 - 0.28 * k) + 74.0 * 0.28 * k
                    b = b * (1.0 - 0.22 * k) + 92.0 * 0.22 * k
                if v > ridge2:
                    k = _clamp((v - ridge2) / 0.04, 0.0, 1.0)
                    r = r * (1.0 - 0.42 * k) + 28.0 * 0.42 * k
                    g = g * (1.0 - 0.38 * k) + 52.0 * 0.38 * k
                    b = b * (1.0 - 0.32 * k) + 68.0 * 0.32 * k
                r += band_val * 0.8
                g += band_val * 0.9
                b += band_val
            else:
                # 桌面无壁纸兜底：清透晨雾蓝绿渐变
                r = 166.0 + 42.0 * (1.0 - v) + 26.0 * (1.0 - u)
                g = 192.0 + 30.0 * (1.0 - v) + 18.0 * u
                b = 208.0 + 26.0 * (1.0 - v) - 8.0 * u
            buf[idx] = int(_clamp(r, 0.0, 255.0))
            buf[idx + 1] = int(_clamp(g, 0.0, 255.0))
            buf[idx + 2] = int(_clamp(b, 0.0, 255.0))
            idx += 3
    img = Image.frombytes("RGB", (gw, gh), bytes(buf))
    return img.resize((w, h), _RESAMPLE_BILINEAR)


def _make_frosted(scene_rgb: Image.Image) -> Image.Image:
    """以 1/3 分辨率预生成柔和磨砂图（等效半径 ~24px 的平滑高斯模糊）。"""
    sw, sh = scene_rgb.size
    fw = max(16, int(round(sw / 3.0)))
    fh = max(16, int(round(sh / 3.0)))
    small = scene_rgb.resize((fw, fh), _RESAMPLE_BILINEAR)
    blurred = small.filter(ImageFilter.GaussianBlur(radius=9.0))
    return blurred.resize((sw, sh), _RESAMPLE_BILINEAR)


def _make_tinted_edge_image(scene_rgb: Image.Image) -> Image.Image:
    """轻微增强色度（对应 optics.js rich(rgb, 1.11)）。"""
    return ImageEnhance.Color(scene_rgb).enhance(1.13)


class DesktopBackdropProvider:
    """按屏幕尺寸缓存真实桌面壁纸原图与柔化磨砂图（不执行截屏）。"""

    def __init__(self) -> None:
        self._cache_key: tuple[Any, ...] | None = None
        self._scene: Image.Image | None = None
        self._frosted: Image.Image | None = None
        self._version: str = ""
        self._drag_bodies: OrderedDict[tuple[str, bool], Image.Image] = OrderedDict()
        self._custom_cache: OrderedDict[tuple[int, int, int, int], tuple[Image.Image, Image.Image, str]] = OrderedDict()

    def clear(self) -> None:
        self._cache_key = None
        self._scene = None
        self._frosted = None
        self._version = ""
        self._drag_bodies.clear()
        self._custom_cache.clear()

    @staticmethod
    def build_preview_backdrop(width: int, height: int) -> Image.Image:
        """为「收纳盒颜色」弹窗生成柔和彩光山岚预览底图。"""
        base = _build_gradient_backdrop(width, height, rich_preview=True)
        draw = ImageDraw.Draw(base, "RGBA")
        w, h = base.size
        # 几道轻柔的半透明斜光与圆斑，帮助用户一眼看出玻璃边缘折射弯折
        draw.ellipse((-w * 0.08, -h * 0.35, w * 0.42, h * 0.55), fill=(255, 224, 182, 46))
        draw.ellipse((w * 0.48, h * 0.05, w * 0.96, h * 0.85), fill=(118, 206, 198, 42))
        draw.line((0, h * 0.38, w, h * 0.14), fill=(255, 248, 232, 68), width=max(2, int(round(h * 0.028))))
        draw.line((w * 0.08, h * 0.86, w * 0.94, h * 0.52), fill=(224, 242, 255, 58), width=max(2, int(round(h * 0.022))))
        return base

    def get_screen_backdrop(
        self,
        screen_w: int,
        screen_h: int,
        *,
        custom_image: Image.Image | None = None,
        wallpaper_path_override: str | None = None,
        use_cached: bool = False,
    ) -> tuple[Image.Image, Image.Image, str]:
        sw = max(16, int(screen_w))
        sh = max(16, int(screen_h))

        if (
            use_cached
            and custom_image is None
            and self._scene is not None
            and self._frosted is not None
            and self._scene.size == (sw, sh)
        ):
            return self._scene, self._frosted, self._version

        if custom_image is not None:
            ckey = (id(custom_image), custom_image.size[0], custom_image.size[1], sw * 100000 + sh)
            cached = self._custom_cache.get(ckey)
            if cached is not None:
                self._custom_cache.move_to_end(ckey)
                return cached
            rgb = custom_image.convert("RGB")
            if rgb.size != (sw, sh):
                rgb = _adapt_wallpaper(rgb, sw, sh, "10", "0")
            fr = _make_frosted(rgb)
            ver = f"custom:{id(custom_image)}:{sw}x{sh}"
            entry = (rgb, fr, ver)
            self._custom_cache[ckey] = entry
            while len(self._custom_cache) > 8:
                self._custom_cache.popitem(last=False)
            return entry

        wp_path: str | None = None
        style = "10"
        tile = "0"
        bg_rgb: tuple[int, int, int] | None = None

        if wallpaper_path_override and str(wallpaper_path_override).strip():
            cand = Path(str(wallpaper_path_override).strip())
            if cand.is_file():
                wp_path = str(cand)

        if wp_path is None:
            wp_path, style, tile, bg_rgb = _read_windows_wallpaper_info()

        mtime_ns = 0
        norm_path = ""
        if wp_path:
            try:
                p = Path(wp_path)
                st = p.stat()
                norm_path = os.path.normcase(os.path.abspath(str(p)))
                mtime_ns = int(st.st_mtime_ns)
            except OSError:
                wp_path = None

        key = (norm_path, mtime_ns, style, tile, bg_rgb, sw, sh)
        if key == self._cache_key and self._scene is not None and self._frosted is not None:
            return self._scene, self._frosted, self._version

        scene: Image.Image | None = None
        if wp_path:
            try:
                with Image.open(wp_path) as raw:
                    raw.load()
                    oriented = ImageOps.exif_transpose(raw).convert("RGB")
                scene = _adapt_wallpaper(oriented, sw, sh, style, tile, bg_rgb or (28, 44, 62))
            except Exception:
                scene = None

        if scene is None:
            if bg_rgb is not None:
                # 系统设为纯色桌面时叠加极柔和微光，保证玻璃轮廓仍可见
                base = Image.new("RGB", (sw, sh), bg_rgb)
                grad = _build_gradient_backdrop(sw, sh, rich_preview=False)
                scene = Image.blend(base, grad, 0.16)
            else:
                scene = _build_gradient_backdrop(sw, sh, rich_preview=False)

        frosted = _make_frosted(scene)
        self._cache_key = key
        self._scene = scene
        self._frosted = frosted
        self._version = f"{norm_path}:{mtime_ns}:{style}:{tile}:{bg_rgb}:{sw}x{sh}"
        self._drag_bodies.clear()
        return scene, frosted, self._version

    def get_drag_backdrop(
        self,
        screen_w: int,
        screen_h: int,
        *,
        is_inbox: bool = False,
        custom_image: Image.Image | None = None,
        wallpaper_path_override: str | None = None,
        use_cached: bool = True,
    ) -> tuple[Image.Image, Image.Image, str]:
        """获取并缓存拖动专用的全屏混合玻璃底图，避免拖动期间逐帧重算磨砂混合与注册表。"""
        scene, frosted, ver = self.get_screen_backdrop(
            screen_w,
            screen_h,
            custom_image=custom_image,
            wallpaper_path_override=wallpaper_path_override,
            use_cached=use_cached,
        )
        dkey = (ver, bool(is_inbox))
        cached = self._drag_bodies.get(dkey)
        if cached is not None:
            self._drag_bodies.move_to_end(dkey)
            return scene, cached, ver
        clear_weight = 0.32 if is_inbox else 0.38
        drag_body = _make_tinted_edge_image(Image.blend(frosted, scene, clear_weight))
        self._drag_bodies[dkey] = drag_body
        while len(self._drag_bodies) > 4:
            self._drag_bodies.popitem(last=False)
        return scene, drag_body, ver


def _build_panel_axes(length: int, lip: float) -> list[float]:
    """为面板构建非均匀网格刻度：两端卷边细分成 4 段，中心大跨度合并为 1 段。"""
    n = max(1, int(length))
    b = max(2.0, min(float(lip), n / 2.0))
    pts = {0.0, float(n)}
    for frac in (0.18, 0.42, 0.70, 1.0):
        pts.add(round(b * frac, 2))
        pts.add(round(n - b * frac, 2))
    # 中心至少保留 1 个分割点以免过于稀疏
    if n > 2.0 * b + 4.0:
        pts.add(round(n * 0.5, 2))
    ordered = sorted(p for p in pts if 0.0 <= p <= float(n))
    dedup: list[float] = []
    for p in ordered:
        if not dedup or p - dedup[-1] >= 0.9:
            dedup.append(p)
    if dedup[-1] < float(n):
        dedup[-1] = float(n)
    return dedup


def _build_mesh_quads(
    pw: int,
    ph: int,
    rad_px: float,
    pad: int,
    scale: float,
) -> tuple[list[tuple[tuple[int, int, int, int], tuple[float, ...]]], float, float]:
    """生成 Pillow Image.Transform.MESH 网格，移植 optics.js 卷边折射公式。"""
    half_w = pw / 2.0
    half_h = ph / 2.0
    min_half = min(half_w, half_h)
    r = max(0.0, min(rad_px, min_half))
    # 对齐 optics.js panel 分支：height = min(0.38*r, 15*scale), travel = min(0.58*r, 24*scale)
    lip_h = max(2.0, min(0.38 * min_half, 15.0 * scale))
    travel = min(0.58 * min_half, 24.0 * scale)

    xs = _build_panel_axes(pw, max(lip_h, r * 0.85))
    ys = _build_panel_axes(ph, max(lip_h, r * 0.85))

    def _src_uv(px: float, py: float) -> tuple[float, float]:
        lx = px - half_w
        ly = py - half_h
        d, nx, ny = _rounded_rect_sdf_and_normal(lx, ly, half_w, half_h, r)
        t = _clamp(1.0 - max(0.0, d) / lip_h, 0.0, 1.0)
        if t <= 0.0:
            return (px + pad, py + pad)
        arc = t * (1.0 + 0.22 * (1.0 - t))
        arc_c = min(0.9999, arc)
        roll = 1.0 - math.sqrt(max(0.0, 1.0 - arc_c * arc_c))
        disp = travel * roll
        return (px + pad - nx * disp, py + pad - ny * disp)

    uv_grid = [[_src_uv(x, y) for x in xs] for y in ys]
    quads: list[tuple[tuple[int, int, int, int], tuple[float, ...]]] = []
    for yi in range(len(ys) - 1):
        y0 = int(round(ys[yi]))
        y1 = int(round(ys[yi + 1]))
        if y1 <= y0:
            continue
        for xi in range(len(xs) - 1):
            x0 = int(round(xs[xi]))
            x1 = int(round(xs[xi + 1]))
            if x1 <= x0:
                continue
            nw = uv_grid[yi][xi]
            sw = uv_grid[yi + 1][xi]
            se = uv_grid[yi + 1][xi + 1]
            ne = uv_grid[yi][xi + 1]
            # Pillow MESH source quad 顺序: (nw, sw, se, ne)
            quads.append(((x0, y0, x1, y1), (nw[0], nw[1], sw[0], sw[1], se[0], se[1], ne[0], ne[1])))
    return quads, lip_h, travel


def _build_panel_lut(
    pw: int,
    ph: int,
    rad_px: int,
    scale: float,
    dark_ink: bool,
) -> dict[str, Any]:
    """预计算指定尺寸、圆角和前景明暗下的面板光学查找层。"""
    half_w = pw / 2.0
    half_h = ph / 2.0
    min_half = min(half_w, half_h)
    r = float(max(0, min(rad_px, pw // 2, ph // 2)))
    pad = int(math.ceil(min(0.58 * min_half, 24.0 * scale))) + 6
    mesh_quads, lip_h, travel = _build_mesh_quads(pw, ph, r, pad, scale)

    aa_mask = _build_rounded_mask(pw, ph, int(round(r)))
    # 用于桌面透明色键窗口：保留抗锯齿圆角与外部透明的清晰二值外边界
    hard_alpha = aa_mask.point(lambda p: 255 if p >= 16 else 0)

    # 在 1/3 分辨率生成柔和光学遮罩（大幅降低冷启动耗时，同时保留 1:1 矢量锐利内高光弧）
    lw = max(24, min(pw, int(round(pw / 3.0))))
    lh = max(24, min(ph, int(round(ph / 3.0))))
    sx_ratio = pw / float(lw)
    sy_ratio = ph / float(lh)

    t_buf = bytearray(lw * lh)
    shade_buf = bytearray(lw * lh)
    rim_buf = bytearray(lw * lh * 4)

    # 边高光随 DPI 保持柔和精致的物理观感
    px_unit = max(1.0, scale)
    rim_idx = 0
    for iy in range(lh):
        py = (iy + 0.5) * sy_ratio
        ly = py - half_h
        uy = py / max(1.0, float(ph))
        for ix in range(lw):
            px = (ix + 0.5) * sx_ratio
            lx = px - half_w
            ux = px / max(1.0, float(pw))
            d, nx, ny = _rounded_rect_sdf_and_normal(lx, ly, half_w, half_h, r)
            t = _clamp(1.0 - max(0.0, d) / lip_h, 0.0, 1.0)
            p_idx = iy * lw + ix
            # 卷边厚度带（仅边缘显著，中心 0）
            t_buf[p_idx] = int(_clamp(t * 255.0, 0.0, 255.0))
            # 厚度微暗乘数：1 - 0.13 * t^2
            shade_buf[p_idx] = int(_clamp((1.0 - 0.13 * t * t) * 255.0, 0.0, 255.0))

            if d < -2.0 * px_unit:
                rim_idx += 4
                continue

            cosine = nx * _SUN_X + ny * _SUN_Y
            alignment = abs(cosine)
            head = max(0.0, cosine)
            tail = max(0.0, -cosine)
            facet = alignment * alignment * alignment * alignment
            sheen = max(0.0, (ux - 0.5) * _SUN_X + (uy - 0.5) * _SUN_Y + 0.36)

            rim = _band(d - 0.58 * px_unit, 1.05 * px_unit)
            sub = _band(d - 1.35 * px_unit, 1.95 * px_unit)
            line1 = _band(d - 1.35 * px_unit, 0.90 * px_unit)
            line2 = _band(d - lip_h * 0.25, max(1.2, 0.65 * px_unit + 0.04 * lip_h))
            meniscus = _band(d - lip_h * 0.21, max(1.5, lip_h * 0.22))

            # 主体高光能量：左上锐利亮弧 + 右下柔和冷青回光 + 表面柔光斜掠
            white_spec = (
                rim * (0.16 + 0.72 * facet)
                + line1 * (0.12 + 0.34 * head + 0.10 * tail)
                + line2 * (0.09 + 0.22 * head)
                + 0.055 * sub
                + 0.085 * sheen * sheen
            )
            cool_bounce = meniscus * (0.06 + 0.19 * tail) + line2 * 0.11 * tail

            if dark_ink:
                # 浅色背景：叠加极克制外轮廓细暗边以稳固玻璃轮廓，高光柔和不发白死
                edge_ink = (0.11 * rim + 0.05 * sub) * (1.0 - 0.35 * head)
                alpha_f = _clamp(white_spec * 0.58 + cool_bounce * 0.42 + edge_ink * 0.75, 0.0, 0.88)
                if alpha_f > 0.002:
                    w_mix = (white_spec * 0.58) / alpha_f
                    c_mix = (cool_bounce * 0.42) / alpha_f
                    i_mix = max(0.0, 1.0 - w_mix - c_mix)
                    cr = 250.0 * w_mix + 206.0 * c_mix + 48.0 * i_mix
                    cg = 252.0 * w_mix + 228.0 * c_mix + 66.0 * i_mix
                    cb = 255.0 * w_mix + 248.0 * c_mix + 92.0 * i_mix
                else:
                    cr = cg = cb = 255.0
            else:
                # 深色背景：晶莹方向性冷银高光与右下青蓝回光
                alpha_f = _clamp(white_spec * 0.68 + cool_bounce * 0.52, 0.0, 0.90)
                if alpha_f > 0.002:
                    c_ratio = (cool_bounce * 0.52) / alpha_f
                    cr = 248.0 * (1.0 - c_ratio) + 186.0 * c_ratio
                    cg = 251.0 * (1.0 - c_ratio) + 222.0 * c_ratio
                    cb = 255.0
                else:
                    cr = cg = cb = 255.0

            rim_buf[rim_idx] = int(_clamp(cr, 0.0, 255.0))
            rim_buf[rim_idx + 1] = int(_clamp(cg, 0.0, 255.0))
            rim_buf[rim_idx + 2] = int(_clamp(cb, 0.0, 255.0))
            rim_buf[rim_idx + 3] = int(_clamp(alpha_f * 255.0, 0.0, 255.0))
            rim_idx += 4

    t_mask = Image.frombytes("L", (lw, lh), bytes(t_buf)).resize((pw, ph), _RESAMPLE_BILINEAR)
    shade_mul = Image.frombytes("L", (lw, lh), bytes(shade_buf)).resize((pw, ph), _RESAMPLE_BILINEAR)
    rim_overlay = Image.frombytes("RGBA", (lw, lh), bytes(rim_buf)).resize((pw, ph), _RESAMPLE_BILINEAR)

    # 边缘锐利 1px 菲涅尔内高光弧（在原尺寸用矢量绘制消除 1/2 缩放的略微模糊）
    crisp_rim = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    cd = ImageDraw.Draw(crisp_rim)
    stroke_w = max(1, int(round(1.0 * px_unit)))
    inset = max(0, stroke_w // 2)
    rim_col = (255, 255, 255, 118 if not dark_ink else 155)
    cd.rounded_rectangle(
        (inset, inset, pw - 1 - inset, ph - 1 - inset),
        radius=max(0, int(round(r)) - inset),
        outline=rim_col,
        width=stroke_w,
    )
    # 沿左下 -> 右上淡出锐利内边，突出左上受光感
    grad_line = Image.new("L", (64, 64), 0)
    gpx = grad_line.load()
    for y in range(64):
        for x in range(64):
            u = x / 63.0
            v = y / 63.0
            tl = _clamp(1.0 - (u * 0.65 + v * 0.75), 0.0, 1.0)
            br = _clamp((u * 0.65 + v * 0.75) - 0.85, 0.0, 1.0) * 0.55
            gpx[x, y] = int(_clamp((0.28 + 0.72 * (tl ** 1.35) + br) * 255.0, 0.0, 255.0))
    rim_alpha = ImageChops.multiply(crisp_rim.getchannel("A"), grad_line.resize((pw, ph), _RESAMPLE_BILINEAR))
    crisp_rim.putalpha(rim_alpha)
    rim_overlay = Image.alpha_composite(rim_overlay, crisp_rim)

    edge_clarity_mask = t_mask.point(lambda p: int(p * 0.44))
    shade_rgb = Image.merge("RGB", (shade_mul, shade_mul, shade_mul))
    drag_veil = Image.new("RGBA", (pw, ph), (244, 249, 255, 58) if dark_ink else (190, 218, 245, 28))
    drag_overlay = Image.alpha_composite(drag_veil, rim_overlay)
    drag_overlay_rgb = drag_overlay.convert("RGB")
    drag_overlay_a = drag_overlay.getchannel("A")

    return {
        "pad": pad,
        "lip_h": lip_h,
        "travel": travel,
        "mesh_quads": mesh_quads,
        "t_mask": t_mask,
        "edge_clarity_mask": edge_clarity_mask,
        "shade_mul": shade_mul,
        "shade_rgb": shade_rgb,
        "rim_overlay": rim_overlay,
        "drag_overlay_rgb": drag_overlay_rgb,
        "drag_overlay_a": drag_overlay_a,
        "aa_mask": aa_mask,
        "hard_alpha": hard_alpha,
    }


def _apply_edge_dispersion(refracted_rgb: Image.Image, t_mask: Image.Image, shift_px: int) -> Image.Image:
    """仅在玻璃卷边厚度带内叠加轻微 RGB 棱镜色散，中心阅读区零重影。"""
    s = max(1, int(shift_px))
    r, g, b = refracted_rgb.split()
    r_shift = ImageChops.offset(r, s, s // 2)
    b_shift = ImageChops.offset(b, -s, -(s // 2))
    dispersed = Image.merge("RGB", (r_shift, g, b_shift))
    # 用 0.42 权重乘以卷边厚度遮罩 t_mask，中心 0、边缘轻柔色散
    edge_weight = t_mask.point(lambda p: int(p * 0.42))
    return Image.composite(dispersed, refracted_rgb, edge_weight)


def _crop_padded_backdrop(
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    pad: int,
) -> Image.Image:
    """按屏幕坐标安全裁切带 pad 边距的背景块，超出屏幕边缘处用边缘像素延展防黑边。"""
    sw, sh = img.size
    x1 = x - pad
    y1 = y - pad
    x2 = x + w + pad
    y2 = y + h + pad

    if x1 >= 0 and y1 >= 0 and x2 <= sw and y2 <= sh:
        return img.crop((x1, y1, x2, y2))

    # 边界夹取延展
    out = Image.new("RGB", (w + 2 * pad, h + 2 * pad), (120, 140, 160))
    cx1 = max(0, x1)
    cy1 = max(0, y1)
    cx2 = min(sw, x2)
    cy2 = min(sh, y2)
    if cx2 > cx1 and cy2 > cy1:
        sub = img.crop((cx1, cy1, cx2, cy2))
        out.paste(sub, (cx1 - x1, cy1 - y1))
        # 填充上下左右延展条，防止边缘折射拉入背景纯色
        dx1, dy1 = cx1 - x1, cy1 - y1
        dx2, dy2 = dx1 + sub.size[0], dy1 + sub.size[1]
        if dy1 > 0:
            top_row = sub.crop((0, 0, sub.size[0], 1)).resize((sub.size[0], dy1))
            out.paste(top_row, (dx1, 0))
        if dy2 < out.size[1]:
            bot_row = sub.crop((0, sub.size[1] - 1, sub.size[0], sub.size[1])).resize((sub.size[0], out.size[1] - dy2))
            out.paste(bot_row, (dx1, dy2))
        if dx1 > 0:
            left_col = out.crop((dx1, 0, dx1 + 1, out.size[1])).resize((dx1, out.size[1]))
            out.paste(left_col, (0, 0))
        if dx2 < out.size[0]:
            right_col = out.crop((dx2 - 1, 0, dx2, out.size[1])).resize((out.size[0] - dx2, out.size[1]))
            out.paste(right_col, (dx2, 0))
    return out


class LiquidGlassRenderer:
    """桌面收纳盒与设置预览共用的青音 3.0 液态玻璃渲染器（含 LUT 与贴图双层 LRU 缓存）。"""

    def __init__(self, max_entries: int = 96, backdrop_provider: DesktopBackdropProvider | None = None):
        self.max_entries = max(4, int(max_entries))
        self.backdrop = backdrop_provider if backdrop_provider is not None else DesktopBackdropProvider()
        self._lut_cache: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
        self._photo_cache: OrderedDict[tuple[Any, ...], tuple[ImageTk.PhotoImage, float, bool]] = OrderedDict()
        self._photo_tks: dict[tuple[Any, ...], Any] = {}
        self._pinned_refs: list[ImageTk.PhotoImage] = []

    @property
    def cache_size(self) -> int:
        return len(self._photo_cache)

    def clear(self) -> None:
        self._photo_cache.clear()
        self._photo_tks.clear()
        self._lut_cache.clear()
        self._pinned_refs.clear()
        self.backdrop.clear()
        clear_transparent_glass_shell_cache()

    def pin(self, photo: ImageTk.PhotoImage | None) -> None:
        if photo is not None:
            self._pinned_refs.append(photo)

    def unpin_all(self) -> None:
        self._pinned_refs.clear()

    def _get_lut(self, pw: int, ph: int, rad_px: int, scale: float, dark_ink: bool) -> dict[str, Any]:
        sc_q = round(max(0.5, min(4.0, float(scale))), 2)
        key = (pw, ph, rad_px, sc_q, bool(dark_ink))
        cached = self._lut_cache.get(key)
        if cached is not None:
            self._lut_cache.move_to_end(key)
            return cached
        lut = _build_panel_lut(pw, ph, rad_px, sc_q, dark_ink)
        self._lut_cache[key] = lut
        while len(self._lut_cache) > 64:
            self._lut_cache.popitem(last=False)
        return lut

    def render_pil(
        self,
        screen_x: float,
        screen_y: float,
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float = 22.0,
        screen_size: tuple[int, int] = (1920, 1080),
        badge_tone: str | None = None,
        hovered: bool = False,
        hot: bool = False,
        custom_backdrop: Image.Image | None = None,
        wallpaper_path_override: str | None = None,
        is_inbox: bool = False,
        premultiply_backdrop: bool = True,
    ) -> tuple[Image.Image, float, bool]:
        """渲染单块液态玻璃面板，返回 (RGBA图像, 最终表面相对亮度, 是否采用深墨文字)。"""
        sc = max(0.5, min(4.0, float(scale)))
        pw = max(16, int(round(float(width) * sc)))
        ph = max(16, int(round(float(height) * sc)))
        rad_px = max(0, min(int(round(float(radius) * sc)), pw // 2, ph // 2))
        sx = int(round(float(screen_x)))
        sy = int(round(float(screen_y)))

        scene_bg, frosted_bg, _ver = self.backdrop.get_screen_backdrop(
            screen_size[0],
            screen_size[1],
            custom_image=custom_backdrop,
            wallpaper_path_override=wallpaper_path_override,
        )

        # 先采样面板中心区域亮度以决定深/浅前景体系（对齐 optics.js darkInk 判断）
        raw_crop = _crop_padded_backdrop(scene_bg, sx, sy, pw, ph, 0)
        base_lum = _mean_luminance(raw_crop)
        dark_ink = base_lum >= 0.48

        lut = self._get_lut(pw, ph, rad_px, sc, dark_ink)
        pad = lut["pad"]
        mesh_quads = lut["mesh_quads"]
        t_mask = lut["t_mask"]
        edge_clarity_mask = lut["edge_clarity_mask"]
        shade_rgb = lut["shade_rgb"]
        rim_overlay = lut["rim_overlay"]
        aa_mask = lut["aa_mask"]
        hard_alpha = lut["hard_alpha"]

        scene_patch = _crop_padded_backdrop(scene_bg, sx, sy, pw, ph, pad)
        frosted_patch = _crop_padded_backdrop(frosted_bg, sx, sy, pw, ph, pad)

        # 均衡通透配比：保留 38% 清晰背景轮廓 + 62% 柔化磨砂
        # 待归位略微更清稳一档，形成与收纳盒的微妙层次
        clear_weight = 0.32 if is_inbox else 0.38
        body_patch = Image.blend(frosted_patch, scene_patch, clear_weight)
        body_patch = _make_tinted_edge_image(body_patch)

        # 卷边透镜网格折射（C 级 Pillow MESH）
        refracted_body = body_patch.transform((pw, ph), _TRANSFORM_MESH, mesh_quads, resample=_RESAMPLE_BILINEAR)
        refracted_clear = scene_patch.transform((pw, ph), _TRANSFORM_MESH, mesh_quads, resample=_RESAMPLE_BILINEAR)

        # 边缘厚度带稍微透出更多清晰折射细节，凸显液态曲面弯折感
        glass_rgb = Image.composite(refracted_clear, refracted_body, edge_clarity_mask)

        # 边缘棱镜微色散（仅厚度带，中心零重影）
        disp_shift = max(1, int(round(1.4 * sc)))
        glass_rgb = _apply_edge_dispersion(glass_rgb, t_mask, disp_shift)

        # 青音 3.0 面纱与环境亮度保护（避免纯白/极暗壁纸下文字失读）
        post_lum = _mean_luminance(glass_rgb)
        if dark_ink:
            bright = _smoothstep(0.29, 0.93, post_lum)
            veil_alpha = _clamp(0.18 + 0.24 * (1.0 - bright), 0.14, 0.38)
            if is_inbox:
                veil_alpha = _clamp(veil_alpha + 0.05, 0.18, 0.44)
            veil_layer = Image.new("RGB", (pw, ph), (244, 249, 255))
            glass_rgb = Image.blend(glass_rgb, veil_layer, veil_alpha)
        else:
            bright = _smoothstep(0.29, 0.93, post_lum)
            # 深色背景：轻微冰青冷霜反射提亮，避免液态玻璃在暗壁纸上融成黑块
            lift_layer = Image.new("RGB", (pw, ph), (190, 218, 245))
            glass_rgb = Image.blend(glass_rgb, lift_layer, 0.11 if not is_inbox else 0.14)
            veil_alpha = _clamp(0.10 + 0.18 * bright, 0.08, 0.28)
            veil_layer = Image.new("RGB", (pw, ph), (18, 30, 48))
            glass_rgb = Image.blend(glass_rgb, veil_layer, veil_alpha)

        # 轻柔折射环境色：略微染入盒子本身徽章色调，仅 4% 保持整体冰晶清透感
        if badge_tone and isinstance(badge_tone, str) and len(badge_tone) == 7 and badge_tone.startswith("#"):
            try:
                bt = (int(badge_tone[1:3], 16), int(badge_tone[3:5], 16), int(badge_tone[5:7], 16))
                glass_rgb = Image.blend(glass_rgb, Image.new("RGB", (pw, ph), bt), 0.045)
            except ValueError:
                pass

        # 卷边内侧厚度微暗带（1 - 0.13 * t^2）
        glass_rgb = ImageChops.multiply(glass_rgb, shade_rgb)

        # 叠加方向性菲涅尔高光、弯月面光带与斜掠反光
        glass_rgba = glass_rgb.convert("RGBA")
        glass_rgba = Image.alpha_composite(glass_rgba, rim_overlay)

        if hovered or hot:
            boost = Image.new("RGBA", (pw, ph), (255, 255, 255, 28 if hot else 18))
            glass_rgba = Image.alpha_composite(glass_rgba, boost)

        final_lum = _mean_luminance(glass_rgba.convert("RGB"))
        final_dark_ink = final_lum >= 0.48

        if premultiply_backdrop:
            # Windows -transparentcolor 零黑边零锯齿绝技：
            # 圆角抗锯齿过渡像素与未折射原壁纸预乘混合，再赋予硬二值化外轮廓 alpha
            merged_rgb = Image.composite(glass_rgba.convert("RGB"), raw_crop, aa_mask)
            out_rgba = merged_rgb.convert("RGBA")
            out_rgba.putalpha(hard_alpha)
        else:
            out_rgba = glass_rgba
            out_rgba.putalpha(aa_mask)

        return out_rgba, final_lum, final_dark_ink

    def render(
        self,
        screen_x: float,
        screen_y: float,
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float = 22.0,
        screen_size: tuple[int, int] = (1920, 1080),
        badge_tone: str | None = None,
        hovered: bool = False,
        hot: bool = False,
        custom_backdrop: Image.Image | None = None,
        wallpaper_path_override: str | None = None,
        is_inbox: bool = False,
        premultiply_backdrop: bool = True,
        master: Any = None,
    ) -> tuple[ImageTk.PhotoImage | None, float, bool]:
        """渲染并按屏幕物理坐标与版本 LRU 缓存 ImageTk.PhotoImage。"""
        sc = max(0.5, min(4.0, float(scale)))
        pw = max(16, int(round(float(width) * sc)))
        ph = max(16, int(round(float(height) * sc)))
        rad_px = max(0, min(int(round(float(radius) * sc)), pw // 2, ph // 2))
        sx = int(round(float(screen_x)))
        sy = int(round(float(screen_y)))

        _, _, ver = self.backdrop.get_screen_backdrop(
            screen_size[0],
            screen_size[1],
            custom_image=custom_backdrop,
            wallpaper_path_override=wallpaper_path_override,
        )
        key = (ver, sx, sy, pw, ph, rad_px, badge_tone or "", bool(hovered), bool(hot), bool(is_inbox), bool(premultiply_backdrop))
        master_tk = getattr(master, "tk", None) if master is not None else None
        cached = self._photo_cache.get(key)
        if cached is not None:
            cached_tk = self._photo_tks.get(key)
            if master_tk is None or cached_tk is master_tk:
                self._photo_cache.move_to_end(key)
                return cached
            self._photo_cache.pop(key, None)
            self._photo_tks.pop(key, None)

        img, lum, dark_ink = self.render_pil(
            sx,
            sy,
            width,
            height,
            scale=sc,
            radius=radius,
            screen_size=screen_size,
            badge_tone=badge_tone,
            hovered=hovered,
            hot=hot,
            custom_backdrop=custom_backdrop,
            wallpaper_path_override=wallpaper_path_override,
            is_inbox=is_inbox,
            premultiply_backdrop=premultiply_backdrop,
        )
        try:
            photo = ImageTk.PhotoImage(img, master=master) if master is not None else ImageTk.PhotoImage(img)
        except Exception:
            return None, lum, dark_ink

        entry = (photo, lum, dark_ink)
        self._photo_cache[key] = entry
        self._photo_tks[key] = master_tk if master_tk is not None else getattr(getattr(photo, "_PhotoImage__photo", None), "tk", None)
        self._photo_cache.move_to_end(key)
        while len(self._photo_cache) > self.max_entries:
            old_key, _ = self._photo_cache.popitem(last=False)
            self._photo_tks.pop(old_key, None)
        return entry

    def render_fast(
        self,
        screen_x: float,
        screen_y: float,
        width: float,
        height: float,
        *,
        scale: float = 1.0,
        radius: float = 22.0,
        screen_size: tuple[int, int] = (1920, 1080),
        dark_ink: bool = False,
        wallpaper_path_override: str | None = None,
        is_inbox: bool = False,
        premultiply_backdrop: bool = True,
        master: Any = None,
    ) -> ImageTk.PhotoImage | None:
        """拖动极速渲染通道：复用全屏混合底图与 LUT 预合成罩层，不写入主 LRU 缓存。"""
        sc = max(0.5, min(4.0, float(scale)))
        pw = max(16, int(round(float(width) * sc)))
        ph = max(16, int(round(float(height) * sc)))
        rad_px = max(0, min(int(round(float(radius) * sc)), pw // 2, ph // 2))
        sx = int(round(float(screen_x)))
        sy = int(round(float(screen_y)))

        scene_bg, drag_body, _ver = self.backdrop.get_drag_backdrop(
            screen_size[0],
            screen_size[1],
            is_inbox=is_inbox,
            wallpaper_path_override=wallpaper_path_override,
            use_cached=True,
        )
        lut = self._get_lut(pw, ph, rad_px, sc, bool(dark_ink))
        raw_crop = _crop_padded_backdrop(scene_bg, sx, sy, pw, ph, 0)
        body_crop = _crop_padded_backdrop(drag_body, sx, sy, pw, ph, 0)
        glass_rgb = Image.composite(lut["drag_overlay_rgb"], body_crop, lut["drag_overlay_a"])
        if premultiply_backdrop:
            merged_rgb = Image.composite(glass_rgb, raw_crop, lut["aa_mask"])
            out = merged_rgb.convert("RGBA")
            out.putalpha(lut["hard_alpha"])
        else:
            out = glass_rgb.convert("RGBA")
            out.putalpha(lut["aa_mask"])
        try:
            return ImageTk.PhotoImage(out, master=master) if master is not None else ImageTk.PhotoImage(out)
        except Exception:
            return None


_SHELL_LUT_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_SHELL_BGRA_CACHE: OrderedDict[tuple[Any, ...], tuple[bytes, int, int]] = OrderedDict()
_SHELL_PIL_CACHE: OrderedDict[tuple[Any, ...], Image.Image] = OrderedDict()


def clear_transparent_glass_shell_cache() -> None:
    """清空真半透明液态玻璃外壳贴图与 LUT 缓存。"""
    _SHELL_BGRA_CACHE.clear()
    _SHELL_PIL_CACHE.clear()
    _SHELL_LUT_CACHE.clear()


def _get_shell_lut(pw: int, ph: int, rad_px: int, scale: float) -> dict[str, Any]:
    sc_q = round(max(0.5, min(4.0, float(scale))), 2)
    key = (pw, ph, rad_px, sc_q)
    cached = _SHELL_LUT_CACHE.get(key)
    if cached is not None:
        _SHELL_LUT_CACHE.move_to_end(key)
        return cached
    lut = _build_panel_lut(pw, ph, rad_px, sc_q, False)
    _SHELL_LUT_CACHE[key] = lut
    while len(_SHELL_LUT_CACHE) > 48:
        _SHELL_LUT_CACHE.popitem(last=False)
    return lut


def _mix_rgb_tuple(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    u = _clamp(float(t), 0.0, 1.0)
    return (
        int(round(a[0] * (1.0 - u) + b[0] * u)),
        int(round(a[1] * (1.0 - u) + b[1] * u)),
        int(round(a[2] * (1.0 - u) + b[2] * u)),
    )


def _vertical_gradient_rgba(
    pw: int,
    ph: int,
    top_rgba: tuple[int, int, int, int],
    bot_rgba: tuple[int, int, int, int],
) -> Image.Image:
    strip = bytearray(ph * 4)
    denom = max(1, ph - 1)
    for y in range(ph):
        t = y / denom
        off = y * 4
        strip[off] = int(round(top_rgba[0] * (1.0 - t) + bot_rgba[0] * t))
        strip[off + 1] = int(round(top_rgba[1] * (1.0 - t) + bot_rgba[1] * t))
        strip[off + 2] = int(round(top_rgba[2] * (1.0 - t) + bot_rgba[2] * t))
        strip[off + 3] = int(round(top_rgba[3] * (1.0 - t) + bot_rgba[3] * t))
    col = Image.frombytes("RGBA", (1, ph), bytes(strip))
    return col.resize((pw, ph), _RESAMPLE_BILINEAR)


def build_transparent_glass_shell_pil(
    pw: int,
    ph: int,
    rad_px: int,
    *,
    scale: float = 1.0,
    opacity_percent: int = 32,
    is_liquid_glass: bool = True,
    hovered: bool = False,
    hot: bool = False,
    fill_rgb: tuple[int, int, int] = (236, 245, 255),
    accent_rgb: tuple[int, int, int] = (45, 106, 142),
    border_rgb: tuple[int, int, int] = (200, 218, 232),
    badge_rgb: tuple[int, int, int] | None = None,
) -> Image.Image:
    """生成带真 Alpha 通道的青音 3.0 液态水晶玻璃外壳或半透明圆角底板（输入为物理像素）。"""
    w = max(16, int(round(pw)))
    h = max(16, int(round(ph)))
    rad = max(0, min(int(round(rad_px)), w // 2, h // 2))
    sc_q = round(max(0.5, min(4.0, float(scale))), 2)
    op = max(10, min(100, int(opacity_percent)))
    b_rgb = tuple(int(c) for c in badge_rgb) if badge_rgb else None
    key = (
        w,
        h,
        rad,
        sc_q,
        op,
        bool(is_liquid_glass),
        bool(hovered),
        bool(hot),
        tuple(int(c) for c in fill_rgb),
        tuple(int(c) for c in accent_rgb),
        tuple(int(c) for c in border_rgb),
        b_rgb,
    )
    cached = _SHELL_PIL_CACHE.get(key)
    if cached is not None:
        _SHELL_PIL_CACHE.move_to_end(key)
        return cached

    base_a = max(14, min(238, int(round(op / 100.0 * 255.0))))

    if is_liquid_glass:
        lut = _get_shell_lut(w, h, rad, sc_q)
        t_mask = lut["t_mask"]
        shade_mul = lut["shade_mul"]
        rim_overlay = lut["rim_overlay"]
        aa_mask = lut["aa_mask"]

        # 1. 中心高通透冰晶水体渐变（确保背后桌面/动态壁纸清晰透出）
        top_rgb = _mix_rgb_tuple((236, 246, 255), b_rgb, 0.05) if b_rgb else (236, 246, 255)
        bot_rgb = _mix_rgb_tuple((188, 220, 248), b_rgb, 0.08) if b_rgb else (188, 220, 248)
        if hovered or hot:
            top_rgb = _mix_rgb_tuple(top_rgb, (255, 255, 255), 0.16)
            bot_rgb = _mix_rgb_tuple(bot_rgb, accent_rgb, 0.12)
        top_a = min(235, base_a + (18 if (hovered or hot) else 8))
        bot_a = max(14, base_a - 6)
        body = _vertical_gradient_rgba(w, h, (*top_rgb, top_a), (*bot_rgb, bot_a))

        # 2. 卷边厚玻璃折射带 + 厚度立体暗槽（基于青音 t_mask 与 shade_mul）
        edge_rgb = _mix_rgb_tuple((168, 206, 244), b_rgb, 0.06) if b_rgb else (168, 206, 244)
        edge_a = min(228, base_a + 78)
        edge_layer = Image.new("RGBA", (w, h), (*edge_rgb, edge_a))
        edge_weight = t_mask.point(lambda p: int(p * 0.78))
        shell = Image.composite(edge_layer, body, edge_weight)

        # 卷边棱镜微色散边缘光：左上冰青亮偏、右下冷蓝回光
        shift = max(1, int(round(1.5 * sc_q)))
        disp_hi = ImageChops.offset(t_mask, -shift, -shift).point(lambda p: int(p * 0.42))
        disp_lo = ImageChops.offset(t_mask, shift, shift).point(lambda p: int(p * 0.36))
        shell = Image.composite(Image.new("RGBA", (w, h), (225, 245, 255, min(235, base_a + 96))), shell, disp_hi)
        shell = Image.composite(Image.new("RGBA", (w, h), (150, 198, 255, min(225, base_a + 82))), shell, disp_lo)

        # 卷边厚度内暗槽乘入 RGB 通道
        shell_rgb = ImageChops.multiply(shell.convert("RGB"), Image.merge("RGB", (shade_mul, shade_mul, shade_mul)))
        shell_a = shell.getchannel("A")
        shell = shell_rgb.convert("RGBA")
        shell.putalpha(shell_a)

        # 3. 顶部斜掠柔和玻璃面反光（顶 32% 高度平滑淡出）
        gloss_h = max(16, min(int(round(h * 0.34)), int(round(96 * sc_q))))
        gloss = _vertical_gradient_rgba(
            w,
            gloss_h,
            (255, 255, 255, min(110, int(round(36 + op * 0.55)))),
            (255, 255, 255, 0),
        )
        gloss_full = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gloss_full.paste(gloss, (0, 0))
        shell = Image.alpha_composite(shell, gloss_full)

        # 4. 叠加青音 3.0 完整方向性菲涅尔双层高光 + 弯月面反光弧（适度提振透底可见度）
        rim_boost = rim_overlay.copy()
        rim_boost.putalpha(rim_boost.getchannel("A").point(lambda a: min(255, int(round(a * 1.18)))))
        shell = Image.alpha_composite(shell, rim_boost)

        if hot or hovered:
            halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            hd = ImageDraw.Draw(halo)
            sw_px = max(1, int(round((1.8 if hot else 1.2) * sc_q)))
            inset = max(0, sw_px // 2)
            hd.rounded_rectangle(
                (inset, inset, w - 1 - inset, h - 1 - inset),
                radius=max(0, rad - inset),
                outline=(*accent_rgb, 210 if hot else 145),
                width=sw_px,
            )
            shell = Image.alpha_composite(shell, halo)

        # 5. 4x 超采样抗锯齿圆角裁切（盒外 alpha=0 保证鼠标穿透，盒内 >=14 保证不穿透）
        final_a = ImageChops.multiply(shell.getchannel("A"), aa_mask)
        shell.putalpha(final_a)
    else:
        aa_mask = _build_rounded_mask(w, h, rad)
        tint_rgb = _mix_rgb_tuple(fill_rgb, accent_rgb, 0.10) if hot else tuple(int(c) for c in fill_rgb)
        shell = Image.new("RGBA", (w, h), (*tint_rgb, base_a))
        edge_rgb = accent_rgb if (hovered or hot) else border_rgb
        edge_a = min(242, base_a + 54)
        ed = ImageDraw.Draw(shell)
        sw_px = max(1, int(round((1.8 if hot else 1.2) * sc_q)))
        inset = max(0, sw_px // 2)
        ed.rounded_rectangle(
            (inset, inset, w - 1 - inset, h - 1 - inset),
            radius=max(0, rad - inset),
            outline=(*edge_rgb, edge_a),
            width=sw_px,
        )
        final_a = ImageChops.multiply(shell.getchannel("A"), aa_mask)
        shell.putalpha(final_a)

    _SHELL_PIL_CACHE[key] = shell
    while len(_SHELL_PIL_CACHE) > 64:
        _SHELL_PIL_CACHE.popitem(last=False)
    return shell


def build_transparent_glass_shell_bgra(
    pw: int,
    ph: int,
    rad_px: int,
    *,
    scale: float = 1.0,
    opacity_percent: int = 32,
    is_liquid_glass: bool = True,
    hovered: bool = False,
    hot: bool = False,
    fill_rgb: tuple[int, int, int] = (236, 245, 255),
    accent_rgb: tuple[int, int, int] = (45, 106, 142),
    border_rgb: tuple[int, int, int] = (200, 218, 232),
    badge_rgb: tuple[int, int, int] | None = None,
) -> tuple[bytes, int, int]:
    """返回 Windows UpdateLayeredWindow (AC_SRC_ALPHA) 所需的预乘 BGRA 字节串与物理宽高。"""
    w = max(16, int(round(pw)))
    h = max(16, int(round(ph)))
    rad = max(0, min(int(round(rad_px)), w // 2, h // 2))
    sc_q = round(max(0.5, min(4.0, float(scale))), 2)
    op = max(10, min(100, int(opacity_percent)))
    b_rgb = tuple(int(c) for c in badge_rgb) if badge_rgb else None
    key = (
        w,
        h,
        rad,
        sc_q,
        op,
        bool(is_liquid_glass),
        bool(hovered),
        bool(hot),
        tuple(int(c) for c in fill_rgb),
        tuple(int(c) for c in accent_rgb),
        tuple(int(c) for c in border_rgb),
        b_rgb,
    )
    cached = _SHELL_BGRA_CACHE.get(key)
    if cached is not None:
        _SHELL_BGRA_CACHE.move_to_end(key)
        return cached

    pil_img = build_transparent_glass_shell_pil(
        w,
        h,
        rad,
        scale=sc_q,
        opacity_percent=op,
        is_liquid_glass=is_liquid_glass,
        hovered=hovered,
        hot=hot,
        fill_rgb=fill_rgb,
        accent_rgb=accent_rgb,
        border_rgb=border_rgb,
        badge_rgb=b_rgb,
    )
    # 注意必须用小写 'BGRa'（预乘 Alpha），才能匹配 UpdateLayeredWindow AC_SRC_ALPHA 无白晕
    bgra = pil_img.tobytes("raw", "BGRa")
    entry = (bgra, w, h)
    _SHELL_BGRA_CACHE[key] = entry
    while len(_SHELL_BGRA_CACHE) > 64:
        _SHELL_BGRA_CACHE.popitem(last=False)
    return entry
