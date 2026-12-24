# -*- coding: utf-8 -*-
"""开机自启与桌面启动加固单元测试：全程使用内存注册表后端，绝不污染真实系统注册表。"""

import ctypes
import importlib.util
import shutil
import sys
import tkinter as tk
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from appearance_popups import BaseAppearancePopup  # noqa: E402
from core import Organizer  # noqa: E402
from settings_dialog import SettingsDialog  # noqa: E402
from startup_manager import (  # noqa: E402
    APPROVED_ENABLED_BYTES,
    APPROVED_KEY_PATH,
    DEFAULT_VALUE_NAME,
    REG_BINARY,
    REG_SZ,
    RUN_KEY_PATH,
    STARTUP_FLAG,
    MemoryRegistryBackend,
    StartupManager,
    build_startup_command,
    is_approved_disabled,
    split_windows_command,
)
from tests.test_desktop_smoke import FakeWin32Backend, _seed_virtual_desktop  # noqa: E402

spec = importlib.util.spec_from_file_location("guiwei_desktop_startup_test", str(ROOT / "desktop.pyw"))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


class StartupManagerTests(unittest.TestCase):
    def setUp(self):
        # 使用包含空格和中文全角感叹号的真实风格路径
        self.app_dir = Path(r"D:\try agrin！\guiwei")
        self.pyw = self.app_dir / "runtime" / "python" / "pythonw.exe"
        self.script = self.app_dir / "desktop.pyw"
        self.backend = MemoryRegistryBackend()
        self.mgr = StartupManager(
            self.app_dir,
            registry_backend=self.backend,
            pythonw_path=self.pyw,
            script_path=self.script,
        )

    def test_command_quoting_with_spaces_and_fullwidth_bang(self):
        cmd = build_startup_command(self.pyw, self.script)
        self.assertTrue(cmd.startswith('"'))
        self.assertIn(r'"D:\try agrin！\guiwei\runtime\python\pythonw.exe"', cmd)
        self.assertIn(r'"D:\try agrin！\guiwei\desktop.pyw"', cmd)
        self.assertTrue(cmd.endswith(f" {STARTUP_FLAG}"))

        tokens = split_windows_command(cmd)
        self.assertEqual(
            tokens,
            [
                r"D:\try agrin！\guiwei\runtime\python\pythonw.exe",
                r"D:\try agrin！\guiwei\desktop.pyw",
                STARTUP_FLAG,
            ],
        )

    def test_enable_query_disable_lifecycle(self):
        self.assertFalse(self.mgr.is_enabled())
        st0 = self.mgr.get_status()
        self.assertFalse(st0["registered"])
        self.assertTrue(st0["approved"])
        self.assertFalse(st0["enabled"])

        res = self.mgr.enable()
        self.assertTrue(res["ok"])
        self.assertTrue(self.mgr.is_enabled())
        st1 = self.mgr.get_status()
        self.assertTrue(st1["registered"])
        self.assertTrue(st1["approved"])
        self.assertTrue(st1["enabled"])
        self.assertTrue(st1["path_matches"])

        raw_item = self.backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME)
        self.assertIsNotNone(raw_item)
        self.assertEqual(raw_item[1], REG_SZ)
        self.assertEqual(raw_item[0], self.mgr.expected_command())

        dis = self.mgr.disable()
        self.assertTrue(dis["ok"])
        self.assertTrue(dis["removed"])
        self.assertFalse(self.mgr.is_enabled())
        self.assertIsNone(self.backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))

    def test_startup_approved_disabled_detection_and_cleanup(self):
        disabled_blob = bytes([0x03, 0x00, 0x00, 0x00, 0xAA, 0xBB, 0xCC, 0xDD, 0x01, 0x02, 0x03, 0x04])
        self.assertTrue(is_approved_disabled(disabled_blob))
        self.assertFalse(is_approved_disabled(APPROVED_ENABLED_BYTES))
        self.assertFalse(is_approved_disabled(None))

        self.backend.set_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME, self.mgr.expected_command(), REG_SZ)
        self.backend.set_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME, disabled_blob, REG_BINARY)

        st = self.mgr.get_status()
        self.assertTrue(st["registered"])
        self.assertFalse(st["approved"])
        self.assertFalse(st["enabled"])

        # 重新启用时自动清除 StartupApproved 禁用记录
        res = self.mgr.enable()
        self.assertTrue(res["ok"])
        self.assertTrue(res["cleared_approved"])
        self.assertIsNone(self.backend.get_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME))
        self.assertTrue(self.mgr.is_enabled())

    def test_startup_approved_fallback_overwrite_when_delete_denied(self):
        disabled_blob = bytes([0x03] + [0x00] * 11)
        backend = MemoryRegistryBackend(fail_delete_subkeys={APPROVED_KEY_PATH})
        mgr = StartupManager(
            self.app_dir,
            registry_backend=backend,
            pythonw_path=self.pyw,
            script_path=self.script,
        )
        backend.set_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME, disabled_blob, REG_BINARY)
        res = mgr.enable()
        self.assertTrue(res["ok"])
        self.assertTrue(res["cleared_approved"])
        val = backend.get_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME)
        self.assertIsNotNone(val)
        self.assertEqual(val[0], APPROVED_ENABLED_BYTES)
        self.assertEqual(val[1], REG_BINARY)
        self.assertTrue(mgr.is_enabled())

    def test_heal_path_if_needed(self):
        # 未注册时不擅自开启
        r0 = self.mgr.heal_path_if_needed()
        self.assertFalse(r0["healed"])
        self.assertEqual(r0["reason"], "not_registered")
        self.assertIsNone(self.backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))

        # 已注册但目录已移动（或缺少 --startup），应自动更新为当前路径
        old_cmd = r'"C:\Old Path\guiwei\runtime\python\pythonw.exe" "C:\Old Path\guiwei\desktop.pyw"'
        self.backend.set_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME, old_cmd, REG_SZ)
        r1 = self.mgr.heal_path_if_needed()
        self.assertTrue(r1["healed"])
        self.assertEqual(r1["reason"], "updated")
        self.assertEqual(r1["old_command"], old_cmd)
        self.assertEqual(r1["new_command"], self.mgr.expected_command())
        self.assertEqual(self.mgr.get_registered_command(), self.mgr.expected_command())

        # 已匹配时不再重复修改
        r2 = self.mgr.heal_path_if_needed()
        self.assertFalse(r2["healed"])
        self.assertEqual(r2["reason"], "up_to_date")

        # 若用户在任务管理器中禁用，路径变化也不擅自改写注册表
        self.backend.set_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME, old_cmd, REG_SZ)
        self.backend.set_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME, bytes([0x03] + [0x00] * 11), REG_BINARY)
        r3 = self.mgr.heal_path_if_needed()
        self.assertFalse(r3["healed"])
        self.assertEqual(r3["reason"], "disabled_by_user")
        self.assertEqual(self.mgr.get_registered_command(), old_cmd)

    def test_enable_succeeds_when_approved_already_enabled_and_delete_denied(self):
        backend = MemoryRegistryBackend(fail_delete_subkeys={APPROVED_KEY_PATH})
        backend.set_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME, APPROVED_ENABLED_BYTES, REG_BINARY)
        mgr = StartupManager(
            self.app_dir,
            registry_backend=backend,
            pythonw_path=self.pyw,
            script_path=self.script,
        )
        res = mgr.enable()
        self.assertTrue(res["ok"])
        self.assertFalse(res["cleared_approved"])
        self.assertTrue(mgr.is_enabled())

    def test_error_resilience(self):
        bad_read = MemoryRegistryBackend(fail_on_read=PermissionError("模拟拒绝读取"))
        mgr_r = StartupManager(self.app_dir, registry_backend=bad_read, pythonw_path=self.pyw, script_path=self.script)
        st = mgr_r.get_status()
        self.assertFalse(st["enabled"])
        self.assertIn("模拟拒绝读取", st["error"])

        bad_write = MemoryRegistryBackend(fail_on_write=PermissionError("模拟拒绝写入"))
        mgr_w = StartupManager(self.app_dir, registry_backend=bad_write, pythonw_path=self.pyw, script_path=self.script)
        res = mgr_w.enable()
        self.assertFalse(res["ok"])
        self.assertIn("模拟拒绝写入", res["error"])


