# fnOS x86-64 调试包

当前调试包仅接入 fnOS 统一网关入口，`/app/mihomo-multi-manager/`。**不要用 NAS 根地址或二级反向代理地址直接打开**：旧包版本中 `url` 曾指向应用自身前缀，部分桌面宿主会将它解释为顶级路径（表现为回到桌面首页），并非浏览器登录失效。重新构建和安装本包后，应从飞牛桌面的应用图标启动；HTTP `5666` 和 HTTPS `5667` 来源必须在向导中明确配置，UI 当前入口 Origin 不在名单时写操作会返回 `request_origin_denied`，需先核对 `TRIM_PKGETC/gateway.json`，然后使用应用中心配置更新并重启。

使用目标设备已有的 `/usr/bin/python3`（Linux x86-64 CPython 3.11，用户只读确认目标机为 3.11.2）。不声明 `python312`、不使用系统 PyYAML、不执行 `pip` 或安装系统依赖。主控和服务子进程均以 `-I -S -B` 运行，并从 `app/vendor` 加载固定的 PyYAML 6.0.2；找不到包内模块、版本不符、原生扩展无法加载或解析自检失败时拒绝启动。固件升级到其他 Python 小版本系列后，需要重新选定对应的 wheel 并重新验证，不自动回退到系统包。

## 离线构建

