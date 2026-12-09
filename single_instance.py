"""使用 Windows 命名事件实现单实例及二次启动唤起，不占用 TCP 端口。"""

from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Callable


class SingleInstance:
    def __init__(self, name: str = r"Local\VastNext.MihomoInstanceManager.Activate") -> None:
        if sys.platform != "win32":
            raise RuntimeError("单实例窗口唤起目前仅支持 Windows。")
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
        if not self._kernel.SetEvent(self._handle):
            raise OSError(ctypes.get_last_error(), "无法唤起已运行的管理器。")

    def listen(self, callback: Callable[[], None]) -> None:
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
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None
