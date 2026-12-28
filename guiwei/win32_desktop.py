# -*- coding: utf-8 -*-
"""Windows 桌面层级管理与「归」印可见性控制。

提供两项核心能力（Win32 API 调用与纯判断/状态机逻辑解耦，便于单元测试）：
1. DesktopOverlayController：修复左键点击 Windows 右下角「显示桌面」或 Win+D 后
   透明收纳盒画布消失的问题。采用「GWLP_HWNDPARENT 绑定桌面宿主（Owner）+
   Z-order 精准定位在桌面宿主正上方」的双重保障，不改变 WS_POPUP 顶层性质，
   完全兼容 Tkinter -transparentcolor、鼠标拖拽交互，且退出时干净解除。
2. ToolbarVisibilityController：控制右上角朱砂「归」印仅在处于桌面状态时显示，
   切换到非桌面应用或右上角/桌面被外部应用遮挡时立即隐藏；打开菜单或归位自身
   模态对话框期间锁定防误隐，且显示时不抢焦点。
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Sequence, Tuple

# ---------- Win32 常量 ----------

GWL_STYLE = -16
GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8

WS_CHILD = 0x40000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

HWND_TOP = 0
HWND_BOTTOM = 1
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SW_SHOWNA = 8
SW_RESTORE = 9

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080
SWP_NOOWNERZORDER = 0x0200

GA_ROOT = 2
GW_HWNDNEXT = 2
GW_HWNDPREV = 3

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
LWA_ALPHA = 0x00000002

DESKTOP_HOST_CLASSES = frozenset({"Progman", "WorkerW"})
TASKBAR_CLASSES = frozenset({
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "TrayShowDesktopButtonWClass",
    "ReBarWindow32",
    "MSTaskSwWClass",
    "MSTaskListWClass",
})
DESKTOP_FOREGROUND_CLASSES = DESKTOP_HOST_CLASSES | TASKBAR_CLASSES

# 不应被视为“遮挡桌面的外部应用窗口”的系统壳层/辅助类名
IGNORED_OCCLUDER_CLASSES = (
    DESKTOP_HOST_CLASSES
    | TASKBAR_CLASSES
    | frozenset({
        "NotifyIconOverflowWindow",
        "DummyDWMListenerWindow",
        "EdgeUiInputTopWndClass",
        "NativeHWNDHost",
        "ApplicationManager_ImmersiveShellWindow",
        "Shell_InputSwitchTopLevelWindow",
        "ForegroundStaging",
        "TaskListThumbnailWnd",
        "Windows.UI.Core.CoreWindow",
    })
)

Rect = Tuple[int, int, int, int]


@dataclass(frozen=True)
class WindowInfo:
    """顶层窗口快照，纯数据结构便于单元测试构造。"""
    hwnd: int
    class_name: str = ""
    title: str = ""
    pid: int = 0
    rect: Optional[Rect] = None
    visible: bool = True
    minimized: bool = False
    cloaked: bool = False
    ex_style: int = 0
    style: int = 0
    fully_transparent: bool = False


# ---------- 纯几何与判定逻辑（无 ctypes 依赖） ----------

def rects_intersect(a: Rect, b: Rect) -> bool:
    """判断两个屏幕矩形 (left, top, right, bottom) 是否存在正面积相交。"""
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def rect_area(r: Rect) -> int:
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def rect_intersection_area(a: Rect, b: Rect) -> int:
    left = max(a[0], b[0])
    top = max(a[1], b[1])
    right = min(a[2], b[2])
    bottom = min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0
    return (right - left) * (bottom - top)


def is_occluding_app_window(
    win: WindowInfo,
    own_hwnds: Iterable[int] = (),
    own_pid: Optional[int] = None,
) -> bool:
    """判断一个顶层窗口是否是会遮挡桌面/右上角的外部可见应用窗口。"""
    if not win or not win.hwnd:
        return False
    own_set = set(int(h) for h in own_hwnds if h)
    if win.hwnd in own_set:
        return False
    if own_pid is not None and win.pid and win.pid == own_pid:
        return False
    if not win.visible or win.minimized or win.cloaked or win.fully_transparent:
        return False
    if win.style & WS_CHILD:
        return False
    if win.class_name in IGNORED_OCCLUDER_CLASSES:
        return False
    # 点击穿透且不激活的透明悬浮层（例如输入法浮窗/屏幕录制边框）不视为遮挡应用
    if (win.ex_style & WS_EX_TRANSPARENT) and (win.ex_style & WS_EX_NOACTIVATE):
        return False
    if win.rect is None:
        return False
    w = win.rect[2] - win.rect[0]
    h = win.rect[3] - win.rect[1]
    if w <= 1 or h <= 1:
        return False
    return True


def is_desktop_visible(
    fg_info: Optional[WindowInfo],
    top_windows_above_desktop: Sequence[WindowInfo],
    own_hwnds: Iterable[int] = (),
    own_pid: Optional[int] = None,
    toolbar_rect: Optional[Rect] = None,
    work_area_rect: Optional[Rect] = None,
    menu_open: bool = False,
    modal_open: bool = False,
    last_visible: bool = True,
    desktop_cover_ratio: float = 0.65,
) -> Tuple[bool, str]:
    """判定当前是否应显示右上角「归」印，返回 (should_show, reason)。

    核心规则：
    1. 菜单或归位自身模态对话框打开期间，强制保持显示（绝不误隐藏）。
    2. 前台窗口属于归位自身（own_hwnds 或 own_pid）时，保持显示。
    3. 前台窗口是其他外部应用（不在桌面/任务栏类名白名单中）时，立即隐藏。
    4. 前台窗口是桌面/任务栏时，进一步检查位于桌面宿主 Z-order 之上的外部可见窗口：
       - 若遮挡了右上角「归」印区域，或覆盖工作区面积 >= desktop_cover_ratio，则隐藏；
       - 否则（包括点击「显示桌面」后桌面宿主被提升到普通窗口之上）显示。
    """
    if menu_open:
        return True, "menu_open"
    if modal_open:
        return True, "modal_open"

    own_set = {int(h) for h in own_hwnds if h}

    # 检查前台窗口归属
    if fg_info is not None and fg_info.hwnd:
        if fg_info.hwnd in own_set or (own_pid is not None and fg_info.pid and fg_info.pid == own_pid):
            return True, "own_foreground"
        if fg_info.class_name not in DESKTOP_FOREGROUND_CLASSES:
            return False, f"foreign_foreground:{fg_info.class_name or 'unknown'}"
    else:
        # 窗口切换瞬间 GetForegroundWindow 可能短暂为 0；若无外部遮挡则维持上一状态防闪烁
        if not last_visible:
            return False, "no_foreground_keep_hidden"

    # 前台为桌面/任务栏（或瞬时为空）：检查 Z-order 位于桌面宿主之上的外部可见应用是否遮挡
    work_area_px = rect_area(work_area_rect) if work_area_rect else 0
    for win in top_windows_above_desktop:
        if not is_occluding_app_window(win, own_hwnds=own_set, own_pid=own_pid):
            continue
        if toolbar_rect is not None and win.rect is not None and rects_intersect(win.rect, toolbar_rect):
            return False, f"toolbar_occluded:{win.class_name or win.hwnd}"
        if work_area_rect is not None and work_area_px > 0 and win.rect is not None:
            cover = rect_intersection_area(win.rect, work_area_rect) / float(work_area_px)
            if cover >= desktop_cover_ratio:
                return False, f"desktop_occluded:{win.class_name or win.hwnd}"

    if fg_info is None or not fg_info.hwnd:
        return last_visible, "no_foreground_unoccluded"
    return True, f"desktop_foreground:{fg_info.class_name}"


def plan_overlay_zorder(
    overlay_hwnd: int,
    desktop_host: int,
    z_order_hwnds: Sequence[int],
    overlay_visible: bool = True,
    overlay_iconic: bool = False,
    *,
    raise_to_top: bool = False,
    anchor_below_hwnd: int = 0,
    desktop_sub_hwnds: Sequence[int] = (),
) -> dict:
    """根据当前顶层窗口 Z-order（从顶到底），规划透明画布的恢复与置底/前置动作。

    默认目标位置：严格紧贴在 desktop_host（承载 SHELLDLL_DefView 的 Progman/WorkerW）
    的正上方一层，从而既处于所有普通应用窗口之下，又在点击「显示桌面」桌面宿主被
    提升时始终浮在桌面之上不被盖住。
    当提供 desktop_sub_hwnds（如玻璃底窗、倾斜命中垫等位于画布与桌面宿主之间的
    同属桌面底层窗口）时，允许它们夹在 overlay_hwnd 与 desktop_host 之间，
    避免周期维护时互抢 Z 序。
    当 raise_to_top=True（仅保留兼容，直接调用方按需指定）：
    - 若提供有效的 anchor_below_hwnd 且其在 z_order_hwnds 中，将画布锚定在
      anchor_below_hwnd 正下方；
    - 否则放到 HWND_TOP。
    """
    need_show = (not overlay_visible) or overlay_iconic
    show_cmd = SW_SHOWNOACTIVATE

    if not overlay_hwnd:
        return {
            "need_show": False,
            "show_cmd": show_cmd,
            "need_reposition": False,
            "insert_after": None,
            "reason": "no_overlay_hwnd",
        }

    z_list = list(z_order_hwnds)
    try:
        idx_ov = z_list.index(overlay_hwnd)
    except ValueError:
        idx_ov = -1

    if raise_to_top:
        anchor = int(anchor_below_hwnd or 0)
        if anchor > 0 and anchor != overlay_hwnd:
            try:
                idx_anchor = z_list.index(anchor)
            except ValueError:
                idx_anchor = -1
            if idx_anchor != -1:
                if idx_ov != -1 and idx_ov == idx_anchor + 1:
                    return {
                        "need_show": need_show,
                        "show_cmd": show_cmd,
                        "need_reposition": False,
                        "insert_after": None,
                        "reason": "already_below_focused_modal",
                    }
                return {
                    "need_show": need_show,
                    "show_cmd": show_cmd,
                    "need_reposition": True,
                    "insert_after": anchor,
                    "reason": "raise_below_focused_modal",
                }
        return {
            "need_show": need_show,
            "show_cmd": show_cmd,
            "need_reposition": True,
            "insert_after": HWND_TOP,
            "reason": "raise_below_topmost_modal",
        }

    if not desktop_host:
        return {
            "need_show": need_show,
            "show_cmd": show_cmd,
            "need_reposition": True,
            "insert_after": HWND_BOTTOM,
            "reason": "no_desktop_host_fallback_bottom",
        }

    try:
        idx_host = list(z_order_hwnds).index(desktop_host)
    except ValueError:
        return {
            "need_show": need_show,
            "show_cmd": show_cmd,
            "need_reposition": True,
            "insert_after": HWND_BOTTOM,
            "reason": "desktop_host_not_in_zorder",
        }

    try:
        idx_ov = list(z_order_hwnds).index(overlay_hwnd)
    except ValueError:
        idx_ov = -1

    sub_set = {
        int(h)
        for h in desktop_sub_hwnds
        if h and int(h) not in (int(overlay_hwnd), int(desktop_host or 0))
    }

    # 已经在 desktop_host 上方，且与 desktop_host 之间仅存在自有底层同伴窗时，无需挪动
    if idx_ov != -1 and idx_ov < idx_host:
        between = [h for h in z_list[idx_ov + 1 : idx_host] if h and int(h) != int(overlay_hwnd)]
        if all(int(h) in sub_set for h in between):
            return {
                "need_show": need_show,
                "show_cmd": show_cmd,
                "need_reposition": False,
                "insert_after": None,
                "reason": "already_above_desktop_host",
            }

    # 寻找 desktop_host 正上方的参考窗口（排除 overlay 自身及自有底层同伴窗）
    prev_hwnd = None
    for idx in range(idx_host - 1, -1, -1):
        cand = z_order_hwnds[idx]
        if cand and int(cand) != int(overlay_hwnd) and int(cand) not in sub_set:
            prev_hwnd = cand
            break

    insert_after = prev_hwnd if prev_hwnd is not None else HWND_TOP
    if idx_ov == -1 or idx_ov > idx_host:
        reason = "recover_from_below_desktop_host"
    else:
        reason = "sink_above_desktop_host"

    return {
        "need_show": need_show,
        "show_cmd": show_cmd,
        "need_reposition": True,
        "insert_after": insert_after,
        "reason": reason,
    }


def resolve_desktop_layer_insert_after(
    anchor_hwnd: int,
    self_hwnd: int,
    *,
    get_window: Callable[[int, int], int],
    get_exstyle: Callable[[int], int],
    skip_hwnds: Iterable[int] = (),
    ceiling_hwnds: Iterable[int] = (),
    is_window: Optional[Callable[[int], bool]] = None,
) -> Optional[int]:
    """为桌面附属浮层计算安全的 SetWindowPos(insert_after) 锚点。

    规则：
    1. 提前解析 valid_ceilings（有效非置顶天花板窗，如设置面板/弹窗）及其沿 GW_HWNDNEXT
       最靠下的 lowest_ceiling。
    2. 从 anchor_hwnd 沿 GW_HWNDPREV 向上查找第一个非 WS_EX_TOPMOST、且不在 skip 集合中的窗口；
       若找到候选窗口 cand，且 valid_ceilings 非空，则检查 cand 是否位于任一天花板窗口之上；
       一旦发现 cand 位于天花板之上，强制返回 lowest_ceiling，确保绝不越顶覆盖设置面板。
    3. 若向上全为置顶窗口导致找不到非置顶候选窗口，也返回 lowest_ceiling（无有效天花板时返回 None）。
    """
    anchor = int(anchor_hwnd or 0)
    self_h = int(self_hwnd or 0)
    if not anchor or not self_h:
        return None

    skip_set = {int(h) for h in skip_hwnds if h}
    skip_set.add(self_h)

    valid_ceilings: list[int] = []
    for cand_c in ceiling_hwnds:
        ch = int(cand_c or 0)
        if not ch or ch in skip_set or ch == anchor:
            continue
        if is_window is not None:
            try:
                if not is_window(ch):
                    continue
            except Exception:
                continue
        try:
            if int(get_exstyle(ch) or 0) & WS_EX_TOPMOST:
                continue
        except Exception:
            pass
        if ch not in valid_ceilings:
            valid_ceilings.append(ch)

    ceiling_set = set(valid_ceilings)
    lowest_ceiling: Optional[int] = None
    if len(valid_ceilings) == 1:
        lowest_ceiling = valid_ceilings[0]
    elif len(valid_ceilings) > 1:
        best = valid_ceilings[0]
        probe = best
        seen_next = {probe}
        n_steps = 0
        while probe and n_steps < 256:
            n_steps += 1
            nxt = int(get_window(probe, GW_HWNDNEXT) or 0)
            if not nxt or nxt in seen_next:
                break
            seen_next.add(nxt)
            if nxt in ceiling_set:
                best = nxt
            probe = nxt
        lowest_ceiling = best

    seen = {anchor}
    cur = int(get_window(anchor, GW_HWNDPREV) or 0)
    steps = 0
    while cur and steps < 256:
        steps += 1
        if cur not in skip_set:
            try:
                ex = int(get_exstyle(cur) or 0)
            except Exception:
                ex = 0
            if not (ex & WS_EX_TOPMOST):
                cand = int(cur)
                if valid_ceilings and cand != lowest_ceiling:
                    probe_c = cand
                    seen_c = {probe_c}
                    c_steps = 0
                    while probe_c and c_steps < 256:
                        c_steps += 1
                        nxt_c = int(get_window(probe_c, GW_HWNDNEXT) or 0)
                        if not nxt_c or nxt_c in seen_c:
                            break
                        seen_c.add(nxt_c)
                        if nxt_c in ceiling_set:
                            return lowest_ceiling
                        probe_c = nxt_c
                return cand
        if cur in seen:
            break
        seen.add(cur)
        cur = int(get_window(cur, GW_HWNDPREV) or 0)

    return lowest_ceiling


# ---------- Win32 API 后端实现 ----------

class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class Win32Backend:
    """封装所有 user32 / dwmapi 调用；在非 Windows 或测试环境中可被 mock 替换。"""

    def __init__(self):
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            self._dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        except Exception:
            self._dwmapi = None
        self._configure_signatures()

    def _configure_signatures(self):
        u = self._user32
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindow.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.IsIconic.argtypes = [wintypes.HWND]
        u.IsIconic.restype = wintypes.BOOL
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetParent.argtypes = [wintypes.HWND]
        u.GetParent.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetWindow.restype = wintypes.HWND
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = wintypes.HWND
        u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowExW.restype = wintypes.HWND
        u.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u.SetWindowPos.restype = wintypes.BOOL
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.GetLayeredWindowAttributes.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.COLORREF),
            ctypes.POINTER(wintypes.BYTE), ctypes.POINTER(wintypes.DWORD),
        ]
        u.GetLayeredWindowAttributes.restype = wintypes.BOOL

        self._get_window_long_ptr = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        self._get_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
        self._get_window_long_ptr.restype = ctypes.c_ssize_t

        self._set_window_long_ptr = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
        self._set_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        self._set_window_long_ptr.restype = ctypes.c_ssize_t

        self._enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [self._enum_proc_type, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL

        if self._dwmapi is not None:
            self._dwmapi.DwmGetWindowAttribute.argtypes = [
                wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
            ]
            self._dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    def get_current_pid(self) -> int:
        return os.getpid()

    def is_window(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        try:
            return bool(self._user32.IsWindow(wintypes.HWND(hwnd)))
        except Exception:
            return False

    def is_window_visible(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        try:
            return bool(self._user32.IsWindowVisible(wintypes.HWND(hwnd)))
        except Exception:
            return False

    def is_iconic(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        try:
            return bool(self._user32.IsIconic(wintypes.HWND(hwnd)))
        except Exception:
            return False

    def get_foreground_window(self) -> int:
        try:
            return int(self._user32.GetForegroundWindow() or 0)
        except Exception:
            return 0

    def get_class_name(self, hwnd: int) -> str:
        if not hwnd:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(256)
            n = self._user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
            return buf.value if n > 0 else ""
        except Exception:
            return ""

    def get_window_text(self, hwnd: int) -> str:
        if not hwnd:
            return ""
        try:
            length = self._user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(min(length + 1, 512))
            self._user32.GetWindowTextW(wintypes.HWND(hwnd), buf, len(buf))
            return buf.value
        except Exception:
            return ""

    def get_window_pid(self, hwnd: int) -> int:
        if not hwnd:
            return 0
        try:
            pid = wintypes.DWORD(0)
            self._user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            return int(pid.value)
        except Exception:
            return 0

    def get_window_rect(self, hwnd: int) -> Optional[Rect]:
        if not hwnd:
            return None
        r = _RECT()
        # 优先使用 DWM 扩展边框矩形，避免 Win10/11 不可见阴影边框导致误判相交
        if self._dwmapi is not None:
            try:
                hr = self._dwmapi.DwmGetWindowAttribute(
                    wintypes.HWND(hwnd),
                    DWMWA_EXTENDED_FRAME_BOUNDS,
                    ctypes.byref(r),
                    ctypes.sizeof(r),
                )
                if hr == 0:
                    return (int(r.left), int(r.top), int(r.right), int(r.bottom))
            except Exception:
                pass
        try:
            if self._user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
                return (int(r.left), int(r.top), int(r.right), int(r.bottom))
        except Exception:
            pass
        return None

    def get_window_long(self, hwnd: int, index: int) -> int:
        if not hwnd:
            return 0
        try:
            return int(self._get_window_long_ptr(wintypes.HWND(hwnd), index))
        except Exception:
            return 0

    def set_window_long(self, hwnd: int, index: int, value: int) -> int:
        if not hwnd:
            return 0
        try:
            ctypes.set_last_error(0)
            return int(self._set_window_long_ptr(wintypes.HWND(hwnd), index, int(value)))
        except Exception:
            return 0

    def is_window_cloaked(self, hwnd: int) -> bool:
        if not hwnd or self._dwmapi is None:
            return False
        try:
            cloaked = wintypes.DWORD(0)
            hr = self._dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                DWMWA_CLOAKED,
                ctypes.byref(cloaked),
                ctypes.sizeof(cloaked),
            )
            return hr == 0 and bool(cloaked.value)
        except Exception:
            return False

    def is_fully_transparent_layered(self, hwnd: int, ex_style: Optional[int] = None) -> bool:
        if not hwnd:
            return False
        if ex_style is None:
            ex_style = self.get_window_long(hwnd, GWL_EXSTYLE)
        if not (ex_style & WS_EX_LAYERED):
            return False
        try:
            key = wintypes.COLORREF(0)
            alpha = wintypes.BYTE(255)
            flags = wintypes.DWORD(0)
            ok = self._user32.GetLayeredWindowAttributes(
                wintypes.HWND(hwnd), ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags)
            )
            if ok and (flags.value & LWA_ALPHA) and alpha.value == 0:
                return True
        except Exception:
            pass
        return False

    def get_ancestor(self, hwnd: int, flags: int = GA_ROOT) -> int:
        if not hwnd:
            return 0
        try:
            return int(self._user32.GetAncestor(wintypes.HWND(hwnd), flags) or 0)
        except Exception:
            return 0

    def get_window(self, hwnd: int, cmd: int) -> int:
        if not hwnd:
            return 0
        try:
            return int(self._user32.GetWindow(wintypes.HWND(hwnd), cmd) or 0)
        except Exception:
            return 0

    def find_desktop_host(self) -> int:
        """查找当前承载桌面图标视图 SHELLDLL_DefView 的顶层宿主窗口（Progman 或 WorkerW）。"""
        try:
            prog = int(self._user32.FindWindowW("Progman", None) or 0)
            if prog:
                dv = int(self._user32.FindWindowExW(wintypes.HWND(prog), None, "SHELLDLL_DefView", None) or 0)
                if dv:
                    return prog
        except Exception:
            prog = 0

        found = []

        def _each(hwnd, _lparam):
            try:
                dv = self._user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
                if dv:
                    found.append(int(hwnd))
                    return False
            except Exception:
                pass
            return True

        try:
            self._user32.EnumWindows(self._enum_proc_type(_each), 0)
        except Exception:
            pass
        if found:
            return found[0]
        return prog

    def enum_top_level_windows(self) -> list[int]:
        """按 Z-order 从顶到底返回顶层窗口句柄列表。"""
        hwnds: list[int] = []

        def _each(hwnd, _lparam):
            hwnds.append(int(hwnd))
            return True

        try:
            self._user32.EnumWindows(self._enum_proc_type(_each), 0)
        except Exception:
            pass
        return hwnds

    def get_window_info(self, hwnd: int) -> Optional[WindowInfo]:
        if not hwnd or not self.is_window(hwnd):
            return None
        visible = self.is_window_visible(hwnd)
        minimized = self.is_iconic(hwnd)
        ex_style = self.get_window_long(hwnd, GWL_EXSTYLE)
        style = self.get_window_long(hwnd, GWL_STYLE)
        return WindowInfo(
            hwnd=int(hwnd),
            class_name=self.get_class_name(hwnd),
            title=self.get_window_text(hwnd),
            pid=self.get_window_pid(hwnd),
            rect=self.get_window_rect(hwnd),
            visible=visible,
            minimized=minimized,
            cloaked=self.is_window_cloaked(hwnd) if visible else False,
            ex_style=ex_style,
            style=style,
            fully_transparent=self.is_fully_transparent_layered(hwnd, ex_style) if visible else False,
        )

    def set_window_pos(
        self,
        hwnd: int,
        insert_after: int,
        x: int = 0,
        y: int = 0,
        cx: int = 0,
        cy: int = 0,
        flags: int = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER,
    ) -> bool:
        if not hwnd:
            return False
        try:
            return bool(
                self._user32.SetWindowPos(
                    wintypes.HWND(hwnd),
                    wintypes.HWND(insert_after),
                    int(x),
                    int(y),
                    int(cx),
                    int(cy),
                    int(flags),
                )
            )
        except Exception:
            return False

    def show_window(self, hwnd: int, cmd: int) -> bool:
        if not hwnd:
            return False
        try:
            return bool(self._user32.ShowWindow(wintypes.HWND(hwnd), int(cmd)))
        except Exception:
            return False

    def apply_tool_style(self, hwnd: int) -> bool:
        """应用工具窗口与不激活扩展样式，避免出现在任务栏和 Alt+Tab。"""
        if not hwnd:
            return False
        ex = self.get_window_long(hwnd, GWL_EXSTYLE)
        new_ex = (ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        if new_ex != ex:
            self.set_window_long(hwnd, GWL_EXSTYLE, new_ex)
        return True


def window_hwnd(tk_window, backend: Optional[Win32Backend] = None) -> int:
    """从 Tkinter 窗口安全提取顶层 Win32 HWND。"""
    if tk_window is None:
        return 0
    try:
        raw = int(tk_window.winfo_id())
    except Exception:
        return 0
    if not raw:
        return 0
    b = backend or _get_default_backend()
    if b is not None:
        root_hwnd = b.get_ancestor(raw, GA_ROOT)
        if root_hwnd:
            return root_hwnd
    return raw


_DEFAULT_BACKEND: Optional[Win32Backend] = None


def _get_default_backend() -> Optional[Win32Backend]:
    global _DEFAULT_BACKEND
    if _DEFAULT_BACKEND is None and os.name == "nt":
        _DEFAULT_BACKEND = Win32Backend()
    return _DEFAULT_BACKEND


# ---------- 控制器 1：收纳盒防「显示桌面」消失 ----------

class DesktopOverlayController:
    """管理透明桌面画布与 Windows 桌面宿主窗口的关系及 Z-order 恢复。

    双重保障：
    1. 通过 GWLP_HWNDPARENT 将透明画布的 Owner 设为当前承载 SHELLDLL_DefView 的
       桌面宿主（Progman / WorkerW），使点击右下角「显示桌面」或 Win+D 提升桌面时，
       Windows 窗口管理器自动将画布随桌面宿主一起带到顶层，不消失、不破坏透明与拖拽。
    2. 在定期维护 ensure_visible() 中检测宿主变化（如 Explorer 重启或壁纸切换）、
       检测画布是否被隐藏/最小化或意外落到桌面宿主下方，并精准放回桌面宿主正上方一层。
    3. 退出时 detach() 干净还原 GWLP_HWNDPARENT，绝不破坏系统桌面。
    """

    def __init__(self, overlay_hwnd: int = 0, backend: Optional[Win32Backend] = None):
        self.backend = backend or _get_default_backend()
        self.overlay_hwnd = int(overlay_hwnd or 0)
        self.desktop_host = 0
        self._orig_owner = 0
        self._attached = False

    def attach(self, overlay_hwnd: Optional[int] = None) -> bool:
        if overlay_hwnd is not None:
            self.overlay_hwnd = int(overlay_hwnd or 0)
        if not self.overlay_hwnd or self.backend is None:
            return False
        self.backend.apply_tool_style(self.overlay_hwnd)
        if not self._attached:
            self._orig_owner = self.backend.get_window_long(self.overlay_hwnd, GWLP_HWNDPARENT)
        host = self.backend.find_desktop_host()
        if host and host != self.overlay_hwnd:
            self.backend.set_window_long(self.overlay_hwnd, GWLP_HWNDPARENT, host)
            self.desktop_host = host
            self._attached = True
        else:
            self.desktop_host = 0
        self.ensure_visible()
        return self._attached

    def ensure_visible(
        self,
        *,
        raise_to_top: bool = False,
        anchor_below_hwnd: int = 0,
        desktop_sub_hwnds: Sequence[int] = (),
    ) -> dict:
        if not self.overlay_hwnd or self.backend is None:
            return {"ok": False, "reason": "no_overlay_or_backend"}
        if not self.backend.is_window(self.overlay_hwnd):
            return {"ok": False, "reason": "invalid_overlay_hwnd"}

        # 检测桌面宿主是否切换（如 Explorer 重启、切换壁纸/幻灯片导致 WorkerW 变更）
        host = self.backend.find_desktop_host()
        rebound = False
        if host and host != self.overlay_hwnd and host != self.desktop_host:
            self.backend.set_window_long(self.overlay_hwnd, GWLP_HWNDPARENT, host)
            self.desktop_host = host
            self._attached = True
            rebound = True
        elif host:
            self.desktop_host = host

        visible = self.backend.is_window_visible(self.overlay_hwnd)
        iconic = self.backend.is_iconic(self.overlay_hwnd)
        z_order = self.backend.enum_top_level_windows()

        plan = plan_overlay_zorder(
            overlay_hwnd=self.overlay_hwnd,
            desktop_host=self.desktop_host,
            z_order_hwnds=z_order,
            overlay_visible=visible,
            overlay_iconic=iconic,
            raise_to_top=raise_to_top,
            anchor_below_hwnd=int(anchor_below_hwnd or 0),
            desktop_sub_hwnds=desktop_sub_hwnds,
        )

        if plan["need_show"]:
            self.backend.show_window(self.overlay_hwnd, plan["show_cmd"])

        if plan["need_reposition"] and plan["insert_after"] is not None:
            self.backend.set_window_pos(
                self.overlay_hwnd,
                plan["insert_after"],
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER,
            )

        return {
            "ok": True,
            "rebound": rebound,
            "desktop_host": self.desktop_host,
            **plan,
        }

    def detach(self) -> None:
        """退出时干净解除 Owner 绑定，不破坏系统桌面。"""
        if not self._attached or not self.overlay_hwnd or self.backend is None:
            self._attached = False
            self.desktop_host = 0
            return
        try:
            if self.backend.is_window(self.overlay_hwnd):
                restore_owner = self._orig_owner if self._orig_owner != self.desktop_host else 0
                self.backend.set_window_long(self.overlay_hwnd, GWLP_HWNDPARENT, restore_owner)
        finally:
            self._attached = False
            self.desktop_host = 0


# ---------- 控制器 2：右上角「归」印桌面可见性状态机 ----------

class ToolbarVisibilityController:
    """控制右上角朱砂「归」印仅在用户处于桌面时显示，切换其他软件时自动隐藏。"""

    def __init__(
        self,
        toolbar_hwnd: int = 0,
        backend: Optional[Win32Backend] = None,
        own_pid: Optional[int] = None,
        desktop_cover_ratio: float = 0.65,
    ):
        self.backend = backend or _get_default_backend()
        self.toolbar_hwnd = int(toolbar_hwnd or 0)
        self.own_pid = own_pid if own_pid is not None else (
            self.backend.get_current_pid() if self.backend is not None else os.getpid()
        )
        self.desktop_cover_ratio = float(desktop_cover_ratio)
        self.menu_open = False
        self.modal_open = False
        self.visible = True
        self.last_reason = "init"

    def set_toolbar_hwnd(self, hwnd: int) -> None:
        self.toolbar_hwnd = int(hwnd or 0)

    def set_menu_open(self, is_open: bool) -> None:
        self.menu_open = bool(is_open)

    def set_modal_open(self, is_open: bool) -> None:
        self.modal_open = bool(is_open)

    def evaluate(
        self,
        own_hwnds: Iterable[int] = (),
        toolbar_rect: Optional[Rect] = None,
        work_area_rect: Optional[Rect] = None,
        menu_open: Optional[bool] = None,
        modal_open: Optional[bool] = None,
    ) -> Tuple[bool, str]:
        """评估当前是否应显示「归」印，不直接执行 ShowWindow。"""
        effective_menu = self.menu_open if menu_open is None else bool(menu_open)
        effective_modal = self.modal_open if modal_open is None else bool(modal_open)

        if effective_menu:
            self.last_reason = "menu_open"
            return True, self.last_reason
        if effective_modal:
            self.last_reason = "modal_open"
            return True, self.last_reason

        if self.backend is None:
            self.last_reason = "no_backend"
            return self.visible, self.last_reason

        own_set = {int(h) for h in own_hwnds if h}
        if self.toolbar_hwnd:
            own_set.add(self.toolbar_hwnd)

        fg_hwnd = self.backend.get_foreground_window()
        fg_info = self.backend.get_window_info(fg_hwnd) if fg_hwnd else None

        # 快速路径：如果前台窗口已经是归位自身或非桌面外部应用，直接交由纯判定函数，免去枚举
        if fg_info is not None and fg_info.hwnd:
            if fg_info.hwnd in own_set or (self.own_pid and fg_info.pid == self.own_pid):
                self.last_reason = "own_foreground"
                return True, self.last_reason
            if fg_info.class_name not in DESKTOP_FOREGROUND_CLASSES:
                self.last_reason = f"foreign_foreground:{fg_info.class_name or 'unknown'}"
                return False, self.last_reason

        # 前台是桌面/任务栏（或瞬时为空）：只检查 Z-order 位于桌面宿主之上的可见窗口
        desktop_host = self.backend.find_desktop_host()
        z_order = self.backend.enum_top_level_windows()
        if desktop_host and desktop_host in z_order:
            above_hwnds = z_order[: z_order.index(desktop_host)]
        else:
            above_hwnds = z_order

        above_infos: list[WindowInfo] = []
        for h in above_hwnds:
            if not h or h in own_set:
                continue
            if not self.backend.is_window_visible(h):
                continue
            info = self.backend.get_window_info(h)
            if info is not None:
                above_infos.append(info)

        if toolbar_rect is None and self.toolbar_hwnd:
            toolbar_rect = self.backend.get_window_rect(self.toolbar_hwnd)

        should_show, reason = is_desktop_visible(
            fg_info=fg_info,
            top_windows_above_desktop=above_infos,
            own_hwnds=own_set,
            own_pid=self.own_pid,
            toolbar_rect=toolbar_rect,
            work_area_rect=work_area_rect,
            menu_open=effective_menu,
            modal_open=effective_modal,
            last_visible=self.visible,
            desktop_cover_ratio=self.desktop_cover_ratio,
        )
        self.last_reason = reason
        return should_show, reason

    def sync(
        self,
        own_hwnds: Iterable[int] = (),
        toolbar_rect: Optional[Rect] = None,
        work_area_rect: Optional[Rect] = None,
        menu_open: Optional[bool] = None,
        modal_open: Optional[bool] = None,
        on_show: Optional[Callable[[], None]] = None,
        on_hide: Optional[Callable[[], None]] = None,
        force: bool = False,
    ) -> bool:
        """评估并同步「归」印窗口显隐状态，显示时绝不抢夺焦点。"""
        should_show, _ = self.evaluate(
            own_hwnds=own_hwnds,
            toolbar_rect=toolbar_rect,
            work_area_rect=work_area_rect,
            menu_open=menu_open,
            modal_open=modal_open,
        )

        # 检查窗口真实可见性（防止外部事件或显示桌面导致与内部缓存不一致）
        actual_visible = self.visible
        if self.backend is not None and self.toolbar_hwnd and self.backend.is_window(self.toolbar_hwnd):
            actual_visible = self.backend.is_window_visible(self.toolbar_hwnd)

        if force or should_show != actual_visible or should_show != self.visible:
            if should_show:
                if on_show is not None:
                    on_show()
                elif self.backend is not None and self.toolbar_hwnd:
                    self.backend.show_window(self.toolbar_hwnd, SW_SHOWNOACTIVATE)
                    self.backend.set_window_pos(
                        self.toolbar_hwnd,
                        HWND_TOPMOST,
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                    )
            else:
                if on_hide is not None:
                    on_hide()
                elif self.backend is not None and self.toolbar_hwnd:
                    self.backend.show_window(self.toolbar_hwnd, SW_HIDE)
            self.visible = should_show

        return self.visible


# ---------- 便捷函数接口 ----------

def attach_overlay(overlay_hwnd: int, backend: Optional[Win32Backend] = None) -> DesktopOverlayController:
    """挂载透明收纳盒画布到 Windows 桌面宿主并返回控制器。"""
    ctrl = DesktopOverlayController(overlay_hwnd=overlay_hwnd, backend=backend)
    ctrl.attach(overlay_hwnd)
    return ctrl


def ensure_overlay_visible(
    controller: Optional[DesktopOverlayController],
    *,
    raise_to_top: bool = False,
    anchor_below_hwnd: int = 0,
    desktop_sub_hwnds: Sequence[int] = (),
) -> dict:
    """周期维护透明收纳盒画布可见性与桌面层 Z 序。"""
    if controller is None:
        return {"ok": False, "reason": "no_controller"}
    return controller.ensure_visible(
        raise_to_top=raise_to_top,
        anchor_below_hwnd=anchor_below_hwnd,
        desktop_sub_hwnds=desktop_sub_hwnds,
    )


def detach_overlay(controller: Optional[DesktopOverlayController]) -> None:
    """退出时安全解除桌面宿主绑定。"""
    if controller is not None:
        controller.detach()
