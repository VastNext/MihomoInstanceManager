# Mihomo Instance Manager

<p align="center">
  <img src="assets/app.png" alt="Mihomo Instance Manager icon" width="96">
</p>

<p align="center"><strong>A lightweight Mihomo GUI client for Windows with multiple instances, independent subscriptions and proxy ports.</strong></p>
<p align="center">基于 Mihomo 的轻量 Windows 图形化代理客户端，支持多实例、独立订阅与独立端口。</p>
<p align="center"><strong>No system proxy integration or TUN mode · 不支持系统代理接管与 TUN 模式</strong></p>
<p align="center"><a href="README.md">简体中文</a> · English · <a href="https://github.com/VastNext/MihomoInstanceManager/releases/latest">Download</a></p>

## Overview

Mihomo Instance Manager provides familiar proxy-client tools: subscription management, proxy groups, node selection, latency testing, connections and logs. Its interaction design takes inspiration from [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev), with a focus on **running multiple subscriptions at once and giving different applications independent proxy endpoints**.

Each instance has its own subscription, configuration directory, proxy port, controller port and Mihomo process. Configure an application to use an instance's HTTP / SOCKS5 port to route its traffic through that instance's selected node.

This is an independent implementation, not an official Clash Verge Rev release or code fork, and it does not provide all of Clash Verge Rev's features. The application uses Python and WebView2; releases currently target Windows amd64.

## Features

- **Multiple concurrent instances** with independent configurations, ports and core processes.
- **Subscriptions and configurations** from HTTPS Mihomo / Clash YAML subscriptions, local YAML files or YAML node lists. Running instances support candidate validation and hot reload, with attempted rollback of configuration and node selections on failure.
- **Proxy strategies** in subscription declaration order, with manual node selection and rule, global and direct modes.
- **Latency testing** with clickable per-node retests, concurrent group testing, progress and separate success, timeout and error states.
- **Runtime information** including connection counts, accumulated traffic, active connections, read-only rules and per-instance logs. Close individual connections or all connections.
- **Local and LAN access**: proxy ports are loopback-only by default, with an optional per-instance LAN switch. Controller APIs remain bound to `127.0.0.1`.
- **System tray** with configurable close-to-exit or close-to-tray behavior.
- **Single-instance operation** within a Windows session. Launching the app again restores the existing window, including when it is hidden in the system tray, rather than starting another manager.
- **Portable folder distribution**: cores, configurations, logs, settings and WebView user data stay in `data/` next to the executable. No Python installation is needed for packaged releases.
- **Core management**: CI releases include the official Mihomo compatible build. Update or replace it, open its folder and configure a local download proxy from global settings.

### Intentionally not supported

- **System proxy integration**: the application does not change Windows system proxy settings. Set a proxy explicitly in each target application.
- **TUN mode**: the application does not create a virtual network adapter, enable TUN or route all system traffic. Imported configurations have TUN disabled.
- No macOS / Linux release packages or full feature parity with Clash Verge Rev.

## Download and use

1. Download the Windows amd64 ZIP from [Releases](https://github.com/VastNext/MihomoInstanceManager/releases/latest).
2. Extract it to a writable directory and run `MihomoInstanceManager.exe`.
3. Create an instance using a subscription URL or local YAML. New proxy ports are suggested sequentially from `17891` and can be changed.
4. Start the instance and choose a proxy group and node.
5. Copy its connection URL, such as `http://127.0.0.1:17891`, into your application's proxy settings. HTTP and SOCKS5 share the same mixed port.

**Keep the entire folder together; do not copy only the EXE:**

```text
MihomoInstanceManager/
├── MihomoInstanceManager.exe
├── _internal/                  # Runtime dependencies
└── data/                       # Local data; directories are created as needed
    ├── core/mihomo.exe          # Independent core, included in CI releases
    ├── instances/              # Per-instance configurations, logs and backups
    ├── instances.json
    ├── proxy-settings.json
    ├── tray-settings.json
    └── webview/
```

A working WebView2 Runtime is required on Windows. Folder-based builds avoid one-file startup extraction, although Windows and the WebView2 runtime may still create their own system-level files.

## Settings and limitations

- **Download proxy**: configure it in global settings. The default is `http://127.0.0.1:7890`; use another running local instance, such as `http://127.0.0.1:17890`, or select a direct connection. Downloads fail if the configured proxy instance is not running.
- **Core location**: `data/core/mihomo.exe`. Open the folder or replace the core from settings after stopping instances. The core is distributed separately rather than embedded in the manager executable.
- **LAN access**: use only on trusted networks and check your firewall. The switch affects only the selected instance's proxy port, does not expose its controller API and does not modify firewall rules.
- **Subscription formats**: Base64 / V2Ray URI share-link lists and configurations containing additional `listeners` are not supported. Mihomo controls automatic groups; use a `select` group for manual switching.
- **Coexistence**: the application does not read or modify Clash Verge Rev's configurations, cores or data directories. Avoid conflicting ports.

### Does closing the window stop instances?

The default exit behavior stops instances **started and still tracked by the current manager process**; there is no need to stop them individually. Closing to the tray keeps instances running. Choose Exit from the tray menu to stop instances and quit. Forced termination, crashes and instances left by another process are not guaranteed to be cleaned up automatically.

### Data and backups

`data/` may contain subscription URLs, node credentials and logs. Do not publish it or commit it to Git. Move the entire application folder to carry your data. For older versions using `%APPDATA%/MihomoInstanceManager/`, exit the old application first, back up its data, then copy instance and core files into the new `data/` directory. Delete old data only after verification. The portable version does not rely on absolute paths stored in an old `core-path.txt`.

## Development and builds

Source runs require Python 3.10+; CI uses Python 3.11.

```powershell
python -m pip install -r requirements.txt
pythonw app.pyw
```

Build and test locally:

```powershell
.\build.ps1
python -m unittest discover -q
node --test tests/ui_preview.test.js
```

Output is placed in `dist/MihomoInstanceManager/`. The build script stages the build, updates the manager and `_internal/`, and preserves existing `data/`. Exit the manager before rebuilding. `build.ps1 -IncludeCore` additionally checks for an existing core in the local distribution directory; it does not download one.

Pushing a `v*` tag triggers GitHub Actions to test, build, download and verify the official compatible core, and publish a Release ZIP. CI packages include the core version, license and official source URL, **never local subscriptions or user data**. Core download or verification failures prevent publishing a package without a core.

## Acknowledgments

- [Mihomo](https://github.com/MetaCubeX/mihomo): proxy core and controller API.
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev): proxy-client interaction inspiration.
- [pywebview](https://github.com/r0x0r/pywebview) and [pystray](https://github.com/moses-palmer/pystray): desktop windows and the system tray.

The bundled core's license and source URL are included in `data/core/`. Refer to each project's repository and packaged notices for licensing details.
