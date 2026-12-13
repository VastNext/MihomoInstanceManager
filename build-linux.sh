#!/usr/bin/env bash
# 在 Ubuntu 24.04 amd64 原生构建；不读取或覆盖现有用户数据。
set -euo pipefail
ROOT="$(dirname "$(realpath "$0")")"
PYTHON="${PYTHON:-$ROOT/.venv-linux/bin/python}"
if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
  printf '%s\n' '仅支持 Linux amd64 原生构建。' >&2
  exit 1
fi
if [[ ! -x "$PYTHON" ]]; then
  printf '%s\n' '请先建立 .venv-linux（--system-site-packages）并安装 requirements.txt。' >&2
  exit 1
fi
"$PYTHON" -c "import gi; gi.require_version('Gtk','3.0'); gi.require_version('WebKit2','4.1'); from gi.repository import Gtk, WebKit2"
STAGE="$(mktemp -d "$ROOT/build-linux.XXXXXX")"
"$PYTHON" -m PyInstaller --noconfirm --clean --onedir --windowed \
  --distpath "$STAGE/dist" --workpath "$STAGE/work" --specpath "$STAGE" \
  --name MihomoInstanceManager --paths "$ROOT" \
  --hidden-import webview.platforms.gtk --hidden-import gi.repository.WebKit2 \
  --hidden-import gi.repository.Gtk --hidden-import gi.repository.Gdk \
  --collect-all webview --collect-all yaml --collect-all PIL \
  --exclude-module webview.platforms.qt --exclude-module webview.platforms.winforms \
  --exclude-module webview.platforms.edgechromium \
  --add-data "$ROOT/ui-preview.html:." --add-data "$ROOT/assets:assets" "$ROOT/app.pyw"
cp "$ROOT/docs/linux-desktop.md" "$STAGE/dist/MihomoInstanceManager/Linux说明.md"
chmod u+x "$STAGE/dist/MihomoInstanceManager/MihomoInstanceManager"
printf '%s\n' "构建完成：$STAGE/dist/MihomoInstanceManager"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  printf 'bundle=%s\n' "$STAGE/dist/MihomoInstanceManager" >> "$GITHUB_OUTPUT"
fi
