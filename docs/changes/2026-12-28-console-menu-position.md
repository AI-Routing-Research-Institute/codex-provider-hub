+++
id = "2026-12-28-console-menu-position"
type = "feature"
release_bump = "minor"
status = "verified"
headline = "控制台可在显示偏好中选择顶部菜单或左侧菜单，保存后生效。"
+++

# 控制台菜单栏位置

## 目标

在“运行设置 → 显示偏好 → 界面偏好”中选择顶部或左侧菜单。点击“保存设置”成功后才应用，刷新后保留选择。

## 现状

控制台共用一排顶部导航，窄屏将部分入口放进“更多”。运行设置已有草稿、撤销和保存流程，尚无菜单位置偏好。

## 设计范围

- 复用现有页面入口、选中态、请求计数及监控可见性。宽屏左侧纵向排列，窄屏通过菜单按钮展开左侧导航。
- 菜单位置保存在共享运行设置中，Codex 和 Claude Code 共用。重新读取或成功保存时应用，编辑、撤销及失败时不移动菜单。

## 非目标

不新增第二套控制台，不修改转发、监控、数据库和主题行为，不发布。

## 兼容性

新增可选字段 `menu_position`，取值为 `top` 或 `side`。旧配置默认顶部，旧客户端省略此项时保留原值。无需迁移，新增可选功能采用 `minor`。

## 风险

侧栏可能挤压表格、覆盖操作或导致窄屏入口不可达。保留完整的页面宽度自适应逻辑，检查窄屏展开、键盘关闭和主题对比度。校验无效值后再写入配置。

## 测试计划

覆盖默认值、跨协议持久化、无效值、未保存、撤销、保存失败及成功切换。检查两种菜单的页面切换、窄屏和深浅主题，执行仓库全量验证。

### 开发前自审

- 当前功能分支基于已同步的 `origin/main`（`76b4b04`），保留此前移除新版界面的两次提交。沿用已核验的主线规则，仅本地提交。
- 复用运行设置表单及现有导航，不建立独立的浏览器偏好副本。用隔离数据验证设置保存，避免改动用户配置。

## 实际改动

- `local_proxy/shared_settings.py` 保存、校验并返回共享的 `menu_position`。未配置时使用顶部，旧客户端省略字段时保留已保存值。
- `proxy_static/classic/index.html`、`proxy_static/classic/app.js`、`proxy_static/classic/styles.css` 在界面偏好中加入顶部和左侧选项，沿用表单的修改提示和撤销。只按服务端已保存的值布局，切换后保留当前页面。左侧模式根据可用宽度排列供应商卡片，窄屏用左上角菜单按钮展开导航。
- `tests/test_shared_settings.py` 覆盖默认值、持久化、两个控制台共享、旧客户端和非法值。`tests/local_proxy_console_ui.test.js` 覆盖编辑、撤销、保存失败和成功。`tests/local_proxy_conversation_turn_limit.test.js`、`tests/local_proxy_full_request_logging.test.js` 同步设置表单的测试环境。
- `docs/codex-local-proxy.md` 补充菜单设置路径及保存方法。

## 验证结果

- `python -m unittest tests.test_shared_settings` 通过 10 项。
- `node --test tests/local_proxy_console_ui.test.js tests/local_proxy_conversation_turn_limit.test.js tests/local_proxy_full_request_logging.test.js tests/monitor_menu_visibility.test.js` 通过 21 项。补充保存失败和成功用例后，`node --test tests/local_proxy_console_ui.test.js` 通过 18 项。
- `node .build/menu-preview/check.cjs` 使用隔离的临时测试数据与无头 Chrome，验证编辑、跨页面保留草稿、撤销、保存失败、成功切换、刷新、跨协议共享、监控入口、深浅主题以及 320 至 1440 像素窗口下的导航与卡片布局，均通过。

- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过。依赖安装、构建、JavaScript 语法检查、Python 和 JavaScript 测试通过，基线豁免 0 项，无新增失败。
- `git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/131