1. 使用 Linux 构建机或隔离的 fnOS 测试环境已有的[飞牛官方 `fnpack`](https://developer.fnnas.com/docs/cli/fnpack/)，无需为本包替换工具。脚本先执行 `fnpack build --help`：必须声明 `--directory`，只有声明 `--nosign` 才传入；像目标机 1.0.0 这样仅声明 `--directory` 的版本使用旧版默认行为。不探测版本号，也不在构建失败后盲目重试。产物仅用于调试，不适用于上架。Windows 版能生成归档，但实测会丢失 Unix 执行位；脚本会拒绝输出这种包。
2. 准备 [Mihomo v1.19.34 Linux amd64 compatible gzip](https://github.com/MetaCubeX/mihomo/releases/download/v1.19.34/mihomo-linux-amd64-compatible-v1.19.34.gz)、[对应提交的 LICENSE 原文](https://raw.githubusercontent.com/MetaCubeX/mihomo/0455d0d28c4526937380505153e65a843d8612e8/LICENSE) 和 [PyYAML 6.0.2 CPython 3.11 Linux x86-64 wheel](https://files.pythonhosted.org/packages/75/e4/2c27590dfc9992f73aabbeb9241ae20220bd9452df27483b6e56d3975cc5/PyYAML-6.0.2-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl)。`build.py` 校验三份文件的固定 SHA-256，构建和启动均不下载。FPK 内核心旁必须有 `LICENSE.mihomo` 和 `SOURCE.mihomo.txt`，许可证缺失、字节不符或归档不含交付材料时不输出 FPK。向他人分发前，另行确认 GPL 对应源码的完整性和交付方式；包内链接不是再分发合规保证。
3. 在仓库根目录运行以下命令，输出目录应预先存在且独立于真实数据。缺少 `fnos_service.py` 时构建会停止，不生成占位 FPK。

```sh
/usr/bin/python3 -B packaging/fnos/build.py --fnpack /path/to/fnpack \
  --core /path/to/mihomo-linux-amd64-compatible-v1.19.34.gz \
  --core-license /path/to/LICENSE \
  --wheel /path/to/PyYAML-6.0.2-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl \
  --output /path/to/isolated-output
```

## GitHub Actions 构建和下载

独立工作流 `.github/workflows/build-fnos.yml`（Actions 中名为 **Build fnOS FPK**）使用 GitHub 托管的 `ubuntu-22.04`、Python 3.11 和 Node 20。`main` 上修改飞牛打包、运行时输入、图标、飞牛测试或该 workflow 时自动运行；推送 `v*` 标签也运行（GitHub 的标签推送不应用 paths 过滤），支持手动触发。**包括标签构建在内都只上传 artifact，不创建或修改 Release**，因此不与 Windows 发版竞争。只授予 `contents: read`，检出不保留凭据，无自托管 runner、NAS 连接、签名密钥或自定义 Secret。

1. 将 workflow 及它引用的源码、`packaging/fnos/`、飞牛测试一起推送到仓库；仅存在于本地的未跟踪文件不会进入 CI。手动触发入口需要 workflow 已存在于默认分支。
2. 打开仓库 **Actions → Build fnOS FPK → Run workflow**，选择包含完整飞牛源码的分支，再点击 **Run workflow**。
3. 等待运行成功，进入该次运行页面底部的 **Artifacts**，下载 `fnos-x86_64-<提交 SHA>-<运行尝试次数>`（需登录 GitHub）。默认保留 14 天，过期后重新触发即可。
4. 解压 GitHub 下载的外层 artifact ZIP，可见项目发行 ZIP 和同名 `.zip.sha256`。先在该目录用 `sha256sum --check *.zip.sha256` 核对项目 ZIP，再解压项目 ZIP，在其中运行 `sha256sum --check SHA256SUMS` 核对 FPK。两份 SHA 也会显示在运行摘要和构建日志中；GitHub 外层 artifact ZIP 不是项目 ZIP，不能拿其字节与项目 ZIP 的 SHA 比较。
5. 项目 ZIP 内包含唯一的 `.fpk`、`SHA256SUMS` 和本说明。按下文隔离验证边界安装测试；CI 成功不表示通过 fnOS 实机验证，也不表示可以上架或已满足再分发合规要求。

CI 只从公网下载固定构建输入，不安装 `requirements.txt` 中的桌面依赖。先校验 fnpack SHA，才赋予执行权限并允许 `build.py` 调用；核心固定 v1.19.34，wheel 和许可证的固定 SHA 统一由现有 `build.py` 校验，校验成功构建后才从该 wheel 离线安装测试所需的 PyYAML。运行 `python -B -m unittest discover -s tests -p 'test_fnos_*.py' -v` 和 `node --test tests/fnos_*.test.js`；通过 `FNOS_TEST_*` 注入四份真实输入，启用原本可跳过的 fnpack 合成载荷构建测试。`build.py` 和产物步骤均检查 FPK 的执行位及核心交付材料，随后复核 ZIP 完整性；任何步骤失败都不上传产物。

### fnpack 固定输入证据

- 来源：[飞牛官方 fnpack 文档](https://developer.fnnas.com/docs/cli/fnpack/)，其中 Linux x86 链接指向 [fnpack-1.3.4-linux-amd64](https://static2.fnnas.com/fnpack/fnpack-1.3.4-linux-amd64)。不使用 `latest` 或第三方镜像。
- 本次实际下载核验：HTTP 200，4,960,440 字节，Linux x86-64 静态 ELF；SHA-256 为 `f1c8579c161b4dea79cbe193343a32a52b238a77312c73ade7672880408a0269`，已锁定在 workflow。
- 这是官方 HTTPS 下载文件的实测 SHA，不是官方发布的签名或独立校验清单；所查官方文档未提供 SHA。上游同 URL 内容变化会导致 CI 立即失败，禁止取消校验或构建时自动信任新 hash。升级时应重新核验官方来源、实际下载、审查 SHA 变更并跑完整构建测试。
- 本机公网核验使用 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY=http://127.0.0.1:7890`，`NO_PROXY=localhost,127.0.0.1`。此开发机代理不写入 GitHub 托管 runner，避免把 runner 的回环地址误当成可用代理。

## 隔离验证边界

只在独立测试设备上使用合成订阅和独立应用数据；不替换现有 NAS 服务。配置准确的 `FNOS_GATEWAY_UID` 和浏览器 `FNOS_ORIGIN`，不能猜测网关 UID，也不能以包用户之外的身份启动服务。非 root 且不同于包用户的网关 UID 还需要设备已具备 `setfacl`，并允许其遍历 `target` 路径；不安装工具、不扩大系统目录权限。网关联通、非 root 生命周期、异常退出恢复和升级数据保留要在目标固件上单独验证。

## 升级和卸载前手动备份

### 可信来源与局域网访问

`gateway.json` 的 `origin` 保持兼容旧单字符串，也可显式配置字符串列表，例如 `["http://192.168.50.10:5666", "https://192.168.50.10:5667"]`。`FNOS_ORIGIN` 或向导 `wizard_origin` 输入单个来源或相同的 JSON 列表；保存后手动重启应用。协议、主机和端口必须明确列出，不从 Host、同域关系或请求 Origin 自动扩充信任。来源按主机大小写和默认端口规范化；路径（包括末尾 `/`）、userinfo、查询、片段、`null` 和重复 Origin 请求头均不接受，名单之外的 POST 仍返回 403。所有管理操作仍必须通过网关 UID 和管理员身份校验。

经验证的管理员可显式开启无代理认证的 LAN 访问；保留订阅中已有的 `authentication`，不会自动生成或注入密码，也不修改防火墙。无认证时可达设备均可能使用该代理，请仅在可信网络开启，并由管理员自行限制网络访问范围。创建、更新订阅和启动均不再强制要求代理认证。运行中切换 LAN 仅停止并重启目标实例，成功响应带 `restarted: true`；停止中的实例或无需切换时为 `false`。失败尝试恢复旧配置、清单和原实例，恢复失败会明确报错。本地回归测试不等于真实 Mihomo 或 fnOS 实机验证。

卸载钩子只请求停止服务，不递归删除用户数据。**目标固件是否在升级或卸载时保留包目录尚未验证，不能依赖自动保留。**

1. 在 fnOS 应用中心停止应用，确认停止成功。若提示运行记录归属不明、后端锁被占用或 socket 状态不明，先排查，不要手动删锁、按进程名杀进程或继续卸载。
2. 由设备管理员核实该应用实际的 `TRIM_PKGVAR` 和 `TRIM_PKGETC` 路径。将 `TRIM_PKGVAR/mihomo-multi-manager/` 中的实例数据和 `TRIM_PKGETC/gateway.json`（若存在）分别备份到包目录以外、仅管理员可读的独立位置。备份含订阅、配置和凭据，不放在公开共享目录；检查备份可读且文件完整后，再进行升级或卸载。不备份 `app.sock`、`.fnos-control/` 或 `.fnos-service.lock`。
3. 恢复时，先安装兼容版本并保持停止。核实新安装的包目录和实际包用户，仅将实例数据放回新 `TRIM_PKGVAR/mihomo-multi-manager/`，由管理员恢复其包用户属主及私有权限。网关配置优先通过应用向导重新填写；只有确认原 UID 与访问来源仍适用，才恢复 `gateway.json`。如新目录已有实例，先单独备份，不覆盖混用。启动后核对实例清单和配置，再按需手动启动实例。
