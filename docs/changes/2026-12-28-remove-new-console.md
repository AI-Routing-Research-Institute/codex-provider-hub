+++
id = "2026-12-28-remove-new-console"
type = "refactor"
release_bump = "minor"
status = "verified"
headline = "控制台统一使用经典界面，移除新版界面和切换选项。旧书签仍可打开控制台。"
+++

# 移除新版控制台和界面选择配置

## 目标

Codex、Claude Code 与独立控制台只提供经典界面，运行设置不再显示、返回或保存界面选择。保留经典界面的完整操作和明暗主题。

## 现状

默认页面由新版 Vue 入口构建，服务端根据共享设置 `console_ui` 或查询参数 `ui` 选择页面。经典入口也通过 Vite 加载 Vue 组件，包含脱敏、用量、分享、来源和请求详情。两个入口当前一起构建和打包。

## 设计范围

- 固定控制台页面及其静态资源，移除独立新版入口、专用组件、样式和构建配置，收拢共用组件的经典分支。
- 移除运行设置的单选项、切换跳转、后端字段及相关校验。旧配置和请求中的废弃字段按未知字段忽略，下一次正常保存时丢弃。
- 同步启动自检、打包资源、使用文档和测试。保留经典页需要的构建及自动化门禁。

## 非目标

不重做经典版布局、主题、监控开关与其他偏好，不改变协议转发、重试、供应商、日志或数据库行为。不改写历史功能说明，不主动改写用户本地配置或触发发布。

## 兼容性

旧链接仍可打开经典控制台，`ui` 参数不再生效。旧配置可直接读取，无需迁移数据。此次调整涉及默认界面和设置选项，按次版本更新（`minor`）处理。运行设置接口不再返回 `console_ui`，依赖该字段的调用方需相应调整。

## 风险

误删经典页引用的组件或样式会影响页面加载、筛选与弹窗。构建后逐个核对静态资源和两平台自检，使用隔离设置检查保留功能。防止历史构建残留仍可访问，防止设置保存误触刷新。

## 测试计划

- 检查单协议及统一入口、旧链接、静态资源、旧配置读取和保存、设置响应与两平台打包自检。
- 更新 JS 行为测试，保留经典界面及共用逻辑的有效覆盖。检查隔离控制台的导航、运行设置、共享组件及明暗主题。
- 执行 `npm ci --prefix proxy_static`、构建、JS 语法、Python 和 JS 全量测试及基线对比，检查完整差异并在同步主线后复验。

### 开发前自审

- 基线与权限已核对。工作区初始干净，基于最新 `origin/main` 的 `76b4b04` 新建 `fix/remove-new-console`，远端 `agent-delivery-main` 规则已启用并要求 PR。
- 范围已核对。新版指运行设置中的 `modern`，经典页面仍使用 `classic-features` 构建入口。保留协议专属 `ui-config` 与显示偏好。
- 兼容与验证已核对。历史字段无需用户清理，以旧设置、旧请求和旧链接覆盖升级路径。仅在隔离目录内验证写操作。

## 实际改动

- `local_proxy/control_ui.py`、`core.py` 和 `server.py` 统一返回 `classic/index.html`，忽略旧链接的界面参数，仅提供经典脚本、样式和两个功能资源。页面和资源均禁止缓存。
- `local_proxy/shared_settings.py` 删除界面选择的默认值、校验、读写和运行设置返回字段。`proxy_static/classic/index.html`、`app.js` 和 `styles.css` 移除单选项与刷新逻辑，将保留的监控入口和快捷操作归到“显示偏好”。
- 删除 `proxy_static/index.html`、`src/App.vue`、`src/main.js` 及新版专用视图、工具和样式。`src/classic-features.js`、`components/MaskingView.vue`、`OriginalPreview.vue`、`RequestTimeline.vue`、`SourcesView.vue` 及配套 CSS 仅保留经典界面所需实现。
- `proxy_static/vite.config.js`、`package.json`、`package-lock.json` 和 `.gitattributes` 去除新版构建和 Tailwind 依赖。开发命令监听功能组件变更。`local_proxy/application.py` 与 `packaging/CodexLocalProxy{,.macos}.spec` 仅检查或打包经典资源。
- `README.md`、`README.en.md` 和 `docs/codex-local-proxy.md` 更新现行使用说明。`tests/test_control_ui.py`、`test_server.py`、`test_proxy_core.py`、`test_shared_settings.py`、两个平台的发布测试与 `tests/*.test.js` 增加升级兼容覆盖，保留经典功能测试。

## 验证结果

- `python -m unittest tests.test_control_ui tests.test_shared_settings tests.test_server tests.test_proxy_core tests.test_macos_release tests.test_windows_release` 通过 196 项。
- `python -m unittest discover -s tests -p "test_*.py"` 通过 873 项。`node --test tests/*.test.js` 首轮发现脱敏记录筛选仍引用已移除的列表、请求详情测试仍要求两个组件。修复并整理测试后，最终 162 项全部通过。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过。包含 `npm ci --prefix proxy_static`、`npm run build --prefix proxy_static`、12 个脚本的 `node --check` 和全量 Python、JS 测试。相对 `76b4b04` 无新增失败，忽略 0 项。构建仅输出 `classic-features.js` 和 `classic-features.css`。
- 通过隔离的用户目录和测试数据库启动本地中转，运行临时 jsdom 检查 `node .build/console-dom-check/check-current.cjs`。Codex 和 Claude Code 的旧链接均返回经典页，三种主题、请求、脱敏、用量、来源及显示偏好正常。保存后无跳转，旧字段清除，端口和局域网开关不变。浏览器宿主无法连接，未核对实际渲染布局。
- `git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/131
