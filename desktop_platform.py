"""桌面平台核心资产与目录操作。"""
import gzip
import os
import platform
import subprocess
import sys
from pathlib import Path
from language_settings import translate as t


def core_name() -> str:
    return 'mihomo' if sys.platform in ('linux', 'darwin') else 'mihomo.exe'


def core_asset_name(version: str) -> str:
    machine = platform.machine().lower()
    if sys.platform == 'darwin' and machine in ('arm64', 'x86_64'):
        variant = 'arm64' if machine == 'arm64' else 'amd64-compatible'
        return f'mihomo-darwin-{variant}-v{version}.gz'
    if sys.platform not in ('win32', 'linux') or machine not in ('amd64', 'x86_64'):
        raise ValueError(t('当前平台或处理器不受支持。', 'Unsupported desktop platform or CPU.'))
    system, suffix = ('linux', 'gz') if sys.platform == 'linux' else ('windows', 'zip')
    return f'mihomo-{system}-amd64-compatible-v{version}.{suffix}'


def validate_unix_core(path: Path) -> None:
    with path.open('rb') as source:
        header = source.read(64)
    if sys.platform == 'darwin':
        cpu = {'arm64': 0x0100000c, 'x86_64': 0x01000007}.get(platform.machine().lower())
        if (len(header) < 32 or header[:4] != b'\xcf\xfa\xed\xfe'
                or int.from_bytes(header[4:8], 'little') != cpu
                or int.from_bytes(header[12:16], 'little') != 2):
            raise ValueError(t('请选择与当前应用架构一致的 macOS 单架构 Mach-O 可执行文件。',
                               'Choose a single-architecture macOS Mach-O executable matching this app.'))
        return
    if (len(header) < 64 or header[:7] != b'\x7fELF\x02\x01\x01'
            or int.from_bytes(header[16:18], 'little') not in (2, 3)
            or int.from_bytes(header[18:20], 'little') != 62):
        raise ValueError(t('请选择 Linux amd64 ELF 核心文件（不是 EXE、脚本或压缩包）。',
                           'Select a Linux amd64 ELF core (not an EXE, script or archive).'))


def extract_unix_core(source, target: Path, *, limit: int = 250_000_000) -> None:
    # 忽略 gzip 内部文件名，限制解压后的总大小。
    with gzip.GzipFile(fileobj=source) as compressed, target.open('wb') as output:
        total = 0
        while chunk := compressed.read(min(1024 * 1024, limit - total + 1)):
            total += len(chunk)
            if total > limit:
                raise ValueError(t('解压后的核心超过大小限制。', 'Extracted core exceeds the size limit.'))
            output.write(chunk)
    validate_unix_core(target)
    target.chmod(0o700)


def mac_clipboard(text: str | None = None):
    # Finder 启动时不依赖终端的 PATH 或语言环境。
    command = '/usr/bin/pbpaste' if text is None else '/usr/bin/pbcopy'
    try:
        result = subprocess.run([command], input=None if text is None else text.encode('utf-8'),
                                env={**os.environ, 'LC_ALL': 'en_US.UTF-8'}, capture_output=True,
                                check=True, timeout=5)
        return result.stdout.decode('utf-8') if text is None else None
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise ValueError(t('无法访问系统剪贴板，请确认在 macOS 桌面会话中运行。',
                           'Could not access the system clipboard. Run this in a macOS desktop session.')) from exc


def open_directory(folder: Path) -> None:
    if sys.platform == 'win32':
        subprocess.Popen(['explorer.exe', str(folder)])
    elif sys.platform in ('darwin', 'linux'):
        opener = '/usr/bin/open' if sys.platform == 'darwin' else 'xdg-open'
        try:
            subprocess.run([opener, str(folder)], check=True, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(t('无法打开目录，请检查桌面文件管理器与 xdg-utils。',
                               'Could not open the folder. Check your desktop file manager and xdg-utils.')) from exc
    else:
        raise ValueError(t('当前桌面平台不受支持。', 'This desktop platform is unsupported.'))
