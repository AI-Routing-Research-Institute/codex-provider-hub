+++
id = "2026-12-21-progressive-provider-cooldown"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 延长并渐进调整备用节点冷却

## 目标

让失效供应商在无限重试期间被暂时跳过，优先使用可用备用节点，同时保留自动回到故障节点的能力。

## 现状

当前总重试可以设置为无限。节点熔断计数主要在请求最终耗尽时更新，单个无限重试请求不会及时触发跨请求熔断。现有冷却配置较短，故障节点容易快速回到轮换队列造成抖动。

## 设计范围

- 保留总重试无限语义，不因节点冷却而结束请求。
- 节点连续失败达到阈值后暂时跳过。默认基础冷却 5 分钟，再次触发依次延长到 15 分钟、30 分钟。
- 保留用户当前设置的失败阈值。只有旧冷却配置短于 5 分钟时提升到 5 分钟基线。
- 节点成功后清除失败计数和冷却状态。
- 冷却中的节点不参与新请求初始选择，也不参与当前请求的备用轮转；其他节点继续处理请求。
- 节点已进入冷却时，立即跳过，不再等待“每节点尝试次数”达到上限；备用节点全冷却但当前节点仍可用时，继续尝试当前节点。
- 冷却结束后自动重新加入备用池。
- 在经典版和 Vue 版重试设置中提供 5、15、30 分钟基础冷却选项，并保留旧配置兼容。

## 非目标

- 不改变备用节点列表、会话指定供应商或 API Key 轮转顺序。
- 不改变客户端已经开始接收输出后的重试边界。
- 不把所有节点不可用变成终止条件，仍按现有无限重试策略继续运行。

## 兼容性

无新增配置字段。`circuit_cooldown_seconds` 继续表示基础冷却时间。旧版低于 300 秒的配置读取时提升到 300 秒，高于 1800 秒的配置截到 1800 秒；用户原有失败阈值及重试次数保持不变。冷却状态仅保存在运行内存中，进程重启后重新累计。

## 风险

冷却过长可能延迟故障节点恢复。通过 5/15/30 分钟阶梯上限、冷却结束自动回池、成功清除状态和仍可用节点继续接请求降低风险。

## 测试计划

- 增加渐进冷却计算、成功清除、旧冷却配置兼容、立即跳过冷却节点以及备用池冷却时继续尝试可用当前节点的测试。
- 验证无限重试仍可跨备用节点持续运行。
- 运行 Python 单测、相关 Node 测试、JS 语法检查、前端构建和 `git diff --check`。

## 实际改动

已完成 `local_proxy/core.py`、经典版 `proxy_static/classic/index.html` / `proxy_static/classic/app.js`、Vue 版 `proxy_static/src/components/SettingsView.vue` 与 `tests/test_provider_failover.py` / `tests/test_proxy_core.py` 修改。每个供应商 API Key 分别维护失败次数、冷却时间和渐进级别。默认 5 分钟，重新达到阈值后延长至 15、30 分钟并封顶。任何已经冷却的节点会立即从本次请求的候选中跳过。若备用节点均冷却但当前节点仍可尝试，请求继续使用当前节点；候选均不可用时等待最早冷却结束。成功请求清除该 Key 的失败次数与冷却级别。经典和 Vue 设置均提供基础冷却档位，旧短冷却配置自动提升到 5 分钟，失败阈值设置保持原值。

## 验证结果

验证结果：

- `python -m unittest discover -s tests -p test_provider_failover.py -q`：38 项通过。
- `python -m unittest discover -s tests -p test_proxy_core.py -q`：158 项通过。
- `python -m unittest discover -s tests -p test_shared_settings.py -q`：9 项通过。
- `node --test (Get-ChildItem tests -Filter '*.test.js' | ForEach-Object { $_.FullName })`：161 项通过。
- `npm run build`（`proxy_static`）：通过。
- `python -m compileall -q local_proxy/core.py tests/test_provider_failover.py tests/test_proxy_core.py`：通过。
- `node --check proxy_static/classic/app.js` 和 `node --check tests/local_proxy_console_ui.test.js`：通过。
- `git diff --check`：通过。

未重启中转服务；由用户手动重启后验证实际站点切换和冷却提示。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/124

## 版本选择理由

`patch`，改进故障节点重试调度，保留现有配置结构与失败阈值。
