+++
id = "2026-12-19-monitor-menu-visibility"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 运行设置中的监控管理菜单开关

## 目标

允许用户在运行设置中开启或关闭“监控管理”导航入口；关闭入口时继续保留监控配置、数据和后台能力。

## 现状

新版 Vue 菜单和经典版菜单都始终显示“监控管理”。运行设置没有控制该菜单的选项。

## 设计范围

- 在 Codex 和 Claude 各自的运行设置中持久化 `show_monitor_management` 布尔设置，默认 `true`，兼容既有设置文件。
- 在经典版和新版运行设置页面提供“显示监控管理”开关，并通过现有运行设置 API 保存。
- 两种界面的导航都按该设置隐藏或显示“监控管理”。如果关闭时当前页面或上次保存的页面是监控管理，回到供应商页并更新页面状态。
- 隐藏菜单只影响导航显示和进入入口，不删除数据、不停用监控。

## 非目标

- 不修改监控检测、供应商管理、数据保留或后台任务。
- 不增加独立的全局共享开关；Codex 与 Claude 控制台各自保存显示偏好。
- 不调整其它导航项或运行设置布局风格。

## 兼容性

既有设置文件缺少该字段时按 `true` 处理，维持升级前菜单可见行为。设置通过当前协议运行设置端点保存；不改变转发请求或监控 API。

## 风险

浏览器可能保存了 `monitor` 为上次打开页面；隐藏菜单后若不校验已保存页面，可能出现无入口的空白视图。新版与经典版都需在设置加载和切换时回退至供应商页。

## 测试计划

- Python 单元测试覆盖默认值、布尔类型校验、持久化和两个协议的运行设置读写。
- JavaScript UI 测试覆盖新版与经典版的菜单可见性、开关保存和隐藏监控页时的回退。
- 执行项目要求的 Python 单测、JS 语法检查和 JS 测试；构建前端并检查工作区差异。

## 实际改动

- `local_proxy/shared_settings.py` 为协议设置加入默认开启的 `show_monitor_management`，并验证其 API 输入必须为布尔值。
- `local_proxy/codex_profile.py`、`local_proxy/claude_profile.py` 读取、返回并持久化该偏好；旧设置文件缺少字段时保持菜单可见。
- `proxy_static/src/components/RuntimeView.vue`、`ViewTabs.vue`、`App.vue` 在新版运行设置中增加开关，控制菜单显示；关闭时将当前页和存储页回到供应商页。
- `proxy_static/classic/index.html`、`app.js` 为经典版增加同一设置，并在恢复已保存页面前读取运行设置。
- `tests/test_shared_settings.py`、`test_codex_profile.py`、`test_claude_profile.py`、`test_conversation_turn_limit.py` 和 `monitor_menu_visibility.test.js` 覆盖默认值、保存、校验以及两种菜单行为。
- `tests/test_claude.py` 和 `test_proxy_core.py` 改为汇总多个前端样式包再检查页面样式，适配已拆分的 CSS 产物。

## 验证结果

- `python scripts/team_policy.py install-hooks`：成功。
- `git fetch origin main`：成功；开发前 `HEAD` 与 `origin/main` 同为 `599f94024d054c67dba7eb025d87d0d3f291ae86`。
- `npm ci --prefix proxy_static`：成功；npm 报告锁定依赖中有 5 条审计告警，本次未变更依赖。
- `npm run build --prefix proxy_static`：成功。
- JavaScript 语法检查：`node --check proxy_static/classic/app.js`、`proxy_static/src/*.js` 和 `provider_status/static/app.js` 均通过。
- `python -m unittest discover -s tests -p "test_*.py"`：810 项通过。
- 遍历运行 `node --test` 对应 `tests/*.test.js`：全部通过，包含两项监控菜单行为测试。
- 修复了运行设置预读和已拆分 CSS 导致的旧测试假设；完整测试复跑通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
