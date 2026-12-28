# -*- coding: utf-8 -*-
"""Windows 当前用户开机自启管理模块（支持任务计划程序 ONLOGON 极速自启 + HKCU\\Run 双后端协同）。

仅操作当前用户权限范围内的配置，不申请管理员权限：
1. HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
2. HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StartupApproved\\Run
3. 当前用户登录计划任务（GuiweiDesktopStartup，绕过 Explorer 开机延迟与排队）

通过依赖注入 RegistryBackend 与 TaskSchedulerBackend，单元测试可完全在内存中运行，
绝不触碰真实系统注册表或计划任务。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
DEFAULT_VALUE_NAME = "GuiweiDesktop"
DEFAULT_TASK_NAME = "GuiweiDesktopStartup"
STARTUP_FLAG = "--startup"

REG_SZ = 1
REG_BINARY = 3

# Windows StartupApproved\Run 启用态标准 12 字节值（首字节 0x02 表示允许自启）
APPROVED_ENABLED_BYTES = bytes([0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])

_UNSET = object()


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


def resolve_current_user_id() -> str:
    """获取当前 Windows 登录账号标识（DOMAIN\\USER 或 USER），用于普通用户级计划任务。"""
    user = str(os.environ.get("USERNAME") or "").strip()
    domain = str(os.environ.get("USERDOMAIN") or "").strip()
    if domain and user:
        return f"{domain}\\{user}"
    return user


def _build_task_arguments(script_path: Path | str, extra_args: tuple[str, ...] = (STARTUP_FLAG,)) -> str:
    script_str = str(Path(script_path).resolve())
    parts = [f'"{script_str}"']
    for arg in extra_args:
        text = str(arg).strip()
        if not text:
            continue
        if any(ch.isspace() for ch in text) and not (text.startswith('"') and text.endswith('"')):
            parts.append(f'"{text}"')
        else:
            parts.append(text)
    return " ".join(parts)


def build_logon_task_xml(
    pythonw_path: Path | str,
    script_path: Path | str,
    app_dir: Path | str,
    extra_args: tuple[str, ...] = (STARTUP_FLAG,),
    user_id: str | None = None,
) -> str:
    """生成 UTF-16 兼容的 Windows Task Scheduler 1.2 登录即启 XML（免 UAC、支持电池、无超时强杀）。"""
    py_str = str(Path(pythonw_path).resolve())
    args_str = _build_task_arguments(script_path, extra_args)
    dir_str = str(Path(app_dir).resolve())
    uid = resolve_current_user_id() if user_id is None else str(user_id).strip()

    trigger_uid = f"\n      <UserId>{xml_escape(uid)}</UserId>" if uid else ""
    principal_uid = f"\n      <UserId>{xml_escape(uid)}</UserId>" if uid else ""

    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <RegistrationInfo>\n"
        "    <Description>归位桌面收纳盒开机极速自启任务</Description>\n"
        "  </RegistrationInfo>\n"
        "  <Triggers>\n"
        "    <LogonTrigger>\n"
        f"      <Enabled>true</Enabled>{trigger_uid}\n"
        "    </LogonTrigger>\n"
        "  </Triggers>\n"
        "  <Principals>\n"
        '    <Principal id="Author">'
        f"{principal_uid}\n"
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>LeastPrivilege</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>false</AllowHardTerminate>\n"
        "    <StartWhenAvailable>true</StartWhenAvailable>\n"
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>false</Hidden>\n"
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n"
        "    <Priority>5</Priority>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{xml_escape(py_str)}</Command>\n"
        f"      <Arguments>{xml_escape(args_str)}</Arguments>\n"
        f"      <WorkingDirectory>{xml_escape(dir_str)}</WorkingDirectory>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def _strip_xml_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def parse_task_xml_info(xml_text: str) -> dict[str, Any] | None:
    """解析 Windows 计划任务 XML 中的执行命令、参数、工作目录与启用状态。"""
    if not xml_text or not isinstance(xml_text, str):
        return None
    cleaned = xml_text.lstrip("\ufeff").strip()
    if not cleaned:
        return None
    try:
        root = ET.fromstring(cleaned)
    except Exception:
        return None

    command = ""
    arguments = ""
    working_dir = ""
    settings_enabled = True
    trigger_enabled = True

    for elem in root.iter():
        name = _strip_xml_ns(elem.tag)
        if name == "Exec":
            for child in elem:
                cname = _strip_xml_ns(child.tag)
                text = (child.text or "").strip()
                if cname == "Command":
                    command = text
                elif cname == "Arguments":
                    arguments = text
                elif cname == "WorkingDirectory":
                    working_dir = text
        elif name == "Settings":
            for child in elem:
                if _strip_xml_ns(child.tag) == "Enabled":
                    settings_enabled = (child.text or "").strip().lower() != "false"
        elif name == "LogonTrigger":
            for child in elem:
                if _strip_xml_ns(child.tag) == "Enabled":
                    trigger_enabled = (child.text or "").strip().lower() != "false"

    if not command:
        return None
    return {
        "command": command,
        "arguments": arguments,
        "working_directory": working_dir,
        "enabled": bool(settings_enabled and trigger_enabled),
    }


def _decode_schtasks_bytes(raw: bytes) -> str:
    if not raw:
        return ""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw[:64]:
        return raw.decode("utf-16-le", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "mbcs"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


class WindowsTaskSchedulerBackend:
    """真实 Windows 任务计划程序后端（使用 schtasks.exe + UTF-16 XML，免 UAC、零黑窗）。"""

    def __init__(self, schtasks_exe: str | None = None) -> None:
        self.schtasks_exe = schtasks_exe or os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"),
            "System32",
            "schtasks.exe",
        )

    def _run(self, args: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.schtasks_exe, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=15,
            check=False,
        )

    def query(self, task_name: str) -> dict[str, Any] | None:
        proc = self._run(["/Query", "/TN", task_name, "/XML"])
        if proc.returncode != 0:
            return None
        xml_text = _decode_schtasks_bytes(proc.stdout)
        return parse_task_xml_info(xml_text)

    def create_or_update(self, task_name: str, xml_text: str) -> None:
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix="guiwei-task-",
                suffix=".xml",
                delete=False,
            ) as fp:
                fp.write(xml_text.encode("utf-16"))
                tmp_path = Path(fp.name)
            proc = self._run(["/Create", "/TN", task_name, "/XML", str(tmp_path), "/F"])
            if proc.returncode != 0:
                err = _decode_schtasks_bytes(proc.stderr or proc.stdout).strip()
                raise RuntimeError(err or f"schtasks /Create 失败，返回码 {proc.returncode}")
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    def delete(self, task_name: str) -> bool:
        proc = self._run(["/Delete", "/TN", task_name, "/F"])
        if proc.returncode == 0:
            return True
        if self.query(task_name) is None:
            return False
        err = _decode_schtasks_bytes(proc.stderr or proc.stdout).strip()
        raise RuntimeError(err or f"schtasks /Delete 失败，返回码 {proc.returncode}")


class MemoryTaskSchedulerBackend:
    """纯内存计划任务替身，专供自动化测试隔离使用。"""

    def __init__(
        self,
        initial: dict[str, str] | None = None,
        *,
        fail_on_read: Exception | None = None,
        fail_on_write: Exception | None = None,
        fail_on_delete: Exception | None = None,
    ) -> None:
        self._tasks: dict[str, str] = dict(initial or {})
        self.fail_on_read = fail_on_read
        self.fail_on_write = fail_on_write
        self.fail_on_delete = fail_on_delete

    def query(self, task_name: str) -> dict[str, Any] | None:
        if self.fail_on_read is not None:
            raise self.fail_on_read
        xml_text = self._tasks.get(task_name)
        if not xml_text:
            return None
        return parse_task_xml_info(xml_text)

    def create_or_update(self, task_name: str, xml_text: str) -> None:
        if self.fail_on_write is not None:
            raise self.fail_on_write
        self._tasks[task_name] = str(xml_text)

    def delete(self, task_name: str) -> bool:
        if self.fail_on_delete is not None:
            raise self.fail_on_delete
        return self._tasks.pop(task_name, None) is not None

    def get_raw_xml(self, task_name: str) -> str | None:
        return self._tasks.get(task_name)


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
    """归位 Windows 开机自启管理器（协同 HKCU\\Run 与任务计划程序 ONLOGON 极速任务）。"""

    def __init__(
        self,
        app_dir: Path | str,
        *,
        registry_backend: Any | None = None,
        scheduler_backend: Any | None = _UNSET,
        pythonw_path: Path | str | None = None,
        script_path: Path | str | None = None,
        value_name: str = DEFAULT_VALUE_NAME,
        task_name: str = DEFAULT_TASK_NAME,
    ) -> None:
        self.app_dir = Path(app_dir).resolve()
        self.backend = registry_backend if registry_backend is not None else WinregBackend()
        if scheduler_backend is _UNSET:
            if registry_backend is None and os.name == "nt":
                self.scheduler_backend: Any | None = WindowsTaskSchedulerBackend()
            else:
                self.scheduler_backend = None
        else:
            self.scheduler_backend = scheduler_backend
        self.pythonw_path = Path(pythonw_path).resolve() if pythonw_path else resolve_pythonw_path(self.app_dir)
        self.script_path = Path(script_path).resolve() if script_path else (self.app_dir / "desktop.pyw").resolve()
        self.value_name = str(value_name or DEFAULT_VALUE_NAME)
        self.task_name = str(task_name or DEFAULT_TASK_NAME)

    def expected_command(self) -> str:
        return build_startup_command(self.pythonw_path, self.script_path, (STARTUP_FLAG,))

    def expected_task_xml(self) -> str:
        return build_logon_task_xml(self.pythonw_path, self.script_path, self.app_dir, (STARTUP_FLAG,))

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

    def get_scheduled_task(self) -> dict[str, Any] | None:
        if self.scheduler_backend is None:
            return None
        return self.scheduler_backend.query(self.task_name)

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

    def task_matches_current(self, info: dict[str, Any] | None) -> bool:
        if not info or not isinstance(info, dict):
            return False
        if not bool(info.get("enabled", True)):
            return False
        cmd_ok = _norm_win_path(str(info.get("command") or "")) == _norm_win_path(str(self.pythonw_path))
        tokens = split_windows_command(str(info.get("arguments") or ""))
        if not tokens:
            return False
        script_ok = _norm_win_path(tokens[0]) == _norm_win_path(str(self.script_path))
        has_flag = STARTUP_FLAG in tokens[1:]
        wdir = str(info.get("working_directory") or "").strip()
        wdir_ok = (not wdir) or (_norm_win_path(wdir) == _norm_win_path(str(self.app_dir)))
        return bool(cmd_ok and script_ok and has_flag and wdir_ok)

    def get_status(self, *, include_scheduler: bool = True) -> dict[str, Any]:
        expected = self.expected_command()
        fast_registered = False
        fast_enabled = False
        fast_matches = False
        fast_error: str | None = None
        if include_scheduler and self.scheduler_backend is not None:
            try:
                task_info = self.get_scheduled_task()
                if task_info is not None:
                    fast_registered = True
                    fast_enabled = bool(task_info.get("enabled", True))
                    fast_matches = self.task_matches_current(task_info)
            except Exception as exc:
                fast_error = str(exc)

        try:
            cmd = self.get_registered_command()
            approved = self.is_approved()
            registered = bool(cmd)
            if not approved:
                enabled = False
            else:
                enabled = bool((registered and approved) or (fast_registered and fast_enabled))
            return {
                "registered": registered,
                "approved": approved,
                "enabled": enabled,
                "command": cmd,
                "expected_command": expected,
                "path_matches": self.command_matches_current(cmd),
                "fast_task_registered": fast_registered,
                "fast_task_matches": fast_matches,
                "fast_task_error": fast_error,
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
                "fast_task_registered": fast_registered,
                "fast_task_matches": fast_matches,
                "fast_task_error": fast_error,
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
        except Exception as exc:
            return {
                "ok": False,
                "enabled": False,
                "command": cmd,
                "cleared_approved": False,
                "fast_task_ok": False,
                "fast_task_error": None,
                "error": str(exc),
            }

        fast_task_ok = False
        fast_task_error: str | None = None
        if self.scheduler_backend is not None:
            try:
                self.scheduler_backend.create_or_update(self.task_name, self.expected_task_xml())
                fast_task_ok = True
            except Exception as exc:
                fast_task_error = str(exc)

        return {
            "ok": True,
            "enabled": True,
            "command": cmd,
            "cleared_approved": cleared,
            "fast_task_ok": fast_task_ok,
            "fast_task_error": fast_task_error,
            "error": None,
        }

    def disable(self) -> dict[str, Any]:
        fast_task_removed = False
        fast_task_error: str | None = None
        try:
            removed = self.backend.delete_value(RUN_KEY_PATH, self.value_name)
            try:
                self.backend.delete_value(APPROVED_KEY_PATH, self.value_name)
            except Exception:
                pass
            if self.scheduler_backend is not None:
                try:
                    fast_task_removed = bool(self.scheduler_backend.delete(self.task_name))
                except Exception as exc:
                    fast_task_error = str(exc)
            return {
                "ok": True,
                "enabled": False,
                "removed": removed,
                "fast_task_removed": fast_task_removed,
                "fast_task_error": fast_task_error,
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "enabled": self.is_enabled(),
                "removed": False,
                "fast_task_removed": fast_task_removed,
                "fast_task_error": fast_task_error,
                "error": str(exc),
            }

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        return self.enable() if bool(enabled) else self.disable()

    def heal_path_if_needed(self) -> dict[str, Any]:
        """路径自愈与平滑升级：修正变更路径、为旧 Run 项自动补建极速登录计划任务，并尊重任务管理器禁用态。"""
        status = self.get_status()
        if status["error"] is not None:
            return {"healed": False, "reason": "read_error", "error": status["error"]}

        if status["registered"] and not status["approved"]:
            # 用户在任务管理器禁用了自启：不修改 Run，且自动清理残留的极速计划任务
            if self.scheduler_backend is not None and status["fast_task_registered"]:
                try:
                    self.scheduler_backend.delete(self.task_name)
                except Exception:
                    pass
            return {"healed": False, "reason": "disabled_by_user", "error": None}

        if not status["registered"] and not status["fast_task_registered"]:
            return {"healed": False, "reason": "not_registered", "error": None}

        old_cmd = status["command"]
        new_cmd = status["expected_command"]
        run_updated = False
        task_updated = False
        task_error: str | None = None

        if not status["registered"] or not status["path_matches"]:
            try:
                self.backend.set_value(RUN_KEY_PATH, self.value_name, new_cmd, REG_SZ)
                run_updated = True
            except Exception as exc:
                return {
                    "healed": False,
                    "reason": "write_error",
                    "old_command": old_cmd,
                    "new_command": new_cmd,
                    "error": str(exc),
                }

        if self.scheduler_backend is not None and not status["fast_task_matches"]:
            try:
                self.scheduler_backend.create_or_update(self.task_name, self.expected_task_xml())
                task_updated = True
            except Exception as exc:
                task_error = str(exc)

        if run_updated or task_updated:
            return {
                "healed": True,
                "reason": "updated",
                "old_command": old_cmd,
                "new_command": new_cmd,
                "run_updated": run_updated,
                "task_updated": task_updated,
                "fast_task_error": task_error,
                "error": None,
            }
        return {
            "healed": False,
            "reason": "up_to_date",
            "fast_task_error": task_error,
            "error": None,
        }
