+++
id = "2026-12-06-configurable-history-limits"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 历史 reasoning 与工具调用保留数量可配置

## 目标

在原有两个开关旁配置历史保留数量；reasoning 默认 260 项，工具调用默认 85 组，保存后对新请求生效。

## 现状

Codex 两套界面只有开启/关闭，开启时固定保留 300 项 reasoning 与 85 组工具调用。独立数量限制不保证所有历史都低于上游总轮数限制，用户需要根据会话调整。

## 设计范围

- 新增 `reasoning_history_limit_count`、`tool_history_limit_count`，默认分别 260、85；Codex 设置 API、持久化和两套界面支持读取、保存。
- 保留现有两个开关；关闭时记住数量，不裁剪；数量接受 1 至 100000 的整数，拒绝布尔值、字符串、浮点数及越界值，校验失败不修改共享设置。
- 普通 Responses 请求按开始时快照数量裁剪，仅变更发送副本；重试沿用快照。工具调用与结果成组删除，未完成调用保留；压缩请求继续保留完整历史。
- 界面分别提供有单位的数字输入，说明当前值，关闭开关时禁用对应输入；不改变客户端的 reasoning effort。

## 非目标

不改总轮数算法，不自动规避所有上游限制，不更改完整日志功能，不重启实际服务，不发送真实上游测试包。

## 兼容性

旧配置缺少数量时使用 260/85，保留开关值。旧 reasoning 默认从 300 降为用户指定的 260。Claude 不提供这两个能力；不影响其请求。新增可选设置，按 minor 计入版本。

## 风险

数量减少可能丢失更多历史推理或工具细节；成对删除和压缩绕过继续保留。数量提高仍可能触发上游限制，界面不承诺通用安全值。前后端必须一致校验，避免无效值导致清空历史或部分保存。

## 测试计划

参数化裁剪的边界、默认值、工具配对与待完成项、压缩绕过；运行设置默认/保存/重载/无效值及不部分写入；单服务与统一服务实际出站、关闭与重试快照；两套 UI 保存回读与隔离交互；完整基线验证、Ruleset、准确 HEAD PR 交付。

## 结构化自审

- 范围：覆盖两项可配数量，reasoning 默认按用户更正使用 260。
- 兼容：保留布尔开关与压缩绕过，旧配置数量缺失时采用明确默认。
- 数据：只裁剪转发副本，工具对和未完成工具行为保持；不改实际用户配置。
- 验证：覆盖真实路由出站、重试快照和拒绝非法数字，避免只测试常量。

## 实际改动

- `local_proxy/protocols/responses_history.py`：reasoning 默认改为 260，两个裁剪函数接受数量参数，严格校验整数范围。
- `local_proxy/shared_settings.py`、`codex_profile.py`：新增两个数量设置，旧配置回退默认，保存/回读与 API 验证；非法数量在共享设置写入前拒绝。
- `local_proxy/core.py`、`server.py`：单服务和统一服务快照数量并贯穿重试转发。
- `proxy_static/classic/index.html`、`app.js` 与 Vue `RuntimeView.vue`：两个开关下增加有单位的数字输入，关闭时禁用并记住值，客户端校验后保存。
- `tests/test_history_limit_counts.py` 与现有历史限制测试：覆盖自定义数量、边界、旧配置、API 原子拒绝、路由出站、重试快照、压缩保留、两套前端保存和非法值。

## 验证结果

- 新增 `.venv\Scripts\python.exe -m unittest tests.test_history_limit_counts -q`：5 项通过。
- `node --test tests/local_proxy_reasoning_history_limit.test.js tests/local_proxy_tool_history_limit.test.js tests/local_proxy_full_request_logging.test.js`：7 项通过。
- `.venv\Scripts\python.exe -m unittest tests.test_history_limit_counts tests.test_reasoning_history_limit tests.test_tool_history_limit tests.test_shared_settings tests.test_codex_profile tests.test_claude_profile tests.test_background_debug tests.test_request_debug tests.test_deepseek_dsml tests.test_deepseek_runtime_conversion -q`：85 项通过。
- `npm run build --prefix proxy_static`：通过。
- 隔离 UI（127.0.0.1:17993、临时数据目录）：初始默认 260/85 且关闭输入禁用；经典开启后改为 240/70 保存；新版回读一致；新版改为 260/85 并关闭保存，刷新仍为 260/85 且禁用。测试页及服务已关闭，端口不再监听；未修改实际服务设置。
- `scripts.team_policy.verify_ruleset`：`agent-delivery-main`（21697881）验证通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：最终完整复跑通过，忽略 4 项基线既有失败，无新增失败；`npm ci`、构建、所有 JS 语法检查均通过。首轮遇当前小时用量矩阵测试的时间边界失败；检查该测试并在同环境对主线重新执行完整基线，没有修改用量功能或豁免新增失败，后续完整复跑通过。完整输出位于本机临时验证日志，不提交生成物。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/104
