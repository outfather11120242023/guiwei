"""桌面悬浮层的无干扰集成与回归测试：使用独立临时桌面与数据目录，不触碰正式 data/，不显示真实窗口。"""

import importlib.util
import json
import queue
import shutil
import sys
import time
import tkinter as tk
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import COLORS, Organizer  # noqa: E402
from layout_engine import LayoutConfig, has_any_overlap  # noqa: E402
from settings_store import default_settings  # noqa: E402
from win32_desktop import (  # noqa: E402
    GWLP_HWNDPARENT,
    HWND_TOPMOST,
    SW_HIDE,
    SW_SHOWNOACTIVATE,
    WindowInfo,
)

spec = importlib.util.spec_from_file_location("guiwei_desktop", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)
TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


class FakeWin32Backend:
    """可控的 Win32 后端替身，既避免测试时弹窗干扰真实桌面，又完整验证集成调用链。"""

    def __init__(self, desktop_host=9001, own_pid=4242):
        self.desktop_host = desktop_host
        self.own_pid = own_pid
        self.foreground_hwnd = desktop_host
        self.windows = {
            desktop_host: WindowInfo(
                hwnd=desktop_host,
                class_name="Progman",
                title="Program Manager",
                pid=100,
                rect=(0, 0, 1920, 1080),
                visible=True,
            ),
        }
        self.z_order = [desktop_host]
        self.owners = {}
        self.visible_map = {desktop_host: True}
        self.iconic_map = {}
        self.show_calls = []
        self.set_pos_calls = []
        self.set_long_calls = []

    def get_current_pid(self):
        return self.own_pid

    def get_ancestor(self, hwnd, flags=2):
        return int(hwnd or 0)

    def apply_tool_style(self, hwnd):
        if hwnd:
            self.visible_map.setdefault(int(hwnd), True)
            if int(hwnd) not in self.z_order:
                self.z_order.insert(0, int(hwnd))
        return True

    def is_window(self, hwnd):
        return bool(hwnd)

    def is_window_visible(self, hwnd):
        return bool(self.visible_map.get(int(hwnd), True))

    def is_iconic(self, hwnd):
        return bool(self.iconic_map.get(int(hwnd), False))

    def get_foreground_window(self):
        return self.foreground_hwnd

    def get_window_info(self, hwnd):
        h = int(hwnd or 0)
        if h in self.windows:
            info = self.windows[h]
            return WindowInfo(
                hwnd=info.hwnd,
                class_name=info.class_name,
                title=info.title,
                pid=info.pid,
                rect=info.rect,
                visible=self.visible_map.get(h, info.visible),
                minimized=self.iconic_map.get(h, info.minimized),
                cloaked=info.cloaked,
                ex_style=info.ex_style,
                style=info.style,
                fully_transparent=info.fully_transparent,
            )
        if h:
            return WindowInfo(
                hwnd=h,
                class_name="TkTopLevel",
                title="guiwei",
                pid=self.own_pid,
                rect=(0, 0, 100, 100),
                visible=self.visible_map.get(h, True),
            )
        return None

    def get_window_rect(self, hwnd):
        info = self.windows.get(int(hwnd or 0))
        return info.rect if info else None

    def get_window_long(self, hwnd, index):
        if index == GWLP_HWNDPARENT:
            return int(self.owners.get(int(hwnd), 0))
        return 0

    def set_window_long(self, hwnd, index, value):
        h = int(hwnd)
        prev = self.owners.get(h, 0)
        if index == GWLP_HWNDPARENT:
            self.owners[h] = int(value)
        self.set_long_calls.append((h, index, int(value)))
        return prev

    def find_desktop_host(self):
        return self.desktop_host

    def enum_top_level_windows(self):
        return list(self.z_order)

    def show_window(self, hwnd, cmd):
        h = int(hwnd)
        self.show_calls.append((h, int(cmd)))
        if cmd == SW_HIDE:
            self.visible_map[h] = False
        else:
            self.visible_map[h] = True
            self.iconic_map[h] = False
        return True

    def set_window_pos(self, hwnd, insert_after, x=0, y=0, cx=0, cy=0, flags=0):
        h = int(hwnd)
        self.set_pos_calls.append((h, int(insert_after), int(flags)))
        if h in self.z_order:
            self.z_order.remove(h)
        if insert_after == 0 or insert_after == HWND_TOPMOST:
            self.z_order.insert(0, h)
        elif insert_after == 1:
            self.z_order.append(h)
        elif insert_after in self.z_order:
            idx = self.z_order.index(insert_after)
            self.z_order.insert(idx + 1, h)
        else:
            self.z_order.insert(0, h)
        return True


def _seed_virtual_desktop(desk_dir: Path) -> None:
    """在独立临时目录中创建确定性的虚拟桌面文件，不依赖本机真实桌面。"""
    desk_dir.mkdir(parents=True, exist_ok=True)
    # 文档资料
    for name in ("季度计划.docx", "会议纪要.pdf", "项目说明.txt", "预算表.xlsx"):
        (desk_dir / name).write_text("doc", encoding="utf-8")
    # 图片素材
    for name in ("海报草图.png", "封面图.jpg", "截图01.png", "图标参考.webp"):
        (desk_dir / name).write_bytes(b"img")
    # 文件夹
    for name in ("设计稿", "客户资料", "归档备份"):
        (desk_dir / name).mkdir()
    # 快捷方式/压缩包/其他
    (desk_dir / "常用工具.lnk").write_bytes(b"lnk")
    (desk_dir / "素材包.zip").write_bytes(b"zip")
    (desk_dir / "未分类数据.dat").write_bytes(b"bin")


class DesktopSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_ensure = desktop.DesktopApp._ensure_icons
        desktop.DesktopApp._ensure_icons = lambda self: None

    @classmethod
    def tearDownClass(cls):
        desktop.DesktopApp._ensure_icons = cls._orig_ensure

    def setUp(self):
        self.base = TMP / ("desk-" + uuid.uuid4().hex[:8])
        self.fake_desktop = self.base / "desktop"
        self.data_dir = self.base / "data"
        _seed_virtual_desktop(self.fake_desktop)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        # 用独立虚拟桌面初始化一份按类型归位的测试夹具，完全不接触正式 data/
        org = Organizer(self.data_dir, str(self.fake_desktop))
        org.scan()
        org.state["boxes"] = []
        org.state["free"] = {}
        org.last_undo = None
        org.organize(["docs", "images", "folders"])
        org.save_state()

        self.fake_win32 = FakeWin32Backend()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1420x900+20+20")
        self.root.update_idletasks()
        orig_deiconify = tk.Tk.deiconify
        tk.Tk.deiconify = lambda me: None
        try:
            self.app = desktop.DesktopApp(self.root, {
                "data_dir": str(self.data_dir),
                "desktop": str(self.fake_desktop),
                "no_hide_icons": True,
                "win32_backend": self.fake_win32,
            })
        finally:
            tk.Tk.deiconify = orig_deiconify
        try:
            self.app.floating_orb.withdraw()
        except Exception:
            pass
        self.root.update_idletasks()

    def tearDown(self):
        try:
            self.app.quit_app()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        shutil.rmtree(self.base, ignore_errors=True)

    def ev(self, x, y):
        return SimpleNamespace(x=x, y=y, x_root=self.root.winfo_rootx() + x, y_root=self.root.winfo_rooty() + y,
                               delta=0)

    def center_of_tile(self, iid):
        x, y, w, h = self.app.tile_rects[iid]
        return x + w / 2, y + h / 2

    def _drain_animations(self, timeout=1.5):
        deadline = time.monotonic() + timeout
        while self.app._motion_animator.is_animating() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.root.update_idletasks()

    def _assert_all_panels_valid_and_disjoint(self, app=None):
        app = app or self.app
        cfg = LayoutConfig(margin=desktop.MARGIN, gap=desktop.GAP, scale=1.0)
        for key, (x, y, w, h) in app.panel_rects.items():
            self.assertGreaterEqual(x, desktop.MARGIN - 1e-3, (key, x, y, w, h))
            self.assertGreaterEqual(y, desktop.MARGIN - 1e-3, (key, x, y, w, h))
            self.assertLessEqual(x + w, app.W - desktop.MARGIN + 1.0, (key, x, y, w, h))
            self.assertLessEqual(y + h, app.H - desktop.MARGIN + 1.0, (key, x, y, w, h))
        self.assertFalse(has_any_overlap(app.panel_rects, config=cfg), app.panel_rects)

    def test_01_layout_loaded_and_drawn(self):
        app = self.app
        self.assertGreaterEqual(len(app.core.items), 14)
        self.assertEqual(len(app.panel_rects), len(app.core.state["boxes"]) + 2)
        self.assertIn("_inbox", app.panel_rects)
        self.assertIn(desktop.CLIPBOARD_BOX_KEY, app.panel_rects)
        self.assertGreater(len(app.tile_rects), 0)
        self._assert_all_panels_valid_and_disjoint(app)
        self.assertTrue((self.data_dir / "state.json").exists())
        self.assertTrue((self.data_dir / "desktop.json").exists())

    def test_02_drag_from_box_to_free_desktop_and_undo(self):
        app = self.app
        boxes = {b["name"]: b for b in app.core.state["boxes"]}
        docs = boxes["文档资料"]
        iid = next(i for i in docs["items"] if i in app.tile_rects)
        x, y = self.center_of_tile(iid)
        tx, ty = app.W - 120, app.H - 120
        app._on_press(self.ev(x, y))
        self.assertEqual(app.drag_candidate[0], iid)
        app._on_motion(self.ev(tx, ty))
        self.assertEqual(app.drag_item, iid)
        if app.drag_ghost is not None:
            app.drag_ghost.withdraw()
        app._on_release(self.ev(tx, ty))
        self.assertIn(iid, app.core.state["free"])
        self.assertIsNone(app.core.owner_of(iid))
        self.assertTrue(app._toast is not None)
        app.hide_toast()
        token = app.core.last_undo["token"]
        app.undo_current(token)
        self.assertNotIn(iid, app.core.state["free"])
        self.assertEqual(app.core.owner_of(iid), docs["id"])
        if app._toast is not None:
            app._toast.withdraw()

    def test_03_drag_between_boxes(self):
        app = self.app
        boxes = {b["name"]: b for b in app.core.state["boxes"]}
        docs, folder = boxes["文档资料"], boxes["文件夹"]
        iid = next(i for i in docs["items"] if i in app.tile_rects)
        x, y = self.center_of_tile(iid)
        fx, fy, fw, fh = app.panel_rects[folder["id"]]
        tx, ty = fx + fw / 2, fy + fh / 2
        app._on_press(self.ev(x, y))
        app._on_motion(self.ev(tx, ty))
        self.assertEqual(app.drop_target, folder["id"])
        if app.drag_ghost is not None:
            app.drag_ghost.withdraw()
        app._on_release(self.ev(tx, ty))
        self.assertEqual(app.core.owner_of(iid), folder["id"])
        self.assertGreater(len(folder["items"]), 0)

    def test_04_box_drag_and_collapse_click(self):
        app = self.app
        box = next(b for b in app.core.state["boxes"] if b["name"] == "图片素材")
        x, y, w, h = app.panel_rects[box["id"]]
        px, py = x + w * 0.35, y + 23
        tags = app._tags_at(px, py)
        self.assertTrue(any(t.startswith("collapse:") for t in tags), tags)
        before = tuple(app.pos[box["id"]])
        app._on_press(self.ev(px, py))
        self.assertIsNotNone(app.box_candidate)
        app._on_motion(self.ev(px + 16, py + 12))
        self.assertEqual(app.moving_box, box["id"])
        mid = app.panel_rects[box["id"]]
        # 第二次及以后的移动必须继续累计，旧 bug 只移动第一小步
        app._on_motion(self.ev(px + 35, py + 25))
        after = app.panel_rects[box["id"]]
        self.assertAlmostEqual(after[0] - mid[0], 19, places=3)
        self.assertAlmostEqual(after[1] - mid[1], 13, places=3)
        app._on_motion(self.ev(px + 51, py + 41))
        after2 = app.panel_rects[box["id"]]
        self.assertAlmostEqual(after2[0] - after[0], 16, places=3)
        app._on_release(self.ev(px + 51, py + 41))
        self._drain_animations()
        self.assertNotEqual(tuple(app.pos[box["id"]]), before)
        self._assert_all_panels_valid_and_disjoint(app)
        # 点击标题（不移动）折叠/展开
        x, y, w, h = app.panel_rects[box["id"]]
        px, py = x + w * 0.35, y + 23
        old_col = box["collapsed"]
        app._on_press(self.ev(px, py))
        app._on_release(self.ev(px, py))
        self._drain_animations()
        self.assertEqual(next(b for b in app.core.state["boxes"] if b["id"] == box["id"])["collapsed"], not old_col)
        self.assertLess(app.panel_rects[box["id"]][3], h)
        self._assert_all_panels_valid_and_disjoint(app)

    def test_05_dialog_classes_compatible(self):
        app = self.app
        old_box_present, old_org_present = desktop.BoxEditor._present, desktop.OrganizePicker._present
        desktop.BoxEditor._present = lambda self, focus=None: None
        desktop.OrganizePicker._present = lambda self, focus=None: None
        try:
            app.open_box_dialog(None)
            self.assertIsNotNone(app._modal)
            self.assertEqual(app._modal.__class__.__name__, "BoxEditor")
            app._modal.name_var.set("临时测试盒")
            app._modal._pick("sage")
            app._modal._save()
            self.assertTrue(any(b["name"] == "临时测试盒" for b in app.core.state["boxes"]))
            self.assertIsNone(app._modal)
            self._assert_all_panels_valid_and_disjoint(app)
            first_box = app.core.state["boxes"][0]
            if first_box["items"]:
                app.core.move_item(first_box["items"][0], None)
            app.core.last_undo = None
            app.render_all()
            app.open_organize_dialog()
            self.assertIsNotNone(app._modal)
            self.assertEqual(app._modal.__class__.__name__, "OrganizePicker")
            app._modal._close()
        finally:
            desktop.BoxEditor._present, desktop.OrganizePicker._present = old_box_present, old_org_present

    def test_06_watcher_gets_change_event(self):
        d = self.base / "watch"
        d.mkdir()
        q = queue.Queue()
        w = desktop.DesktopWatcher([str(d)], q)
        w.start()
        time.sleep(0.4)
        (d / "新快捷方式.lnk").write_text("x", encoding="utf-8")
        try:
            ev = q.get(timeout=6)
        finally:
            w.stop()
        self.assertEqual(ev, "fs")

    def test_07_drag_box_from_blank_body(self):
        app = self.app
        box = next(b for b in app.core.state["boxes"] if b["name"] == "图片素材")
        x, y, w, h = app.panel_rects[box["id"]]
        px, py = x + w - 40, y + h - 5   # 底部留白处，不属于标题标签，也不属于卡片
        before = tuple(app.pos[box["id"]])
        app._on_press(self.ev(px, py))
        self.assertIsNotNone(app.box_candidate, "空白处应可作为拖动握持区")
        app._on_motion(self.ev(px + 32, py + 22))
        self.assertEqual(app.moving_box, box["id"])
        mid = app.panel_rects[box["id"]]
        app._on_motion(self.ev(px + 52, py + 40))
        self.assertAlmostEqual(app.panel_rects[box["id"]][0] - mid[0], 20, places=3)
        app._on_release(self.ev(px + 52, py + 40))
        self._drain_animations()
        self.assertNotEqual(tuple(app.pos[box["id"]]), before)
        self._assert_all_panels_valid_and_disjoint(app)

    def test_08_no_box_overlap_on_drag_expand_create_relayout_and_load(self):
        """需求 1：拖动松手、折叠展开撑大、新建、重排、启动加载重叠布局均严格禁止堆叠重叠。"""
        app = self.app
        boxes = {b["name"]: b for b in app.core.state["boxes"]}
        docs_id = boxes["文档资料"]["id"]
        img_id = boxes["图片素材"]["id"]

        # 1. 把图片素材直接拖到文档资料正上方松手 -> 必须自动避让无重叠
        dx, dy, dw, dh = app.panel_rects[docs_id]
        ix, iy, iw, ih = app.panel_rects[img_id]
        px, py = ix + iw * 0.35, iy + 23
        app._on_press(self.ev(px, py))
        app._on_motion(self.ev(px + (dx - ix), py + (dy - iy)))
        app._on_release(self.ev(px + (dx - ix), py + (dy - iy)))
        self._drain_animations()
        self._assert_all_panels_valid_and_disjoint(app)

        # 2. 折叠文档资料，把图片素材放到紧贴其下方，再展开文档资料 -> 展开撑大后必须推开无重叠
        app.toggle_box(docs_id)
        self._drain_animations()
        dx, dy, dw, dh = app.panel_rects[docs_id]
        app._set_pos_px(img_id, dx, dy + dh + desktop.GAP, iw, ih)
        app.render_all()
        self._assert_all_panels_valid_and_disjoint(app)
        app.toggle_box(docs_id)
        self._drain_animations()
        self._assert_all_panels_valid_and_disjoint(app)

        # 3. 写入人为严重重叠的 desktop.json 后重新加载 -> 必须自动消解
        corrupt = {
            "version": 1,
            "positions": {
                key: [0.1, 0.1] for key in app.panel_rects
            },
        }
        (self.data_dir / "desktop.json").write_text(json.dumps(corrupt), encoding="utf-8")
        app._load_layout()
        app.render_all()
        self._assert_all_panels_valid_and_disjoint(app)

        # 4. 新建盒子 & relayout 均无重叠
        app.core.add_box("新建校验盒", "amber")
        app.render_all()
        self._assert_all_panels_valid_and_disjoint(app)
        app.relayout()
        self._assert_all_panels_valid_and_disjoint(app)

    def test_09_corner_snap_with_margin_and_no_corner_stacking(self):
        """需求 4：拖动靠近工作区四角自动吸附并保留明显空隙，且两个盒子不会叠在同一角。"""
        app = self.app
        boxes = {b["name"]: b for b in app.core.state["boxes"]}
        docs_id = boxes["文档资料"]["id"]
        img_id = boxes["图片素材"]["id"]

        # 将文档资料拖到靠近右下角（留少量偏移在吸附阈值内）
        x, y, w, h = app.panel_rects[docs_id]
        px, py = x + w * 0.35, y + 23
        target_x = app.W - desktop.MARGIN - w - 12
        target_y = app.H - desktop.MARGIN - h - 10
        app._on_press(self.ev(px, py))
        app._on_motion(self.ev(px + (target_x - x), py + (target_y - y)))
        app._on_release(self.ev(px + (target_x - x), py + (target_y - y)))
        self._drain_animations()

        nx, ny, nw, nh = app.panel_rects[docs_id]
        self.assertAlmostEqual(nx, app.W - desktop.MARGIN - nw, places=0)
        self.assertAlmostEqual(ny, app.H - desktop.MARGIN - nh, places=0)
        self.assertGreaterEqual(app.W - (nx + nw), desktop.MARGIN - 1)
        self.assertGreaterEqual(app.H - (ny + nh), desktop.MARGIN - 1)

        # 再把图片素材也拖到右下角 -> 绝不能和文档资料叠在一起
        ix, iy, iw, ih = app.panel_rects[img_id]
        ipx, ipy = ix + iw * 0.35, iy + 23
        target2_x = app.W - desktop.MARGIN - iw - 8
        target2_y = app.H - desktop.MARGIN - ih - 8
        app._on_press(self.ev(ipx, ipy))
        app._on_motion(self.ev(ipx + (target2_x - ix), ipy + (target2_y - iy)))
        app._on_release(self.ev(ipx + (target2_x - ix), ipy + (target2_y - iy)))
        self._drain_animations()

        self._assert_all_panels_valid_and_disjoint(app)
        nx2, ny2, nw2, nh2 = app.panel_rects[img_id]
        self.assertTrue(
            abs(nx2 - (app.W - desktop.MARGIN - nw2)) > 1 or abs(ny2 - (app.H - desktop.MARGIN - nh2)) > 1,
            "第二个盒子不应与第一个盒子叠在同一个右下角",
        )

    def test_10_orb_visibility_desktop_only_and_menu_guard(self):
        """需求 2：可拖动芒星仅在桌面显示，切换其他软件立即隐藏，打开菜单/模态框时不误隐。"""
        app = self.app
        fb = self.fake_win32
        orb_hwnd = app._orb_hwnd

        # 初始处于桌面（Progman 前台且无外部窗口遮挡）-> 显示
        fb.foreground_hwnd = fb.desktop_host
        self.assertTrue(app._sync_orb_visibility(force=True))
        self.assertTrue(fb.is_window_visible(orb_hwnd))

        # 切换到外部应用（如记事本）-> 立即隐藏
        notepad_hwnd = 7777
        fb.windows[notepad_hwnd] = WindowInfo(
            hwnd=notepad_hwnd,
            class_name="Notepad",
            title="记事本",
            pid=9999,
            rect=(100, 100, 1400, 900),
            visible=True,
        )
        fb.z_order.insert(0, notepad_hwnd)
        fb.foreground_hwnd = notepad_hwnd
        self.assertFalse(app._sync_orb_visibility())
        self.assertFalse(fb.is_window_visible(orb_hwnd))
        self.assertIn((orb_hwnd, SW_HIDE), fb.show_calls)

        # 菜单打开期间即使前台变化也绝不误隐
        app._menu_open = True
        app._orb_vis_ctrl.set_menu_open(True)
        self.assertTrue(app._sync_orb_visibility())
        self.assertTrue(fb.is_window_visible(orb_hwnd))
        app._menu_open = False
        app._orb_vis_ctrl.set_menu_open(False)

        # 模态对话框打开期间不误隐
        app._orb_vis_ctrl.set_modal_open(True)
        self.assertTrue(app._sync_orb_visibility())
        app._orb_vis_ctrl.set_modal_open(False)

        # 外部窗口最小化并切回桌面 -> 恢复显示（且使用不抢焦点的 SW_SHOWNOACTIVATE）
        fb.iconic_map[notepad_hwnd] = True
        fb.foreground_hwnd = fb.desktop_host
        self.assertTrue(app._sync_orb_visibility())
        self.assertTrue(fb.is_window_visible(orb_hwnd))
        self.assertIn((orb_hwnd, SW_SHOWNOACTIVATE), fb.show_calls)

    def test_11_show_desktop_overlay_recovery_and_clean_detach(self):
        """需求 3：模拟点击「显示桌面」后画布恢复可见并位于桌面宿主正上方，退出时干净解除绑定。"""
        app = self.app
        fb = self.fake_win32
        ov_hwnd = app._overlay_hwnd

        # 启动时已将画布 Owner 绑定到桌面宿主
        self.assertEqual(fb.owners.get(ov_hwnd), fb.desktop_host)

        # 模拟点击右下角「显示桌面」：桌面宿主抬升，画布被压在桌面宿主下方且被隐藏/最小化
        fb.visible_map[ov_hwnd] = False
        fb.iconic_map[ov_hwnd] = True
        fb.z_order = [fb.desktop_host, ov_hwnd]

        app._keep_bottom()

        # 画布应被不抢焦点地恢复显示，并放回桌面宿主正上方一层
        self.assertTrue(fb.is_window_visible(ov_hwnd))
        self.assertFalse(fb.is_iconic(ov_hwnd))
        self.assertIn((ov_hwnd, SW_SHOWNOACTIVATE), fb.show_calls)
        self.assertLess(fb.z_order.index(ov_hwnd), fb.z_order.index(fb.desktop_host))

        # 退出时干净解除 GWLP_HWNDPARENT 绑定
        app.quit_app()
        self.assertEqual(fb.owners.get(ov_hwnd), 0)

    def test_12_box_wallpaper_border_color_badges_and_motion_integration(self):
        """收纳盒壁纸渲染与坏图降级、4 种边框、自定义颜色保留独立编号徽章、动效开关全链路回归。"""
        from PIL import Image

        app = self.app
        boxes = {b["name"]: b for b in app.core.state["boxes"]}
        docs = boxes["文档资料"]
        img_box = boxes["图片素材"]
        docs_id = docs["id"]

        # 1. 收纳盒壁纸真实渲染 + 坏图优雅降级
        wp_img = self.base / "real_wp.png"
        Image.new("RGB", (120, 80), (150, 180, 165)).save(wp_img)
        cfg = default_settings()
        cfg["appearance"]["box_wallpaper"]["enabled"] = True
        cfg["appearance"]["box_wallpaper"]["image_path"] = str(wp_img)
        app.apply_settings(cfg, persist=False, notify=False)
        self.assertGreater(len(app.canvas.find_withtag("bx_wp_" + docs_id)), 0)

        cfg_bad = default_settings()
        cfg_bad["appearance"]["box_wallpaper"]["enabled"] = True
        cfg_bad["appearance"]["box_wallpaper"]["image_path"] = str(self.base / "missing_wp.png")
        app.apply_settings(cfg_bad, persist=False, notify=False)
        self.assertEqual(len(app.canvas.find_withtag("bx_wp_" + docs_id)), 0)

        # 2. 4 种边框样式 + 自定义粗细/颜色
        for style, expect_nonempty in (("solid", True), ("dashed", True), ("double", True), ("none", False)):
            cfg_b = default_settings()
            cfg_b["appearance"]["box_border"]["style"] = style
            cfg_b["appearance"]["box_border"]["width"] = 3
            cfg_b["appearance"]["box_border"]["color_mode"] = "custom"
            cfg_b["appearance"]["box_border"]["custom_color"] = "#8f4a2e"
            app.apply_settings(cfg_b, persist=False, notify=False)
            border_items = app.canvas.find_withtag("bx_border_" + docs_id)
            if expect_nonempty:
                self.assertGreater(len(border_items), 0, f"border style {style} should draw items")
            else:
                self.assertEqual(len(border_items), 0, "border style none should draw no border at rest")

        # 3. 自定义盒体颜色但必须保留各盒子独立编号徽章色
        cfg_c = default_settings()
        cfg_c["appearance"]["box_color"]["preset"] = "custom"
        cfg_c["appearance"]["box_color"]["card_bg"] = "#eef4f0"
        cfg_c["appearance"]["box_color"]["inbox_bg"] = "#e3ebe6"
        cfg_c["appearance"]["box_color"]["accent_color"] = "#3b6e5c"
        app.apply_settings(cfg_c, persist=False, notify=False)
        docs_spec = app._panel_specs[docs_id][4]
        img_spec = app._panel_specs[img_box["id"]][4]
        self.assertEqual(docs_spec.card_bg, "#eef4f0")
        self.assertEqual(docs_spec.badge_tone, COLORS[docs["color"]]["tone"])
        self.assertEqual(img_spec.badge_tone, COLORS[img_box["color"]]["tone"])
        self.assertNotEqual(docs_spec.badge_tone, img_spec.badge_tone)

        # 4. 液态玻璃模式渲染桌面收纳盒与待归位，并保留独立编号徽章色
        cfg_g = default_settings()
        cfg_g["appearance"]["box_color"]["preset"] = "liquid_glass"
        app.apply_settings(cfg_g, persist=False, notify=False)
        self.assertGreaterEqual(len(app.canvas.find_withtag("bx_glass_" + docs_id)), 1)
        self.assertGreaterEqual(len(app.canvas.find_withtag("bx_glass__inbox")), 1)
        docs_g_spec = app._panel_specs[docs_id][4]
        self.assertTrue(docs_g_spec.is_liquid_glass)
        self.assertEqual(docs_g_spec.badge_tone, COLORS[docs["color"]]["tone"])

        # 5. 动效开关与悬停反馈
        dx, dy, dw, dh = app.panel_rects[docs_id]
        app._on_cursor(self.ev(dx + dw / 2, dy + 20))
        self.assertEqual(app._motion_animator.hovered_key, docs_id)

        # 开启动效时折叠应启动异步动画，跑完后归零
        app.toggle_box(docs_id)
        self.assertTrue(app._motion_animator.is_animating(docs_id))
        self._drain_animations()
        self.assertFalse(app._motion_animator.is_animating(docs_id))

        # 关闭动效总开关后折叠立刻同步完成，不启动定时器
        cfg_m = default_settings()
        cfg_m["appearance"]["box_motion"]["enabled"] = False
        app.apply_settings(cfg_m, persist=False, notify=False)
        app.toggle_box(docs_id)
        self.assertFalse(app._motion_animator.is_animating(docs_id))
        app.quit_app()
        self.assertEqual(app._motion_animator.active_count, 0)

    def test_13_liquid_glass_box_drag_coalescing_and_smooth_release(self):
        """液态玻璃模式下高频拖动事件合并至极速通道、同步跟手且松手动画不反复重绘全屏。"""
        from unittest import mock

        app = self.app
        cfg = default_settings()
        cfg["appearance"]["box_color"]["preset"] = "liquid_glass"
        app.apply_settings(cfg, persist=False, notify=False)

        box = next(b for b in app.core.state["boxes"] if b["name"] == "图片素材")
        bid = box["id"]
        bx0, by0, _, _ = app.panel_rects[bid]
        px, py = bx0 + 60, by0 + 20

        # 拖向远端空白位置以便触发平滑滑动归位
        fast_calls = []
        full_calls = []
        render_all_calls = []

        orig_fast = app._glass_renderer.render_fast
        orig_full = app._glass_renderer.render
        orig_render_all = app.render_all

        def _spy_fast(*args, **kwargs):
            fast_calls.append(args[:2])
            return orig_fast(*args, **kwargs)

        def _spy_full(*args, **kwargs):
            full_calls.append(args[:2])
            return orig_full(*args, **kwargs)

        def _spy_render_all(*args, **kwargs):
            render_all_calls.append(True)
            return orig_render_all(*args, **kwargs)

        with (
            mock.patch.object(app._glass_renderer, "render_fast", side_effect=_spy_fast),
            mock.patch.object(app._glass_renderer, "render", side_effect=_spy_full),
            mock.patch.object(app, "render_all", side_effect=_spy_render_all),
        ):
            app._on_press(self.ev(px, py))
            for i in range(1, 31):
                mx = px + i * 5
                my = py + i * 3
                app._on_motion(self.ev(mx, my))
                self.assertAlmostEqual(app.panel_rects[bid][0], bx0 + i * 5, places=3)
                self.assertAlmostEqual(app.panel_rects[bid][1], by0 + i * 3, places=3)
            # 拖动期间禁止在主循环调用全精度 MESH 折射，且 _keep_bottom 自动礼让
            self.assertEqual(full_calls, [])
            self.assertEqual(render_all_calls, [])
            self.assertGreaterEqual(len(fast_calls), 1)
            self.assertLess(len(fast_calls), 30)

            keep_calls_before = len(self.fake_win32.set_pos_calls)
            app._keep_bottom()
            self.assertEqual(len(self.fake_win32.set_pos_calls), keep_calls_before)

            # 放到待归位正上方松手触发避让滑动：中间帧不再全量 render_all，结束时精绘 1 次
            ibx, iby, ibw, ibh = app.panel_rects["_inbox"]
            rel_x = px + (ibx - bx0)
            rel_y = py + (iby - by0)
            app._on_motion(self.ev(rel_x, rel_y))
            app._on_release(self.ev(rel_x, rel_y))
            while app._motion_animator.is_animating():
                self.root.update()
                time.sleep(0.01)
            self.root.update_idletasks()

            self.assertEqual(len(render_all_calls), 1)
            self.assertGreaterEqual(len(full_calls), 1)
            self.assertIsNone(app._drag_glass_photo)

    def test_14_focused_modal_anchor_zorder_and_alt_tab_sink(self):
        """收纳盒仅在桌面层面显示，任何情况下（含设置面板/子弹窗聚焦）都不覆盖其他应用或设置面板。"""
        app = self.app
        fb = self.fake_win32
        ov_hwnd = app._overlay_hwnd

        modal_win = tk.Toplevel(self.root)
        modal_win.withdraw()
        sub_win = tk.Toplevel(modal_win)
        sub_win.withdraw()
        try:
            modal_win.update_idletasks()
            sub_win.update_idletasks()
            modal_hwnd = desktop.win32_window_hwnd(modal_win, backend=fb)
            sub_hwnd = desktop.win32_window_hwnd(sub_win, backend=fb)
            modal_win.active_sub_popup = sub_win
            app._modal = modal_win
            modal_win.state = lambda: "normal"

            other_app = 8888
            fb.windows[other_app] = WindowInfo(
                hwnd=other_app,
                class_name="Chrome_WidgetWin_1",
                title="Browser",
                pid=7777,
                rect=(0, 0, 1400, 900),
                visible=True,
            )
            fb.z_order = [sub_hwnd, modal_hwnd, other_app, ov_hwnd, fb.desktop_host]

            # 1. 设置弹窗聚焦 -> 画布也严禁抬升覆盖 other_app，必须停留在 desktop_host 正上方
            fb.foreground_hwnd = modal_hwnd
            self.assertTrue(app._is_modal_focused())
            self.assertEqual(app._focused_modal_hwnd(), modal_hwnd)
            app._keep_bottom()
            self.assertEqual(fb.z_order.index(ov_hwnd), fb.z_order.index(fb.desktop_host) - 1)
            self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(other_app))
            self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(modal_hwnd))

            # 2. 外观子弹窗聚焦且假定画布意外错位到最上方 -> _keep_bottom 立即把它压回桌面层
            fb.foreground_hwnd = sub_hwnd
            fb.z_order = [ov_hwnd, sub_hwnd, modal_hwnd, other_app, fb.desktop_host]
            app._keep_bottom()
            self.assertEqual(fb.z_order.index(ov_hwnd), fb.z_order.index(fb.desktop_host) - 1)
            self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(other_app))
            self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(modal_hwnd))

            # 3. Alt+Tab 切到外部应用 -> 画布继续停留在桌面宿主正上方
            fb.foreground_hwnd = other_app
            app._keep_bottom()
            self.assertEqual(fb.z_order.index(ov_hwnd), fb.z_order.index(fb.desktop_host) - 1)
            self.assertGreater(fb.z_order.index(ov_hwnd), fb.z_order.index(other_app))
        finally:
            app._modal = None
            try:
                sub_win.destroy()
            except Exception:
                pass
            try:
                modal_win.destroy()
            except Exception:
                pass

    def test_15_clipboard_box_capture_click_copy_delete_clear_collapse_drag_and_hide(self):
        """需求 3：使用 MemoryClipboardBackend 测试桌面剪切板收纳盒完整生命周期。"""
        from clipboard_box import MemoryClipboardBackend

        app = self.app
        # win32_backend 注入模式下自动隔离真实剪贴板
        self.assertIsInstance(app.clipboard_monitor.backend, MemoryClipboardBackend)
        mem_cb = app.clipboard_monitor.backend

        clip_key = desktop.CLIPBOARD_BOX_KEY
        self.assertIn(clip_key, app.panel_rects)
        self.assertEqual(app.clipboard_history_count(), 0)

        # 空状态提示文案渲染在画布上
        empty_texts = [
            app.canvas.itemcget(i, "text")
            for i in app.canvas.find_withtag("bx_" + clip_key)
            if app.canvas.type(i) == "text"
        ]
        self.assertIn("复制文字或文件后自动收纳于此", empty_texts)

        # 1. 推入文本、链接与文件列表，触发轮询捕获并渲染
        mem_cb.push_text("第一段测试剪贴板文本")
        app._poll_clipboard()
        mem_cb.push_text("https://example.com/guiwei-docs")
        app._poll_clipboard()
        mem_cb.push_files([str(self.fake_desktop / "季度计划.docx")])
        app._poll_clipboard()

        self.assertEqual(app.clipboard_history_count(), 3)
        self._assert_all_panels_valid_and_disjoint(app)
        entries = app.clipboard_store.list_entries()
        self.assertEqual(len(app.clip_item_rects), 3)

        box_texts = [
            app.canvas.itemcget(i, "text")
            for i in app.canvas.find_withtag("bx_" + clip_key)
            if app.canvas.type(i) == "text"
        ]
        self.assertIn("3 条", box_texts)
        self.assertIn("文", box_texts)
        self.assertIn("链", box_texts)
        self.assertIn("档", box_texts)

        # 2. 左键单击历史条目回贴（不触发拖盒），递增使用次数并弹 toast
        target_entry = next(e for e in entries if e.kind == "text" and "第一段" in e.text)
        rx, ry, rw, rh = app.clip_item_rects[target_entry.id]
        cx, cy = rx + rw * 0.5, ry + rh * 0.5
        before_pos = tuple(app.pos[clip_key])
        app._on_press(self.ev(cx, cy))
        self.assertIsNone(app.box_candidate, "点击历史条目不应触发盒拖动候选")
        app._on_motion(self.ev(cx + 2, cy + 1))
        self.assertIsNone(app.moving_box)
        app._on_release(self.ev(cx + 2, cy + 1))

        self.assertEqual(tuple(app.pos[clip_key]), before_pos)
        self.assertGreaterEqual(len(mem_cb.written_entries), 1)
        self.assertEqual(mem_cb.written_entries[-1].id, target_entry.id)
        updated_entry = app.clipboard_store.get(target_entry.id)
        self.assertEqual(updated_entry.use_count, 1)
        self.assertIsNotNone(app._toast)
        app.hide_toast()

        # 3. 置顶与删除单条
        self.assertTrue(app.toggle_pin_clipboard_entry(target_entry.id, notify=False))
        self.assertTrue(app.clipboard_store.get(target_entry.id).pinned)
        pinned_texts = [
            app.canvas.itemcget(i, "text")
            for i in app.canvas.find_withtag("bx_" + clip_key)
            if app.canvas.type(i) == "text"
        ]
        self.assertIn("顶", pinned_texts)

        url_entry = next(e for e in entries if "example.com" in e.text)
        self.assertTrue(app.remove_clipboard_entry(url_entry.id, notify=False))
        self.assertEqual(app.clipboard_history_count(), 2)

        # 4. 拖动标题栏/留白可移动盒子并遵守防重叠
        bx, by, bw, bh = app.panel_rects[clip_key]
        drag_x, drag_y = bx + bw * 0.35, by + 23
        app._on_press(self.ev(drag_x, drag_y))
        self.assertIsNotNone(app.box_candidate)
        app._on_motion(self.ev(drag_x + 40, drag_y + 30))
        self.assertEqual(app.moving_box, clip_key)
        app._on_release(self.ev(drag_x + 40, drag_y + 30))
        self._drain_animations()
        self._assert_all_panels_valid_and_disjoint(app)

        # 5. 点击标题栏折叠/展开
        bx, by, bw, bh = app.panel_rects[clip_key]
        app._on_press(self.ev(bx + bw * 0.35, by + 23))
        app._on_release(self.ev(bx + bw * 0.35, by + 23))
        self._drain_animations()
        self.assertTrue(app.clipboard_collapsed)
        self.assertLess(app.panel_rects[clip_key][3], bh)
        self._assert_all_panels_valid_and_disjoint(app)

        app._on_press(self.ev(bx + bw * 0.35, by + 23))
        app._on_release(self.ev(bx + bw * 0.35, by + 23))
        self._drain_animations()
        self.assertFalse(app.clipboard_collapsed)
        self._assert_all_panels_valid_and_disjoint(app)

        # 6. 点击清空按钮（clip_clear）清空全部历史
        clear_items = app.canvas.find_withtag("clip_clear")
        self.assertGreater(len(clear_items), 0)
        x1, y1, x2, y2 = app.canvas.bbox("clip_clear")
        clx = (x1 + x2) / (2.0 * desktop.SCALE)
        cly = (y1 + y2) / (2.0 * desktop.SCALE)
        app._on_press(self.ev(clx, cly))
        app._on_release(self.ev(clx, cly))
        self.assertEqual(app.clipboard_history_count(), 0)

        # 7. 通过 apply_settings 隐藏与重新显示桌面剪切板盒，及关闭总开关暂停捕获
        cfg_hide = default_settings()
        cfg_hide["clipboard"]["desktop_box_enabled"] = False
        app.apply_settings(cfg_hide, persist=False, notify=False)
        self.assertNotIn(clip_key, app.panel_rects)
        self.assertEqual(app.canvas.find_withtag("bx_" + clip_key), ())

        cfg_show = default_settings()
        cfg_show["clipboard"]["desktop_box_enabled"] = True
        app.apply_settings(cfg_show, persist=False, notify=False)
        self.assertIn(clip_key, app.panel_rects)
        self._assert_all_panels_valid_and_disjoint(app)

        cfg_off = default_settings()
        cfg_off["clipboard"]["enabled"] = False
        app.apply_settings(cfg_off, persist=False, notify=False)
        self.assertNotIn(clip_key, app.panel_rects)
        mem_cb.push_text("关闭时不应被捕获")
        app._poll_clipboard()
        self.assertEqual(app.clipboard_history_count(), 0)

        app.quit_app()
        self.assertIsNone(app._clipboard_after)


if __name__ == "__main__":
    unittest.main(verbosity=2)
