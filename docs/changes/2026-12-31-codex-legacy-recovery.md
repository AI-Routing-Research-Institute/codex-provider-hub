+++
id = "2026-12-31-codex-legacy-recovery"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 为历史膨胀的 Codex 会话提供限次的出站恢复

## 目标

让已混入多次大块推理、被上游拒绝的会话有机会继续使用，保留用户、助手正文和工具链。

## 现状

客户端 resume 会重送旧的失败尝试；仅阻止新污染无法让已有超限请求通过。历史输入没有可靠的逐项失败标记。

## 设计范围

只有明确收到 413 且检测到重复的大块、无摘要、无正文的推理模式时，才对当前转发副本做一次变小恢复；不改写正常输入，不跨轮次合并判断。成功后仅在同一会话、供应商、相同内容指纹下短期复用，避免每轮再发大包，不缓存正文。

## 非目标

不扫描或重写会话文件，不使用在用客户端、真实供应商或全局配置；不承诺任意超长上下文都可恢复。

## 兼容性

patch：不改变存储和接口。仅影响原本已经失败的可识别 Codex 请求；原始历史仍在客户端。

## 风险

结构化自审：无法仅从大小确定失败来源；明确拒绝、连续重复模式和保护工具边界同时把关。只在已结束的旧轮次移除成组的不透明项，保留当前轮推理和所有可读内容；保护并发隔离、脱敏与请求项修复，禁止盲重发。

## 测试计划

覆盖 413 恢复、原文保留、二次拒绝、正常与不确定输入、非 Codex 对照；以隔离真实 CLI 制造历史后续聊，执行 team_policy 全量验证及 pre-push。

## 实际改动

- `local_proxy/protocols/responses_history.py`：只识别已结束的旧轮次中成组出现的大块不透明推理（每项至少 256 KiB），保护当前轮、可读内容及工具边界，跳过引用型输入。此结构只能提示历史污染，不能证明来源。
- `local_proxy/core.py`：在启用重试、明确识别的原生 Codex 流首次收到 413 后，仅允许用严格变小的转发副本恢复一次，重新执行映射和脱敏。无候选或再次被拒不重复尝试。成功终态后才在本路由内按会话、供应商和内容指纹复用，最多 256 条、一小时有效，不记录正文，不写客户端历史。
- `tests/test_codex_legacy_recovery.py`：验证成功与失败的缓存行为、隔离、敏感边界、历史保护及不适用场景。

## 验证结果

- 定向 `python -B -m unittest` 组合回归 382 项通过（完整命令见同期 `2026-12-31-responses-stream-commit.md`），其中历史恢复模块 4 项。
- `python -B "$qa/legacyfix.py"`（`$qa` 为工作树外临时测试目录；独立 Codex CLI 0.180.0、临时代理及本地 1 MiB 限额上游）：模拟旧会话 3,210,176 字节收到 413 后，以 64,196 字节恢复，下一轮仅发一次 64,533 字节；夹有进度消息的样本为 3,189,663 → 43,683 字节，下一轮仅发一次 44,020 字节。
- `python -B -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：基于 `origin/main` 的 `6efb846`，`npm ci`、前端构建、`node --check`、Python 和 JS 测试均通过，基线豁免 0 项，无新增失败。
- `git push --set-upstream origin HEAD:refs/heads/fix/codex-retry-recovery`：`a41d779` 的 pre-push 全量验证通过，基线豁免 0 项。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/168
