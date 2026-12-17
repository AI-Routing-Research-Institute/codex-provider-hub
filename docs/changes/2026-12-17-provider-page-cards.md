+++
id = "2026-12-17-provider-page-cards"
type = "feature"
release_bump = "patch"
status = "verified"
+++

# 供应商页卡片布局改版

## 目标

将经典控制台和 Vue 新版的供应商页统一改为用户确认的 B 版信息层级：顶部标题和筛选、用量概览、供应商卡片网格、右侧当前路由详情；管理操作从卡片内按钮组改为贴近卡片右上角的浮层菜单。修正新版卡片的 Token 历史入口，使其外观与卡片统计项一致。

## 现状

经典控制台仍以多列表格呈现供应商，管理操作直接铺在表格末列；Vue 新版已改为卡片网格，但 Token 历史按钮仍继承旧表格按钮的背景、边框和最小高度，视觉上像一块突兀的色板。用户要求整体按最新版本改版，因此两个页面都必须一致。

## 设计范围

- 将经典控制台和 Vue 供应商列表统一为响应式卡片网格，显示当前状态、供应商名称、地址、备用标记、Token、请求次数和最近请求时间。
- 保留用量时间范围、总 Token 概览、搜索、请求历史、分享卡片和现有管理操作；按此前要求移除供应商页中的服务器检测摘要及详情，监控管理页不受影响。
- 管理模式显示新增/导入工具和每卡片“···”按钮；浮层菜单支持切换、备用节点、编辑、模型映射、隐藏/恢复，并适配视口边缘、点击外部、Esc 和关闭按钮。
- 右侧当前路由面板继续展示当前供应商、活动请求、最近状态、认证、协议、自动恢复和旧请求信息。
- 在供应商页提供备用节点自动切换快捷开关，并通过现有重试策略接口保存其值。

## 非目标

- 不调整后端路由、重试算法、API 响应、数据库结构或凭据处理。
- 不重做全局标题栏、导航或其他页面。
- 不更改现有供应商编辑、导入、排序、隐藏及模型映射业务规则。

## 兼容性

沿用已有状态和控制接口；不新增配置格式或迁移。备用切换快捷开关复用当前重试策略对象的全部值，只更新 `failover_enabled`。两个页面共用现有 API，但分别维护原生 DOM 与 Vue 的交互状态；此改动为 UI 视觉和交互调整，版本选择 patch。

## 风险

- 窄窗口下卡片信息和右侧路由面板可能拥挤；使用断点将网格收为单列，并把路由面板移到卡片之后。
- 卡片浮层可能被祖先容器裁切或遮挡；使用全局 Teleport 与 fixed 定位，并按按钮和视口空间计算位置。
- 经典页卡片菜单与其请求历史、健康详情等浮层可能相互遮挡；使用独立菜单状态、fixed 定位，并在关闭或切换卡片时清理状态。
- 快捷开关可能覆盖其他重试参数；提交当前状态中完整策略对象，仅改备用切换字段。
- Token 历史和活动会话详情使用现有弹层，改版需维持其打开、关闭和定位行为。

## 测试计划

- 更新经典页与 Vue UI 行为测试，覆盖卡片统计、快捷开关和浮层菜单动作及关闭方式，并确认 Token 历史按钮不再呈现旧表格底色。
- 执行 Vue UI 测试与 `npm run build --prefix proxy_static`。
- 执行仓库完整验证并检查 `git diff --check`；浏览器检查桌面和窄窗口布局、卡片菜单层级及边缘定位。

## 结构化自审

- 当前分支 `feat/provider-failover-pool` 基于最新 `origin/main`；已有备用切换改动属于当前用户授权任务的一部分，将保留。
- 工作区存在与供应商备用路由相关的未提交文件及一个内容为 4 字节的既有未跟踪文件 `x`；本功能只编辑本说明、经典与 Vue 供应商页、对应静态资源版本和 UI 测试。
- 开发阶段不暂存或提交；用户于本次明确授权提交并合并到远端 main，交付仍排除无关文件且不自动发布。
- 页面统计只读取现有 `status`/`usage` 数据，不在前端伪造请求时间或状态。
- 右侧详情沿用现有真实状态字段；页面改版不改变请求转发或密钥安全边界。

## 实际改动

- `proxy_static/classic/index.html`、`proxy_static/classic/app.js`、`proxy_static/classic/styles.css`：经典供应商表格改为响应式卡片目录，展示名称、地址、备用标记、当前状态、Token、请求次数和最近调用；移除供应商目录内服务器检测展示，并递增资源缓存版本。
- `proxy_static/src/components/ProvidersView.vue`、`proxy_static/src/styles.css`：新版采用相同卡片信息层级，移除供应商页检测摘要和详情；Token 历史入口清除旧表格按钮的背景、边框和最小高度。
- 两个页面的管理操作统一放入卡片右上角菜单，支持切换、备用标记、编辑、模型映射、隐藏和恢复；菜单使用固定定位，支持边缘适配、点击外部、Esc、关闭按钮以及离开页面时清理。
- 供应商页提供备用切换快捷开关，调用现有重试策略接口，保留其他重试参数；不再将“没有旧请求”呈现为警告。
- `tests/local_proxy_vue_ui.test.js`、`tests/classic_usage_features.test.js`、`tests/local_proxy_model_mapping.test.js`：同步卡片入口、统计、备用操作、映射菜单及资源版本的断言。

## 验证结果

- `node --test tests/local_proxy_vue_ui.test.js tests/local_proxy_console_ui.test.js tests/local_proxy_requests.test.js`：49 项通过。
- `node --test tests/classic_usage_features.test.js tests/local_proxy_model_mapping.test.js`：12 项通过。
- `npm run build --prefix proxy_static`：通过。
- `node --check proxy_static/classic/app.js`、`node --check proxy_static/src/classic-features.js`：通过。
- `python scripts/team_policy.py pre-push`：提交 `b751d4caf97cb5e7d8389dce2c12332939aa5c89` 同步主线后重新执行并通过；包含 npm ci、构建、全部语法检查、Python 和 JavaScript 测试，与主线基线对比既有失败 0 项、新增失败 0 项。
- `git diff --check` 和 `git diff --cached --check`：通过。
- `python scripts/team_policy.py verify-ruleset --repo AI-Routing-Research-Institute/codex-provider-hub`：通过，规则集 `agent-delivery-main` 已验证。
- 自动化验证已完成；本轮未完成浏览器现场的窄窗口和菜单边缘目视验收，用户提供的经典页实际运行截图已显示卡片布局及备用切换开关。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/121
