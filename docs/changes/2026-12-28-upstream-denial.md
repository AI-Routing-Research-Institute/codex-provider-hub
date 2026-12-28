+++
id = "2026-12-28-upstream-denial"
type = "fix"
release_bump = "patch"
status = "verified"
headline = "上游明确拒绝客户端、凭据、余额或模型权限时停止无效重试，返回真实状态和脱敏原因。"
+++

# 保留上游明确拒绝的状态和原因

## 目标

让客户端、请求历史与诊断记录都能区分明确拒绝与临时不可用。

## 现状

明确限制官方客户端的 403 会重复发送并最终包装为 502。

## 设计范围

复用输出前的错误摘要，在重试路径仅识别明确的 401/402/403 拒绝特征，立即失败，不切备用、不计入暂时故障；保留错误状态和安全摘要。

## 非目标

不改变客户端身份、供应商策略、一般 403、可恢复的配额、限流、断流和重试关闭时的透传。

## 兼容性

patch：修正错误分类，无新增配置或数据迁移。

## 风险

自审：用明确语义或错误码避免误判；错误摘要沿用限长脱敏，不直接转发原始响应；验证启用备用和单节点路径。

## 测试计划

模拟双模式拒绝、敏感信息、临时 403、配额与备用回归；运行仓库完整基线验证。

## 实际改动

- local_proxy/core.py：识别明确拒绝，终止重试及切换，保留上游状态码、脱敏原因和失败记录。
- tests/test_provider_failover.py：覆盖客户端限制、权限、凭据、余额、脱敏及备用开关。

## 验证结果

- `python -m unittest discover -s tests -p test_provider_failover.py`：45 项通过。修复前明确拒绝用例中 7 个子场景均请求 3 次而非 1 次。
- `python -m unittest discover -s tests -p test_proxy_core.py -k http_403 -k http_402`：5 项通过。
- `python -X utf8 -c "from scripts.team_policy import run_full_verification;run_full_verification()"`：依赖安装、构建、JS 语法、Python 和 JS 全量验证通过，基线豁免 0 项，无新增失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/130
