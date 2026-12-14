# Linux 桌面版

## 支持边界

目标为 Ubuntu 24.04 amd64 普通用户桌面，使用 GTK3 和 WebKit2 4.1。不是 NAS 服务、容器后台或 macOS 版本；不启用 TUN、不修改系统代理、不需要 root。保留 Windows 延迟结果、订阅更新、节点切换与中英双语功能。Windows 继续使用绿色目录和原生 Win32 接口。

当前状态：代码与自动化测试已实施，真实 Ubuntu 桌面及分发包尚待验收。CI 原生构建通过也不等于 Wayland/X11 桌面验证通过。

## 运行目录包

Ubuntu 系统依赖：

```bash
sudo apt-get install libgtk-3-0t64 libwebkit2gtk-4.1-0 xdg-utils
tar -xzf MihomoInstanceManager-版本-linux-amd64.tar.gz
./MihomoInstanceManager/MihomoInstanceManager
```

保留目录中的 `_internal` 和静态资源，不能只复制启动文件。在已登录桌面会话中启动，不用 `sudo`。无显示服务器、缺少 GTK/WebKit 或通过纯 SSH 启动不在支持范围内。

Linux 包不附带核心，首次进入全局设置下载官方 `mihomo-linux-amd64-compatible-版本.gz`，或选择已解压的 Linux amd64 ELF 核心。不能选择 Windows EXE、ARM 核心、脚本或 gzip 文件本身。导入后复制到用户数据目录并设置用户执行权限；更新时保留失败回滚。下载限制为压缩包 150 MB、解压后 250 MB，并检查 ELF 格式和架构。这些检查不是数字签名或来源真实性证明；只导入自己信任的程序。

核心下载默认使用 `http://127.0.0.1:7890`。没有运行中的本机代理时，在全局设置显式留空保存，表示直接下载，或者改成已有本机 HTTP 代理端口。失败不会自动绕过配置直连。

## 数据与生命周期

- 默认数据：`${XDG_DATA_HOME}/mihomo-instance-manager`，未设置或不是绝对路径时用 `~/.local/share/mihomo-instance-manager`。配置、实例、可更新核心和 WebView 存储都在该目录，不写程序安装目录。不自动迁移已有 Windows 数据。
- 单实例作用域：同一 Linux 用户共享互斥锁和私有本地激活通道，两个安装副本不能同时操作同一用户实例。异常退出后内核释放锁，下一次启动清理陈旧 socket；锁文件保留，不按 PID 猜测进程存活。
- 二次启动请求显示并恢复已有窗口。Wayland 可能拒绝抢焦点，请通过桌面任务栏选择现有窗口，不承诺绕过合成器策略。
- Linux 首版禁用托盘。窗口关闭将停止本管理器启动的全部核心并退出；旧设置中的“隐藏到托盘”也不能导致失联。设置里尝试保存托盘选项会明确拒绝。
- 剪贴板通过 GTK 主循环访问，支持中文与空文本。退出后保留依赖桌面剪贴板管理器，不能保证没有管理器的会话仍保存文本。
- 打开目录使用 `xdg-open`；失败时检查 `xdg-utils`、默认文件管理器及桌面会话。路径含中文和空格不使用 shell 拼接。
- 开放局域网代理前检查可信网络、防火墙与认证；控制 API 仍只在本机回环。不要做公网端口映射。

## 源码与原生构建

使用系统 Python 3.12 与 GI 系统包，虚拟环境必须允许访问系统包：

```bash
sudo apt-get install python3-venv python3-tk python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1 xdg-utils
/usr/bin/python3 -m venv --system-site-packages .venv-linux
.venv-linux/bin/python -m pip install -r requirements.txt
.venv-linux/bin/python -m unittest discover -s tests
node --test
.venv-linux/bin/python app.pyw
bash build-linux.sh
```

脚本每次使用全新 `build-linux.*` 暂存目录，不清空现有 `dist`、数据或 Windows 包。构建完成会输出目录路径；tar 打包保留执行权限。脚本本身不安装依赖、不下载核心、不创建系统服务。系统依赖不随包完全静态链接，不承诺旧 Ubuntu 或其他发行版。

GitHub Actions 分别在 `windows-latest`、`ubuntu-24.04`、macOS x86_64/arm64 各平台先运行 Python/Node 回归再原生构建，飞牛任务构建并测试 FPK；全部成功后由单独 release 任务聚合产物与校验和。手动触发仅上传产物，不发版。

## 真实验收清单

待在 Ubuntu 24.04 默认 GNOME 的实际 Wayland / X11 会话逐项记录：首次窗口与桥接、中文/空剪贴板及重复写入、取消和选择中文空格路径、文件管理器打开、两个进程并发启动与激活、强退后重启、核心下载/导入/更新回滚、合成 YAML 启停和端口释放、关闭窗口停止全部实例、干净系统目录包运行。不得使用真实订阅或现有用户数据验收，也不能用 mock 或虚拟 X 显示冒充真实桌面证据。
