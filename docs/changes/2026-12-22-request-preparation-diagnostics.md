+++
id = "2026-12-22-request-preparation-diagnostics"
type = "fix"
release_bump = "patch"
status = "verified"
headline = "请求在转发前中断时，可以查看失败阶段和已读字节数，普通诊断日志不包含正文或原始报错。"
+++

# 请求准备异常诊断增强

## 目标

当本地代理在读取或准备入站请求时遇到异常，可以从受控日志确定异常代码位置、处理阶段和已接收正文规模，并在启用完整请求日志时保留读取失败前已收到的请求体分块。

## 现状

请求异常统一记录异常类型，未记录异常文本和堆栈。完整请求日志在 `_read_request_body()` 成功返回后才保存请求体，因此读取流中途异常时，日志只有请求头且请求体显示为零。无法据此确认 `TypeError` 的具体来源，也无法区分正文未发送和部分正文已接收。

## 设计范围

- 在请求准备阶段异常边界记录异常类型、避免写入任意异常原文的安全摘要，以及限长的文件、行号和函数调用栈。
- 结构化诊断字段包含请求 ID、阶段、请求方法与路径、来源标识、供应商标识、声明长度和已读字节数。
- 诊断日志不写入 Authorization、API Key、Cookie、完整请求体或任意请求头集合。
- 完整请求日志启用时，在读取过程中将正文缓冲限制在既有单请求大小上限；读取正常时保持现有正文记录语义，读取异常时保存缓冲片段并标注部分捕获状态。
- 请求调试详情 API 可区分正文完整、部分捕获、尚未捕获和超限截断，并提供安全异常摘要及类型。
- 为请求流在首个分块或后续分块抛出异常的情况增加测试，覆盖日志无泄露及不创建上游尝试。

## 非目标

- 不记录所有正常请求的 traceback 或完整正文到普通诊断日志。
- 不改变上游重试、供应商路由、客户端响应状态或请求体大小限制。
- 不修复本次记录中尚未确定的具体 TypeError 根因。
- 不重启正在运行的本地中转。

## 兼容性

完整请求日志数据库增加可选的正文捕获状态和异常诊断字段，旧记录读取时按缺省状态兼容。现有 API 的其他字段和默认请求转发行为保持不变。版本 bump 选择 `patch`，本次补充诊断能力，不改变正常请求功能。

## 风险

- 异常文本可能带有凭据或请求内容，因此只记录异常类型和通用安全摘要，不写原始异常文本。
- 请求正文先在内存中按既有单请求上限做有界捕获，再交给现有后台日志队列；队列溢出时仍由既有机制标记记录不完整。
- ASGI 请求流一次性消费，正文捕获不能额外读取流或和断连监视器并发消费。
- 部分请求正文具有敏感性，只允许进入用户显式启用的完整请求日志数据库，不进入常规诊断日志。

## 测试计划

- 模拟请求流返回部分字节后抛出 TypeError，断言错误摘要和堆栈日志可定位，完整日志保留已读字节并标记 partial。
- 模拟首个分块即抛错，断言捕获长度为零但状态为 failed，不伪装为完整空正文。
- 验证敏感字段值、正文内容及源码行文本不出现在常规诊断日志。
- 回归正常请求体、请求体超限和客户端取消行为。
- 已运行聚焦的 Python 单测、完整 Python 单测、Node 测试、JS 语法检查、前端构建及 `python scripts/team_policy.py pre-push`。

## 实际改动

- `local_proxy/core.py` 在请求体读取前标注阶段，校验 ASGI 分块类型并累计已读字节。完整请求日志启用时，正文捕获缓冲受单请求上限约束；读取成功、异常中断和超限分别标记 `complete`、`partial`/`failed`、`too_large`。异常诊断事件记录请求号、阶段、方法、路径、来源与供应商 ID、声明长度、已读长度、异常类型和文件/行号/函数栈，不保存原始异常文本、请求头或请求正文。
- `local_proxy/request_debug.py` 为完整请求日志增加正文捕获状态和异常字段迁移，并遵循既有单请求与总容量限制。
- `local_proxy/background_debug.py` 支持异常正文状态和安全错误元数据的后台写入。
- `local_proxy/server.py` 将诊断日志传入统一代理的请求转发路径。
- `tests/test_request_debug.py` 覆盖首块非法类型、后续读取异常、部分正文留存、异常堆栈定位、无上游尝试、敏感内容隔离和数据库迁移。
- `tests/test_background_debug.py` 覆盖正文捕获状态和异常元数据的后台持久化。
- `tests/test_server.py` 覆盖统一代理入口向请求转发函数传递诊断日志，避免签名不同步时在创建请求记录前返回 500。

## 验证结果

`python -m unittest tests.test_server.UnifiedProxyAppTests.test_unified_request_forwards_diagnostic_log_to_request_handler tests.test_request_debug tests.test_background_debug` 通过，共 22 项。`python scripts/team_policy.py pre-push` 通过，前端 `npm ci` 和构建通过，完整 Python/Node 基线对比没有新增失败。npm 安装提示依赖树当前有 5 项审计告警（1 moderate、3 high、1 critical），本次未改依赖。基于该验证结果将说明状态设为 `verified`。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/126
