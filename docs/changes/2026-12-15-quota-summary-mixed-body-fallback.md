+++
id = "2026-12-15-quota-summary-mixed-body-fallback"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 额度错误摘要避免回退到混杂原文

## 目标

额度错误响应包含乱码前缀和 JSON 错误字段时，请求详情显示 JSON 中可读的错误消息；无法提取消息时显示短摘要，不显示整段乱码正文。

## 现状

`_response_retry_details` 对整个正文解析失败后，如果匹配到额度错误标记，会直接把完整正文放入摘要。该分支绕过了已有的嵌入 JSON 提取器，导致请求详情仍可能显示乱码前缀和冗余响应文本。

## 设计范围

- 保留整段合法 JSON 的现有摘要行为。
- 混杂正文触发额度错误时，优先提取嵌入 JSON 中已知错误字段。
- 无可读错误字段时，使用简短额度错误说明作为回退。
- 增加回归测试覆盖混杂前缀和无可提取字段两种情况。

## 非目标

- 不修改上游响应转发、重试策略、供应商切换或额度记忆逻辑。
- 不追溯修改已保存的历史请求记录。
- 不更改 UI 展示布局或日志存储格式。

## 兼容性

仅影响新生成的错误摘要；接口、配置、数据库结构和历史数据均无迁移。

## 风险

额度错误响应没有结构化消息时会失去原始正文片段，但请求详情仍保留 HTTP 状态并提供明确的额度错误摘要，避免显示乱码。

## 测试计划

- 验证带乱码前缀和嵌入中文错误 JSON 的 403 额度响应只显示提取出的中文消息。
- 验证无可提取 JSON 字段时使用短回退，不包含整段响应原文。
- 执行 provider failover 专项测试、Python 语法检查、diff 检查及仓库 pre-push 门禁。

## 结构化自审

- 本次在已同步的 `fix/provider-failure-memory` 分支上继续工作，保留工作区现有改动。
- 变更范围仅限额度错误摘要回退和对应测试。
- 不包含凭据、完整请求正文或本地数据库内容。

## 实际改动

- 在 `local_proxy/core.py` 把混杂正文的额度错误分支改为优先提取嵌入 JSON 中的结构化错误消息；无法提取时显示“供应商额度已耗尽”的短提示。
- 将结构化字段提取拆成可返回空值的辅助函数，同时保留普通错误摘要原有的原文回退行为。
- 在 `tests/test_provider_failover.py` 增加乱码前缀含有效 JSON 和无可提取 JSON 字段时的回归测试。

## 验证结果

- `python -m unittest tests.test_provider_failover -v`：32 项通过。
- `python -m py_compile local_proxy/core.py tests/test_provider_failover.py`：通过。
- `git diff --check`：通过。
- `python scripts/team_policy.py pre-push`：全量验证通过，忽略基线既有失败 0 项，无新增失败；依赖安装、前端构建及仓库内其他检查均通过。
- 门禁依赖审计报告 5 项漏洞（1 项中危、3 项高危、1 项严重）；本次未升级依赖。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/122
