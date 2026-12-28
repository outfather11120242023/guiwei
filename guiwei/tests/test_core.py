"""核心逻辑测试：用临时桌面目录验证扫描、归盒、撤销与持久化。"""

import sys
import shutil
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import Organizer, OrganizerError  # noqa: E402
TMP_ROOT = ROOT / "tests" / "_tmp"
TMP_ROOT.mkdir(parents=True, exist_ok=True)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.base = TMP_ROOT / ("core-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True)
        base = self.base
        self.desktop = base / "desktop"
        self.data = base / "data"
        self.desktop.mkdir()
        for name in ["文档.txt", "照片.png", "安装包.zip", "应用.lnk", "说明.pdf", "一个文件夹"]:
            p = self.desktop / name
            if name == "一个文件夹":
                p.mkdir()
            else:
                p.write_bytes(b"sample-" + name.encode("utf-8"))
        (self.desktop / "desktop.ini").write_text("skip", encoding="utf-8")
        (self.desktop / ".hidden").write_text("skip", encoding="utf-8")
        self.org = Organizer(self.data, str(self.desktop))
        self.assertTrue(self.org.scan())

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def by_title(self, title):
        return next(i for i in self.org.items if i.title == title)

    def test_scan_classifies_and_skips_system_files(self):
        self.assertEqual(len(self.org.items), 6)
        kinds = {i.title: i.kind for i in self.org.items}
        self.assertEqual(kinds["文档"], "doc")
        self.assertEqual(kinds["照片"], "image")
        self.assertEqual(kinds["安装包"], "archive")
        self.assertEqual(kinds["应用"], "shortcut")
        self.assertEqual(kinds["说明"], "doc")
        self.assertEqual(kinds["一个文件夹"], "folder")
        self.assertFalse(self.org.scan())
        self.assertEqual(self.org.assigned_count(), 0)

    def test_box_create_edit_and_validation(self):
        box = self.org.add_box("  常用  ", "sage")
        self.assertEqual(box["name"], "常用")
        self.assertEqual(box["color"], "sage")
        with self.assertRaises(OrganizerError):
            self.org.add_box("常用", "coral")
        with self.assertRaises(OrganizerError):
            self.org.add_box("   ", "coral")
        with self.assertRaises(OrganizerError):
            self.org.add_box("一" * 19, "coral")
        with self.assertRaises(OrganizerError):
            self.org.add_box("另一个", "not-a-color")
        self.assertTrue(self.org.update_box(box["id"], name="常用软件", color="indigo"))
        self.assertEqual(self.org.state["boxes"][0]["name"], "常用软件")
        self.assertEqual(self.org.state["boxes"][0]["color"], "indigo")
        with self.assertRaises(OrganizerError):
            self.org.add_box("常用软件", "coral")
        self.assertFalse(self.org.update_box(box["id"], collapsed=False))
        self.assertTrue(self.org.update_box(box["id"], collapsed=True))

    def test_move_and_undo(self):
        box = self.org.add_box("常用", "sage")
        item = self.by_title("文档")
        token = self.org.move_item(item.id, box["id"])
        self.assertIsNotNone(token)
        self.assertEqual(self.org.owner_of(item.id), box["id"])
        self.assertEqual(self.org.assigned_count(), 1)
        self.assertIsNone(self.org.move_item(item.id, box["id"]))
        self.org.undo(token)
        self.assertIsNone(self.org.owner_of(item.id))
        with self.assertRaises(OrganizerError):
            self.org.undo(token)
        token2 = self.org.move_item(item.id, box["id"])
        self.org.undo(token2)
        self.assertIsNone(self.org.owner_of(item.id))

    def test_collapse_keeps_undo_but_rename_clears_it(self):
        box = self.org.add_box("常用", "sage")
        item = self.by_title("照片")
        token = self.org.move_item(item.id, box["id"])
        self.org.update_box(box["id"], collapsed=True)
        self.org.undo(token)
        self.assertIsNone(self.org.owner_of(item.id))
        token = self.org.move_item(item.id, box["id"])
        self.org.update_box(box["id"], color="plum")
        with self.assertRaises(OrganizerError):
            self.org.undo(token)
        self.assertEqual(self.org.owner_of(item.id), box["id"])

    def test_organize_preview_and_partial(self):
        preview = self.org.organize_preview()
        self.assertEqual(preview["total"], 6)
        names = [g["name"] for g in preview["groups"]]
        self.assertEqual(names, ["应用与快捷方式", "文档资料", "图片素材", "压缩包", "文件夹"])
        groups = {g["key"]: g for g in preview["groups"]}
        summary = self.org.organize(["docs"])
        self.assertEqual(summary["total"], groups["docs"]["count"])
        self.assertEqual(summary["created"], 1)
        self.assertEqual(self.org.owner_of(self.by_title("文档").id), summary and
                         next(b["id"] for b in self.org.state["boxes"] if b["name"] == "文档资料"))
        token = self.org.last_undo["token"]
        self.org.undo(token)
        self.assertEqual(self.org.state["boxes"], [])
        summary = self.org.organize(None)
        self.assertEqual(summary["total"], 6)
        self.assertEqual(len(self.org.state["boxes"]), 5)
        self.assertEqual(self.org.organize_preview()["total"], 0)
        self.assertIsNone(self.org.organize(None))
        # 再次按类型归位应复用已有的同名盒子
        token = self.org.last_undo["token"]
        self.org.undo(token)
        again = self.org.organize(None)
        self.assertEqual(again["created"], 5)
        self.assertEqual(len(self.org.state["boxes"]), 5)

    def test_delete_box_and_undo(self):
        summary = self.org.organize(["images", "folders"])
        self.assertEqual(summary["total"], 2)
        box = next(b for b in self.org.state["boxes"] if b["name"] == "图片素材")
        token = self.org.delete_box(box["id"])
        self.assertFalse(any(b["id"] == box["id"] for b in self.org.state["boxes"]))
        self.assertIsNone(self.org.owner_of(self.by_title("照片").id))
        self.org.undo(token)
        self.assertTrue(any(b["id"] == box["id"] for b in self.org.state["boxes"]))
        self.assertEqual(self.org.owner_of(self.by_title("照片").id), box["id"])

    def test_scan_reconciles_and_adds_new_item(self):
        box = self.org.add_box("常用", "sage")
        self.org.move_item(self.by_title("文档").id, box["id"])
        (self.desktop / "新文件.txt").write_text("new", encoding="utf-8")
        self.assertTrue(self.org.scan())
        self.assertIsNotNone(self.by_title("新文件"))
        self.assertIsNone(self.org.owner_of(self.by_title("新文件").id))
        (self.desktop / "文档.txt").unlink()
        self.assertTrue(self.org.scan())
        self.assertEqual(self.org.state["boxes"][0]["items"], [])
        self.assertEqual(len(self.org.items), 6)

    def test_persistence(self):
        box = self.org.add_box("游戏", "plum")
        item = self.by_title("应用")
        self.org.move_item(item.id, box["id"])
        self.org.update_box(box["id"], collapsed=True)
        other = Organizer(self.data, str(self.desktop))
        other.scan()
        self.assertFalse(other.scan())
        self.assertEqual(len(other.state["boxes"]), 1)
        self.assertEqual(other.state["boxes"][0]["name"], "游戏")
        self.assertTrue(other.state["boxes"][0]["collapsed"])
        self.assertEqual(other.owner_of(item.id), box["id"])

    def test_icon_keys_are_stable_and_change_with_file(self):
        item = self.by_title("文档")
        self.assertEqual(len(item.icon_key), 16)
        self.org.scan()
        self.assertEqual(self.by_title("文档").icon_key, item.icon_key)
        time.sleep(0.01)
        (self.desktop / "文档.txt").write_text("changed", encoding="utf-8")
        self.assertTrue(self.org.scan())
        self.assertNotEqual(self.by_title("文档").icon_key, item.icon_key)

    def test_free_desktop_positions_persist_and_undo(self):
        box = self.org.add_box("常用", "sage")
        item = self.by_title("文档")
        token = self.org.float_item(item.id, 0.52, 0.61)
        self.assertEqual(self.org.owner_of(item.id), None)
        self.assertEqual(self.org.state["free"][item.id], [0.52, 0.61])
        self.assertEqual(self.org.assigned_count(), 1)
        self.assertFalse(any(item.id in b["items"] for b in self.org.state["boxes"]))
        self.assertEqual(self.org.organize_preview()["total"], 5)
        loaded = Organizer(self.data, str(self.desktop))
        loaded.scan()
        self.assertEqual(loaded.state["free"][item.id], [0.52, 0.61])
        token2 = loaded.move_item(item.id, box["id"])
        self.assertNotIn(item.id, loaded.state["free"])
        self.assertEqual(loaded.owner_of(item.id), box["id"])
        loaded.undo(token2)
        self.assertEqual(loaded.state["free"][item.id], [0.52, 0.61])
        self.assertEqual(loaded.owner_of(item.id), None)
        token3 = loaded.float_item(item.id, 0.1, 0.2)
        loaded.undo(token3)
        self.assertEqual(loaded.state["free"][item.id], [0.52, 0.61])
        token4 = loaded.float_item(item.id, 0.3, 0.4)
        token5 = loaded.move_item(item.id, None)
        self.assertNotIn(item.id, loaded.state["free"])
        loaded.undo(token5)
        self.assertIn(item.id, loaded.state["free"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
