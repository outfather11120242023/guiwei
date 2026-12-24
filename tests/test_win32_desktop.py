# -*- coding: utf-8 -*-
"""win32_desktop.py 单元测试（不依赖真实桌面状态，全量 mock Win32 后端）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import win32_desktop as wd


class FakeWin32Backend:
    """可控的 Win32 后端替身，用于模拟窗口 Z-order、显示桌面、前台切换与样式修改。"""

    def __init__(self, own_pid: int = 9999):
        self.own_pid = own_pid
        self.desktop_host = 100
        self.foreground = 100
        self.windows: dict[int, wd.WindowInfo] = {}
        self.z_order: list[int] = []
        self.longs: dict[tuple[int, int], int] = {}
        self.show_calls: list[tuple[int, int]] = []
        self.set_pos_calls: list[tuple[int, int, int]] = []
        self.set_long_calls: list[tuple[int, int, int]] = []
        self.tool_style_calls: list[int] = []

    def add_window(self, info: wd.WindowInfo, owner: int = 0) -> None:
        self.windows[info.hwnd] = info
        self.longs[(info.hwnd, wd.GWL_EXSTYLE)] = info.ex_style
        self.longs[(info.hwnd, wd.GWL_STYLE)] = info.style
        self.longs[(info.hwnd, wd.GWLP_HWNDPARENT)] = owner
        if info.hwnd not in self.z_order:
            self.z_order.append(info.hwnd)

    def get_current_pid(self) -> int:
        return self.own_pid

    def is_window(self, hwnd: int) -> bool:
        return hwnd in self.windows

    def is_window_visible(self, hwnd: int) -> bool:
        w = self.windows.get(hwnd)
        return bool(w and w.visible)

    def is_iconic(self, hwnd: int) -> bool:
        w = self.windows.get(hwnd)
        return bool(w and w.minimized)

    def get_foreground_window(self) -> int:
        return self.foreground

    def get_window_info(self, hwnd: int):
        return self.windows.get(hwnd)

    def get_window_rect(self, hwnd: int):
        w = self.windows.get(hwnd)
        return w.rect if w else None

    def get_window_long(self, hwnd: int, index: int) -> int:
        return self.longs.get((hwnd, index), 0)

    def set_window_long(self, hwnd: int, index: int, value: int) -> int:
        old = self.longs.get((hwnd, index), 0)
        self.longs[(hwnd, index)] = value
        self.set_long_calls.append((hwnd, index, value))
        return old

    def find_desktop_host(self) -> int:
        return self.desktop_host

    def enum_top_level_windows(self) -> list[int]:
        return list(self.z_order)

    def show_window(self, hwnd: int, cmd: int) -> bool:
        self.show_calls.append((hwnd, cmd))
        w = self.windows.get(hwnd)
        if w is not None:
            vis = cmd != wd.SW_HIDE
            minimized = False if vis else w.minimized
            self.windows[hwnd] = wd.WindowInfo(
                hwnd=w.hwnd,
                class_name=w.class_name,
                title=w.title,
                pid=w.pid,
                rect=w.rect,
                visible=vis,
                minimized=minimized,
                cloaked=w.cloaked,
                ex_style=w.ex_style,
                style=w.style,
                fully_transparent=w.fully_transparent,
            )
        return True

    def set_window_pos(self, hwnd: int, insert_after: int, x=0, y=0, cx=0, cy=0, flags=0) -> bool:
        self.set_pos_calls.append((hwnd, insert_after, flags))
        if hwnd in self.z_order:
            self.z_order.remove(hwnd)
        if insert_after == wd.HWND_TOP or insert_after == wd.HWND_TOPMOST:
            self.z_order.insert(0, hwnd)
        elif insert_after == wd.HWND_BOTTOM:
            self.z_order.append(hwnd)
        elif insert_after in self.z_order:
            idx = self.z_order.index(insert_after)
            self.z_order.insert(idx + 1, hwnd)
        else:
            self.z_order.append(hwnd)
        return True

    def apply_tool_style(self, hwnd: int) -> bool:
        self.tool_style_calls.append(hwnd)
        ex = self.get_window_long(hwnd, wd.GWL_EXSTYLE)
        new_ex = (ex | wd.WS_EX_TOOLWINDOW | wd.WS_EX_NOACTIVATE) & ~wd.WS_EX_APPWINDOW
        self.set_window_long(hwnd, wd.GWL_EXSTYLE, new_ex)
        return True


class TestDesktopVisibilityLogic(unittest.TestCase):
    """纯函数 is_desktop_visible 的核心判定测试。"""

    WORK_AREA = (0, 0, 1920, 1040)
    TOOLBAR_RECT = (1850, 16, 1902, 68)

    def test_desktop_foreground_unoccluded_shows(self):
        fg = wd.WindowInfo(hwnd=100, class_name="WorkerW", pid=1000, rect=self.WORK_AREA)
        show, reason = wd.is_desktop_visible(
            fg_info=fg,
            top_windows_above_desktop=[],
            own_hwnds={200, 201},
            own_pid=9999,
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
        )
        self.assertTrue(show)
        self.assertIn("desktop_foreground", reason)

    def test_foreign_app_foreground_hides_immediately(self):
        fg = wd.WindowInfo(hwnd=300, class_name="Chrome_WidgetWin_1", title="Chrome", pid=4000, rect=(100, 100, 1200, 800))
        show, reason = wd.is_desktop_visible(
            fg_info=fg,
            top_windows_above_desktop=[fg],
            own_hwnds={200, 201},
            own_pid=9999,
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
        )
        self.assertFalse(show)
        self.assertIn("foreign_foreground", reason)

    def test_start_menu_foreground_hides(self):
        fg = wd.WindowInfo(hwnd=305, class_name="Windows.UI.Core.CoreWindow", title="Start", pid=2222, rect=(600, 300, 1300, 1000))
        show, _ = wd.is_desktop_visible(
            fg_info=fg,
            top_windows_above_desktop=[fg],
            own_hwnds={200, 201},
            own_pid=9999,
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
        )
        self.assertFalse(show)

    def test_own_window_or_own_pid_foreground_shows(self):
        fg_own_hwnd = wd.WindowInfo(hwnd=200, class_name="TkTopLevel", pid=8888, rect=self.WORK_AREA)
        show1, reason1 = wd.is_desktop_visible(fg_own_hwnd, [], own_hwnds={200}, own_pid=9999)
        self.assertTrue(show1)
        self.assertEqual(reason1, "own_foreground")

        fg_own_pid = wd.WindowInfo(hwnd=299, class_name="#32768", pid=9999, rect=(1600, 70, 1850, 300))
        show2, reason2 = wd.is_desktop_visible(fg_own_pid, [], own_hwnds={200}, own_pid=9999)
        self.assertTrue(show2)
        self.assertEqual(reason2, "own_foreground")

    def test_menu_open_and_modal_open_never_hide(self):
        foreign = wd.WindowInfo(hwnd=300, class_name="Chrome_WidgetWin_1", pid=4000, rect=self.WORK_AREA)
        show_menu, reason_menu = wd.is_desktop_visible(
            fg_info=foreign,
            top_windows_above_desktop=[foreign],
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
            menu_open=True,
        )
        self.assertTrue(show_menu)
        self.assertEqual(reason_menu, "menu_open")

        show_modal, reason_modal = wd.is_desktop_visible(
            fg_info=foreign,
            top_windows_above_desktop=[foreign],
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
            modal_open=True,
        )
        self.assertTrue(show_modal)
        self.assertEqual(reason_modal, "modal_open")

    def test_taskbar_foreground_but_toolbar_corner_occluded_hides(self):
        taskbar = wd.WindowInfo(hwnd=101, class_name="Shell_TrayWnd", pid=1000, rect=(0, 1040, 1920, 1080))
        app = wd.WindowInfo(hwnd=301, class_name="Notepad", pid=5000, rect=(1400, 0, 1920, 600))
        show, reason = wd.is_desktop_visible(
            fg_info=taskbar,
            top_windows_above_desktop=[taskbar, app],
            own_hwnds={200, 201},
            own_pid=9999,
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
        )
        self.assertFalse(show)
        self.assertIn("toolbar_occluded", reason)

    def test_taskbar_foreground_but_large_window_covers_desktop_hides(self):
        taskbar = wd.WindowInfo(hwnd=101, class_name="Shell_TrayWnd", pid=1000, rect=(0, 1040, 1920, 1080))
        # 大窗口没盖到右上角 1850..1902，但覆盖了 > 65% 工作区
        app = wd.WindowInfo(hwnd=302, class_name="CabinetWClass", pid=5000, rect=(0, 0, 1700, 1000))
        show, reason = wd.is_desktop_visible(
            fg_info=taskbar,
            top_windows_above_desktop=[taskbar, app],
            own_hwnds={200, 201},
            own_pid=9999,
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
        )
        self.assertFalse(show)
        self.assertIn("desktop_occluded", reason)

    def test_cloaked_minimized_and_passthrough_windows_ignored(self):
        fg = wd.WindowInfo(hwnd=100, class_name="Progman", pid=1000, rect=self.WORK_AREA)
        cloaked_uwp = wd.WindowInfo(hwnd=401, class_name="ApplicationFrameWindow", pid=6000, rect=self.WORK_AREA, cloaked=True)
        minimized_app = wd.WindowInfo(hwnd=402, class_name="Chrome_WidgetWin_1", pid=6001, rect=self.WORK_AREA, minimized=True)
        passthrough = wd.WindowInfo(
            hwnd=403,
            class_name="OverlayHUD",
            pid=6002,
            rect=self.WORK_AREA,
            ex_style=wd.WS_EX_TRANSPARENT | wd.WS_EX_NOACTIVATE,
        )
        transparent = wd.WindowInfo(
            hwnd=404,
            class_name="GhostWindow",
            pid=6003,
            rect=self.WORK_AREA,
            fully_transparent=True,
        )
        show, _ = wd.is_desktop_visible(
            fg_info=fg,
            top_windows_above_desktop=[cloaked_uwp, minimized_app, passthrough, transparent],
            own_hwnds={200, 201},
            own_pid=9999,
            toolbar_rect=self.TOOLBAR_RECT,
            work_area_rect=self.WORK_AREA,
        )
        self.assertTrue(show)

    def test_transient_no_foreground_preserves_last_state(self):
        show_when_hidden, _ = wd.is_desktop_visible(None, [], last_visible=False)
        self.assertFalse(show_when_hidden)
        show_when_visible, _ = wd.is_desktop_visible(None, [], last_visible=True)
        self.assertTrue(show_when_visible)


class TestOverlayZOrderPlanning(unittest.TestCase):
    """纯函数 plan_overlay_zorder 测试。"""

    def test_already_right_above_desktop_host_no_reposition(self):
        plan = wd.plan_overlay_zorder(
            overlay_hwnd=200,
            desktop_host=100,
            z_order_hwnds=[300, 301, 200, 100],
            overlay_visible=True,
            overlay_iconic=False,
        )
        self.assertFalse(plan["need_show"])
        self.assertFalse(plan["need_reposition"])
        self.assertEqual(plan["reason"], "already_above_desktop_host")

    def test_show_desktop_raised_host_to_top_recovers_overlay(self):
        # 点击右下角「显示桌面」后，desktop_host(100) 被提到最顶层，overlay(200) 落到了下面
        plan = wd.plan_overlay_zorder(
            overlay_hwnd=200,
            desktop_host=100,
            z_order_hwnds=[100, 300, 301, 200],
            overlay_visible=True,
            overlay_iconic=False,
        )
        self.assertTrue(plan["need_reposition"])
        self.assertEqual(plan["insert_after"], wd.HWND_TOP)
        self.assertEqual(plan["reason"], "recover_from_below_desktop_host")

    def test_show_desktop_with_taskbar_on_top_places_between_taskbar_and_host(self):
        # 任务栏(101) 在最顶，桌面宿主(100) 第二，overlay(200) 掉在下面
        plan = wd.plan_overlay_zorder(
            overlay_hwnd=200,
            desktop_host=100,
            z_order_hwnds=[101, 100, 300, 200],
            overlay_visible=False,
            overlay_iconic=False,
        )
        self.assertTrue(plan["need_show"])
        self.assertEqual(plan["show_cmd"], wd.SW_SHOWNOACTIVATE)
        self.assertTrue(plan["need_reposition"])
        self.assertEqual(plan["insert_after"], 101)

    def test_overlay_floated_above_apps_sinks_back_above_desktop_host(self):
        plan = wd.plan_overlay_zorder(
            overlay_hwnd=200,
            desktop_host=100,
            z_order_hwnds=[200, 300, 301, 100],
            overlay_visible=True,
            overlay_iconic=False,
        )
        self.assertTrue(plan["need_reposition"])
        self.assertEqual(plan["insert_after"], 301)
        self.assertEqual(plan["reason"], "sink_above_desktop_host")

    def test_fallback_when_desktop_host_missing(self):
        plan = wd.plan_overlay_zorder(
            overlay_hwnd=200,
            desktop_host=0,
            z_order_hwnds=[300, 200],
            overlay_visible=True,
            overlay_iconic=True,
        )
        self.assertTrue(plan["need_show"])
        self.assertTrue(plan["need_reposition"])
        self.assertEqual(plan["insert_after"], wd.HWND_BOTTOM)

    def test_raise_to_top_when_modal_focused(self):
        plan = wd.plan_overlay_zorder(
            overlay_hwnd=200,
            desktop_host=100,
            z_order_hwnds=[300, 200, 100],
            overlay_visible=True,
            overlay_iconic=False,
            raise_to_top=True,
        )
        self.assertTrue(plan["need_reposition"])
        self.assertEqual(plan["insert_after"], wd.HWND_TOP)
        self.assertEqual(plan["reason"], "raise_below_topmost_modal")


class TestControllersWithMockBackend(unittest.TestCase):
    """DesktopOverlayController 与 ToolbarVisibilityController 端到端状态机 mock 测试。"""

    def _build_backend(self) -> FakeWin32Backend:
        b = FakeWin32Backend(own_pid=9999)
        b.add_window(wd.WindowInfo(hwnd=101, class_name="Shell_TrayWnd", pid=1000, rect=(0, 1040, 1920, 1080)))
        b.add_window(wd.WindowInfo(hwnd=300, class_name="Chrome_WidgetWin_1", pid=4000, rect=(0, 0, 1920, 1040)))
        b.add_window(wd.WindowInfo(hwnd=200, class_name="TkTopLevel", pid=9999, rect=(0, 0, 1920, 1040)))
        b.add_window(wd.WindowInfo(hwnd=201, class_name="TkTopLevel", pid=9999, rect=(1850, 16, 1902, 68)))
        b.add_window(wd.WindowInfo(hwnd=100, class_name="WorkerW", pid=1000, rect=(0, 0, 1920, 1040)))
        b.desktop_host = 100
        b.z_order = [101, 201, 300, 200, 100]
        return b

    def test_overlay_attach_show_desktop_recovery_rebind_and_detach(self):
        b = self._build_backend()
        ctrl = wd.attach_overlay(200, backend=b)

        # 绑定时设置工具样式并将 Owner 设为 desktop_host(100)
        self.assertIn(200, b.tool_style_calls)
        self.assertEqual(b.get_window_long(200, wd.GWLP_HWNDPARENT), 100)

        # 模拟左键点击右下角「显示桌面」：desktop_host(100) 提升到 Chrome(300) 上方，
        # 且假设极端情况下 overlay(200) 被隐藏并落到 desktop_host 下方
        b.z_order = [101, 100, 300, 200]
        b.show_window(200, wd.SW_HIDE)
        res = wd.ensure_overlay_visible(ctrl)
        self.assertTrue(res["ok"])
        self.assertTrue(res["need_show"])
        self.assertTrue(b.is_window_visible(200))
        # 验证恢复后 overlay(200) 严格位于 desktop_host(100) 正上方
        self.assertEqual(b.z_order.index(200), b.z_order.index(100) - 1)

        # 模拟 Explorer 重启/切换壁纸产生新的 WorkerW(105)
        b.add_window(wd.WindowInfo(hwnd=105, class_name="WorkerW", pid=1000, rect=(0, 0, 1920, 1040)))
        b.desktop_host = 105
        b.z_order = [101, 300, 105, 200]
        res2 = wd.ensure_overlay_visible(ctrl)
        self.assertTrue(res2["rebound"])
        self.assertEqual(b.get_window_long(200, wd.GWLP_HWNDPARENT), 105)
        self.assertEqual(b.z_order.index(200), b.z_order.index(105) - 1)

        # 退出时干净解除 Owner，且幂等
        wd.detach_overlay(ctrl)
        self.assertEqual(b.get_window_long(200, wd.GWLP_HWNDPARENT), 0)
        wd.detach_overlay(ctrl)
        self.assertEqual(b.get_window_long(200, wd.GWLP_HWNDPARENT), 0)

    def test_toolbar_visibility_state_machine_full_lifecycle(self):
        b = self._build_backend()
        tb = wd.ToolbarVisibilityController(toolbar_hwnd=201, backend=b, own_pid=9999)
        work_area = (0, 0, 1920, 1040)

        # 1. Chrome 在前台 -> 隐藏「归」印
        b.foreground = 300
        self.assertFalse(tb.sync(own_hwnds={200, 201}, work_area_rect=work_area))
        self.assertFalse(b.is_window_visible(201))

        # 2. 用户点任务栏，但 Chrome 依然盖在桌面之上 -> 保持隐藏
        b.foreground = 101
        self.assertFalse(tb.sync(own_hwnds={200, 201}, work_area_rect=work_area))
        self.assertFalse(b.is_window_visible(201))

        # 3. 用户左键点右下角「显示桌面」：desktop_host(100) 提升到 Chrome(300) 上方
        b.z_order = [101, 201, 200, 100, 300]
        b.foreground = 100
        b.show_calls.clear()
        b.set_pos_calls.clear()
        self.assertTrue(tb.sync(own_hwnds={200, 201}, work_area_rect=work_area))
        self.assertTrue(b.is_window_visible(201))
        # 验证显示时采用无焦点方式，绝不抢焦点
        self.assertIn((201, wd.SW_SHOWNOACTIVATE), b.show_calls)
        self.assertTrue(any(h == 201 and (f & wd.SWP_NOACTIVATE) for h, _, f in b.set_pos_calls))

        # 4. 打开「归」印菜单期间，即使前台瞬时变动也不误隐藏
        tb.set_menu_open(True)
        b.foreground = 300
        self.assertTrue(tb.sync(own_hwnds={200, 201}, work_area_rect=work_area))
        self.assertTrue(b.is_window_visible(201))

        # 5. 关闭菜单后打开模态框（如新建收纳盒对话框），仍不误隐藏
        tb.set_menu_open(False)
        tb.set_modal_open(True)
        self.assertTrue(tb.sync(own_hwnds={200, 201}, work_area_rect=work_area))
        self.assertTrue(b.is_window_visible(201))

        # 6. 关闭模态框且前台是 Chrome -> 立即隐藏
        tb.set_modal_open(False)
        self.assertFalse(tb.sync(own_hwnds={200, 201}, work_area_rect=work_area))
        self.assertFalse(b.is_window_visible(201))


if __name__ == "__main__":
    unittest.main()
