+++
id = "2026-12-20-provider-management-ui-fix"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 供应商管理页面修正

## 目标

让供应商管理页面按设计统一显示操作入口，编辑窗口只保留当前场景可用的字段，并把多 API Key 管理和页面视觉层级完整落地到经典与新版页面。

## 现状

供应商操作菜单和编辑窗口在经典、新版页面之间不一致。部分页面仍把删除放在编辑窗口，当前供应商的禁用操作提示不统一，编辑窗口存在重复的 API Key 输入区域，高级设置、Key 管理和保存操作的层级不清晰，页面密度和按钮样式也没有对齐设计。

## 设计范围

- 经典和新版供应商卡片统一使用操作菜单；编辑和删除从编辑窗口移到菜单，当前供应商隐藏删除。
- 编辑已有供应商时只显示 Key 列表和多 Key 管理；新增供应商显示首条 Key 输入，避免重复输入框。
- 高级设置默认折叠，名称、Base URL、Key 管理和保存操作保持首屏清晰。
- 统一操作菜单、Key 行、按钮、编辑窗口的间距、颜色、边界和响应式布局。
- 使用实际运行页面的 DOM 树和布局尺寸检查两个控制台入口。

## 非目标

不改变供应商保存接口、重试切换算法、API Key 存储格式、脱敏规则或请求转发行为。

## 兼容性

现有单 Key 配置继续兼容。经典页面和新版页面使用同一组 Key 管理 API，旧供应商数据无需迁移。

## 风险

操作入口移动后，旧的编辑路径可能让用户找不到删除；菜单标题和禁用提示必须清楚。Key 操作是即时保存，编辑窗口的保存按钮只保存供应商基础字段，页面需要明确这个边界。

## 测试计划

执行经典、新版 UI 测试、Key 管理测试、JS 语法检查和前端构建；通过本地控制台实际 DOM 检查菜单项、编辑窗口中 Key 输入的显隐、按钮可用状态、窗口边界和响应式容器。

## 结构化自审

- 授权：用户已明确要求继续修改并手动重启，范围仅限本地代码和验证。
- 边界：不提交、推送或发版，不调用真实供应商请求。
- 数据：API Key 仍由本机控制 API 按需返回，页面列表继续默认掩码。
- 故障：删除当前供应商继续由前端隐藏和后端保护双重限制；Key 操作失败显示错误，不静默丢失。

## 实际改动

- `proxy_static/classic/app.js`：经典页面操作菜单始终显示删除入口；当前供应商显示禁用状态和“请先切换”提示；菜单按钮统一为单字符省略号。
- `proxy_static/src/components/ProvidersView.vue`：新版页面对齐删除入口文案和当前供应商保护逻辑，新增/编辑的 API Key 区域保持场景隔离。
- `proxy_static/classic/index.html`：经典页面静态资源缓存版本更新到 `styles.css?v=34` 和 `app.js?v=40`，确保桌面端加载本次修改。
- `proxy_static/classic/styles.css`、`proxy_static/src/styles.css`：统一供应商工具栏、管理栏、卡片状态、操作菜单、编辑窗口和多 Key 行的间距、边界、背景层级与窄屏布局。
- `tests/local_proxy_console_ui.test.js`、`tests/local_proxy_vue_ui.test.js`：覆盖经典/新版删除入口、当前供应商禁用保护、资源版本号和样式分隔规则。
- `proxy_static/src/components/ProvidersView.vue`：操作菜单改为按稳定 `provider_id` 绑定，状态轮询不会把已打开菜单换成其他供应商。
- `proxy_static/classic/app.js`：经典页面在操作菜单打开时暂缓被动列表重建，关闭菜单后再应用最新状态，避免刷新时锚点漂移。
- `proxy_static/src/components/ProvidersView.vue`、`proxy_static/classic/index.html`、`proxy_static/classic/app.js`：多 Key 编辑区改为统一操作组和同行添加区，清空 Key 改为独立的带说明警告行。

## 验证结果

- `python scripts/team_policy.py install-hooks`：通过。
- `git fetch origin main`：通过；验证时功能分支基于最新 `origin/main`。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：通过；`npm ci`、生产构建、JS 语法检查以及 Python/JS 套件基线对比均通过，基线既有失败 0 项、新增失败 0 项。
- `git diff --check`：通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
