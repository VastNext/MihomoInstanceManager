# Mihomo 实例管理器

一个轻量 Windows 桌面工具，为每个 Mihomo 实例保存独立配置目录和端口，并管理多个核心进程。界面为原生窗口 + WebView 渲染。核心独立保存在程序所在目录的 `data\core\mihomo.exe`，使用官方 `compatible` 构建，兼容不支持 AVX2 的旧 CPU。

## 当前功能

- 从 HTTPS 订阅地址获取 Mihomo/Clash YAML，或导入本地 YAML 文件；订阅 User-Agent 可按服务商要求自定义。
- 为每个实例分配独立的 mixed proxy port 和控制端口。
- 配置包含 `dns.listen` 时，自动为该实例分配独立 DNS 端口并绑定到 `127.0.0.1`。
- 生成每实例独立的配置目录，启动、停止并显示进程状态。
- 管理多个独立运行实例的策略组与节点选择，并切换规则、全局、直连模式。
- 查看活动连接和核心日志，支持关闭单条连接或全部连接。
- 停止或运行中均可更新订阅；运行中先校验候选配置，再热加载，失败时尝试恢复原配置与节点选择；覆盖前保留备份。
- 复制 HTTP 或 SOCKS5 代理地址，打开实例目录查看日志。
- 支持系统托盘：关闭窗口时可选择彻底退出（停止全部实例）或隐藏到托盘继续运行。
- 不修改 Windows 系统代理；为避免实例接管整机流量，导入配置时会关闭该配置的 TUN 开关。
- 不读取 Clash Verge 的目录、进程或数据；不自动接管系统代理或启用 TUN，实例监听 localhost。

持久数据一律写入 EXE 同级的 `data\`：实例配置及日志在 `data\instances\<实例ID>\`，核心在 `data\core\`，托盘设置、下载代理设置和 WebView 用户数据均在 `data\` 下。源码运行时写入项目目录的 `data\`。将整个程序文件夹复制到其他可写目录即可携带数据。

## 运行

### 直接运行源码

需要 Python 3.10+。在项目目录执行：

```powershell
python -m pip install -r requirements.txt
pythonw app.pyw
```

或者双击 `启动管理器.bat`。

### 构建独立 EXE

在 PowerShell 执行：

```powershell
.\build.ps1
```

当前目录已迁入 `data\core\mihomo.exe`，构建脚本只更新管理器和 `_internal\`，不会覆盖该核心。需要在构建时确认核心已在发行目录，可运行 `.\build.ps1 -IncludeCore`；若缺少核心会明确报错，且不会从 C 盘取文件。分发时复制**整个** `dist\MihomoInstanceManager\` 文件夹，核心会作为独立文件随包同行。

生成目录：`dist\MihomoInstanceManager\`，其中 `MihomoInstanceManager.exe` 与 `_internal\` 必须一起保留，不能单独复制 EXE；运行后自动创建同级 `data\`。目录版不会像旧单文件版那样每次启动都向系统临时目录解包。构建使用 `assets\app.ico` 作为程序图标，并打包托盘图标。管理器不把 Mihomo 核心嵌入 EXE；发行时可将单独的官方兼容版核心放入 `data\core\mihomo.exe`，整个文件夹一起复制即可离线使用。重新构建管理器会保留已有 `data\`，不会覆盖核心或订阅。

## 自动发布

推送 `v*` 标签会触发 GitHub Actions：测试、构建 Windows 目录版、下载并运行验证官方 compatible 核心，再发布 Release ZIP。CI 默认包含 `data/core/mihomo.exe`、核心版本、许可证和官方源码地址，不包含任何本机订阅或用户配置。下载或验证核心失败时不会发布缺少核心的发行包。

## 系统托盘与关闭行为

应用启动后会常驻系统托盘，托盘菜单提供「显示窗口」和「退出」两项。

关闭窗口的行为可在“全局设置”切换，保存在 `data\tray-settings.json`：

- `quit`（默认）：彻底退出，调用 `manager.stop_all()` 停止**当前管理器进程启动并仍在跟踪的**全部实例；无需逐个手动停止。
- `minimize`：隐藏到托盘，保留正在运行的实例；从托盘菜单选择「退出」才会停止实例并退出。

强制结束进程、系统崩溃或实例已成为其他管理器进程的遗留进程时，无法保证自动停止这些实例；此类进程可能继续占用端口。

图标为项目原创的绿色多出口图标，源文件与打包资源位于 `assets\`（`app.ico` 多尺寸程序图标、`tray.png` 托盘图标）。

## 订阅要求

远程链接需为 HTTPS，响应内容需是 Mihomo/Clash YAML，至少包含 `proxies` 或 `proxy-providers`。纯节点 YAML 列表也会自动包装成一个可选择节点的最小配置。Base64、V2Ray URI、仅含服务器分享链接的订阅暂不支持。含额外 `listeners` 的配置暂不支持。

代理策略页可选择 `select` 类型的节点策略组并手动切换节点。`url-test`、`fallback` 等自动组由 Mihomo 决定当前节点。运行模式可在规则、全局和直连之间切换。

首次运行后，在“全局设置”点击“下载 / 更新核心”，应用会从 MetaCubeX Mihomo 官方 GitHub Releases 下载 Windows amd64 compatible 核心并安全安装到 `data\core\`。下载代理在设置页修改，默认 `http://127.0.0.1:7890`，可改为 `http://127.0.0.1:17890` 等本机 HTTP 代理或选择直连；核心及地理数据下载严格使用该设置。订阅获取先直连、失败后尝试本机代理。也可用“更换核心”选择已有可执行文件，或打开核心目录自行放入新版核心。

实例配置包含 `GEOIP` / `GEOSITE` 规则时，首次启动会自动经本机代理预下载 `geoip.metadb` 与 `geosite.dat` 到实例目录，避免核心自行下载时直连 GitHub 超时。

当前机器上旧版 `%APPDATA%\MihomoInstanceManager\` 的两个实例、实例目录和官方兼容版核心已**复制**到 `dist\MihomoInstanceManager\data\`，旧 C 盘原件保留作为备份，未删除。旧 `core-path.txt` 是指向 C 盘的绝对路径，因此没有复制；新版固定从自身 `data\core\mihomo.exe` 读取核心。复制到其他电脑时只需带上整个程序目录，不需旧绝对路径。若日后还有其他旧数据需要迁移，先退出程序再复制到 `data\`；含订阅凭据的目录不得公开分享。确认新版的订阅、启动和停止均正常后，再自行决定是否删除 C 盘备份。

## 端口

代理端口为 HTTP 和 SOCKS5 共用的 mixed port。每个实例另有仅监听 `127.0.0.1` 的控制端口。代理端口默认仅允许本机访问；可在“应用连接地址”下方针对单个实例开启局域网访问。开启后同一局域网设备可使用该代理端口，请只在可信网络中使用，并检查 Windows 防火墙；此操作不会对外开放控制 API，也不会自动修改防火墙。程序启动前用 Mihomo `-t` 校验配置，并检查端口占用。
