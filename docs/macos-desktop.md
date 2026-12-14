# macOS 桌面版

## 支持边界

目标为使用 Intel（x86_64）或 Apple Silicon（arm64）的 macOS 桌面，使用 PyObjC 的 Cocoa / WKWebView 后端。三个桌面平台共用同一份 `ui-preview.html` 和桥接交互，只替换系统剪贴板、单实例、目录打开、核心资产与窗口生命周期等后端实现。不启用 TUN、不修改系统代理、不需要 root，也不提供系统托盘首版降级。

Intel 包在 `macos-15-intel` 原生构建，Apple Silicon 包在 `macos-15` 原生构建；包内不使用 universal2。当前自动化构建与回归通过不等于真实 Mac 桌面交互或 Apple 公证已通过。

## 运行 DMG

1. 从 Release 下载匹配本机芯片的 `*-macos-x86_64.dmg` 或 `*-macos-arm64.dmg`。
2. 打开 DMG，将 `MihomoInstanceManager.app` 拖入 Applications。不要只复制应用包内部的可执行文件。
3. 首次启动时若 Gatekeeper 阻止未公证应用，请使用 Finder 的“打开”确认，或由维护者提供 Developer ID 签名并公证后的版本。不要关闭系统安全机制。

**当前签名状态：**自动构建只做 ad-hoc 签名，未做 Apple Developer ID 签名、hardened runtime 与公证。ad-hoc 包适合本地构建与开发验证，不应当当作面向陌生用户的可信公开发行包。正式分发前必须准备 Apple 开发者证书，完成签名、公证与票据验证。

macOS 包不附带核心。首次进入“全局设置”下载官方核心（Intel 使用 `mihomo-darwin-amd64-compatible-v版本.gz`，Apple Silicon 使用 `mihomo-darwin-arm64-v版本.gz`），或选择同架构的本地 Mach-O 可执行核心。导入只检查文件头为对应架构的单架构 64 位 Mach-O，不代表它确为 Mihomo 或来自受信任发布者；只导入可信核心。压缩包上限 150 MB，解压后上限 250 MB，校验失败保留原核心。

核心下载默认使用 `http://127.0.0.1:7890`。如本机无运行中的下载代理，在“全局设置”留空保存表示直连，或填写已有本地 HTTP 代理。下载失败不会自动绕过所配置的代理。

## 数据与生命周期

- 数据目录：`~/Library/Application Support/MihomoInstanceManager`，配置、实例、核心与 WebView 数据均在应用包外；不要把可变数据写入 `.app`，也不自动迁移 Windows 数据。
- 单实例：同一 macOS 用户在同一 `/tmp` 私有目录下使用文件锁与 Unix 数据报，不占 TCP 端口，多个副本不能同时运行。再次启动会尝试唤起并显示已有窗口。Dock 重开与系统模拟器焦点行为仍须实机验证。
- 关闭窗口：首版禁用托盘；关闭窗口会停止当前管理器启动的全部实例并退出。旧设置里的“隐藏到托盘”不能使窗口失联。
- 剪贴板：使用 `/usr/bin/pbcopy`、`/usr/bin/pbpaste` 等系统剪贴板命令（通过系统路径调用），不依赖终端 `PATH`，显式设置 UTF-8 语言环境支持中文和空文本。
- 打开目录：使用 `/usr/bin/open` 传参数列表，不拼 shell；失败给出本地化提示。
- 文件选择：核心导入打开系统文件对话框并允许选择无扩展名的 Mach-O 文件；YAML 导入沿用同一份 HTML 桥接。
- 单实例与剪贴板均不依赖终端登录环境；系统语言跟随优先读取 `NSLocale.preferredLanguages()`，失败才回退 `locale.getlocale()`。

## 源码与原生构建

要求 macOS 15 与 Python 3.11；Python、PyInstaller、PyObjC 与 Xcode 命令行工具需可用：

```bash
python3.11 -m venv .venv-macos
source .venv-macos/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests
node --test
ARCH="$(uname -m)" PYTHON="$PWD/.venv-macos/bin/python" bash build-macos.sh
```

脚本校验 Python 架构等于目标架构，生成 `.icns` 图标，使用 PyInstaller 打包 `.app`，用 `lipo` 校验主程序单架构，进行 ad-hoc 签名并 `codesign --verify --deep --strict`。脚本只用临时构建目录，不清理现有构建或用户数据，不下载核心。正式签名、公证与票据验证不在脚本默认流程内。

GitHub Actions 在 `macos-15-intel`（x86_64）与 `macos-15`（arm64）各自先执行 Python 全量测试与 Node 测试，再原生打包 `.app`、生成并验证 DMG、上传 artifact。只有 Windows、Ubuntu、macOS 双架构和飞牛 FPK 任务全部成功，正式标签才会进入统一 Release，上传平台包与 `SHA256SUMS`。

## 真实验收清单

需要分别在真实 Intel 和 Apple Silicon Mac 上逐项记录：Finder 启动与 Gatekeeper；共享界面、语言切换与重启；中文/空剪贴板；文件选择取消与无扩展名核心选择；打开目录；两个进程并发与二次激活；Dock/关闭/退出；合成 YAML 启动与停止释放端口；核心下载、导入和失败回滚；DMG 拖入 Applications 后从干净用户目录运行；签名、公证、隔离属性与更新核心后的行为。自动化与 CI 构建不能替代这些实验；真实测试前不得宣称 macOS 公开发布已验收。
