"""Windows 命名事件 / Unix 用户级文件锁与本地激活，不占用 TCP 端口。"""

from __future__ import annotations

import ctypes
import hashlib
import os
import socket
import stat
import sys
import threading
import time
from pathlib import Path
from ctypes import wintypes
from typing import Callable


class SingleInstance:
    def __init__(self, name: str = r"Local\VastNext.MihomoInstanceManager.Activate") -> None:
        self._unix = None
        if sys.platform in ('linux', 'darwin'):
            self._unix = _UnixInstance(name)
            self.is_primary = self._unix.is_primary
            return
        if sys.platform != "win32":
            raise RuntimeError("单实例仅支持 Windows、Linux 和 macOS 桌面。")
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        self._kernel.CreateEventW.restype = wintypes.HANDLE
        self._kernel.SetEvent.argtypes = (wintypes.HANDLE,)
        self._kernel.SetEvent.restype = wintypes.BOOL
        self._kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self._kernel.WaitForSingleObject.restype = wintypes.DWORD
        self._kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        self._kernel.CloseHandle.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        self._handle = self._kernel.CreateEventW(None, False, False, name)
        error = ctypes.get_last_error()
        if not self._handle:
            raise OSError(error, "无法创建单实例唤起事件。")
        self.is_primary = error != 183
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def activate(self) -> None:
        if self._unix is not None:
            return self._unix.activate()
        if not self._kernel.SetEvent(self._handle):
            raise OSError(ctypes.get_last_error(), "无法唤起已运行的管理器。")

    def listen(self, callback: Callable[[], None]) -> None:
        if self._unix is not None:
            return self._unix.listen(callback)
        if not self.is_primary:
            raise RuntimeError("只有主实例可以监听唤起事件。")
        if self._thread is not None:
            return

        def wait() -> None:
            while not self._stop.is_set():
                status = self._kernel.WaitForSingleObject(self._handle, 250)
                if status == 0 and not self._stop.is_set():
                    callback()
                elif status not in (0, 258):
                    break

        self._thread = threading.Thread(target=wait, daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._unix is not None:
            return self._unix.close()
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None


class _UnixInstance:
    """同一用户共享文件锁与私有 Unix 数据报；不占用 TCP 端口。"""

    def __init__(self, name: str) -> None:
        import fcntl
        root = Path('/tmp') / f"mihomo-manager-{os.getuid()}"
        root.mkdir(mode=0o700, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("单实例运行目录必须由当前用户独占，且权限为 0700。")
        key = hashlib.sha256(name.encode()).hexdigest()[:24]
        self._path = root / (key + '.sock')
        self._fd = os.open(root / (key + '.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        self._socket = None
        self._stop = threading.Event()
        self._thread = None
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.is_primary = False
            return
        self.is_primary = True
        try:
            self._path.unlink(missing_ok=True)
            self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            self._socket.bind(str(self._path))
            self._path.chmod(0o600)
            self._socket.settimeout(0.25)
        except Exception:
            self.close()
            raise

    def activate(self) -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
            client.settimeout(0.25)
            for _ in range(20):
                try:
                    client.sendto(b'activate', str(self._path))
                    return
                except (FileNotFoundError, ConnectionRefusedError):
                    time.sleep(0.05)
        raise RuntimeError("已有管理器尚未就绪或已退出，请重新启动。")

    def listen(self, callback: Callable[[], None]) -> None:
        if not self.is_primary:
            raise RuntimeError("只有主实例可以监听唤起事件。")
        if self._thread is not None:
            return

        def wait():
            while not self._stop.is_set():
                try:
                    message = self._socket.recv(64)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if message == b'activate' and not self._stop.is_set():
                    try:
                        callback()
                    except Exception:
                        continue

        self._thread = threading.Thread(target=wait, daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._fd is None:
            return
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._socket is not None:
            self._socket.close()
        if self.is_primary:
            self._path.unlink(missing_ok=True)
        os.close(self._fd)
        self._fd = None
