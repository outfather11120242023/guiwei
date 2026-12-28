# -*- coding: utf-8 -*-
"""桌宠模块与设置页「桌宠」集成测试：仅使用独立临时目录，不弹窗、不修改真实桌面。"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tkinter as tk
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import Organizer  # noqa: E402
from desktop_pet import (  # noqa: E402
    GWLP_HWNDPARENT,
    HWND_BOTTOM,
    HWND_TOP,
    HWND_TOPMOST,
    KEY,
    PET_STYLE_META,
    PET_STYLE_ORDER,
    DesktopPet,
    get_pet_style_meta,
    plan_pet_zorder_insert_after,
    render_pet_frame_rgb,
    render_pet_frame_rgba,
)
from settings_store import default_settings  # noqa: E402
from starry_settings import StarrySettingsDialog  # noqa: E402
from tests.test_desktop_smoke import FakeWin32Backend, _seed_virtual_desktop  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_pet_test", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


class DesktopPetArtTests(unittest.TestCase):
    def test_01_four_styles_pixel_matrices_and_frame_rendering(self):
        self.assertEqual(PET_STYLE_ORDER, ("xiaolu", "cinnabar_cat", "ink_mochi", "paper_crane"))
        for style_key in PET_STYLE_ORDER:
            meta = get_pet_style_meta(style_key)
            self.assertEqual(meta["key"], style_key)
            art = meta["art"]
            self.assertEqual(len(art), 19, f"{style_key} 像素画应为 19 行")
            for idx, row in enumerate(art):
                self.assertEqual(len(row), 20, f"{style_key} 第 {idx} 行应为 20 列")

            for face in ("open", "closed", "happy"):
                for squash in (-1, 0, 1):
                    rgba = render_pet_frame_rgba(
                        style=style_key,
                        face=face,
                        squash=squash,
                        look=1,
                        mark=("heart" if face == "happy" else "z0"),
                        pixel_scale=2,
                    )
                    self.assertEqual(rgba.size, (48, 56))
                    self.assertEqual(rgba.mode, "RGBA")
                    rgb = render_pet_frame_rgb(
                        style=style_key,
                        face=face,
                        squash=squash,
                        look=-1,
                        mark="z1",
                        pixel_scale=1,
                    )
                    self.assertEqual(rgb.size, (24, 28))
                    self.assertEqual(rgb.getpixel((0, 0)), KEY)

        self.assertEqual(get_pet_style_meta("unknown_pet")["key"], "xiaolu")


class DesktopPetIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_ensure = desktop.DesktopApp._ensure_icons
        desktop.DesktopApp._ensure_icons = lambda self: None

    @classmethod
    def tearDownClass(cls):
        desktop.DesktopApp._ensure_icons = cls._orig_ensure

    def setUp(self):
        self.base = TMP / ("pet-" + uuid.uuid4().hex[:8])
        self.fake_desktop = self.base / "desktop"
        self.data_dir = self.base / "data"
        _seed_virtual_desktop(self.fake_desktop)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        org = Organizer(self.data_dir, str(self.fake_desktop))
        org.scan()
        org.save_state()

        self.fake_win32 = FakeWin32Backend()
        self._orig_starry_cls = desktop._get_starry_settings_dialog_cls

        class _HeadlessStarry(StarrySettingsDialog):
            def __init__(self, host_app, initial_section="appearance", **kwargs):
                kwargs["headless"] = True
                kwargs["prefer_gpu"] = False
                super().__init__(host_app, initial_section=initial_section, **kwargs)

        desktop._get_starry_settings_dialog_cls = lambda: _HeadlessStarry
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("1420x900+20+20")
        self.root.update_idletasks()
        orig_deiconify = tk.Tk.deiconify
        tk.Tk.deiconify = lambda me: None
        try:
            self.app = desktop.DesktopApp(
                self.root,
                {
                    "data_dir": str(self.data_dir),
                    "desktop": str(self.fake_desktop),
                    "no_hide_icons": True,
                    "win32_backend": self.fake_win32,
                },
            )
        finally:
            tk.Tk.deiconify = orig_deiconify
        try:
            self.app.floating_orb.withdraw()
        except Exception:
            pass
        self.root.update_idletasks()

    def tearDown(self):
        desktop._get_starry_settings_dialog_cls = self._orig_starry_cls
        try:
            if self.app._modal is not None:
                self.app._modal._close(trigger_morph=False)
        except Exception:
            pass
        try:
            self.app.quit_app()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        shutil.rmtree(self.base, ignore_errors=True)

    @staticmethod
    def _hit_box(dlg, hid: str):
        dlg.renderer.render_ui_overlays(100.0, content_alpha=1.0)
        for h, box, meta in dlg.renderer.hitboxes:
            if h == hid:
                return box, meta
        raise AssertionError(f"未找到控件热区: {hid}")

    def test_02_settings_ui_preview_quick_actions_and_apply_lifecycle(self):
        # 默认未启用桌宠
        self.assertIsNone(self.app.desktop_pet)

        self.app.open_settings_dialog("pet")
        dlg = self.app._modal
        self.assertIsInstance(dlg, StarrySettingsDialog)
        self.assertEqual(dlg.model.active_section, "pet")
        self.assertTrue(dlg.model.subbar_open)

        # 验证「伴侣形象」二级弧形栏 4 套形象热区全部存在
        dlg.renderer.render_ui_overlays(100.0, content_alpha=1.0)
        hit_ids = {hid for hid, _, _ in dlg.renderer.hitboxes}
        for style_k in PET_STYLE_ORDER:
            self.assertIn(f"sub:{style_k}", hit_ids)

        # 点击「朱砂灵猫」切换形象，同步更新草稿与选中态
        cbox, cmeta = self._hit_box(dlg, "sub:cinnabar_cat")
        dlg._on_click("sub:cinnabar_cat", cmeta, (cbox[0] + cbox[2]) * 0.5)
        self.assertEqual(dlg.model.data["pet"]["style"], "cinnabar_cat")
        self.assertEqual(dlg.model.active_sub_key, "cinnabar_cat")

        # 再次点击导航「桌宠」收起二级栏，再点可重新展开，切到其他页自动收起
        pbox, pmeta = self._hit_box(dlg, "nav:pet")
        dlg._on_click("nav:pet", pmeta, (pbox[0] + pbox[2]) * 0.5)
        self.assertFalse(dlg.model.subbar_open)
        dlg._on_click("nav:pet", pmeta, (pbox[0] + pbox[2]) * 0.5)
        self.assertTrue(dlg.model.subbar_open)
        gbox, gmeta = self._hit_box(dlg, "nav:audio")
        dlg._on_click("nav:audio", gmeta, (gbox[0] + gbox[2]) * 0.5)
        self.assertFalse(dlg.model.subbar_open)
        pbox2, pmeta2 = self._hit_box(dlg, "nav:pet")
        dlg._on_click("nav:pet", pmeta2, (pbox2[0] + pbox2[2]) * 0.5)
        self.assertTrue(dlg.model.subbar_open)

        # 验证星月夜桌宠页控件及「好感互动」
        for ctrl_id in ("t:pet.enabled", "t:pet.top", "t:pet.music", "t:pet.poke", "sl:pet.scale"):
            self._hit_box(dlg, ctrl_id)
        pk_box, pk_meta = self._hit_box(dlg, "t:pet.poke")
        dlg._on_click("t:pet.poke", pk_meta, (pk_box[0] + pk_box[2]) * 0.5)
        self.assertIn("眨了眨眼", dlg.model.status_text)

        # 切回小露 + 开启桌宠、调至 125% 缩放与左下角停靠并保存 -> 立即在 app 上激活
        xbox, xmeta = self._hit_box(dlg, "sub:xiaolu")
        dlg._on_click("sub:xiaolu", xmeta, (xbox[0] + xbox[2]) * 0.5)
        en_box, en_meta = self._hit_box(dlg, "t:pet.enabled")
        dlg._on_click("t:pet.enabled", en_meta, (en_box[0] + en_box[2]) * 0.5)
        sc_box, sc_meta = self._hit_box(dlg, "sl:pet.scale")
        ratio = (125 - sc_meta["ext"]["min"]) / float(sc_meta["ext"]["max"] - sc_meta["ext"]["min"])
        dlg._apply_slider_at(sc_meta["sx1"] + ratio * (sc_meta["sx2"] - sc_meta["sx1"]), sc_meta, render=False)
        dk_box, dk_meta = self._hit_box(dlg, "s:pet.dock:bottom_left")
        dlg._on_click("s:pet.dock:bottom_left", dk_meta, (dk_box[0] + dk_box[2]) * 0.5)
        self.assertTrue(dlg._save_all_settings())

        pet = self.app.desktop_pet
        self.assertIsInstance(pet, DesktopPet)
        self.assertIs(self.app.pet_plugin, pet)
        self.assertEqual(pet.style, "xiaolu")
        self.assertEqual(pet.scale_percent, 125)
        self.assertEqual(pet.dock_position, "bottom_left")
        self.assertIn(int(pet.hwnd), self.app._own_hwnds())

        # 验证停靠在左下角区间附近
        lo, hi = pet._walk_bounds()
        self.assertGreaterEqual(pet.x, lo - 1)
        self.assertLessEqual(pet.x, hi + 1)

        # 切换到墨玉团子 80% 缩小 -> 热更新大小与缓存
        old_w = pet.W
        cfg2 = default_settings()
        cfg2["pet"]["enabled"] = True
        cfg2["pet"]["style"] = "ink_mochi"
        cfg2["pet"]["scale_percent"] = 80
        cfg2["pet"]["dock_position"] = "bottom_right"
        self.app.apply_settings(cfg2, persist=True, notify=False)
        self.assertIs(self.app.desktop_pet, pet)
        self.assertEqual(pet.style, "ink_mochi")
        self.assertLess(pet.W, old_w)

        # 右键「关闭桌宠」等价路径 -> 持久关闭并销毁实例
        self.app.set_desktop_pet_field("enabled", False)
        self.assertIsNone(self.app.desktop_pet)
        self.assertFalse(self.app.settings_store.load()["pet"]["enabled"])

    def test_03_physics_surfaces_interaction_music_and_fullscreen(self):
        cfg = default_settings()
        cfg["pet"]["enabled"] = True
        cfg["pet"]["style"] = "paper_crane"
        cfg["pet"]["dock_position"] = "free"
        self.app.apply_settings(cfg, persist=False, notify=False)
        pet = self.app.desktop_pet
        self.assertIsNotNone(pet)

        # 找到任一足够低（y*s >= H*0.7）的收纳盒顶边，验证下落能着陆在其顶部
        box_surfs = pet.surfaces()[1:]
        if box_surfs:
            top_y, left_x, right_x = box_surfs[0]
            pet.x = (left_x + right_x) / 2.0
            pet.y = top_y - 18.0
            pet.vy = 200.0
            pet.state = "fall"
            for i in range(20):
                pet.step(100.0 + i * 0.05, 0.05, False)
                if pet.state != "fall":
                    break
            self.assertEqual(pet.state, "idle")
            self.assertAlmostEqual(pet.y, top_y, delta=1.5)

        # 互动开关：启用时单击跳起冒爱心，拖拽更新坐标；关闭时忽略
        pet.apply_settings({"interactive": True})
        pet.on_press(SimpleNamespace(x_root=pet.x, y_root=pet.y))
        pet.on_release(SimpleNamespace(x_root=pet.x, y_root=pet.y))
        self.assertEqual(pet.state, "fall")
        self.assertLess(pet.vy, 0.0)
        self.assertGreater(pet.happy, 0.0)

        start_x = pet.x
        pet.on_press(SimpleNamespace(x_root=start_x, y_root=pet.y))
        pet.on_drag(SimpleNamespace(x_root=start_x + 40.0, y_root=pet.y - 60.0))
        self.assertEqual(pet.state, "drag")
        self.assertGreater(pet.x, start_x + 20.0)
        pet.on_release(SimpleNamespace(x_root=start_x + 40.0, y_root=pet.y - 60.0))

        pet.reset_dock(jump=False)
        pet.apply_settings({"interactive": False})
        pet.state = "idle"
        pet.vy = 0.0
        pet.on_press(SimpleNamespace(x_root=pet.x, y_root=pet.y))
        self.assertIsNone(pet.press)
        pet.on_release(SimpleNamespace(x_root=pet.x, y_root=pet.y))
        self.assertEqual(pet.state, "idle")

        # 音乐联动开关测试
        self.app.ripple_plugin = SimpleNamespace(
            capture=SimpleNamespace(_thread=SimpleNamespace(is_alive=lambda: True), playing=True)
        )
        pet.apply_settings({"music_reactive": True})
        self.assertTrue(pet._is_music_playing())
        pet.state = "sleep"
        pet.step(200.0, 0.05, pet._is_music_playing())
        self.assertEqual(pet.state, "idle")
        face, _sq, _lk, _mk = pet.pose(200.0, True)
        self.assertEqual(face, "happy")

        pet.apply_settings({"music_reactive": False})
        self.assertFalse(pet._is_music_playing())

        # 全屏避让开关测试
        fs_pet = DesktopPet(self.app, cfg["pet"], fullscreen_provider=lambda: True)
        try:
            fs_pet.apply_settings({"hide_on_fullscreen": True})
            self.assertTrue(fs_pet.fullscreen())
            fs_pet.apply_settings({"hide_on_fullscreen": False})
            self.assertFalse(fs_pet.fullscreen())
        finally:
            fs_pet.close()

        # app 退出时应销毁桌宠
        self.app.quit_app()
        self.assertIsNone(self.app.desktop_pet)
        self.assertTrue(pet._closed)

    def test_04_desktop_layer_priority_zorder_and_owner_lifecycle(self):
        # 1. 默认配置必须是「仅桌面层显示」（always_on_top=False）
        cfg = default_settings()
        self.assertFalse(cfg["pet"]["always_on_top"])

        # 2. 纯规划函数验证：外部窗口在收纳盒之上时，插在外部窗口之下、收纳盒正上方
        need, target = plan_pet_zorder_insert_after(500, 200, [888, 200, 9001])
        self.assertTrue(need)
        self.assertEqual(target, 888)

        # 已经位于收纳盒正上方一层时不重复调整
        need2, target2 = plan_pet_zorder_insert_after(500, 200, [888, 500, 200, 9001])
        self.assertFalse(need2)
        self.assertIsNone(target2)

        # 纯桌面无外部窗口遮挡时返回 HWND_TOP，无 overlay_hwnd 返回 HWND_BOTTOM
        self.assertEqual(plan_pet_zorder_insert_after(500, 200, [200, 9001]), (True, HWND_TOP))
        self.assertEqual(plan_pet_zorder_insert_after(500, 0, [9001]), (True, HWND_BOTTOM))

        # 3. 完整集成：通过 FakeWin32Backend 验证绑定 desktop_host 与非置顶 Z 序锚定
        cfg["pet"]["enabled"] = True
        self.app.apply_settings(cfg, persist=False, notify=False)
        pet = self.app.desktop_pet
        self.assertIsNotNone(pet)
        self.assertFalse(pet.always_on_top)
        self.assertEqual(self.fake_win32.owners.get(int(pet.hwnd)), self.fake_win32.desktop_host)
        self.assertIn("桌面层运行中", pet.get_status_text())

        # 模拟外部软件位于收纳盒上方：sync_desktop_layer 必须让桌宠处于外部软件下方、收纳盒上方
        ext_hwnd = 77777
        ov_hwnd = int(self.app._overlay_hwnd)
        self.fake_win32.z_order = [ext_hwnd, ov_hwnd, self.fake_win32.desktop_host]
        res = pet.sync_desktop_layer(overlay_hwnd=ov_hwnd, desktop_host=self.fake_win32.desktop_host)
        self.assertEqual(res["mode"], "desktop_layer")
        self.assertLess(self.fake_win32.z_order.index(ext_hwnd), self.fake_win32.z_order.index(int(pet.hwnd)))
        self.assertLess(self.fake_win32.z_order.index(int(pet.hwnd)), self.fake_win32.z_order.index(ov_hwnd))

        # 稳态验证：桌宠已紧贴收纳盒正上方时再次同步，不应产生多余的 HWND_NOTOPMOST 或 SetWindowPos 调用
        calls_before = len(self.fake_win32.set_pos_calls)
        res_steady = pet.sync_desktop_layer(overlay_hwnd=ov_hwnd, desktop_host=self.fake_win32.desktop_host)
        self.assertEqual(res_steady["mode"], "desktop_layer")
        self.assertIsNone(res_steady["insert_after"])
        self.assertEqual(len(self.fake_win32.set_pos_calls), calls_before)

        # 真实 Win32（_zorder_backend=None）二步定位与稳态短路测试
        pet_id = int(pet.hwnd)
        fake_pos_calls: list[tuple[int, int]] = []

        class _FakeUser32:
            prev_map = {ov_hwnd: 99999}
            exstyle = 0

            def GetWindowLongPtrW(self, hwnd, idx):
                return self.exstyle

            def SetWindowLongPtrW(self, hwnd, idx, val):
                return 0

            def IsIconic(self, hwnd):
                return 0

            def IsWindowVisible(self, hwnd):
                return 1

            def ShowWindow(self, hwnd, cmd):
                return 1

            def GetWindow(self, hwnd, cmd):
                val = hwnd.value if hasattr(hwnd, "value") else hwnd
                return self.prev_map.get(int(val or 0), 0)

            def SetWindowPos(self, hwnd, insert_after, x, y, cx, cy, flags):
                h = hwnd.value if hasattr(hwnd, "value") else hwnd
                ia = insert_after.value if hasattr(insert_after, "value") else insert_after
                fake_pos_calls.append((int(h or 0), 0 if ia is None else int(ia)))
                return 1

        orig_backend = pet._zorder_backend
        orig_user32 = pet.user32
        orig_attrs = pet.win.attributes
        attr_calls: list[tuple[Any, ...]] = []
        fake_u32 = _FakeUser32()
        pet._zorder_backend = None
        pet.user32 = fake_u32
        pet._need_notopmost_reset = False
        pet.win.attributes = lambda *a: attr_calls.append(a)
        try:
            # 非稳态：先沉到 ov 下方，再把 ov 放到 pet 下方
            res_w32 = pet.sync_desktop_layer(overlay_hwnd=ov_hwnd, desktop_host=self.fake_win32.desktop_host)
            self.assertEqual(res_w32["insert_after"], ov_hwnd)
            self.assertEqual(fake_pos_calls, [(pet_id, ov_hwnd), (ov_hwnd, pet_id)])
            self.assertEqual(attr_calls, [])

            # 稳态（GetWindow(ov, GW_HWNDPREV) == pet_id）：直接短路跳过
            fake_u32.prev_map[ov_hwnd] = pet_id
            fake_pos_calls.clear()
            res_w32_steady = pet.sync_desktop_layer(overlay_hwnd=ov_hwnd, desktop_host=self.fake_win32.desktop_host)
            self.assertIsNone(res_w32_steady["insert_after"])
            self.assertEqual(fake_pos_calls, [])
            self.assertEqual(attr_calls, [])
        finally:
            pet._zorder_backend = orig_backend
            pet.user32 = orig_user32
            pet.win.attributes = orig_attrs

        # 切换到「置顶于应用上方」-> 解绑 Owner 并进入 HWND_TOPMOST
        cfg["pet"]["always_on_top"] = True
        self.app.apply_settings(cfg, persist=False, notify=False)
        self.assertTrue(pet.always_on_top)
        self.assertEqual(self.fake_win32.owners.get(int(pet.hwnd), 0), 0)
        self.assertIn("置顶运行中", pet.get_status_text())
        self.assertEqual(self.fake_win32.set_pos_calls[-1][1], HWND_TOPMOST)

        # 切回桌面层并关闭 -> 干净解绑 GWLP_HWNDPARENT
        cfg["pet"]["always_on_top"] = False
        self.app.apply_settings(cfg, persist=False, notify=False)
        self.assertEqual(self.fake_win32.owners.get(int(pet.hwnd)), self.fake_win32.desktop_host)
        pet.close()
        self.assertEqual(self.fake_win32.owners.get(int(pet.hwnd), 0), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
