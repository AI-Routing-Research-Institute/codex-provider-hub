+++
id = "2026-12-22-cooldown-retry-without-backups"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 无备用供应商时保持正常重试间隔

## 目标

修复没有可用备用供应商时，熔断冷却时间覆盖普通重试间隔、导致请求等待数分钟的问题。

## 现状

节点达到失败阈值后会按 5、15、30 分钟阶梯进入冷却。当前请求调度在没有备用供应商候选时，也会把当前 Key 的剩余冷却时间作为本次重试延迟，且新请求初始路由也可能等待该冷却。用户期望长冷却只用于存在真实备用供应商候选时的池调度。

## 设计范围

- 仅在本次请求存在至少一个不同于当前节点、具备凭据且符合协议的备用供应商时，允许熔断冷却延长等待。
- 没有此类备用供应商时，保留失败次数与熔断记忆，但新请求和同一请求的重试不因该冷却额外等待，按现有重试策略尝试当前供应商或其凭据。
- 存在备用池且候选都在冷却时，继续按最早的候选冷却结束时间等待；存在健康备用时仍按现有逻辑切换。
- 不改变失败阈值、5/15/30 分钟冷却级别、重试次数和客户端重试边界。

## 非目标

- 不修改备用池配置、节点排序或 API Key 配置。
- 不改冷却时长、不清除故障记忆，也不把重试限制为有限次数。
- 不改请求详情 UI 或来源路由。

## 兼容性

无配置或持久化格式变化。版本 bump 为 `patch`，仅修正已有冷却状态与重试等待的适用范围。

## 风险

- 需要把“有备用池”判断为本次协议可选且有凭据的不同供应商，避免空配置、当前节点自身或不兼容节点触发长等待。
- 备用池确实存在但全部冷却时，长等待仍应保留，防止短间隔持续探测冷却节点。

## 测试计划

- 测试无备用池时已冷却节点的新请求不会等待长冷却。
- 测试无备用池时同一请求熔断后仍按配置的普通重试延迟继续尝试。
- 测试只有当前供应商或无凭据备用项时不启用长等待。
- 保留并验证健康备用立即接手及全部备用冷却时等待最早冷却的行为。
- 运行 Python 单测、Node 测试、前端构建、JS 语法检查和完整 `python scripts/team_policy.py pre-push`。

## 实际改动

已在 `local_proxy/core.py` 中增加对有效备用供应商候选的判断。`begin_request()`、`route_retry_to_current()` 和无候选时的 `route_retry_to_backup()` 不再用单个冷却凭据覆盖正常重试间隔；只有存在不同的、具备凭据且满足本次路由协议的备用供应商时，才保留候选冷却等待。

已在 `tests/test_provider_failover.py` 增加无备用池的新请求与重试、只有当前节点或无凭据备用项、无备用情况下有限重试间隔等测试，并保留全备用冷却等待测试。

## 验证结果

专项验证通过：`python -m unittest tests.test_provider_failover tests.test_proxy_core -q` 共 201 项通过；`python -m compileall -q local_proxy/core.py tests/test_provider_failover.py` 和 `git diff --check` 通过。`python scripts/team_policy.py pre-push` 全量门禁通过，基线既有失败 0 项，本次无新增失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/125
