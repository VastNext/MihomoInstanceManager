# Linux 桌面实施记录

## 范围与基线

- 基线：Windows 最新 `6d7ba0d`，保留延迟结果、订阅设置、工作区导航与多语言。
- 目标：Ubuntu 24.04 amd64，GTK3 / WebKit2 4.1，普通登录用户桌面。
- 实施用户级单实例与激活、GTK 剪贴板、XDG 用户数据路径、目录打开、Linux gzip 核心与安全解压、执行权限、无托盘降级、平台文件选择与提示、原生构建与统一 release。
- 不做 macOS、NAS、TUN、root、系统服务或第二套 GUI。Linux 首版禁用未经实际桌面确认的托盘，关闭窗口停止实例并退出。
- 保留既有 `instance_manager.py` 的 fnOS `core_path` 注入及全部未跟踪文件；不读 `.env`、`data`，不运行 `e2e_test.py`，不提交、不推送。

## 阶段与验收

1. 基线检查：阅读两份研究、父级规范及已有 diff；运行 Python/Node 回归记录既有失败。
2. 测试先行：为路径、平台资产、解压限制、权限、目录打开、单实例、剪贴板调度与无托盘行为增加失败测试。
3. 最小实现：Windows 保持既有路径/Win32/ZIP；Linux 使用独立用户目录、文件锁和本地激活通道、GTK 主循环剪贴板与安全退出。
4. 发行：Ubuntu 原生目录包、系统依赖清单；Windows/Linux 独立构建，单一 release 聚合任务。
5. 验证与主会话独立审查：`.venv/Scripts/python.exe -m unittest discover -s tests`、`node --test`，补充可用 Linux 环境验证与差异复核。

## 真实验证门槛

单测/mock 只证明分支契约，不证明真实桌面。需另在 Ubuntu 24.04 桌面验证窗口、中文剪贴板、二次激活、文件选择、目录打开、关闭停止核心及干净系统分发；Wayland 抢焦点受桌面策略限制。没有目标桌面时明确记为未验收，不宣称已公开可用。不擅自安装大型服务。

## 进度与证据

- 2026-12-13 阶段 1：HEAD 已确认 `6d7ba0d`；研究与父级规范已读；项目及祖先 OpenSpec 文件不存在。
- 既有差异：`instance_manager.py` 增加可选 `core_path`，其余 fnOS/packaging/研究文件未跟踪，均保留。
- 调度记录：Paseo `cockpit/gpt-6-luna` 子代理完成开发后仍在后台进行 GTK 行为排查；主会话要求暂停编辑并取消了该代理，随后由主会话独立复审。模型开发 agent 的最终报告也确认当时 Linux 原生打包/桌面验收未完成。
- 阶段 1 结果：Python 208 项通过、8 项跳过（81.910 秒）；Node 161 项全部通过，无基线失败。
- 阶段 2 红灯证据：新增 Linux 测试最初 3 失败、4 错误、1 跳过，分别定位 XDG、核心命名、资产、目录、托盘及缺失适配；修正测试 fixture 后重跑确认仍由缺失实现失败。GTK/界面/构建测试也先观察缺失行为失败。
- 阶段 3：已加入 Linux 文件锁与 Unix 数据报激活、GTK 主循环剪贴板、XDG 数据目录、xdg-open、amd64 gzip/ELF 校验与执行位、失败回滚及无托盘安全退出。
- 阶段 4：新增独立 Linux 构建脚本、中文运行说明，Actions 使用 Windows/Ubuntu 两个原生任务与单独 release 聚合；Linux 包首次由用户显式下载/导入核心，不复用包内可变数据。
- 首轮复审发现 UI 的 Linux 托盘提示使用初始 Windows 平台状态渲染：全局设置内的不可用托盘选项现标注禁用，读取旧设置时固定回退退出行为，并补 Node 回归测试。GitHub Actions Linux 依赖增加 `pywebview[gtk]`；独立通过 PyPI 官方 5.1 元数据显示 GTK extra 包含 `PyGObject`、`PyGObject-stubs`，Qt extra 是不同依赖组。
- GTK 行为复核：仓库 pywebview 5.1 GTK 后端源码显示 `window.show()` 会直接 `show_all()`，`window.restore()` 使用 `glib.idle_add`；关窗事件由 GTK 事件循环触发、GTK 后端销毁路径调度到 idle。secondary activation 通过 `gtk_call` 调度。本地契约测试通过，但并未由真实 GTK 会话验证此结论。
- 真实验证阻塞：`wsl --list --quiet` 无发行版；`docker version` 为 127，命令不存在。无 Linux 原生构建机；Linux 文件锁/socket 的 3 项测试跳过。未运行 GUI、Mihomo 核心、真实数据 E2E、Linux 打包或 Windows 打包，未触发远程 CI/Release。GTK 契约 mock 和本机 GTK 源码检查不能替代 Ubuntu 桌面实测。
- 主会话独立复审完成：确认 `import_core` 在选择现有路径时先前会绕过 ELF/执行位验证，已修复；二次激活时此前在线程中直接操作 GTK 窗口，改为 `gtk_call` 调度；补充进程级激活、竞争、异常退出锁释放测试（目标 Linux CI 执行）。上述复审修正完成后，全量回归通过。
- Linux pip 安装验证限制：PyPI pywebview 5.1 官方元数据确认 `gtk` extra 提供 `PyGObject`。Actions 显式安装此 extra 与系统 GI/WebKit 包；本机不是 Linux，未执行 pip Linux 安装。
- 最终命令：`PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest discover -s tests`：222 项，失败 0，跳过 11，退出 0。跳过项包含 3 项真实 Linux 多进程单实例测试。
- 最终命令：`node --test`：163 项通过，失败 0，退出 0。
- 最终命令：`bash -n build-linux.sh` 与 `git diff HEAD --check`：均通过。没有执行 Linux/Windows 原生打包，不声称分发包已可用。
- 工作区复核：当前没有暂存差异；Linux 改动均未暂存。已存在 fnOS 文件由之前提交 `1c85ff2` 纳入 HEAD，`instance_manager.py` 当前仅为 Linux/CRLF 相关未提交差异。未执行 add/commit/push/reset/checkout。

