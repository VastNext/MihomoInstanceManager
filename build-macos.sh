#!/usr/bin/env bash
# 在对应架构的 macOS 上原生构建 .app；数据和核心不写入应用包。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${PYTHON:-$ROOT/.venv-macos/bin/python}"
ARCH="${ARCH:-$(uname -m)}"
if [[ "$(uname -s)" != Darwin ]] || [[ "$ARCH" != arm64 && "$ARCH" != x86_64 ]]; then
  printf '%s\n' '仅支持在 macOS arm64 或 x86_64 上构建同架构应用。' >&2
  exit 1
fi
if ! PYTHON_PATH="$(command -v "$PYTHON" 2>/dev/null)" || [[ ! -x "$PYTHON_PATH" ]]; then
  printf '%s\n' '请先准备 macOS 虚拟环境并安装 requirements.txt。' >&2
  exit 1
fi
PYTHON="$PYTHON_PATH"
"$PYTHON" - "$ARCH" <<'PY'
import platform, sys
machine = platform.machine()
if machine != sys.argv[1]:
    raise SystemExit(f'当前 Python 架构为 {machine}，不能构建 {sys.argv[1]} 应用。')
try:
    import Foundation, AppKit, WebKit, objc  # noqa: F401
except ImportError as exc:
    raise SystemExit(f'缺少 macOS Cocoa 运行时依赖：{exc}')
PY
STAGE="$(mktemp -d "$ROOT/build-macos.XXXXXX")"
ICONSET="$STAGE/MihomoInstanceManager.iconset"
mkdir -p "$ICONSET"
for SIZE in 16 32 128 256 512; do
  DOUBLE=$((SIZE * 2))
  sips -z "$SIZE" "$SIZE" "$ROOT/assets/app.png" --out "$ICONSET/icon_${SIZE}x${SIZE}.png" >/dev/null
  sips -z "$DOUBLE" "$DOUBLE" "$ROOT/assets/app.png" --out "$ICONSET/icon_${SIZE}x${SIZE}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$STAGE/MihomoInstanceManager.icns"
"$PYTHON" -m PyInstaller --noconfirm --clean --windowed --onedir \
  --distpath "$STAGE/dist" --workpath "$STAGE/work" --specpath "$STAGE" \
  --name MihomoInstanceManager --paths "$ROOT" \
  --target-arch "$ARCH" --osx-bundle-identifier com.vastnext.mihomo-instance-manager \
  --icon "$STAGE/MihomoInstanceManager.icns" \
  --hidden-import webview.platforms.cocoa \
  --collect-all webview --collect-all yaml --collect-all PIL \
  --collect-all objc --collect-all AppKit --collect-all Foundation \
  --collect-all WebKit --collect-all PyObjCTools \
  --exclude-module webview.platforms.qt --exclude-module webview.platforms.winforms \
  --exclude-module webview.platforms.edgechromium --exclude-module webview.platforms.gtk \
  --add-data "$ROOT/ui-preview.html:." --add-data "$ROOT/assets:assets" "$ROOT/app.pyw"
APP="$STAGE/dist/MihomoInstanceManager.app"
if [[ ! -d "$APP" ]]; then
  printf '%s\n' 'PyInstaller 未生成预期 .app。' >&2
  exit 1
fi
EXECUTABLE="$APP/Contents/MacOS/MihomoInstanceManager"
if [[ ! -x "$EXECUTABLE" ]]; then
  printf '%s\n' '.app 缺少可执行启动文件。' >&2
  exit 1
fi
if ! lipo -archs "$EXECUTABLE" | grep -qx "$ARCH"; then
  printf '%s\n' '应用二进制架构与目标架构不一致。' >&2
  exit 1
fi
# 默认做 ad-hoc 签名，不具备 Developer ID / 公证身份；真实发布仍须另行签名公证。
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"
printf '%s\n' "构建完成：$APP"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  printf 'app=%s\n' "$APP" >> "$GITHUB_OUTPUT"
fi
