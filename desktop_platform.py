"""桌面平台核心资产与目录操作。"""
import gzip
import platform
import subprocess
import sys
from pathlib import Path
from language_settings import translate as t


def core_name() -> str:
    return 'mihomo' if sys.platform == 'linux' else 'mihomo.exe'


def core_asset_name(version: str) -> str:
    if sys.platform not in ('win32', 'linux') or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise ValueError(t('仅支持 Windows / Linux amd64 桌面。', 'Only Windows / Linux amd64 desktops are supported.'))
    system, suffix = ('linux', 'gz') if sys.platform == 'linux' else ('windows', 'zip')
    return f'mihomo-{system}-amd64-compatible-v{version}.{suffix}'


def validate_linux_core(path: Path) -> None:
    with path.open('rb') as source:
        header = source.read(64)
    if (len(header) < 64 or header[:7] != b'\x7fELF\x02\x01\x01'
            or int.from_bytes(header[16:18], 'little') not in (2, 3)
            or int.from_bytes(header[18:20], 'little') != 62):
        raise ValueError(t('请选择 Linux amd64 ELF 核心文件（不是 EXE、脚本或压缩包）。',
                           'Select a Linux amd64 ELF core (not an EXE, script or archive).'))


def extract_linux_core(source, target: Path, *, limit: int = 250_000_000) -> None:
    # 忽略 gzip 内部文件名，限制解压后的总大小。
    with gzip.GzipFile(fileobj=source) as compressed, target.open('wb') as output:
        total = 0
        while chunk := compressed.read(min(1024 * 1024, limit - total + 1)):
            total += len(chunk)
            if total > limit:
                raise ValueError(t('解压后的核心超过大小限制。', 'Extracted core exceeds the size limit.'))
            output.write(chunk)
    validate_linux_core(target)
    target.chmod(0o700)


def open_directory(folder: Path) -> None:
    if sys.platform == 'win32':
        subprocess.Popen(['explorer.exe', str(folder)])
    elif sys.platform == 'linux':
        try:
            subprocess.run(['xdg-open', str(folder)], check=True, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(t('无法打开目录，请检查桌面文件管理器与 xdg-utils。',
                               'Could not open the folder. Check your desktop file manager and xdg-utils.')) from exc
    else:
        raise ValueError(t('当前桌面平台不受支持。', 'This desktop platform is unsupported.'))
