+++
id = "2026-12-22-source-routing-tabs"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 增加调用来源路由配置

## 目标

在现有会话路由弹窗中增加“会话路由”和“调用来源路由”两个标签页，让指定会话与指定调用来源都可以选择后续供应商，并复用现有备用节点切换和重试逻辑。

## 现状

当前会话路由仅保存 `thread_id -> provider_id`。调用来源只参与 Key 校验、请求归属和用量统计，不能参与供应商选择。将调用来源直接混入会话下拉框会混淆两种对象，也无法表达来源级路由的保存范围。

## 设计范围

- 在经典版会话路由弹窗中增加两个标签页，默认保持“会话路由”当前操作方式。
- 新增调用来源路由页，加载已配置的调用来源并允许选择跟随全局或固定供应商。
- 新增来源级路由配置 `source_id -> provider_id`，复用现有控制接口鉴权、供应商兼容性校验和持久化设置。
- 请求开始路由时按“会话路由 > 调用来源路由 > 全局当前供应商”优先级选择供应商。
- 来源级固定供应商启用备用节点切换时，继续使用现有备用池、Key 轮转、失败重试和渐进冷却逻辑。
- 来源删除后清理对应来源级路由，既有会话路由保持不变。

## 非目标

- 本次不修复会话下拉框中的“未知会话”名称解析。
- 不改变调用来源 Key、加密、认证和用量统计语义。
- 不修改供应商备用节点池配置和重试参数。
- 不把调用来源和会话合并成同一个下拉选项。

## 兼容性

新增可选的 `source_provider_overrides` 设置字段和来源路由控制接口。没有来源级配置的请求行为保持现状。现有 `session_provider_overrides` 数据继续有效，无数据库迁移要求。

## 风险

- 来源级路由会影响同一来源下的多个会话，需要在界面中明确会话级配置优先。
- 来源 Key 被删除或停用后，旧来源路由不能继续生效，需自动清理或回退全局供应商。
- 来源上下文必须在请求开始路由前可用，否则来源级配置可能无法命中。
- 标签页增加后弹窗高度和窄窗口布局需要回归检查。

## 测试计划

- Python 测试覆盖来源路由设置、读取、清除、删除来源清理、优先级和备用切换。
- Node 测试覆盖标签页切换、来源列表、保存请求、会话优先级提示和来源路由接口调用。
- 运行完整 Python 单测、Node 测试、JS 语法检查、前端构建和 `git diff --check`。
- 不处理未知会话名称，不重启桌面端，由用户手动重启验证实际弹窗和请求路由。

## 实际改动

已在 `local_proxy/core.py` 和 `local_proxy/server.py` 增加来源级路由的读取、保存、清除和来源删除联动，并让统一协议与单协议入口都注册相同的控制接口。

已在 `local_proxy/core.py`、`local_proxy/codex_profile.py`、`local_proxy/claude_profile.py` 和 `local_proxy/shared_settings.py` 接入 `source_provider_overrides` 的加载、持久化和请求开始时的优先级选择。请求上下文中的来源 ID 会在会话路由未覆盖时选用来源路由，备用节点切换、Key 轮换和失败重试沿用既有路由器逻辑。

已在 `proxy_static/classic/index.html`、`proxy_static/classic/app.js` 和 `proxy_static/classic/styles.css` 将路由设置弹窗拆为“会话路由”和“调用来源路由”两个标签页，来源页支持选择调用来源、跟随全局或固定供应商，并提示会话路由优先级。

未知会话名称解析仍保持原状，未纳入本次改动。

## 验证结果

已通过以下验证：

- `python -m unittest tests.test_local_proxy_app tests.test_provider_failover tests.test_proxy_core tests.test_client_sources -q`，246 项通过。
- `node --test tests/local_proxy_console_ui.test.js tests/client_sources_ui.test.js`，18 项通过。
- `node --check proxy_static/classic/app.js` 通过。
- `python -m compileall -q local_proxy` 通过。
- `git diff --check` 通过。
- `python scripts/team_policy.py pre-push` 通过，基线既有失败 0 项，本次无新增失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/125

## 版本选择理由

`minor`，增加调用来源级路由配置和新的用户可见路由能力，同时保持旧会话路由兼容。
