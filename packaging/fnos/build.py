import argparse
import gzip
import hashlib
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zipfile


PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parents[1]
CORE_SHA256 = "2763f5b414527f7baf6dc57e3f82f3ab561eedf34bfd7c2f2cde1f7e592efe06"
CORE_LICENSE_SHA256 = "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986"
WHEEL_SHA256 = "3ad2a3decf9aaba3d29c8f537ac4b243e36bef957511b4766cb0057d32b0be85"
PAYLOAD = ("fnos_service.py", "fnos.html", "instance_manager.py", "desktop_platform.py", "portable_config.py", "language_settings.py")
TEMPLATES = ("manifest", "config/privilege", "config/resource", "app/control.py", "app/ui/config",
             "cmd/main", "cmd/install_callback", "cmd/config_callback", "cmd/upgrade_init", "cmd/uninstall_init",
             "wizard/install", "wizard/config")
NOOP_HOOKS = ("install_init", "upgrade_callback", "uninstall_callback", "config_init")


def verified(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{path.name} 的 SHA-256 与锁定值不一致。")
    return data


def stage(destination, core_archive, wheel, core_license):
    core = gzip.decompress(verified(core_archive, CORE_SHA256))
    if core[:6] != b"\x7fELF\x02\x01" or core[18:20] != b"\x3e\x00":
        raise ValueError("核心不是 Linux x86-64 ELF 文件。")
    wheel_bytes = verified(wheel, WHEEL_SHA256)
    if not core_license.is_file():
        raise ValueError("缺少固定版本的 Mihomo 许可证；禁止生成 FPK。")
    license_bytes = verified(core_license, CORE_LICENSE_SHA256)
    for item in TEMPLATES:
        target = destination / item
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((PACKAGE / item).read_bytes().replace(b"\r\n", b"\n"))
        target.chmod(0o755 if item.startswith("cmd/") else 0o644)
    for name in NOOP_HOOKS:
        target = destination / "cmd" / name
        target.write_bytes(b"#!/bin/sh\nexit 0\n")
        target.chmod(0o755)
    for item in PAYLOAD:
        shutil.copyfile(ROOT / item, destination / "app" / item)
    binary = destination / "app/bin/mihomo"
    binary.parent.mkdir()
    binary.write_bytes(core)
    binary.chmod(0o755)
    (binary.parent / "LICENSE.mihomo").write_bytes(license_bytes)
    shutil.copyfile(PACKAGE / "SOURCE.mihomo.txt", binary.parent / "SOURCE.mihomo.txt")
    with zipfile.ZipFile(BytesIO(wheel_bytes)) as archive:
        for item in archive.namelist():
            path = PurePosixPath(item)
            if path.is_absolute() or ".." in path.parts or "\\" in item or ":" in item:
                raise ValueError("PyYAML wheel 包含无效路径。")
        archive.extractall(destination / "app/vendor")
    ico = (ROOT / "assets/app.ico").read_bytes()
    images = destination / "app/ui/images"
    images.mkdir()
    files = {64: (destination / "ICON.PNG", images / "icon_64.png"),
             256: (destination / "ICON_256.PNG", images / "icon_256.png")}
    count = struct.unpack_from("<H", ico, 4)[0]
    for width, height, _, _, _, _, size, offset in struct.iter_unpack("<BBBBHHII", ico[6:6 + 16 * count]):
        if width == height and (width or 256) in files:
            png = ico[offset:offset + size]
            pixels = width or 256
            if (len(png) < 24 or not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                    or struct.unpack_from(">II", png, 16) != (pixels, pixels)):
                raise ValueError(f"应用图标缺少有效的 {pixels}×{pixels} PNG 图层。")
            for output in files.pop(width or 256):
                output.write_bytes(png)
    if files:
        raise ValueError("应用图标缺少 64 或 256 像素图层。")


def check_executable_modes(artifact):
    with tarfile.open(artifact) as bundle:
        members = {member.name.removeprefix("./"): member for member in bundle}
        hooks = (member for name, member in members.items() if name.startswith("cmd/") and member.isfile())
        if any(member.mode & 0o111 != 0o111 for member in hooks):
            raise ValueError("FPK 生命周期钩子丢失 Unix 执行位；请在 Linux 上构建。")
        payload, = (member for name, member in members.items() if name.startswith("app.") and member.isfile())
        with tarfile.open(fileobj=bundle.extractfile(payload)) as files:
            installed = {member.name.removeprefix("./").removeprefix("app/"): member for member in files}
            core = installed.get("bin/mihomo")
            if core is None or not core.isfile() or core.mode & 0o111 != 0o111:
                raise ValueError("FPK 核心丢失 Unix 执行位；请在 Linux 上构建。")
            for name, digest in (("LICENSE.mihomo", CORE_LICENSE_SHA256), ("SOURCE.mihomo.txt", None)):
                member = installed.get(f"bin/{name}")
                if member is None or not member.isfile():
                    raise ValueError(f"FPK 缺少核心交付材料：{name}。")
                content = files.extractfile(member).read()
                if (digest and hashlib.sha256(content).hexdigest() != digest
                        or not digest and content != (PACKAGE / name).read_bytes()):
                    raise ValueError(f"FPK 核心交付材料不一致：{name}。")


def fnpack_build_command(fnpack, staging):
    help_output = subprocess.run([fnpack, "build", "--help"], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                                 check=True, timeout=10).stdout
    flags = set(re.findall(r"^\s*(?:-[\w?],\s*)?(--[\w-]+)(?=[\s=,]|$)", help_output, re.MULTILINE))
    if "--directory" not in flags:
        raise ValueError("fnpack build --help 未声明 --directory；请使用支持该参数的飞牛官方 fnpack。")
    return [fnpack, "build", *(["--nosign"] if "--nosign" in flags else []), "--directory", str(staging)]


def main():
    parser = argparse.ArgumentParser(description="构建 fnOS 本地验证用的 FPK。")
    parser.add_argument("--fnpack", default="fnpack")
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--core-license", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_dir():
        parser.error("--output 必须是已存在的独立目录。")
    fnpack = shutil.which(args.fnpack)
    if not fnpack:
        parser.error("找不到 fnpack。")
    missing = [name for name in PAYLOAD if not (ROOT / name).is_file()]
    if missing:
        parser.error("缺少打包源码：" + ", ".join(missing))
    with tempfile.TemporaryDirectory(prefix="fnos-build-", dir=output) as scratch:
        staging = Path(scratch) / "project"
        try:
            command = fnpack_build_command(str(Path(fnpack).resolve()), staging)
            stage(staging, args.core.resolve(), args.wheel.resolve(), args.core_license.resolve())
            subprocess.run(command, cwd=scratch, check=True)
            artifacts = list(Path(scratch).rglob("*.fpk"))
            if len(artifacts) != 1:
                raise ValueError("fnpack 未在隔离构建目录内生成唯一的 FPK。")
            artifact = artifacts[0]
            check_executable_modes(artifact)
        except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as exc:
            parser.error(str(exc))
        target = output / artifact.name
        with target.open("xb") as stream, artifact.open("rb") as source:
            shutil.copyfileobj(source, stream)
        print(target)


if __name__ == "__main__":
    main()
