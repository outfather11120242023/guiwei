# -*- coding: utf-8 -*-
"""Windows 当前用户开机自启管理模块。

仅操作当前用户注册表（HKCU），不申请管理员权限：
1. HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
2. HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StartupApproved\\Run

通过依赖注入 RegistryBackend，单元测试可完全在内存中运行，绝不触碰真实注册表。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
DEFAULT_VALUE_NAME = "GuiweiDesktop"
STARTUP_FLAG = "--startup"

REG_SZ = 1
REG_BINARY = 3

# Windows StartupApproved\Run 启用态标准 12 字节值（首字节 0x02 表示允许自启）
APPROVED_ENABLED_BYTES = bytes([0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])


class WinregBackend:
    """真实 Windows HKCU 注册表后端（原生 UTF-16）。"""

    def get_value(self, subkey: str, name: str) -> tuple[Any, int] | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_QUERY_VALUE) as key:
                value, reg_type = winreg.QueryValueEx(key, name)
                return value, int(reg_type)
        except FileNotFoundError:
            return None

    def set_value(self, subkey: str, name: str, value: Any, reg_type: int) -> None:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            subkey,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE,
        ) as key:
            winreg.SetValueEx(key, name, 0, int(reg_type), value)

    def delete_value(self, subkey: str, name: str) -> bool:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
                return True
        except FileNotFoundError:
            return False


class MemoryRegistryBackend:
    """纯内存注册表替身，专供自动化测试隔离使用。"""

    def __init__(
        self,
        initial: dict[str, dict[str, tuple[Any, int]]] | None = None,
        *,
        fail_on_read: Exception | None = None,
        fail_on_write: Exception | None = None,
        fail_on_delete: Exception | None = None,
        fail_delete_subkeys: set[str] | None = None,
    ) -> None:
        self._store: dict[str, dict[str, tuple[Any, int]]] = {}
        if initial:
            for subkey, values in initial.items():
                self._store[self._norm_key(subkey)] = dict(values)
        self.fail_on_read = fail_on_read
        self.fail_on_write = fail_on_write
        self.fail_on_delete = fail_on_delete
        self.fail_delete_subkeys = {self._norm_key(k) for k in (fail_delete_subkeys or set())}

    @staticmethod
    def _norm_key(subkey: str) -> str:
        return str(subkey).strip("\\").lower()

    def get_value(self, subkey: str, name: str) -> tuple[Any, int] | None:
        if self.fail_on_read is not None:
            raise self.fail_on_read
        bucket = self._store.get(self._norm_key(subkey))
        if not bucket or name not in bucket:
            return None
        return bucket[name]

    def set_value(self, subkey: str, name: str, value: Any, reg_type: int) -> None:
        if self.fail_on_write is not None:
            raise self.fail_on_write
        key = self._norm_key(subkey)
        self._store.setdefault(key, {})[name] = (value, int(reg_type))

    def delete_value(self, subkey: str, name: str) -> bool:
        norm = self._norm_key(subkey)
        if self.fail_on_delete is not None or norm in self.fail_delete_subkeys:
            raise (self.fail_on_delete or PermissionError(f"模拟删除失败: {subkey}"))
        bucket = self._store.get(norm)
        if not bucket or name not in bucket:
            return False
        del bucket[name]
        return True

    def snapshot(self) -> dict[str, dict[str, tuple[Any, int]]]:
        return {k: dict(v) for k, v in self._store.items()}


def resolve_pythonw_path(app_dir: Path | str, executable: str | None = None) -> Path:
    """定位用于无控制台静默启动的 pythonw.exe 路径。"""
    base = Path(app_dir).resolve()
    bundled = base / "runtime" / "python" / "pythonw.exe"
    if bundled.is_file():
        return bundled

    exe = Path(executable or sys.executable).resolve()
    if exe.name.lower() == "pythonw.exe" and exe.is_file():
        return exe
    sibling = exe.with_name("pythonw.exe")
    if sibling.is_file():
        return sibling
    return exe


def build_startup_command(
    pythonw_path: Path | str,
    script_path: Path | str,
    extra_args: tuple[str, ...] = (STARTUP_FLAG,),
) -> str:
    """构造 Windows Run 键命令行，双引号完整包裹含空格与中文符号的路径。"""
    py_str = str(Path(pythonw_path).resolve())
    script_str = str(Path(script_path).resolve())
    parts = [f'"{py_str}"', f'"{script_str}"']
    for arg in extra_args:
        text = str(arg).strip()
        if not text:
            continue
        if any(ch.isspace() for ch in text) and not (text.startswith('"') and text.endswith('"')):
            parts.append(f'"{text}"')
        else:
            parts.append(text)
    return " ".join(parts)


def split_windows_command(command: str) -> list[str]:
    """按 Windows 命令行引号规则拆分参数，保留反斜杠路径不做 POSIX 转义。"""
    if not command:
        return []
    tokens: list[str] = []
    buf: list[str] = []
    in_quote = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if ch == '"':
            if in_quote and i + 1 < n and command[i + 1] == '"':
                buf.append('"')
                i += 2
                continue
            in_quote = not in_quote
            i += 1
            continue
        if ch.isspace() and not in_quote:
            if buf:
                tokens.append("".join(buf))
                buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return tokens


def _norm_win_path(path_text: str) -> str:
    return os.path.normcase(os.path.normpath(str(path_text).strip()))


def is_approved_disabled(raw: Any) -> bool:
    """判断 StartupApproved\\Run 的 REG_BINARY 是否处于任务管理器禁用态。

    Windows 约定：首字节最低位为 1（如 0x03、0x07）表示禁用；
    首字节最低位为 0（如 0x02、0x06）或键值不存在表示允许启动。
    """
    if raw is None:
        return False
    if isinstance(raw, (bytes, bytearray)) and len(raw) >= 1:
        return (int(raw[0]) & 0x01) == 1
    return False


class StartupManager:
    """归位 Windows 开机自启管理器。"""

    def __init__(
        self,
        app_dir: Path | str,
        *,
        registry_backend: Any | None = None,
        pythonw_path: Path | str | None = None,
        script_path: Path | str | None = None,
        value_name: str = DEFAULT_VALUE_NAME,
    ) -> None:
        self.app_dir = Path(app_dir).resolve()
        self.backend = registry_backend if registry_backend is not None else WinregBackend()
        self.pythonw_path = Path(pythonw_path).resolve() if pythonw_path else resolve_pythonw_path(self.app_dir)
        self.script_path = Path(script_path).resolve() if script_path else (self.app_dir / "desktop.pyw").resolve()
        self.value_name = str(value_name or DEFAULT_VALUE_NAME)

    def expected_command(self) -> str:
        return build_startup_command(self.pythonw_path, self.script_path, (STARTUP_FLAG,))

    def get_registered_command(self) -> str | None:
        item = self.backend.get_value(RUN_KEY_PATH, self.value_name)
        if item is None:
            return None
        val, _reg_type = item
        if isinstance(val, str):
            text = val.strip()
            return text or None
        return None

    def get_approved_raw(self) -> bytes | None:
        item = self.backend.get_value(APPROVED_KEY_PATH, self.value_name)
        if item is None:
            return None
        val, _reg_type = item
        if isinstance(val, (bytes, bytearray)):
            return bytes(val)
        return None

    def is_approved(self) -> bool:
        return not is_approved_disabled(self.get_approved_raw())

    def command_matches_current(self, command: str | None) -> bool:
        if not command:
            return False
        tokens = split_windows_command(command)
        if len(tokens) < 2:
            return False
        py_ok = _norm_win_path(tokens[0]) == _norm_win_path(str(self.pythonw_path))
        script_ok = _norm_win_path(tokens[1]) == _norm_win_path(str(self.script_path))
        has_flag = STARTUP_FLAG in tokens[2:]
        return py_ok and script_ok and has_flag

    def get_status(self) -> dict[str, Any]:
        expected = self.expected_command()
        try:
            cmd = self.get_registered_command()
            approved = self.is_approved()
            registered = bool(cmd)
            return {
                "registered": registered,
                "approved": approved,
                "enabled": bool(registered and approved),
                "command": cmd,
                "expected_command": expected,
                "path_matches": self.command_matches_current(cmd),
                "error": None,
            }
        except Exception as exc:
            return {
                "registered": False,
                "approved": True,
                "enabled": False,
                "command": None,
                "expected_command": expected,
                "path_matches": False,
                "error": str(exc),
            }

    def is_enabled(self) -> bool:
        return bool(self.get_status()["enabled"])

    def clear_approved_disabled(self) -> bool:
        """清除 StartupApproved\\Run 中的同名禁用记录；若删除受限则回退覆写启用字节。"""
        raw = self.get_approved_raw()
        if raw is None or not is_approved_disabled(raw):
            return False
        try:
            if self.backend.delete_value(APPROVED_KEY_PATH, self.value_name):
                return True
        except Exception:
            self.backend.set_value(APPROVED_KEY_PATH, self.value_name, APPROVED_ENABLED_BYTES, REG_BINARY)
            return True
        return False

    def enable(self) -> dict[str, Any]:
        cmd = self.expected_command()
        try:
            self.backend.set_value(RUN_KEY_PATH, self.value_name, cmd, REG_SZ)
            cleared = self.clear_approved_disabled()
            return {
                "ok": True,
                "enabled": True,
                "command": cmd,
                "cleared_approved": cleared,
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "enabled": False,
                "command": cmd,
                "cleared_approved": False,
                "error": str(exc),
            }

    def disable(self) -> dict[str, Any]:
        try:
            removed = self.backend.delete_value(RUN_KEY_PATH, self.value_name)
            try:
                self.backend.delete_value(APPROVED_KEY_PATH, self.value_name)
            except Exception:
                pass
            return {
                "ok": True,
                "enabled": False,
                "removed": removed,
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "enabled": self.is_enabled(),
                "removed": False,
                "error": str(exc),
            }

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        return self.enable() if bool(enabled) else self.disable()

    def heal_path_if_needed(self) -> dict[str, Any]:
        """若用户已启用开机自启但目录已移动，自动修正 Run 键为当前路径。"""
        status = self.get_status()
        if status["error"] is not None:
            return {"healed": False, "reason": "read_error", "error": status["error"]}
        if not status["registered"]:
            return {"healed": False, "reason": "not_registered", "error": None}
        if not status["approved"]:
            return {"healed": False, "reason": "disabled_by_user", "error": None}
        if status["path_matches"]:
            return {"healed": False, "reason": "up_to_date", "error": None}
        old_cmd = status["command"]
        new_cmd = status["expected_command"]
        try:
            self.backend.set_value(RUN_KEY_PATH, self.value_name, new_cmd, REG_SZ)
            return {
                "healed": True,
                "reason": "updated",
                "old_command": old_cmd,
                "new_command": new_cmd,
                "error": None,
            }
        except Exception as exc:
            return {
                "healed": False,
                "reason": "write_error",
                "old_command": old_cmd,
                "new_command": new_cmd,
                "error": str(exc),
            }
