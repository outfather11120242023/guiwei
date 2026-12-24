"""无干扰界面逻辑测试：在隐藏的 Tk 根窗口中加载 GuiweiApp，并直接触发事件处理器。"""

import hashlib
import importlib.util
import shutil
import sys
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

import tkinter as tk

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import core  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_app", str(ROOT / "app.pyw"))
appmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(appmod)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


def tag_for(item_id: str) -> str:
    return "it_" + hashlib.md5(item_id.encode("utf-8")).hexdigest()[:12]


class UISmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # UI 弹窗在测试中保持隐藏，不抢用户当前窗口。
        appmod._BaseDialog.reveal = lambda self: self.withdraw()

    def setUp(self):
        self.base = TMP / ("ui-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1420x900+40+40")
        self.root.update_idletasks()
        self.app = appmod.GuiweiApp(self.root, {
            "data_dir": str(self.base / "data"), "desktop": None, "no_icons": True, "allow_multiple": True,
        })
        self.root.update_idletasks()
        self.assertEqual((self.app.W, self.app.H), (1420, 900))

    def tearDown(self):
        try:
            self.app._closing = True
            self.root.destroy()
        except Exception:
            pass
        shutil.rmtree(self.base, ignore_errors=True)

    def canvas_texts(self, canvas):
        out = []
        for item in canvas.find_all():
            if canvas.type(item) == "text":
                out.append(canvas.itemcget(item, "text"))
        return out

    def event(self, canvas, x, y, x_root=None, y_root=None):
        return SimpleNamespace(widget=canvas, x=x, y=y,
                               x_root=(self.root.winfo_rootx() + x) if x_root is None else x_root,
                               y_root=(self.root.winfo_rooty() + y) if y_root is None else y_root)

    # ---------- 基础渲染 / 搜索 ----------

    def test_01_initial_render(self):
        self.assertGreater(len(self.app.core.items), 10)
        self.assertGreater(len(self.app.tag_to_item), 0)
        self.assertLessEqual(len(self.app.tag_to_item), len(self.app.core.items))
        self.assertGreater(self.app.inbox_scroll_max, 0)
        self.assertTrue(self.app.inbox_scroll == 0)
        self.assertIn("待归位", " ".join(self.canvas_texts(self.app.inbox_panel)))
        # 引导卡应该在 board 上，且带两个按钮标签
        self.assertTrue(self.app.board.find_withtag("btn_onboard_org"))
        self.assertTrue(self.app.board.find_withtag("btn_onboard_create"))
        # 主画布上的静态按钮标签
        self.assertTrue(self.app.main.find_withtag("btn_new"))
        self.assertTrue(self.app.main.find_withtag("btn_help"))
        # 可通行的中文字体
        self.assertIn(self.app.family["serif"], ("STZhongsong", "华文中宋"))

    def test_02_search_filters_and_clears(self):
        self.app.search_var.set("微信")
        self.root.update_idletasks()
        self.assertEqual(self.app.query, "微信")
        displayed = list(self.app.tag_to_item.values())
        self.assertTrue(displayed)
        self.assertLess(len(displayed), len(self.app.core.items))
        for item_id in displayed:
            it = self.app.core.by_id[item_id]
            self.assertIn("微信", it.name + it.title + it.type_label + it.ext)
        self.assertIn("找到 2 项", " ".join(self.canvas_texts(self.app.right_panel)))
        self.app.clear_search()
        self.root.update_idletasks()
        self.assertEqual(self.app.query, "")
        self.assertIn("按住卡片，拖进右侧的收纳盒。", " ".join(self.canvas_texts(self.app.inbox_panel)))
        self.app.search_var.set("zzzz不存在")
        self.root.update_idletasks()
        self.assertTrue(self.app.board.find_withtag("btn_clear_search"))
        self.app.clear_search()

    # ---------- 弹窗 ----------

    def test_03_new_box_dialog_validation_and_create(self):
        self.app.open_box_dialog(None)
        dlg = self.app._modal
        self.assertIsInstance(dlg, appmod.BoxDialog)
        self.assertEqual(dlg.selected_color, core.COLOR_KEYS[0])
        # 空名字被拒绝，弹窗不关闭
        dlg.submit()
        self.assertEqual(dlg.error, "名字不能是空的。")
        self.assertIs(self.app._modal, dlg)
        dlg.name_var.set("常用测试")
        dlg.selected_color = "sage"
        dlg.submit()
        self.assertIsNone(self.app._modal)
        box = self.app.core.state["boxes"][0]
        self.assertEqual((box["name"], box["color"]), ("常用测试", "sage"))
        # 重名拒绝
        self.app.open_box_dialog(None)
        dlg2 = self.app._modal
        dlg2.name_var.set("常用测试")
        dlg2.submit()
        self.assertEqual(dlg2.error, "已经有同名的收纳盒了。")
        dlg2.close()
        self.assertEqual(len(self.app.core.state["boxes"]), 1)

    def test_04_edit_color_and_delete_with_undo(self):
        box = self.app.core.add_box("临时", "sage")
        self.app.render_all()
        self.app.open_box_dialog(self.app.core.state["boxes"][0])
        dlg = self.app._modal
        dlg.name_var.set("常用软件")
        dlg.selected_color = "indigo"
        dlg.submit()
        self.assertEqual(self.app.core.state["boxes"][0]["name"], "常用软件")
        self.assertEqual(self.app.core.state["boxes"][0]["color"], "indigo")
        dlg = None
        self.app.open_box_dialog(self.app.core.state["boxes"][0])
        dlg = self.app._modal
        old = appmod.messagebox.askokcancel
        appmod.messagebox.askokcancel = lambda *a, **k: True
        try:
            dlg.ask_delete()
        finally:
            appmod.messagebox.askokcancel = old
        self.assertEqual(self.app.core.state["boxes"], [])
        self.assertIsNotNone(self.app._toast_token)
        self.app.undo_current(self.app._toast_token)
        self.assertEqual(len(self.app.core.state["boxes"]), 1)

    def test_05_organize_dialog_toggle_confirm_and_undo(self):
        total = len(self.app.core.items)
        self.app.open_organize_dialog()
        dlg = self.app._modal
        self.assertIsInstance(dlg, appmod.OrganizeDialog)
        self.assertEqual(dlg.selected, {"apps", "docs", "images", "folders"})
        # 点击第一组的行切换
        c = dlg.canvas
        first_ids = c.find_withtag("ogr:apps")
        bbox = c.bbox(first_ids[0])
        ev = SimpleNamespace(x=(bbox[0] + bbox[2]) // 2, y=(bbox[1] + bbox[3]) // 2)
        dlg._click(ev)
        self.assertNotIn("apps", dlg.selected)
        dlg._click(ev)
        self.assertIn("apps", dlg.selected)
        dlg.confirm()
        self.assertIsNone(self.app._modal)
        boxes = self.app.core.state["boxes"]
        self.assertEqual(len(boxes), 4)
        self.assertEqual(sum(len(b["items"]) for b in boxes), total)
        self.assertIn("已按类型归位", " ".join(self.canvas_texts(self.app.toast)))
        token = self.app._toast_token
        self.assertIsNotNone(token)
        self.app.undo_current(token)
        self.assertEqual(self.app.core.state["boxes"], [])
        self.assertIn("已撤销上一步", " ".join(self.canvas_texts(self.app.toast)))

    def test_06_help_dialog_draws(self):
        self.app.open_help()
        dlg = self.app._modal
        self.assertIsInstance(dlg, appmod.HelpDialog)
        self.assertIn("桌面收纳盒，这样用。", " ".join(self.canvas_texts(dlg.canvas)))
        dlg.close()
        self.assertIsNone(self.app._modal)

    # ---------- 拖拽 / 双击 / 折叠 ----------

    def _organize_all(self):
        summary = self.app.core.organize(None)
        self.assertIsNotNone(summary)
        self.app.core.last_undo = None
        self.app.render_all()
        self.root.update_idletasks()
        boxes = {b["name"]: b for b in self.app.core.state["boxes"]}
        return boxes

    def _press_tile(self, canvas, item_id):
        tag = tag_for(item_id)
        ids = canvas.find_withtag(tag)
        self.assertTrue(ids, f"no canvas items for {item_id}")
        bbox = canvas.bbox(ids[0])
        x, y = (bbox[0] + bbox[2]) // 2, (bbox[1] + bbox[3]) // 2
        self.app._on_press(self.event(canvas, x, y))
        return x, y

    def test_07_real_drag_between_boxes_and_undo(self):
        boxes = self._organize_all()
        docs, images = boxes["文档资料"], boxes["文件夹"]
        folders_before = len(images["items"])
        item = self.app.core.by_id[docs["items"][0]]
        self.app._on_press(self.event(self.app.board, *self._tile_center(self.app.board, item.id)))
        self.assertIsNotNone(self.app.drag_candidate)
        # 隐藏新出现的拖拽幽灵窗口，避免测试时抢镜头。
        real_toplevel = tk.Toplevel
        class HiddenToplevel(real_toplevel):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.withdraw()
        appmod.tk.Toplevel = HiddenToplevel
        try:
            rect = self.app._box_hit_root[images["id"]]
            tx = self.root.winfo_rootx() + (rect[0] + rect[2]) // 2
            ty = self.root.winfo_rooty() + (rect[1] + rect[3]) // 2
            self.app._on_motion(self.event(self.app.board, 0, 0, x_root=tx, y_root=ty))
            self.assertEqual(self.app.drag_item, item.id)
            self.assertEqual(self.app.drop_target, images["id"])
            self.app._on_release(self.event(self.app.board, 0, 0, x_root=tx, y_root=ty))
        finally:
            appmod.tk.Toplevel = real_toplevel
        self.assertEqual(self.app.core.owner_of(item.id), images["id"])
        self.assertGreater(len(self.app.core.state["boxes"][3]["items"]), folders_before)
        self.assertIsNotNone(self.app._toast_token)
        self.assertIn("放进「文件夹」", " ".join(self.canvas_texts(self.app.toast)))
        self.app.undo_current(self.app._toast_token)
        self.assertEqual(self.app.core.owner_of(item.id), docs["id"])
        self.assertEqual(len(self.app.core.assigned_ids()), len(self.app.core.items))

    def _tile_center(self, canvas, item_id):
        ids = canvas.find_withtag(tag_for(item_id))
        bbox = canvas.bbox(ids[0])
        return (bbox[0] + bbox[2]) // 2, (bbox[1] + bbox[3]) // 2

    def test_08_drag_to_inbox_then_back(self):
        boxes = self._organize_all()
        images = boxes["文档资料"]
        item = self.app.core.by_id[images["items"][0]]
        x, y = self._tile_center(self.app.board, item.id)
        self.app._on_press(self.event(self.app.board, x, y))
        self.root.update_idletasks()
        real_toplevel = tk.Toplevel
        class HiddenToplevel(real_toplevel):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.withdraw()
        appmod.tk.Toplevel = HiddenToplevel
        try:
            L = self.app.layout
            tx = self.root.winfo_rootx() + L["inbox_x"] + L["inbox_w"] // 2
            ty = self.root.winfo_rooty() + L["inbox_y"] + L["inbox_h"] // 2
            self.app._on_motion(self.event(self.app.board, 0, 0, x_root=tx, y_root=ty))
            self.assertEqual(self.app.drop_target, "inbox")
            self.app._on_release(self.event(self.app.board, 0, 0, x_root=tx, y_root=ty))
        finally:
            appmod.tk.Toplevel = real_toplevel
        self.assertIsNone(self.app.core.owner_of(item.id))
        self.assertIn("移回待归位", " ".join(self.canvas_texts(self.app.toast)))
        self.app.undo_current(self.app._toast_token)
        self.assertEqual(self.app.core.owner_of(item.id), images["id"])

    def test_09_double_click_opens_without_actual_launch(self):
        boxes = self._organize_all()
        item = self.app.core.by_id[boxes["文档资料"]["items"][0]]
        opened = []
        self.app.open_item = opened.append
        x, y = self._tile_center(self.app.board, item.id)
        e = self.event(self.app.board, x, y)
        self.app._on_press(e)
        self.app._on_release(e)
        self.app._on_press(e)
        self.assertEqual(opened, [item.id])
        self.app._on_release(e)

    def test_10_collapse_and_fold_all(self):
        boxes = self._organize_all()
        apps = boxes["应用与快捷方式"]
        self.app.toggle_box(apps["id"])
        self.assertTrue(self.app.core.state["boxes"][0]["collapsed"])
        self.assertFalse(self.app.board.find_withtag(tag_for(self.app.core.by_id[apps["items"][0]].id)))
        self.app.toggle_fold_all()
        self.assertTrue(all(b["collapsed"] for b in self.app.core.state["boxes"]))
        self.app.toggle_fold_all()
        self.assertFalse(any(b["collapsed"] for b in self.app.core.state["boxes"]))

    def test_11_open_context_menu_does_not_throw(self):
        boxes = self._organize_all()
        item = self.app.core.by_id[boxes["文档资料"]["items"][0]]
        x, y = self._tile_center(self.app.board, item.id)
        # tk_popup enters a nested grab loop; replace it with a recorder in this test.
        real_menu = tk.Menu
        captured = {}
        class FakeMenu(real_menu):
            def tk_popup(self, *a, **k):
                captured["popup"] = a
        appmod.tk.Menu = FakeMenu
        try:
            self.app._on_context(self.event(self.app.board, x, y))
        finally:
            appmod.tk.Menu = real_menu
        self.assertIn("popup", captured)
        self.assertIsNotNone(getattr(self.app, "_context_menu", None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
