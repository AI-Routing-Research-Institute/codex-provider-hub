+++
id = "2026-12-29-session-token-reconciliation"
headline = "请求详情可对照 Codex 会话的真实累计、日志累计和差额。"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# Codex 会话 Token 统计

## 目标

在请求详情侧栏只读比较同一会话的真实累计消耗和日志累计消耗，显示差额，方便判断按历史轮次触发压缩对总量显示的影响。

## 现状

代理按历史轮次触发压缩时提高发给客户端的总量，代理记录的上游用量仍然准确。Codex 在普通累计和独立用量记录中各自累加，压缩后只重估上下文。只改一处会让两套累计长期不一致。请求历史只保留七天，直接按这些记录求和会漏掉更早或未经过代理的请求。

在核对的 Codex 源码中，[各字段分别累加](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/protocol/src/protocol.rs#L2896-L2903)，[会话和当轮用量单独记录](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/state/session.rs#L262-L302)。[恢复会话时分别读取两套累计](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/session/mod.rs#L2356-L2379)，[状态库索引取普通累计总数](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/state/src/extract.rs#L146-L152)。链接固定到核对时的源码，运行时无需联网。

## 设计范围

- 仅在查看 Codex 请求详情时，按具体会话定位本地日志，读取最新可用的 `token_count.info.total_token_usage`。
- 真实累计取累计输入与累计输出之和，日志累计取同一对象中的总数。展示两者及有符号差额，说明数据属于会话最新统计。
- 查不到可靠统计时显示不可用。缺失数据不当作零，差额不直接归因于某次压缩。

## 非目标

不改变历史轮次、自动压缩、Claude、请求转发、计费和请求列表。不回写 Codex 的日志、数据库或配置，不增加后台任务，不延长请求保留时间。

## 兼容性

请求详情增加可选会话统计。按可识别的本地数据格式读取，兼容旧记录缺少统计的情况，不限制客户端版本。不变更存储结构和设置。新增向后兼容的功能，选择 minor。

## 风险

日志可能有并发写入、上下文估算、重复快照、子会话和压缩归档。核对路径和会话标识，限制读取量。只返回统计数字，读取失败不影响原有详情，不向接口暴露路径、会话标识或对话内容。

## 测试计划

用隔离的模拟上游、临时会话和数据库覆盖会话隔离、累计与估算、过期、异常输入、只读行为和压缩后恢复。测试侧栏状态、缺失字段、切换请求及不同窗口宽度。执行仓库全量验证和差异检查。

### 结构化自审

- 开发前已安装钩子并同步主线，工作区干净，在最新 `origin/main`（`5b79c98`）新建 `feat/session-token-reconciliation`。已核对主线规则 `agent-delivery-main`（21697881）处于启用状态。
- 隔离实验验证只修正普通累计会留下另一套偏高的会话累计。本地试用采用只读展示，区分会话累计消耗和压缩后的上下文估算。
- 异常和不支持的数据优先跳过，保留原有的请求详情和转发行为。

## 实际改动

- `local_proxy/codex_session_tokens.py` 通过本地 Codex 状态库只读定位当前线程的会话文件，校验文件目录、文件名和首条会话标识。从末尾最多回读 1 MiB，跳过还没写完的行和无用量的通知。从同一份累计记录读取输入、输出和总量，缓存与推理用量已在分项内。数据缺失、越界或格式异常时返回不可用。
- `local_proxy/core.py` 和 `local_proxy/server.py` 只在查询有会话标识的 Codex 请求详情时读取统计。独立和统一代理均支持运行中与已结束的请求。沿用七天请求记录期限，不存储额外副本。
- `proxy_static/src/components/RequestTimeline.vue`、`proxy_static/src/request-timing.js` 和 `proxy_static/src/classic-studio.css` 在请求详情中展示会话最新累计与差额。区分日志偏高、偏低、一致和暂无记录，窄屏下长数字可换行。
- `tests/test_codex_session_tokens.py` 和 `tests/request_timeline.test.js` 覆盖只读、活跃会话与归档、重复快照、缺失和异常数据、请求到期、服务隔离、数字格式与状态。

## 验证结果

- `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_codex_session_tokens tests.test_request_timeline tests.test_conversation_turn_limit tests.test_codex_compaction` 通过 65 项。
- `node --test tests/request_timeline.test.js tests/local_proxy_requests.test.js` 通过 35 项，`npm run build --prefix proxy_static` 构建成功。
- 临时 `CODEX_HOME`、真实 Codex CLI、隔离代理和模拟上游验证触发压缩、恢复会话及关闭策略后继续请求。五次请求各 524，代理与分项合计 2,620，日志累计 246,896，差额 244,276。同一会话五条请求的详情显示相同的最新值，查看详情前后日志和状态库文件清单与内容一致。
- 隔离试验中单独校正普通累计后再继续会话，普通累计为 2,096，独立累计仍为 246,372，因此本功能不回写任何会话统计。快速接续请求时出现的 `CancelledError` 在未修改的主线也可复现，五次请求都成功，保留原有转发行为。
- Chrome 在临时代理上切换五条请求，以 320、375、1,280、1,360 像素宽度检查明暗主题、缺失记录、正负差额、相等和长数字，六组断言通过。
- 隔离脚本用 500 组随机分块、读取长度和换行位置核对反向读取结果，另验证新版状态库损坏时的回退和末行 UTF-8 写入不完整时的处理，全部通过。
- `.venv/Scripts/python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过依赖安装、前端构建、JS 语法检查及 Python 和 JS 全量测试。对照 `5b79c98` 未忽略任何既有失败，无新增失败。`git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/135
