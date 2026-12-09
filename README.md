# Mihomo Instance Manager

<p align="center">
  <img src="assets/app.png" alt="Mihomo Instance Manager 图标" width="96">
</p>

<p align="center"><strong>基于 Mihomo 的轻量 Windows 图形化代理客户端，支持多实例、独立订阅与独立端口。</strong></p>
<p align="center">A lightweight Mihomo GUI client for Windows with multiple instances, independent subscriptions and proxy ports.</p>
<p align="center"><strong>不支持系统代理接管与 TUN 模式 · No system proxy integration or TUN mode</strong></p>
<p align="center">简体中文 · <a href="README.en.md">English</a> · <a href="https://github.com/VastNext/MihomoInstanceManager/releases/latest">下载最新版 / Download</a></p>

## 简介

Mihomo Instance Manager 提供订阅管理、策略组与节点切换、延迟测试、连接及日志查看等常用代理客户端功能，交互设计参考 [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)，重点面向**多个订阅同时运行、不同应用使用不同代理出口**的场景。

每个实例使用自己的订阅、配置目录、代理端口、控制端口和 Mihomo 进程。应用只需连接指定实例的 HTTP / SOCKS5 端口，即可使用该实例选择的节点。

本项目是独立实现，并非 Clash Verge Rev 的官方版本或代码分支；功能范围也不等同于 Clash Verge Rev。当前使用 Python + WebView2，发行平台为 Windows amd64。

## 功能

- **多实例并行**：多个订阅同时运行，独立配置、端口与核心进程，互不干扰。
- **订阅与配置管理**：支持 HTTPS Mihomo / Clash YAML 订阅、本地 YAML 与节点列表；运行中可校验新配置并热加载，失败时尝试恢复原配置与节点选择。
- **代理策略**：按订阅配置顺序显示策略组，支持手动选择节点及规则、全局、直连模式。
- **节点延迟测试**：单节点点击重测，批量并发测试显示进度及成功、超时、失败状态。
- **运行状态**：查看连接数、累计流量、连接列表、只读规则和实例日志；支持关闭单条或全部连接。
- **本机与局域网访问**：默认只允许本机使用代理端口，可按实例开启局域网访问；控制 API 始终仅监听 `127.0.0.1`。
- **系统托盘**：支持关窗退出或隐藏到托盘，关闭行为可保存。
- **单实例运行**：同一 Windows 会话只运行一个管理器；再次启动会唤起已有窗口，包括已隐藏到托盘的窗口，不会启动第二份管理器。
- **绿色目录版**：核心、配置、日志、设置和 WebView 用户数据存放在 EXE 同级 `data/`，无需安装 Python。
- **内核管理**：CI 发行包默认附带官方 Mihomo compatible 核心；支持更新、手动更换和打开核心目录，可配置本机下载代理。

### 明确不支持

- **系统代理接管**：不会修改 Windows 系统代理。需要在目标应用中手动填写代理地址。
- **TUN 模式**：不会创建虚拟网卡、开启 TUN 或接管整机流量；导入配置时会关闭 TUN。
- 当前不提供 macOS / Linux 发行包，也不提供 Clash Verge Rev 的全部功能。

## 下载与使用

1. 从 [Releases](https://github.com/VastNext/MihomoInstanceManager/releases/latest) 下载 Windows amd64 ZIP。
2. 解压到具有写入权限的目录，运行 `MihomoInstanceManager.exe`。
3. 新建实例，填写订阅地址或导入本地 YAML。默认从 `17891` 开始递增分配代理端口，可手动调整。
4. 启动实例，在代理页选择策略组和节点。
5. 复制应用连接地址，例如 `http://127.0.0.1:17891`，填入目标应用的代理设置。HTTP 和 SOCKS5 共用该 mixed port。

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

### 关闭窗口会停止实例吗？

默认“退出应用”会停止**当前管理器进程启动并仍在跟踪的实例**，不必逐个停止。选择“隐藏到托盘”后，关窗保留实例运行，托盘菜单“退出”才会停止实例并退出。强制结束、崩溃或其他进程留下的实例不保证能自动清理。

### 数据与备份

`data/` 可能包含订阅地址、节点凭据及日志，请勿公开分享或提交到 Git。移动软件时携带整个程序目录。旧版 `%APPDATA%/MihomoInstanceManager/` 用户应先完全退出旧程序，再备份并复制实例与核心数据到新目录的 `data/`；确认可用后再自行删除旧数据。新版不依赖旧 `core-path.txt` 中的绝对路径。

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

推送 `v*` 标签会触发 GitHub Actions：测试、构建 Windows 目录版、下载并验证官方 compatible 核心，然后发布 Release ZIP。CI 默认附带核心版本、许可证和官方源码地址，**不包含本机订阅与用户数据**；核心下载或验证失败不会发布缺核心的包。

## 致谢

- [Mihomo](https://github.com/MetaCubeX/mihomo)：代理核心及控制 API。
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)：代理客户端交互参考。
- [pywebview](https://github.com/r0x0r/pywebview) 与 [pystray](https://github.com/moses-palmer/pystray)：桌面窗口与系统托盘。

随包核心的许可证与源码地址位于 `data/core/`；项目与依赖的授权信息以各自仓库及随包文件为准。
