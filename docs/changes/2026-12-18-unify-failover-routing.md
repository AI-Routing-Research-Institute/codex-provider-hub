+++
id = "2026-12-18-unify-failover-routing"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 统一故障后的备用池轮转

## 目标

让额度错误与其他可重试故障采用相同的站点尝试次数和备用池轮转顺序，避免错误分类触发额外的立即切换或供应商冷却。

## 现状

额度错误会绕过每站点尝试次数立即切换，并写入供应商级故障记忆。故障记忆按供应商而非具体模型隔离，因此某个模型额度耗尽会在冷却期间跳过该供应商的其他模型请求。其他错误则按每站点尝试次数轮转备用池。

## 设计范围

- 删除额度错误的立即切换特例和供应商故障记忆路由过滤。
- 所有可重试错误都按配置的每站点尝试次数轮转备用池；到达池尾后从池首继续，受总重试次数设置约束。
- 保留错误分类和错误摘要供请求详情诊断，但不让分类改变路由顺序或冷却。
- 保留原有普通熔断器行为、退避、有限/无限总重试配置。
- 保留已存在的 SQLite 故障记忆数据但不再读取或写入，避免删除用户历史数据。

## 非目标

- 不改变错误响应判断、请求正文、供应商凭据、备用节点配置或请求详情 UI。
- 不调整普通熔断阈值、冷却时长或重试退避配置。
- 不迁移或清理已写入的故障记忆行。

## 兼容性

配置与 API 字段保持不变。旧 SQLite 数据库仍可打开；既有故障记忆表变为未使用数据，不影响新路由。

## 风险

已明确额度耗尽的供应商会继续按正常重试策略被尝试，可能增加其错误请求量；这是用户要求恢复统一轮转的直接结果。普通熔断与重试预算保持原行为。

## 测试计划

- 验证 quota 403 与普通 HTTP 错误在每站点尝试阈值及池轮转上行为一致。
- 验证多个备用节点连续失败后回到池首，有限与无限重试配置仍遵守现有语义。
- 运行 Python、JavaScript、前端构建与仓库 pre-push 全量门禁。

## 结构化自审

- 起点为同步 origin/main 的 fix/provider-failure-memory 功能分支；保留当前未提交改动。
- 本说明在本项产品代码修改之前建立，初始状态为 planned。
- 此变更仅撤销额度专属的路由/冷却行为，保留错误诊断字段和既有数据库内容。

## 实际改动

- local_proxy/core.py 移除 ProviderFailureMemoryStore、故障记忆候选过滤、额度错误强制立即切换及请求前冷却等待。
- local_proxy/codex_profile.py 与 local_proxy/claude_profile.py 停止初始化和注入供应商额度故障记忆。
- tests/test_provider_failover.py 删除冷却池探测用例，并增加额度错误按普通每站点阈值轮转、跨请求不形成粘性冷却的回归测试。
- 保留额度错误类型与可读摘要，仅用于诊断；既有 SQLite 表和记录不删除。

## 验证结果

- python -m unittest tests.test_provider_failover -v：30 项通过。
- git diff --check：通过（仅有既有 profile 文件的 CRLF/LF 提示）。
- python -m py_compile local_proxy/core.py local_proxy/codex_profile.py local_proxy/claude_profile.py tests/test_provider_failover.py：通过。
- python scripts/team_policy.py pre-push：全量验证通过，忽略基线既有失败 0 项，无新增失败。
- 门禁中的依赖安装和 Vite 构建通过；依赖审计报告 5 项既有漏洞（1 moderate、3 high、1 critical），本次未升级依赖。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/122
