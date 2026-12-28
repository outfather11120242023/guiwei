# -*- coding: utf-8 -*-
"""clipboard_box 与 settings_store.clipboard.desktop_box_enabled 单元测试。"""

from __future__ import annotations

import ctypes
import io
import json
import shutil
import sys
import unittest
import uuid
from ctypes import wintypes
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipboard_box import (  # noqa: E402
    ClipboardEntry,
    ClipboardHistoryStore,
    ClipboardMonitor,
    MemoryClipboardBackend,
    Win32ClipboardBackend,
    is_sensitive_text,
)
from settings_store import (  # noqa: E402
    DEFAULT_SETTINGS,
    SettingsStore,
    default_settings,
    normalize_settings,
)

TMP = ROOT / "tests" / "_tmp"
TMP.mkdir(parents=True, exist_ok=True)


class _CountingBackend(MemoryClipboardBackend):
    """统计 read_snapshot 调用次数的内存后端，验证无变化零读取开销。"""

    def __init__(self) -> None:
        super().__init__()
        self.read_calls = 0

    def read_snapshot(self, cache_images: bool = True, cache_dir: Path | str | None = None):
        self.read_calls += 1
        return super().read_snapshot(cache_images=cache_images, cache_dir=cache_dir)


class ClipboardSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = TMP / ("clip-cfg-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def test_desktop_box_enabled_default_and_normalization(self) -> None:
        self.assertIs(DEFAULT_SETTINGS["clipboard"]["desktop_box_enabled"], True)
        cfg = default_settings()
        self.assertIs(cfg["clipboard"]["desktop_box_enabled"], True)

        norm_false = normalize_settings({"clipboard": {"desktop_box_enabled": False}})
        self.assertIs(norm_false["clipboard"]["desktop_box_enabled"], False)

        norm_str_off = normalize_settings({"clipboard": {"desktop_box_enabled": "off"}})
        self.assertIs(norm_str_off["clipboard"]["desktop_box_enabled"], False)

        norm_str_true = normalize_settings({"clipboard": {"desktop_box_enabled": "true"}})
        self.assertIs(norm_str_true["clipboard"]["desktop_box_enabled"], True)

        norm_invalid = normalize_settings({"clipboard": {"desktop_box_enabled": "not-a-bool"}})
        self.assertIs(norm_invalid["clipboard"]["desktop_box_enabled"], True)

        store = SettingsStore(self.base)
        saved = store.save(norm_false)
        self.assertIs(saved["clipboard"]["desktop_box_enabled"], False)
        reloaded = store.load()
        self.assertIs(reloaded["clipboard"]["desktop_box_enabled"], False)


class ClipboardEntryAndStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = TMP / ("clip-store-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = ClipboardHistoryStore(self.base, max_history=4)

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def test_entry_roundtrip_and_sanitization(self) -> None:
        entry = ClipboardEntry(
            id="clip_test1",
            kind="files",
            text="C:/a.txt",
            preview="a.txt",
            created_at=100.0,
            last_used_at=105.0,
            use_count=2,
            pinned=True,
            image_path="",
            files=["C:/a.txt"],
        )
        restored = ClipboardEntry.from_dict(entry.to_dict())
        self.assertEqual(restored, entry)

        fallback = ClipboardEntry.from_dict({"kind": "unknown", "text": "hello", "use_count": -5})
        self.assertEqual(fallback.kind, "text")
        self.assertEqual(fallback.use_count, 0)
        self.assertTrue(fallback.id.startswith("clip_"))

    def test_ignore_empty_and_deduplicate_reorders_with_pinned_first(self) -> None:
        self.assertIsNone(self.store.add_entry("text", "   \n\t  "))
        self.assertIsNone(self.store.add_entry("files", "", files=[]))
        self.assertIsNone(self.store.add_entry("image", "", image_path=""))

        e1 = self.store.add_entry("text", "第一条文本", now=10.0)
        e2 = self.store.add_entry("text", "第二条文本", now=20.0)
        e3 = self.store.add_entry("text", "第三条文本", now=30.0)
        self.assertIsNotNone(e1)
        self.assertIsNotNone(e2)
        self.assertIsNotNone(e3)

        # 置顶 e1 后，e1 应排在最前
        self.assertTrue(self.store.toggle_pin(e1.id))
        self.assertEqual([e.id for e in self.store.entries], [e1.id, e3.id, e2.id])

        # 重复添加 e2（相同文本内容），复用原条目并刷新 last_used_at 到非置顶最前，但仍在置顶项之后
        dup = self.store.add_entry("text", "第二条文本", now=40.0)
        self.assertIsNotNone(dup)
        self.assertEqual(dup.id, e2.id)
        self.assertEqual(dup.last_used_at, 40.0)
        self.assertEqual([e.id for e in self.store.entries], [e1.id, e2.id, e3.id])

        # 文件列表同样去重
        f1 = self.store.add_entry("files", "a\nb", files=["C:/demo/a.txt", "C:/demo/b.txt"], now=50.0)
        f2 = self.store.add_entry("files", "a\nb", files=["C:/demo/a.txt", "C:/demo/b.txt"], now=60.0)
        self.assertEqual(f1.id, f2.id)

    def test_eviction_preserves_pinned_and_atomic_persistence(self) -> None:
        e1 = self.store.add_entry("text", "置顶重要内容", now=1.0)
        self.store.toggle_pin(e1.id)
        e2 = self.store.add_entry("text", "普通旧内容", now=2.0)
        e3 = self.store.add_entry("text", "普通中等内容", now=3.0)
        e4 = self.store.add_entry("text", "普通较新内容", now=4.0)
        # 超出 max_history=4，应淘汰最旧的非置顶项 e2，保留置顶项 e1
        e5 = self.store.add_entry("text", "普通最新内容", now=5.0)
        self.assertIsNotNone(e5)

        ids = [e.id for e in self.store.entries]
        self.assertEqual(len(ids), 4)
        self.assertIn(e1.id, ids)
        self.assertNotIn(e2.id, ids)
        self.assertEqual(ids, [e1.id, e5.id, e4.id, e3.id])

        # 动态调小容量也保留置顶项
        self.store.set_max_history(2)
        ids_after = [e.id for e in self.store.entries]
        self.assertEqual(ids_after, [e1.id, e5.id])

        # 原子持久化文件存在且无残留 .tmp，重新加载一致
        self.assertTrue((self.base / "clipboard_history.json").is_file())
        self.assertFalse((self.base / "clipboard_history.json.tmp").exists())
        reloaded = ClipboardHistoryStore(self.base, max_history=2)
        self.assertEqual([e.id for e in reloaded.entries], [e1.id, e5.id])

        # 损坏 JSON 安全降级为空历史
        (self.base / "clipboard_history.json").write_text("{corrupt", encoding="utf-8")
        broken_store = ClipboardHistoryStore(self.base)
        self.assertEqual(broken_store.entries, [])

    def test_mark_used_remove_and_clear_keep_pinned(self) -> None:
        e1 = self.store.add_entry("text", "保留置顶", now=10.0)
        self.store.toggle_pin(e1.id)
        e2 = self.store.add_entry("text", "待贴内容", now=20.0)
        e3 = self.store.add_entry("text", "待删内容", now=30.0)

        used = self.store.mark_used(e2.id, now=50.0)
        self.assertIsNotNone(used)
        self.assertEqual(used.use_count, 1)
        self.assertEqual(used.last_used_at, 50.0)
        self.assertEqual([e.id for e in self.store.entries], [e1.id, e2.id, e3.id])

        self.assertTrue(self.store.remove(e3.id))
        self.assertFalse(self.store.remove("not-exists"))
        self.assertEqual(self.store.clear(keep_pinned=True), 1)
        self.assertEqual([e.id for e in self.store.entries], [e1.id])
        self.assertEqual(self.store.clear(keep_pinned=False), 1)
        self.assertEqual(self.store.entries, [])


class SensitiveFilterTests(unittest.TestCase):
    def test_sensitive_text_detection(self) -> None:
        self.assertTrue(
            is_sensitive_text(
                "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAtest\n-----END RSA PRIVATE KEY-----"
            )
        )
        self.assertTrue(
            is_sensitive_text(
                "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjE=\n-----END OPENSSH PRIVATE KEY-----"
            )
        )
        self.assertTrue(is_sensitive_text("ExcludeClipboardContentFromMonitorProcessing"))
        self.assertTrue(is_sensitive_text("CanIncludeInClipboardHistory==0"))
        self.assertTrue(is_sensitive_text("sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz1234567890"))
        self.assertTrue(is_sensitive_text("ghp_1234567890abcdefghijklmnopqrstuvwxyzABCD"))
        self.assertTrue(
            is_sensitive_text(
                "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
            )
        )
        self.assertTrue(is_sensitive_text("aB3dE6gH9jK2mN5pQ8rS1tU4vW7xY0zA2bC4dE6fG8hJ"))

        # 正常内容不得误拦截
        self.assertFalse(is_sensitive_text("归位桌面收纳盒：普通中文剪贴板文本"))
        self.assertFalse(is_sensitive_text("https://github.com/python/cpython/blob/main/Lib/dataclasses.py"))
        self.assertFalse(is_sensitive_text(r"D:\try agrin！\guiwei\clipboard_box.py"))
        self.assertFalse(is_sensitive_text("The quick brown fox jumps over the lazy dog."))
        self.assertFalse(is_sensitive_text("a" * 64))


class Win32BackendSignatureTests(unittest.TestCase):
    def test_win32_ctypes_64bit_signatures_declared(self) -> None:
        if sys.platform != "win32":
            self.skipTest("仅在 Windows 验证 Win32 ctypes 绑定")
        backend = Win32ClipboardBackend()
        self.assertIsNotNone(backend._user32)
        self.assertIsNotNone(backend._kernel32)
        self.assertIsNotNone(backend._shell32)

        self.assertEqual(backend._user32.GetClipboardSequenceNumber.restype, wintypes.DWORD)
        self.assertEqual(backend._user32.GetClipboardData.restype, wintypes.HANDLE)
        self.assertEqual(backend._user32.SetClipboardData.restype, wintypes.HANDLE)
        self.assertEqual(backend._kernel32.GlobalAlloc.argtypes, [wintypes.UINT, ctypes.c_size_t])
        self.assertEqual(backend._kernel32.GlobalAlloc.restype, wintypes.HGLOBAL)
        self.assertEqual(backend._kernel32.GlobalLock.restype, ctypes.c_void_p)
        self.assertEqual(
            backend._shell32.DragQueryFileW.argtypes,
            [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT],
        )


class ClipboardMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = TMP / ("clip-mon-" + uuid.uuid4().hex[:8])
        self.base.mkdir(parents=True, exist_ok=True)
        self.store = ClipboardHistoryStore(self.base, max_history=20)
        self.backend = _CountingBackend()
        self.monitor = ClipboardMonitor(
            self.store,
            backend=self.backend,
            enabled=True,
            ignore_sensitive=True,
            cache_images=True,
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def test_poll_zero_overhead_when_sequence_unchanged_and_self_write_dedup(self) -> None:
        # 初始空剪贴板只读取一次，序号不变后续零读取
        self.assertIsNone(self.monitor.poll(now=1.0))
        first_reads = self.backend.read_calls
        self.assertIsNone(self.monitor.poll(now=2.0))
        self.assertIsNone(self.monitor.poll(now=3.0))
        self.assertEqual(self.backend.read_calls, first_reads)

        # 新文本入剪贴板 -> poll 捕获
        self.backend.push_text("待粘贴的会议纪要")
        e1 = self.monitor.poll(now=10.0)
        self.assertIsNotNone(e1)
        self.assertEqual(e1.text, "待粘贴的会议纪要")
        self.assertEqual(len(self.store.entries), 1)

        # 再写入第二条
        self.backend.push_text("第二条备忘")
        e2 = self.monitor.poll(now=20.0)
        self.assertIsNotNone(e2)
        self.assertEqual(len(self.store.entries), 2)

        # copy_entry 写回 e1：递增 use_count 且同步序列号，下一轮 poll 不重复抓取或重读
        reads_before_copy = self.backend.read_calls
        copied = self.monitor.copy_entry(e1.id, now=30.0)
        self.assertIsNotNone(copied)
        self.assertEqual(copied.use_count, 1)
        self.assertEqual(self.backend.written_entries[-1].text, "待粘贴的会议纪要")

        self.assertIsNone(self.monitor.poll(now=31.0))
        self.assertEqual(self.backend.read_calls, reads_before_copy)
        self.assertEqual(self.store.get(e1.id).use_count, 1)
        self.assertEqual(self.store.entries[0].id, e1.id)

    def test_sensitive_clipboard_and_text_filtered(self) -> None:
        self.backend.push_text("正常片段", sensitive=True)
        self.assertIsNone(self.monitor.poll(now=10.0))
        self.assertEqual(self.store.entries, [])

        self.backend.push_text("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----")
        self.assertIsNone(self.monitor.poll(now=20.0))
        self.assertEqual(self.store.entries, [])

        # 关闭隐私过滤后可捕获
        self.monitor.update_config(ignore_sensitive=False)
        self.backend.push_text("sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz1234567890")
        captured = self.monitor.poll(now=30.0)
        self.assertIsNotNone(captured)
        self.assertEqual(len(self.store.entries), 1)

    def test_image_cache_and_config_toggle(self) -> None:
        img = Image.new("RGB", (64, 48), color=(198, 80, 47))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        self.backend.push_image(width=64, height=48, image_bytes=png_bytes)
        entry = self.monitor.poll(now=10.0)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.kind, "image")
        self.assertTrue(Path(entry.image_path).is_file())

        # 禁用期间不抓新内容；重新启用时不会把禁用期间内容补抓进来
        self.monitor.update_config(enabled=False)
        self.backend.push_text("禁用期间复制的文本")
        self.assertIsNone(self.monitor.poll(now=20.0))

        self.monitor.update_config(enabled=True)
        self.assertIsNone(self.monitor.poll(now=21.0))

        # 恢复启用后新复制的内容正常捕获
        self.backend.push_text("重新启用后的文本")
        e_new = self.monitor.poll(now=22.0)
        self.assertIsNotNone(e_new)
        self.assertEqual(e_new.text, "重新启用后的文本")


if __name__ == "__main__":
    unittest.main(verbosity=2)
