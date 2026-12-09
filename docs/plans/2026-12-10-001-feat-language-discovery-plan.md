---
title: 多实例定位、多语言与公开文档交付
status: active
date: 2026-12-10
---

# 多实例定位、多语言与公开文档交付

## 需求与边界

- 展示名称突出多实例：Mihomo Multi-Instance Manager，中文为 Mihomo 多实例管理器；不修改仓库地址、EXE 名、命名事件和数据目录。
- 仅在真正需要多独立核心或订阅并行的公开 issue 回复，披露作者身份，不重复推广，不绕过锁帖。
- 默认跟随系统语言，设置支持自动、简体中文、英文；持久化并安全回退。系统中文使用中文，其他语言使用英文。
- 翻译应用界面、动态提示、应用错误、窗口及托盘；用户节点名、配置和核心原始日志不翻译。
- 全量测试、独立审查、本地构建与实测通过后推送版本标签并验证发行附件。
- 之后完善 README、场景教程、静态双语文档站与真实项目介绍。不承诺搜索收录或 AI 推荐。
- 不接管系统代理、不支持 TUN、不改用户真实订阅、不停止用户已有代理进程。

## 实施单元与验证

- [x] 独立监督：监督 agent 每十分钟检查实际 git、测试、构建与部署证据。周期任务 `94685e2e`，结束时删除。
- [x] 相关 issue：已回复 #7907，其余候选锁帖或需求不同，未推广。
- [ ] 语言设置：`language_settings.py`、`webview_app.py`、`tray_runtime.py`、`ui-preview.html` 及必要资源；测试 `tests/test_language_settings.py`、前端测试及托盘测试。覆盖系统语言中文/非中文/失败，缺失和非法配置，重启持久化，翻译缺键、插值、安全转义、动态交互和原生界面。
- [ ] 回归与发布：`build.ps1` 资源完整，Python 与 Node 全量通过；独立审查；保护 `data/`，本地 EXE 能启动并显示对应语言、二次启动唤起；发行包包含 compatible 核心、不含本地凭据。
- [ ] 定位与教程：`README.md`、`README.en.md`、`docs/使用教程.md`、`docs/项目介绍.md`。明确管理器单实例与核心多实例的差别，不承诺不同节点一定产生不同公网出口。
- [ ] 双语文档站：`docs/index.html`、`docs/en/index.html`、`docs/site.css`、`docs/.nojekyll`、`docs/sitemap.xml`；`tests/docs_site.test.js` 检查结构与链接。使用 main/docs 静态发布，独立页面标题、描述、canonical、语言互链，窄屏和桌面浏览验证，部署后核实 HTTP 与正文。

## 协作与风险

实现 agent 只改业务与测试；文档 agent 只改 README 与两篇教程；站点 agent 只改站点与站点测试。主 agent 负责整合审查提交、打包发布及部署。监督 agent 只读检查。

共享目录不并发提交；每项只暂存本任务文件。出现未通过测试、构建或部署必须修复，不把部分完成当成功。保留旧版本回滚路径，用户数据不得进入截图、测试输出或公开站点。

## 阶段证据

- 文档站已通过中文桌面、英文 390px 窄屏浏览器截图检查，未见横向溢出；静态站与流水线检查共 10 项通过。
- 独立文档审查发现本地 YAML 源路径迁移说明不足，已补充 README、教程和站点；英文文档入口已指向 `/en/`。
- CI 已增加 Python 显式失败门禁，运行全部 Node 测试；发行附件名对分支和标签的特殊字符做安全替换。
- 仓库 About 和五个相关 Topics 已更新，Discussions 已启用，项目介绍尚未发布。
- 国际化仍在实现中，尚无本轮完整测试、构建或新版本发布通过证据。

## 已取得的外部依据

- GitHub Pages 官方发布源文档：支持从 main 的 `/docs` 发布，`.nojekyll` 禁用 Jekyll。
- 相关需求：https://github.com/clash-verge-rev/clash-verge-rev/issues/7907
- 已发布回复：https://github.com/clash-verge-rev/clash-verge-rev/issues/7907#issuecomment-7562955329

搜索引擎站长工具验证需要站点控制凭据，尚不假定已有授权会话或已收录；如没有可用权限，只交付公开站点和 sitemap，并如实记录限制。