## 本次文件清单

- `desktop_platform.py`：Linux/Windows 核心名称、精确资产映射、限额 gzip、ELF 校验及平台目录打开。
- `linux_desktop.py`：GTK 主循环调度、剪贴板读写与超时错误。
- `single_instance.py`：保留 Win32 命名事件，新增 Linux 私有目录、文件锁、Unix 数据报激活与清理。
- `portable_config.py`：Linux XDG 用户路径；Windows 绿色路径不变。
- `instance_manager.py`：在既有 fnOS 注入 diff 上叠加核心平台分支、安全导入和目录操作。
- `tray_runtime.py`：Linux 明确禁止未经验证的托盘隐藏，关闭停止实例；激活调度至 GTK。
- `webview_app.py`：GTK 后端、Linux 剪贴板/文件过滤器/目录、平台设置字段。
- `ui-preview.html`：仅针对 Linux 替换系统语言、防火墙与关闭提示，原 Windows/延迟/订阅逻辑保留。
- `build-linux.sh`：Ubuntu amd64 独立暂存目录原生 PyInstaller 构建，不覆盖现有产物或数据。
- `.github/workflows/build.yml`：Windows/Linux 原生测试构建与唯一 release 聚合；未修改独立 fnOS workflow。
- `README.md`、`docs/linux-desktop.md`：中文支持范围、安装构建、数据与安全边界、真实验收清单。
- Linux 手动导入核心只校验 ELF64 amd64 格式，不验证其 Mihomo 身份或发布者签名；仅导入可信来源文件，见 `docs/linux-desktop.md`。
- `tests/test_linux_desktop.py`、`tests/linux_build.test.js`：新增 Linux 分支与发行约束测试。
- `tests/test_core_management.py`、`tests/test_portable_config.py`、`tests/test_tray_runtime.py`、`tests/test_i18n.py`：历史 Windows fixture 显式限定平台，新增模块纳入中英模板校验；不是跳过共享业务测试。
- `tests/test_subscription_update.py`：假核心路径随当前平台获取，不改变订阅行为。
- `tests/ui_preview.test.js`：Linux 提示测试，保留最新 Windows 延迟/订阅/多语言全量用例。
- 本实施记录：范围、红绿证据、每阶段进度、复审与阻塞。

## 交付判断

请求范围内的代码、测试、构建声明和中文说明已落盘，本机回归通过；没有可用非 Paseo subagent，因此最终审查为主会话独立复核，不冒充第二模型审查。Linux 原生构建、文件锁/socket 的真实运行、实际桌面和干净系统分发仍未验证。无 `.env` 或用户数据读取，无真实数据 E2E，无 NAS/Mac/TUN 扩展，无提交推送。新增构建脚本没有下载行为；本轮无需公网访问。
