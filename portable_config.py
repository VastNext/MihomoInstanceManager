"""桌面持久化路径与核心下载代理配置。

Windows 持久数据放在「程序所在目录 / data」：

- PyInstaller 打包运行（``sys.frozen``）：使用 ``sys.executable`` 的父目录，
  也就是 EXE 所在目录。
- 源码运行：使用本文件所在目录（项目根）。

``sys._MEIPASS`` 只用于定位打包进 EXE 的静态资源，绝不参与持久数据路径。
数据目录不可创建或不可写时直接抛出中文错误，不静默回退到 ``%APPDATA%``；
也不会自动迁移或删除旧 ``%APPDATA%`` 中的数据。
Linux 使用 XDG_DATA_HOME/mihomo-instance-manager，macOS 使用
~/Library/Application Support/MihomoInstanceManager，不写安装目录或应用包。
"""

from __future__ import annotations

from language_settings import translate as t

import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_DOWNLOAD_PROXY = "http://127.0.0.1:7890"
PROXY_SETTINGS_FILENAME = "proxy-settings.json"

# 只允许本机回环地址，避免把核心下载流量交给外部代理。
_LOCAL_PROXY_HOSTS = {"localhost", "127.0.0.1"}
_DIRECT_VALUES = {"", "direct", "none", "off", "direct://"}


class DataDirectoryError(PermissionError):
    """数据目录无法创建或写入；错误文案可直接展示给用户。"""


def is_frozen() -> bool:
    """当前是否由 PyInstaller 等打包为可执行文件。"""
    return bool(getattr(sys, "frozen", False))


def executable_dir() -> Path:
    """程序目录：打包时取 EXE 父目录，源码运行时取项目根目录。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def default_data_dir() -> Path:
    """Windows 保持绿色目录；Linux 使用 XDG，macOS 使用 Application Support。"""
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/MihomoInstanceManager'
    if sys.platform == "linux":
        value = os.environ.get("XDG_DATA_HOME", "")
        base = Path(value) if value and Path(value).is_absolute() else Path.home() / ".local/share"
        return base / "mihomo-instance-manager"
    return executable_dir() / "data"


def resolve_data_dir(data_dir: Path | None = None) -> Path:
    """解析持久数据目录；显式传入的 ``data_dir`` 优先（供测试注入）。"""
    return Path(data_dir) if data_dir is not None else default_data_dir()


def ensure_writable_dir(path: Path) -> Path:
    """创建目录并确认可写，但不改动任何已有业务文件。

    用临时探针文件验证写权限，验证后立即删除；不会覆盖 ``instances``、
    ``core`` 等现有数据。
    """
    target = Path(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DataDirectoryError(
            t("无法创建数据目录：{target}。请将程序放到有写入权限的位置，或以管理员身份运行。（{exc}）",
              "Could not create data directory: {target}. Move the application to a writable location or run as administrator. ({exc})",
              target=target, exc=exc)
        ) from exc
    if not target.is_dir():
        raise DataDirectoryError(t("数据目录路径不是文件夹：{target}", "Data directory path is not a folder: {target}", target=target))
    try:
        with tempfile.NamedTemporaryFile(dir=target, prefix=".write-check-", delete=True):
            pass
    except OSError as exc:
        raise DataDirectoryError(
            t("数据目录不可写：{target}。请检查文件夹权限，或将程序移动到可写目录后重试。（{exc}）",
              "Data directory is not writable: {target}. Check folder permissions or move the application to a writable location. ({exc})",
              target=target, exc=exc)
        ) from exc
    return target


def normalize_proxy_url(value: str | None) -> str | None:
    """把用户输入归一化为本机 HTTP 代理 URL；直连返回 ``None``。

    允许 ``127.0.0.1:17890``、``http://127.0.0.1:17890``、``localhost:7890``
    等写法；只接受 ``http://`` 协议和 ``localhost`` / ``127.0.0.1`` 主机。
    空字符串以及 ``direct`` / ``none`` / ``off`` 表示显式直连。
    """
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _DIRECT_VALUES:
        return None
    candidate = text if "://" in text else f"http://{text}"
    try:
        parts = urlsplit(candidate)
    except ValueError as exc:
        raise ValueError(t("下载代理地址格式无效：{text}", "Invalid download proxy URL: {text}", text=text)) from exc
    if parts.scheme.lower() != "http":
        raise ValueError(t("下载代理只支持 HTTP 代理（http://）。", "Download proxy only supports HTTP (http://)."))
    host = (parts.hostname or "").lower()
    if host not in _LOCAL_PROXY_HOSTS:
        raise ValueError(t("下载代理必须是本机地址（localhost 或 127.0.0.1）。", "Download proxy must be local (localhost or 127.0.0.1)."))
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(t("下载代理地址只能包含主机和端口，例如 127.0.0.1:17890。", "Download proxy URL must contain only a host and port, for example 127.0.0.1:17890."))
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError(t("下载代理端口无效：{text}", "Invalid download proxy port: {text}", text=text)) from exc
    if port is None:
        raise ValueError(t("下载代理必须包含端口，例如 127.0.0.1:17890。", "Download proxy must include a port, for example 127.0.0.1:17890."))
    if not 1 <= port <= 65535:
        raise ValueError(t("下载代理端口必须是 1–65535。", "Download proxy port must be from 1 to 65535."))
    return f"http://{host}:{port}"


def load_download_proxy(path: Path) -> str | None:
    """读取下载代理配置；文件缺失或损坏时回退默认本机代理。"""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return DEFAULT_DOWNLOAD_PROXY
    if not isinstance(payload, dict):
        return DEFAULT_DOWNLOAD_PROXY
    if "download_proxy" not in payload:
        return DEFAULT_DOWNLOAD_PROXY
    value = payload["download_proxy"]
    if value is None:
        return None
    try:
        return normalize_proxy_url(value)
    except ValueError:
        return DEFAULT_DOWNLOAD_PROXY


def save_download_proxy(path: Path, value: str | None) -> None:
    """原子保存下载代理配置；``None`` 表示显式直连。"""
    normalized = normalize_proxy_url(value)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(
        json.dumps({"download_proxy": normalized}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temp.replace(target)
