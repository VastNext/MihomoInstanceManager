# Mihomo Multi-Instance Manager

**Mihomo 多实例管理器**: a desktop management interface for Windows, Linux and macOS (plus a fnOS NAS package) that runs multiple independent Mihomo core processes, each with its own subscription, configuration and proxy port. All three desktop builds share one HTML interface and interaction model, with platform-specific desktop backends.

<p align="center">
  <img src="assets/app.png" alt="Mihomo Multi-Instance Manager icon" width="96">
</p>

<p align="center"><strong>Give different applications their own HTTP / SOCKS5 endpoints instead of repeatedly switching a single subscription.</strong></p>
<p align="center">基于 Mihomo 的轻量 Windows / Linux / macOS 图形化代理客户端，支持多实例、独立订阅与独立端口。</p>
<p align="center"><strong>No system proxy integration or TUN mode · 不支持系统代理接管与 TUN 模式</strong></p>
<p align="center"><a href="README.md">简体中文</a> · English · <a href="https://github.com/VastNext/MihomoInstanceManager/releases/latest">Download</a></p>

[Usage tutorial (Chinese)](docs/使用教程.md) · [Project introduction (Chinese)](docs/项目介绍.md) · [English documentation](https://vastnext.github.io/MihomoInstanceManager/en/)

> **One manager instance does not mean one Mihomo core instance.** A desktop user session runs one manager window, which can run multiple cores concurrently. The project does not manage system proxy settings or enable TUN, and is not a feature-equivalent replacement for Clash Verge Rev.

## Overview

Mihomo Multi-Instance Manager provides familiar proxy-client tools: subscription management, proxy groups, node selection, latency testing, connections and logs. Its interaction design takes inspiration from [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev), with a focus on **running multiple subscriptions at once and giving different applications independent proxy endpoints**.

Each instance has its own subscription, configuration directory, proxy port, controller port and Mihomo process. Configure an application to use an instance's HTTP / SOCKS5 port to route its traffic through that instance's selected node.

For example, a development tool can use instance A at `127.0.0.1:17891`, while another proxy-aware application uses instance B at `127.0.0.1:17892`. Each can use a different subscription and be switched or stopped separately. **Different public exit IPs are not guaranteed**: nodes may share an exit, and rules may send requests directly.

This is an independent implementation, not an official Clash Verge Rev release or code fork, and it does not provide all of Clash Verge Rev's features. The application uses Python with native system WebView backends (WebView2 on Windows, GTK/WebKit on Linux, Cocoa/WKWebView on macOS). Releases cover Windows amd64, Ubuntu 24.04 amd64, macOS Intel x86_64 and Apple Silicon arm64, plus a fnOS x86_64 FPK.

## Features

- **Multiple concurrent instances** with separately managed configurations, ports and core processes. They share the host's network and computing resources; they are not security sandboxes.
- **Subscriptions and configurations** from HTTP or HTTPS Mihomo / Clash YAML subscriptions (HTTP is unencrypted), local YAML files or YAML node lists. Running instances support candidate validation and hot reload, with attempted rollback of configuration and node selections on failure.
- **Proxy strategies** in subscription declaration order, with manual node selection and rule, global and direct modes.
- **Latency testing** with clickable per-node retests, concurrent group testing, progress and separate success, timeout and error states.
- **Runtime information** including connection counts, accumulated traffic, active connections, read-only rules and per-instance logs. Close individual connections or all connections.
- **Local and LAN access**: proxy ports are loopback-only by default, with an optional per-instance LAN switch. Controller APIs remain bound to `127.0.0.1`.
- **System tray (Windows)** with configurable close-to-exit or close-to-tray behavior. Linux and macOS first releases disable the tray until native desktop verification; closing the window stops instances and exits.
- **One manager window** within a desktop user session. Launching the app again restores the existing window rather than starting another manager. Multiple Mihomo cores can still run inside it.
- **Portable folder distribution (Windows)**: cores, configurations, logs, settings and WebView user data stay in `data/` next to the executable. No Python installation is needed for packaged releases.
- **Linux / macOS data directories**: Linux uses XDG (default `~/.local/share/mihomo-instance-manager`); macOS uses `~/Library/Application Support/MihomoInstanceManager`, outside the `.app` bundle.
- **Core management**: CI releases include the official Mihomo compatible build. Update or replace it, open its folder and configure a local download proxy from global settings.

### Intentionally not supported

- **System proxy integration**: the application does not change Windows system proxy settings. Set a proxy explicitly in each target application.
- **TUN mode**: the application does not create a virtual network adapter, enable TUN or route all system traffic. Imported configurations have TUN disabled.
- Desktop releases cover Windows, Ubuntu 24.04 and macOS x86_64/arm64, with a fnOS x86_64 FPK; other distributions or architectures and full Clash Verge Rev parity are not promised.

## Download and use

1. Download the package for your platform from [Releases](https://github.com/VastNext/MihomoInstanceManager/releases/latest): Windows amd64 ZIP, Ubuntu 24.04 amd64 tar.gz, macOS Intel (x86_64) or Apple Silicon (arm64) DMG, or fnOS x86_64 FPK. Each release includes `SHA256SUMS`.
2. Extract it to a writable directory and run `MihomoInstanceManager.exe`.
3. Create an instance using a subscription URL or local YAML. New proxy ports are suggested sequentially from `17891` and can be changed.
4. Start the instance and choose a proxy group and node.
5. Copy its connection URL, such as `http://127.0.0.1:17891`, into your application's proxy settings. HTTP and SOCKS5 share the same mixed port.

See the [full usage tutorial (Chinese)](docs/使用教程.md) for two-subscription workflows, HTTP / SOCKS5 settings and troubleshooting. Applications must explicitly use their assigned proxies; this project does not automatically route all traffic by process. Platform notes are in the [Linux guide](docs/linux-desktop.md), [macOS guide](docs/macos-desktop.md) and [fnOS packaging README](packaging/fnos/README.md) (Chinese).

The display name is **Mihomo Multi-Instance Manager / Mihomo 多实例管理器**. The repository URL, `MihomoInstanceManager.exe` filename and `data/` directory remain unchanged.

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

### Interface language and release status

Starting with v0.2.0, Settings → 语言 / Language offers Follow system language (`auto`, the default), Simplified Chinese (`zh-CN`) and English (`en`). Chinese systems default to Chinese; other system languages default to English. Click Save Language to update the interface immediately; native window titles and startup-time tray text require a restart. User node names, configuration content and raw core logs are not translated.

### Does closing the window stop instances?

The default exit behavior stops instances **started and still tracked by the current manager process**; there is no need to stop them individually. On Windows, closing to the tray keeps instances running; choose Exit from the tray menu to stop instances and quit. On Linux and macOS first releases, closing the window stops instances and exits without hiding to a tray. Forced termination, crashes and instances left by another process are not guaranteed to be cleaned up automatically.

### Data and backups

`data/` may contain subscription URLs, node credentials and logs. Do not publish it or commit it to Git. Move the entire application folder to carry your data. External local YAML sources are not included and their original paths are not relocated: back them up separately and recreate affected instances from the new source paths if updates fail. For older versions using `%APPDATA%/MihomoInstanceManager/`, exit the old application first, back up its data, then copy instance and core files into the new `data/` directory. Delete old data only after verification. The portable version does not rely on absolute paths stored in an old `core-path.txt`.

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

Pushing a `v*` tag triggers GitHub Actions to run Python and Node tests on Windows, Ubuntu 24.04 and both macOS architectures before each native build; the fnOS job builds and tests the FPK. Only after every job succeeds does a single Release job publish the Windows ZIP, Linux tar.gz, both macOS DMGs, fnOS FPK and `SHA256SUMS`. Any failed test or build prevents the release. CI packages never contain local subscriptions or user data. Windows ZIPs include the official compatible core; Linux and macOS download or import the core from Settings on first use.

## Acknowledgments

- [Mihomo](https://github.com/MetaCubeX/mihomo): proxy core and controller API.
- [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev): proxy-client interaction inspiration.
- [pywebview](https://github.com/r0x0r/pywebview) and [pystray](https://github.com/moses-palmer/pystray): desktop windows and the system tray.

The bundled core's license and source URL are included in `data/core/`. Refer to each project's repository and packaged notices for licensing details.

## Platform notes

- **Linux desktop:** Ubuntu 24.04 amd64 GTK/WebKit — [Linux guide](docs/linux-desktop.md).
- **macOS desktop:** Intel x86_64 and Apple Silicon arm64 using the shared HTML interface; currently ad-hoc signed and not notarized — [macOS guide](docs/macos-desktop.md).
- **fnOS NAS:** x86_64 FPK with fnOS lifecycle and gateway authentication — [fnOS packaging README](packaging/fnos/README.md).

Linux and macOS desktop interaction still requires real-device verification. No platform provides TUN or system-proxy takeover.