class StartupHardeningTests(unittest.TestCase):
    def setUp(self):
        self.base = TMP / ("startup-hard-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_parse_args_startup_flags(self):
        opts = desktop.parse_args([
            "--data-dir", str(self.base),
            "--startup",
            "--startup-timeout", "4.5",
            "--startup-poll", "0.15",
            "--mutex-name", "Local\\GuiweiTestMutex",
        ])
        self.assertTrue(opts["startup"])
        self.assertAlmostEqual(opts["startup_timeout"], 4.5)
        self.assertAlmostEqual(opts["startup_poll"], 0.15)
        self.assertEqual(opts["mutex_name"], "Local\\GuiweiTestMutex")

    def test_wait_for_desktop_ready_succeeds_and_times_out(self):
        now = [0.0]
        calls = [0]

        def fake_clock():
            return now[0]

        def fake_sleep(dt):
            now[0] += dt

        def check_ready_on_third():
            calls[0] += 1
            if calls[0] < 3:
                return False, {"defview": 0, "work_ok": False}
            return True, {"defview": 12345, "work_ok": True, "work_area": (0, 0, 1920, 1040)}

        res = desktop.wait_for_desktop_ready(
            timeout=15.0,
            poll_interval=0.25,
            check_fn=check_ready_on_third,
            sleep_fn=fake_sleep,
            clock_fn=fake_clock,
        )
        self.assertTrue(res["ready"])
        self.assertEqual(res["attempts"], 3)
        self.assertAlmostEqual(res["elapsed"], 0.5)

        # 超时不卡死，安全返回 ready=False
        now[0] = 0.0
        res_to = desktop.wait_for_desktop_ready(
            timeout=1.0,
            poll_interval=0.3,
            check_fn=lambda: (False, {"defview": 0, "work_ok": False}),
            sleep_fn=fake_sleep,
            clock_fn=fake_clock,
        )
        self.assertFalse(res_to["ready"])
        self.assertGreaterEqual(res_to["elapsed"], 1.0)

    def test_log_startup_writes_utf8_entry(self):
        desktop.log_startup(self.base, "开机测试日志：含中文与全角！")
        log_file = self.base / "startup.log"
        self.assertTrue(log_file.is_file())
        content = log_file.read_text(encoding="utf-8")
        self.assertIn("开机测试日志：含中文与全角！", content)

    def test_icons_hidden_handles_permission_error(self):
        with mock.patch("winreg.OpenKey", side_effect=PermissionError("access denied")):
            self.assertFalse(desktop.icons_hidden())

    def test_set_icons_hidden_fallback_opens_key_with_set_and_query_access(self):
        import winreg

        opened_access = []

        class _FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_create_key_ex(_root, _subkey, _reserved, access):
            opened_access.append(access)
            return _FakeKey()

        with (
            mock.patch.object(desktop, "_desktop_defview", return_value=None),
            mock.patch.object(desktop, "desktop_icons_visible", return_value=None),
            mock.patch.object(desktop, "icons_hidden", return_value=True),
            mock.patch("winreg.CreateKeyEx", side_effect=fake_create_key_ex),
            mock.patch("winreg.SetValueEx") as m_set,
            mock.patch("winreg.QueryValueEx", return_value=(1, winreg.REG_DWORD)) as m_query,
            mock.patch("time.sleep"),
        ):
            ok = desktop.set_icons_hidden(True)
        self.assertTrue(ok)
        self.assertEqual(len(opened_access), 1)
        self.assertEqual(opened_access[0] & (winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE),
                         winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE)
        m_set.assert_called_once()
        m_query.assert_called_once()

    def test_log_startup_truncates_chinese_log_by_bytes(self):
        log_file = self.base / "startup.log"
        # 构造超过 256KB 但字符数少于 128K 的纯中文日志
        line = "这是一条用于验证按字节截断的开机诊断日志记录。\n"
        log_file.write_text(line * 4200, encoding="utf-8")
        self.assertGreater(log_file.stat().st_size, desktop.STARTUP_LOG_MAX_BYTES)
        desktop.log_startup(self.base, "截断后的最新一行")
        self.assertLess(log_file.stat().st_size, desktop.STARTUP_LOG_MAX_BYTES)
        content = log_file.read_text(encoding="utf-8")
        self.assertIn("截断后的最新一行", content)

    def test_main_single_instance_mutex_uses_ctypes_last_error(self):
        mutex_name = f"Local\\GuiweiUnitTestMutex_{uuid.uuid4().hex[:8]}"
        desktop.kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
        desktop.kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
        ctypes.set_last_error(0)
        h = desktop.kernel32.CreateMutexW(None, False, mutex_name)
        self.assertTrue(bool(h))
        try:
            rc = desktop.main(["--data-dir", str(self.base), "--mutex-name", mutex_name])
            self.assertEqual(rc, 0)
            log_text = (self.base / "startup.log").read_text(encoding="utf-8")
            self.assertIn("检测到已有归位实例运行", log_text)
        finally:
            desktop.kernel32.CloseHandle(h)


class StartupSettingsDialogSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_ensure = desktop.DesktopApp._ensure_icons
        cls._orig_present = SettingsDialog._present
        cls._orig_popup_present = BaseAppearancePopup._present
        desktop.DesktopApp._ensure_icons = lambda self: None
        SettingsDialog._present = lambda self: self.withdraw()
        BaseAppearancePopup._present = lambda self: self.withdraw()

    @classmethod
    def tearDownClass(cls):
        desktop.DesktopApp._ensure_icons = cls._orig_ensure
        SettingsDialog._present = cls._orig_present
        BaseAppearancePopup._present = cls._orig_popup_present

    def setUp(self):
        self.base = TMP / ("startup-dlg-" + uuid.uuid4().hex[:8])
        self.fake_desktop = self.base / "desktop"
        self.data_dir = self.base / "data"
        _seed_virtual_desktop(self.fake_desktop)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        org = Organizer(self.data_dir, str(self.fake_desktop))
        org.scan()
        org.save_state()

        self.reg_backend = MemoryRegistryBackend()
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
                "registry_backend": self.reg_backend,
            })
        finally:
            tk.Tk.deiconify = orig_deiconify
        try:
            self.app.toolbar.withdraw()
        except Exception:
            pass
        self.root.update_idletasks()

    def tearDown(self):
        try:
            if self.app._modal is not None:
                self.app._modal._close()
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

    def test_settings_dialog_enables_disables_and_syncs_system_state(self):
        # 1. 打开设置页启用开机自启 -> 写入内存注册表并持久化
        self.app.open_settings_dialog("general")
        dlg = self.app._modal
        self.assertFalse(dlg.draft["general"]["launch_at_startup"])
        dlg._controls["general.launch_at_startup"].set_value(True, notify=True)
        self.assertTrue(dlg._save())

        self.assertTrue(self.app.startup_manager.is_enabled())
        self.assertTrue(self.app.settings_store.load()["general"]["launch_at_startup"])

        # 2. 模拟用户在 Windows 任务管理器中禁用启动项 -> 重新打开设置页必须同步显示关闭
        self.reg_backend.set_value(
            APPROVED_KEY_PATH,
            DEFAULT_VALUE_NAME,
            bytes([0x03] + [0x00] * 11),
            REG_BINARY,
        )
        self.app.open_settings_dialog("general")
        dlg2 = self.app._modal
        self.assertFalse(dlg2.draft["general"]["launch_at_startup"])

        # 3. 再次开启并保存 -> 自动清理 StartupApproved 禁用标记
        dlg2._controls["general.launch_at_startup"].set_value(True, notify=True)
        self.assertTrue(dlg2._save())
        self.assertTrue(self.app.startup_manager.is_enabled())
        self.assertIsNone(self.reg_backend.get_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME))

        # 4. 关闭并保存 -> 从 Run 键移除
        self.app.open_settings_dialog("general")
        dlg3 = self.app._modal
        self.assertTrue(dlg3.draft["general"]["launch_at_startup"])
        dlg3._controls["general.launch_at_startup"].set_value(False, notify=True)
        self.assertTrue(dlg3._save())
        self.assertFalse(self.app.startup_manager.is_enabled())
        self.assertIsNone(self.reg_backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))

    def test_settings_dialog_rolls_back_when_registry_write_fails(self):
        self.reg_backend.fail_on_write = PermissionError("模拟注册表写保护")
        self.app.open_settings_dialog("general")
        dlg = self.app._modal
        dlg._controls["general.launch_at_startup"].set_value(True, notify=True)
        self.assertTrue(dlg._save())

        # 写入失败后，设置与落盘均回滚为真实状态 False
        self.assertFalse(self.app.settings["general"]["launch_at_startup"])
        self.assertFalse(self.app.settings_store.load()["general"]["launch_at_startup"])

    def test_saving_unrelated_settings_does_not_touch_disabled_registry_entry(self):
        # 用户在任务管理器禁用了自启（Run 键仍存在，StartupApproved 为禁用态）
        self.reg_backend.set_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME, self.app.startup_manager.expected_command(), REG_SZ)
        disabled_blob = bytes([0x03] + [0x00] * 11)
        self.reg_backend.set_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME, disabled_blob, REG_BINARY)
        # 同时模拟注册表禁止删除，确保改外观不会误触 disable()
        self.reg_backend.fail_on_delete = PermissionError("不应在未改动自启时删除注册表")

        self.app.open_settings_dialog("appearance")
        dlg = self.app._modal
        self.assertFalse(dlg.draft["general"]["launch_at_startup"])
        cur_index = bool(dlg.draft["appearance"]["show_box_index"])
        dlg._controls["appearance.show_box_index"].set_value(not cur_index, notify=True)
        self.assertTrue(dlg._save())

        # 外观已保存，且原有 Run 与 StartupApproved 记录原封不动
        self.assertEqual(self.app.settings["appearance"]["show_box_index"], not cur_index)
        self.assertIsNotNone(self.reg_backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))
        self.assertEqual(self.reg_backend.get_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME)[0], disabled_blob)

    def test_reopening_existing_settings_dialog_refreshes_external_startup_change(self):
        self.assertTrue(self.app.startup_manager.enable()["ok"])
        self.app.open_settings_dialog("general")
        dlg = self.app._modal
        self.assertTrue(dlg.draft["general"]["launch_at_startup"])

        # 设置弹窗未关闭时，模拟外部在任务管理器禁用启动项并再次唤起设置页
        self.reg_backend.set_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME, bytes([0x03] + [0x00] * 11), REG_BINARY)
        self.app.open_settings_dialog("general")
        self.assertIs(self.app._modal, dlg)
        self.assertFalse(dlg.draft["general"]["launch_at_startup"])
        self.assertFalse(dlg.original_data["general"]["launch_at_startup"])
        self.assertFalse(dlg._controls["general.launch_at_startup"].value)

    def test_toggle_switch_immediately_writes_and_deletes_registry(self):
        self.app.open_settings_dialog("general")
        dlg = self.app._modal
        self.assertFalse(self.app.startup_manager.is_enabled())
        self.assertIsNone(self.reg_backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))

        # 拨到开启：无需点「保存设置」，注册表与 settings.json 立即写入
        dlg._controls["general.launch_at_startup"].set_value(True, notify=True)
        self.assertTrue(self.app.startup_manager.is_enabled())
        self.assertIsNotNone(self.reg_backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))
        self.assertTrue(self.app.settings_store.load()["general"]["launch_at_startup"])

        # 拨到关闭：无需点「保存设置」，注册表项立即删除且 settings.json 同步为 False
        dlg._controls["general.launch_at_startup"].set_value(False, notify=True)
        self.assertFalse(self.app.startup_manager.is_enabled())
        self.assertIsNone(self.reg_backend.get_value(RUN_KEY_PATH, DEFAULT_VALUE_NAME))
        self.assertIsNone(self.reg_backend.get_value(APPROVED_KEY_PATH, DEFAULT_VALUE_NAME))
        self.assertFalse(self.app.settings_store.load()["general"]["launch_at_startup"])
        dlg._close()


if __name__ == "__main__":
    unittest.main()
