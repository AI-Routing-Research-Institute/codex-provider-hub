+++
id = "2026-12-31-codex-retry-budget"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 让可识别的 Codex 流式请求只使用一层代理重试预算

## 目标

保留临时故障的退避和无限重试选项；有限预算耗尽或明确不可恢复时，不再由客户端重新启动一整套相同重试。

## 现状

对隔离的真实 Codex CLI，持续 503 的默认配置实测可触发 120 次上游调用；400 和故障转移的兜底路径会重发不可能成功的参数。

## 设计范围

识别 Codex Responses 流；保留临时错误、Retry-After、已知参数修复与安全重试，区分永久性错误；在输出前返回客户端可终止的明确错误及真实上游状态。

## 非目标

不改现有 Codex 配置、不动任何运行服务，不修改其他协议、通用客户端和已输出后的客户端重连机制。

## 兼容性

patch：仅修复 Codex 的重复请求。客户端终止响应可能与上游状态不同，需保留错误来源；不新增配置或迁移。

## 风险

结构化自审：误判客户端会影响其他调用方，需正反例；过早停止会影响恢复，需验证暂时性 400、429、503 与无限重试；只在输出前做协议转换，不污染会话或共享其他请求预算。

## 测试计划

新增代理集成用例；独立临时配置、数据库和端口下用真实 CLI 验证次数、字节、恢复和取消；执行 team_policy 全量验证及 pre-push。

## 实际改动

- `local_proxy/request_reasoning.py`、`local_proxy/core.py`：仅启用代理重试且有明确 Codex 客户端标记的流式 Responses POST 适用；仅有会话 ID 不算。区分永久错误与暂时失败，保留既有 400 检查和参数修复，识别 2xx 内嵌错误。临时失败按配置限次或无限退避，429/503 考虑 Retry-After 和延时上限。
- 输出前预算耗尽或明确拒绝时，阻止客户端再启动一整套重试：需转换的错误使用 HTTP 400、`proxy_error`、`retry_budget_exhausted` 或 `upstream_rejected`，保留上游状态、次数及脱敏摘要。已经下发内容后不接管 CLI 的重连。
- `tests/test_codex_retry_budget.py`：覆盖识别范围、禁用、退避、耗尽、不可恢复错误、内嵌错误和故障转移等情况。

## 验证结果

- 定向 `python -B -m unittest` 组合回归 382 项通过（完整命令见同期 `2026-12-31-responses-stream-commit.md`），其中重试预算模块 8 项。
- 真实 Codex CLI 0.180.0 + 临时本地代理和模拟上游：`python -B "$qa/failures.py"` 默认持续 503 从 120 次降为 4 次，约 1、2、4 秒退避，同一请求哈希，耗尽后下一条成功。`python -B "$qa/endless.py"` 无限模式下输出前连续失败 20 次，第 21 次成功，21 次均为 42,831 字节且哈希一致；15 次 503 后第 16 次也能成功，取消后活动数归零。
- `python -B "$qa/toolboundary.py"`：连续失败两次，预算 2 时终止、预算 3 时第三次成功。`python -B "$qa/longpair.py"`：两个独立客户端并发，一路退避到 30 秒、约 62 秒后恢复，另一路只请求一次并在约 2.7 秒内完成。`$qa` 为工作树外临时测试目录。
- `python -B "$qa/hard.py"`：400、401、403、无可精简项的 413 均只请求一次；临时 429、输出前断流或失败均为 4 次。已输出单字后失败由 CLI 自行重连，实测共 6 次，每次 42,834 字节，无失败推理。
- `python -B -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：基于 `origin/main` 的 `6efb846`，`npm ci`、前端构建、`node --check`、Python 和 JS 测试均通过，基线豁免 0 项，无新增失败。
- `git push --set-upstream origin HEAD:refs/heads/fix/codex-retry-recovery`：`a41d779` 的 pre-push 全量验证通过，基线豁免 0 项。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/168
