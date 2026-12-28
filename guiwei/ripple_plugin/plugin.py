# -*- coding: utf-8 -*-
"""把声音节拍、液态玻璃状态和波纹窗口串起来。只读取 DesktopApp，不改它。"""
from __future__ import annotations

import ctypes
import json
import math
import os
import random
import time
import traceback
from ctypes import wintypes as wt
from dataclasses import dataclass, fields

from .audio import LoopbackCapture
from .surface import _ANGLES, RippleSurface


@dataclass
class RippleConfig:
    enabled: bool = True
    intensity: float = 1.0        # 波纹浓淡 0.3~1.5
    life: float = 2.8             # 一圈波纹从底部走到四角的秒数
    wobble: float = 1.0           # 波纹起伏幅度，0 为正圆
    glass_through: float = 0.55   # 透过玻璃盒子的可见度，0 为完全被盒子挡住
    tint: tuple = (176, 214, 255)
    fps: int = 30
    max_rings: int = 7
    threshold_db: float = -55.0   # 低于此音量视为静音
    start_after: float = 1.5      # 持续出声多久算音乐（过滤提示音）
    stop_after: float = 2.5
    pause_when_covered: bool = True
    demo: bool = False            # 不听声音，直接放波纹，用来验证接线


class RipplePlugin:
    def __init__(self, app, config):
        self.app = app
        self.cfg = config
        self.scale = max(1.0, min(4.0, float(app.root.winfo_fpixels("1i")) / 96.0))  # 与 desktop.pyw 一致
        self.log_file = app.data_dir / "ripple.log"
        self.capture = LoopbackCapture(
            {"threshold_db": config.threshold_db, "start_after": config.start_after,
             "stop_after": config.stop_after}, log=self.log)
        self.surface = None
        self.rings = []
        self._after = None
        self._closed = False
        self._glass = self._covered = False
        self._next_check = self._last_emit = 0.0
        self._icons, self._icons_key, self._icons_at = [], None, 0.0
        self._errors = 0
        self.user32 = ctypes.WinDLL("user32")
        for name, res, args in (
            ("GetForegroundWindow", wt.HWND, []), ("IsZoomed", wt.BOOL, [wt.HWND]),
            ("IsIconic", wt.BOOL, [wt.HWND]), ("GetWindowRect", wt.BOOL, [wt.HWND, ctypes.c_void_p]),
            ("GetClassNameW", ctypes.c_int, [wt.HWND, wt.LPWSTR, ctypes.c_int]),
            ("GetWindowThreadProcessId", wt.DWORD, [wt.HWND, ctypes.c_void_p]),
        ):
            fn = getattr(self.user32, name)
            fn.restype, fn.argtypes = res, args
        app.root.bind("<Destroy>", self._on_destroy, add="+")
        self._after = app.root.after(300, self._tick)
        self.log("插件已加载")

    def log(self, message):
        try:
            mode = "w" if self.log_file.exists() and self.log_file.stat().st_size > 200_000 else "a"
            with self.log_file.open(mode, encoding="utf-8") as fp:
                fp.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
        except OSError:
            pass

    # ---------- 状态 ----------

    def _is_setting_enabled(self) -> bool:
        """检查插件配置及桌面设置中的桌面声音音波开关是否同时开启。"""
        if not bool(self.cfg.enabled):
            return False
        settings = getattr(self.app, "settings", None)
        if not isinstance(settings, dict):
            return True
        audio_bar = settings.get("audio_bar")
        if not isinstance(audio_bar, dict):
            return True
        return bool(audio_bar.get("sound_ripple_enabled", True))

    def sync_settings(self) -> None:
        """设置变更后立即同步音频采集与波纹显示状态。"""
        if self._closed:
            return
        self._next_check = 0.0
        if not self._is_setting_enabled():
            self._glass = False
            self.capture.stop()
            self._idle()

    def _glass_panels(self):
        """当前以液态玻璃方式绘制的面板（逻辑坐标转物理像素，排除正在 3D 倾斜隐藏中的静态矩形）。"""
        s, out = self.scale, []
        tilted_key = getattr(self.app, "_box_tilt_hidden_key", None)
        for key, (x, y, w, h) in self.app.panel_rects.items():
            if tilted_key is not None and key == tilted_key:
                continue
            info = self.app._panel_specs.get(key)
            if info and info[4].is_liquid_glass:
                out.append((x * s, y * s, w * s, h * s, info[4].corner_radius * s))
        return out

    def _icon_rects(self, now, panels):
        key = tuple(panels)
        if key == self._icons_key and now - self._icons_at < 0.25:
            return self._icons
        canvas, rects = self.app.canvas, []
        for item in canvas.find_all():
            if canvas.type(item) in ("image", "polygon") and any(t.startswith("it_") for t in canvas.gettags(item)):
                box = canvas.bbox(item)
                if box:
                    rects.append((box[0], box[1], box[2] - box[0], box[3] - box[1]))
        self._icons, self._icons_key, self._icons_at = rects, key, now
        return rects

    def _desktop_covered(self):
        """前台是最大化 / 全屏软件时暂停，省 CPU。"""
        u = self.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd or u.IsIconic(hwnd):
            return False
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(hwnd, name, 64)
        if pid.value == os.getpid() or name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "#32769"):
            return False
        if u.IsZoomed(hwnd):
            return True
        r, a = wt.RECT(), self.app
        u.GetWindowRect(hwnd, ctypes.byref(r))
        return (r.left <= a.wx and r.top <= a.wy
                and r.right >= a.wx + a.Wp and r.bottom >= a.wy + a.Hp)

    # ---------- 动画 ----------

    def _emit(self, now, strength):
        if now - self._last_emit < 0.3 or len(self.rings) >= self.cfg.max_rings:
            return
        self._last_emit = now
        self.rings.append({"born": now, "strength": strength,
                           "phase": (random.uniform(0, math.tau), random.uniform(0, math.tau))})

    def _advance(self, now):
        cfg, s = self.cfg, self.scale
        # 以画布底边正中为圆心，能走到左上、右上两角为止
        reach = math.hypot(self.app.Wp / 2.0, self.app.Hp) * 1.08
        alive = []
        for ring in self.rings:
            p = (now - ring["born"]) / max(0.5, cfg.life)
            if p >= 1.0:
                continue
            ring["r"] = reach * (1.0 - (1.0 - p) ** 1.35)
            fade = min(1.0, p / 0.05) * (1.0 - 0.6 * p) * min(1.0, (1.0 - p) / 0.1)
            ring["a"] = ring["strength"] * cfg.intensity * fade
            amp = 8.0 * s * cfg.wobble * ring["strength"] * (1.0 - p) ** 1.5
            a, b = ring["phase"]
            ring["wobble"] = [amp * (0.65 * math.sin(7 * t + a) + 0.35 * math.sin(13 * t + b)) for t in _ANGLES]
            alive.append(ring)
        self.rings = alive

    def _idle(self):
        self.rings.clear()
        self.capture.beats.clear()
        self._last_emit = 0.0
        if self.surface:
            self.surface.hide()

    def _step(self):
        now = time.monotonic()
        if now >= self._next_check:
            self._next_check = now + 0.4
            self._glass = self._is_setting_enabled() and bool(self._glass_panels())
            self._covered = self.cfg.pause_when_covered and self._desktop_covered()
        if not self._glass:              # 不是液态玻璃或已关闭桌面音波：连声音都不采
            self.capture.stop()
            self._idle()
            return 400
        demo = self.cfg.demo or bool(os.environ.get("GUIWEI_RIPPLE_DEMO"))
        if not demo:
            self.capture.start()
        if self._covered:
            self._idle()
            return 400
        if getattr(self.app, "moving_box", None) is not None:
            return 60
        while self.capture.beats:
            self._emit(now, self.capture.beats.popleft())
        if demo and now - self._last_emit >= 0.6:
            self._emit(now, random.uniform(0.6, 1.0))
        self._advance(now)
        if not self.rings:
            if self.surface:
                self.surface.hide()
            return 60
        if self.surface is None:
            a = self.app
            self.surface = RippleSurface(a._overlay_hwnd, a.wx, a.wy, a.Wp, a.Hp)
        panels = self._glass_panels()
        ceiling_fn = getattr(self.app, "_non_desktop_ceiling_hwnds", None)
        ceilings = ceiling_fn() if callable(ceiling_fn) else ()
        try:
            self.surface.render(self.rings, panels, self._icon_rects(now, panels),
                                self.scale, self.cfg.glass_through, self.cfg.tint,
                                ceiling_hwnds=ceilings)
        except TypeError:
            self.surface.render(self.rings, panels, self._icon_rects(now, panels),
                                self.scale, self.cfg.glass_through, self.cfg.tint)
        if ceilings:
            try:
                self.surface.keep_above_owner(ceiling_hwnds=ceilings)
            except TypeError:
                self.surface.keep_above_owner()
        else:
            self.surface.keep_above_owner()
        spent = (time.monotonic() - now) * 1000
        return max(8, int(1000 / max(10, self.cfg.fps) - spent))

    def _tick(self):
        self._after = None
        if self._closed or self.app._quitting:
            self.close()
            return
        try:
            delay = self._step()
            self._errors = 0
        except Exception:
            self._errors += 1
            self.log("渲染出错：\n" + traceback.format_exc())
            if self._errors >= 3:        # 连续出错就停掉插件，不拖累主程序
                self.close()
                return
            delay = 1000
        self._after = self.app.root.after(delay, self._tick)

    def _on_destroy(self, event):
        if event.widget is self.app.root:
            self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.capture.stop()
        try:
            if self._after is not None:
                self.app.root.after_cancel(self._after)
        except Exception:
            pass
        if self.surface:
            self.surface.close()
            self.surface = None


def load_config(app, overrides):
    """默认值 <- data\\ripple.json（可选） <- attach() 的关键字参数。"""
    values = {}
    try:
        values.update(json.loads((app.data_dir / "ripple.json").read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        app.core.log_error(f"ripple.json 读取失败，改用默认值：{exc}")
    values.update(overrides)
    known = {f.name for f in fields(RippleConfig)}
    return RippleConfig(**{k: v for k, v in values.items() if k in known})


def attach(app, **overrides):
    """接入点：在 DesktopApp 创建之后调用一次。"""
    if os.name != "nt":
        return None
    if getattr(app, "ripple_plugin", None) is None:
        app.ripple_plugin = RipplePlugin(app, load_config(app, overrides))
    return app.ripple_plugin
