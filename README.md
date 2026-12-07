# Mihomo 实例管理器

一个轻量 Windows 桌面工具，为每个 Mihomo 实例保存独立配置目录和端口，并管理多个核心进程。默认复用 `D:\Software\Clash Verge\verge-mihomo.exe`。

## 当前功能

- 从 HTTPS 订阅地址获取 Mihomo/Clash YAML，或导入本地 YAML 文件；订阅 User-Agent 默认模拟 Clash Verge，并可按服务商要求自定义。
- 为每个实例分配独立的 mixed proxy port 和控制端口。
- 配置包含 `dns.listen` 时，自动为该实例分配独立 DNS 端口并绑定到 `127.0.0.1`。
- 生成每实例独立的配置目录，启动、停止并显示进程状态。
- 更新远程订阅；覆盖配置前会在实例目录保留一份 `config.yaml.bak`。
- 复制 HTTP 或 SOCKS5 代理地址，打开实例目录查看日志。
- 不修改 Windows 系统代理；为避免实例接管整机流量，导入配置时会关闭该配置的 TUN 开关。

每个实例的 `config.yaml`、`mihomo.log` 和备份位于：
`%APPDATA%\MihomoInstanceManager\instances\<实例ID>`。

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

生成文件：`dist\MihomoInstanceManager.exe`。运行时仍需要本机 Mihomo 核心；可在窗口顶部指定 `verge-mihomo.exe`。

## 订阅要求

远程链接需为 HTTPS，响应内容需是 Mihomo/Clash YAML，至少包含 `proxies` 或 `proxy-providers`。纯节点 YAML 列表也会自动包装成一个可选择节点的最小配置。Base64、V2Ray URI、仅含服务器分享链接的订阅暂不支持。含额外 `listeners` 的配置暂不支持。

配置文件包含代理节点凭据；订阅地址和配置仅保存在本机用户目录，请勿公开分享实例目录或日志。

## 端口

代理端口为 HTTP 和 SOCKS5 共用的 mixed port。每个实例另有本机控制端口。实例绑定 `127.0.0.1`，不会向局域网开放。程序启动前用 Mihomo `-t` 校验配置，并检查代理端口和控制端口是否被占用。
