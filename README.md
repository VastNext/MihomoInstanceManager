# Mihomo 多实例管理器

**Mihomo Multi-Instance Manager**：一个跨平台桌面管理界面（Windows / Linux / macOS，另提供飞牛 NAS 版），同时运行多个独立 Mihomo 核心进程，各自使用独立订阅、配置与代理端口。三个桌面版共用同一套 HTML 界面与交互，仅按平台替换桌面后端。

<p align="center">
  <img src="assets/app.png" alt="Mihomo 多实例管理器图标" width="96">
</p>

<p align="center"><strong>让不同应用连接各自的 HTTP / SOCKS5 代理入口，而不是反复切换同一份订阅。</strong></p>
<p align="center">A lightweight Mihomo GUI client for Windows, Linux and macOS with multiple instances, independent subscriptions and proxy ports.</p>
<p align="center"><strong>不支持系统代理接管与 TUN 模式 · No system proxy integration or TUN mode</strong></p>
<p align="center">简体中文 · <a href="README.en.md">English</a> · <a href="https://github.com/VastNext/MihomoInstanceManager/releases/latest">下载最新版 / Download</a></p>

[使用教程](docs/使用教程.md) · [项目介绍](docs/项目介绍.md) · [中文文档站](https://vastnext.github.io/MihomoInstanceManager/)

> **管理器自身单实例，不代表 Mihomo 核心单实例。** 同一桌面用户会话只打开一个管理器窗口，窗口内可以同时启动多个核心。项目不接管系统代理、不启用 TUN，也不是 Clash Verge Rev 的替代实现或功能等价版本。

## 简介

Mihomo 多实例管理器提供订阅管理、策略组与节点切换、延迟测试、连接及日志查看等常用代理客户端功能，交互设计参考 [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)，重点面向**多个订阅同时运行、不同应用使用各自代理入口**的场景。

每个实例使用自己的订阅、配置目录、代理端口、控制端口和 Mihomo 进程。应用只需连接指定实例的 HTTP / SOCKS5 端口，即可使用该实例选择的节点。

例如，开发工具连接实例 A 的 `127.0.0.1:17891`，另一个支持代理设置的应用连接实例 B 的 `127.0.0.1:17892`。两者可以使用不同订阅、分别切换节点和停止运行。**远端实际出口是否不同取决于节点与规则**：两个节点可能共用出口，规则也可能将请求直连。

本项目是独立实现，并非 Clash Verge Rev 的官方版本或代码分支；功能范围也不等同于 Clash Verge Rev。当前使用 Python + 系统 WebView 后端（Windows WebView2、Linux GTK/WebKit、macOS Cocoa/WKWebView），发行平台为 Windows amd64、Ubuntu 24.04 amd64、macOS x86_64/arm64，以及飞牛 x86_64 FPK。

## 功能

- **多实例并行**：多个订阅同时运行，分别管理配置、端口与核心进程；共享本机网络和计算资源，不是安全沙箱。
- **订阅与配置管理**：支持 HTTP 或 HTTPS Mihomo / Clash YAML 订阅（HTTP 内容未加密传输）、本地 YAML 与节点列表；运行中可校验新配置并热加载，失败时尝试恢复原配置与节点选择。
- **代理策略**：按订阅配置顺序显示策略组，支持手动选择节点及规则、全局、直连模式。
- **节点延迟测试**：单节点点击重测，批量并发测试显示进度及成功、超时、失败状态。
- **运行状态**：查看连接数、累计流量、连接列表、只读规则和实例日志；支持关闭单条或全部连接。
- **本机与局域网访问**：默认只允许本机使用代理端口，可按实例开启局域网访问；控制 API 始终仅监听 `127.0.0.1`。
- **系统托盘（Windows）**：Windows 支持关窗退出或隐藏到托盘，关闭行为可保存；Linux 与 macOS 首版禁用未经桌面实测的托盘，关闭窗口会停止实例并退出。
- **管理器单窗口运行**：同一桌面用户会话只运行一个管理器；再次启动会唤起已有窗口，不会启动第二份管理器。该限制不影响管理器内多个 Mihomo 核心并行。
- **绿色目录版（Windows）**：核心、配置、日志、设置和 WebView 用户数据存放在 EXE 同级 `data/`，无需安装 Python。
- **Linux / macOS 数据目录**：Linux 使用 XDG（默认 `~/.local/share/mihomo-instance-manager`），macOS 使用 `~/Library/Application Support/MihomoInstanceManager`，不写安装目录或 `.app` 包。
- **内核管理**：CI 发行包默认附带官方 Mihomo compatible 核心；支持更新、手动更换和打开核心目录，可配置本机下载代理。

### 明确不支持

- **系统代理接管**：不会修改 Windows 系统代理。需要在目标应用中手动填写代理地址。
- **TUN 模式**：不会创建虚拟网卡、开启 TUN 或接管整机流量；导入配置时会关闭 TUN。
- 桌面发行覆盖 Windows、Ubuntu 24.04 与 macOS x86_64/arm64，飞牛提供 x86_64 FPK；不承诺其他发行版或架构，也不提供 Clash Verge Rev 的全部功能。

## 下载与使用

1. 从 [Releases](https://github.com/VastNext/MihomoInstanceManager/releases/latest) 下载对应平台包：Windows amd64 ZIP、Ubuntu 24.04 amd64 tar.gz、macOS Intel（x86_64）或 Apple Silicon（arm64）DMG，或飞牛 x86_64 FPK。各平台包与 `SHA256SUMS` 一并发布。
2. 解压到具有写入权限的目录，运行 `MihomoInstanceManager.exe`。
3. 新建实例，填写订阅地址或导入本地 YAML。默认从 `17891` 开始递增分配代理端口，可手动调整。
4. 启动实例，在代理页选择策略组和节点。
5. 复制应用连接地址，例如 `http://127.0.0.1:17891`，填入目标应用的代理设置。HTTP 和 SOCKS5 共用该 mixed port。

需要同时运行两个订阅、为应用填写 HTTP / SOCKS5 地址或排查端口冲突？参见[完整使用教程](docs/使用教程.md)。应用必须主动使用对应代理；本项目不会自动按进程分流整机流量。平台安装与限制见 [Linux 桌面说明](docs/linux-desktop.md)、[macOS 桌面说明](docs/macos-desktop.md) 与 [飞牛说明](packaging/fnos/README.md)。

项目展示名调整为 **Mihomo Multi-Instance Manager / Mihomo 多实例管理器**，仓库地址、`MihomoInstanceManager.exe` 文件名和 `data/` 目录保持不变。

**请保留整个目录，不要单独复制 EXE：**

```text
MihomoInstanceManager/
├── MihomoInstanceManager.exe
├── _internal/                  # 程序运行依赖
└── data/                       # 本机数据，首次运行自动创建所需目录
    ├── core/mihomo.exe          # 独立核心，CI 发行包已附带
    ├── instances/              # 各实例配置、日志与备份
    ├── instances.json
    ├── proxy-settings.json
    ├── tray-settings.json
    └── webview/
```

Windows 需具有可用的 WebView2 Runtime。目录版不需要单文件版的启动解包过程，但 Windows 或 WebView2 运行时自身仍可能产生系统级文件。

## 设置与使用边界

- **下载代理**：在“全局设置”中配置，默认 `http://127.0.0.1:7890`；可改为已运行的本机实例（例如 `http://127.0.0.1:17890`）或显式直连。若所选实例未启动，依赖它的下载会失败。
- **核心位置**：`data/core/mihomo.exe`。可从设置页打开目录或更换核心；更换前请停止实例。核心不嵌入管理器 EXE，便于独立升级。
- **局域网**：开启前确认网络可信并检查防火墙。局域网开关只影响该实例的代理端口，不开放控制 API，也不自动修改防火墙。
- **订阅格式**：暂不支持 Base64 / V2Ray URI 等分享链接列表，也不支持带额外 `listeners` 的配置。自动策略组由 Mihomo 选择出口，手动切换需使用 `select` 组。
- **与其他客户端共存**：不读取或修改 Clash Verge Rev 的配置、核心和数据目录；请避免端口冲突。

### 界面语言与版本状态

从 v0.2.0 起，“全局设置 → 语言 / Language”支持跟随系统语言（`auto`，默认）、简体中文（`zh-CN`）和 English（`en`）。中文系统默认中文，其他系统语言默认英文；选择后点击“保存语言设置”，界面即时更新，窗口原生标题及托盘等启动时文案需重启更新。用户节点名、配置内容和核心原始日志不会被翻译。

### 关闭窗口会停止实例吗？

默认“退出应用”会停止**当前管理器进程启动并仍在跟踪的实例**，不必逐个停止。Windows 选择“隐藏到托盘”后，关窗保留实例运行，托盘菜单“退出”才会停止实例并退出。Linux 与 macOS 首版关闭窗口会直接停止实例并退出，不隐藏到托盘。强制结束、崩溃或其他进程留下的实例不保证能自动清理。

### 数据与备份

`data/` 可能包含订阅地址、节点凭据及日志，请勿公开分享或提交到 Git。移动软件时携带整个程序目录。外部本地 YAML 源文件不包含在内，来源路径也不会随程序移动；请另行备份源文件，迁移后如需更改来源路径，应使用新路径重新创建实例。旧版 `%APPDATA%/MihomoInstanceManager/` 用户应先完全退出旧程序，再备份并复制实例与核心数据到新目录的 `data/`；确认可用后再自行删除旧数据。新版不依赖旧 `core-path.txt` 中的绝对路径。

## 开发与构建

源码运行需 Python 3.10+；CI 使用 Python 3.11。

```powershell
python -m pip install -r requirements.txt
pythonw app.pyw
```

本地构建及测试：

```powershell
.\build.ps1
python -m unittest discover -q
node --test tests/ui_preview.test.js
```

产物位于 `dist/MihomoInstanceManager/`。构建使用暂存目录，只更新管理器与 `_internal/`，保留已有 `data/`；运行中的管理器需先退出。`build.ps1 -IncludeCore` 额外检查本地发行目录中已有核心，不负责下载。

推送 `v*` 标签会触发 GitHub Actions：Windows、Ubuntu 24.04、macOS Intel / Apple Silicon 各自先运行 Python 与 Node 测试，再原生构建平台包；飞牛任务构建并测试 FPK。全部成功后由单一 Release 任务聚合发布 Windows ZIP、Linux tar.gz、macOS 双架构 DMG、fnOS FPK 与 `SHA256SUMS`。任一测试或构建失败不会执行 release 聚合；包中**不包含本机订阅与用户数据**。Windows ZIP 附带官方 compatible 核心，Linux、macOS 首次通过设置下载或导入核心。

## 致谢

- [Mihomo](https://github.com/MetaCubeX/mihomo)：代理核心及控制 API。
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)：代理客户端交互参考。
- [pywebview](https://github.com/r0x0r/pywebview) 与 [pystray](https://github.com/moses-palmer/pystray)：桌面窗口与系统托盘。

随包核心的许可证与源码地址位于 `data/core/`；项目与依赖的授权信息以各自仓库及随包文件为准。

## 其他平台说明

- **Linux 桌面**：Ubuntu 24.04 amd64 GTK/WebKit，见 [Linux 桌面说明](docs/linux-desktop.md)。
- **macOS 桌面**：Intel x86_64 / Apple Silicon arm64，共用同一 HTML 界面；当前为 ad-hoc 签名、未公证，见 [macOS 桌面说明](docs/macos-desktop.md) 与真实验收限制。
- **飞牛 NAS**：x86_64 FPK，包内使用飞牛生命周期与网关鉴权，见 [飞牛打包说明](packaging/fnos/README.md)。

Linux 与 macOS 目前尚未完成真实桌面交互验收，所有平台均不提供 TUN 或系统代理接管。
