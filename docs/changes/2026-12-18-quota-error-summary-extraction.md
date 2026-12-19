+++
id = "2026-12-18-quota-error-summary-extraction"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 混杂错误正文中的结构化摘要提取

## 目标

当上游错误正文包含无效字符、包装文本或其他非 JSON 前后缀时，仍能从其中的 JSON 错误对象提取简短可读的错误摘要，避免请求详情展示整段乱码。

## 现状

错误正文摘要先尝试把整段内容解析为 JSON。若正文前后夹有额外字符，整体解析失败后就把原文作为摘要，导致 UI 显示大量不可读内容，即使正文中间包含可解析且可读的 JSON 错误消息。

## 设计范围

- 保留整段 JSON 的现有解析优先级。
- 整段解析失败时扫描正文中可独立解析的 JSON 对象，优先提取 error.message、error.detail、message、detail 等短字段。
- 没有可提取字段时保留当前纯文本回退行为，并继续执行既有脱敏与长度限制。
- 增加带无效前后缀且包含可读中文错误字段的回归用例。

## 非目标

- 不更改普通请求或错误响应的转发字节。
- 不更改供应商重试、额度故障记忆、熔断策略或 UI 布局。
- 不尝试修复错误正文中本身已损坏的字符编码。

## 兼容性

只影响请求详情中错误摘要的提取。没有配置、数据库结构或接口迁移。

## 风险

扫描可能在任意文本中遇到无关 JSON 对象；只提取已知错误字段，受现有摘要脱敏和长度限制约束，并优先保留整段 JSON 解析结果。

## 测试计划

- 对混杂前后缀中的有效错误 JSON 验证中文错误摘要能够被提取。
- 验证普通纯文本和无已知错误字段的 JSON 仍走原有回退路径。
- 执行相关 Python 测试、语法检查和仓库 pre-push 门禁。

## 结构化自审

- 起点为已同步 origin/main 的 fix/provider-failure-memory 功能分支；保留该分支已有未提交改动。
- 本记录在产品代码修改前建立，初始状态为 planned。
- 改动限于错误摘要提取及相应回归测试，不读取或记录请求凭据和完整请求正文。

## 实际改动

- 在 local_proxy/core.py 保留完整 JSON 优先解析；整段解析失败时使用 JSON raw decoder 扫描嵌入对象，并优先提取 error.message、error.detail、message 或 detail。
- 在 tests/test_provider_failover.py 增加混杂前后缀的中文错误提取回归测试，以及无 JSON 错误时保持纯文本回退的测试。

## 验证结果

- python -m unittest tests.test_provider_failover -v：37 项通过。
- python -m py_compile local_proxy/core.py tests/test_provider_failover.py：通过。
- git diff --check：通过（仅有既有 profile 文件的 CRLF/LF 提示）。
- python scripts/team_policy.py pre-push：全量验证通过，忽略基线既有失败 0 项，无新增失败。
- 门禁中的依赖安装和 Vite 构建通过；依赖审计报告 5 项既有漏洞（1 moderate、3 high、1 critical），本次未升级依赖。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/122
