+++
id = "2026-12-06-compaction-turn-limit"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 修复压缩请求绕过 99 轮历史限制

## 目标

开启「限制历史对话至 99 轮」后，普通 Responses 请求与上下文压缩请求都将出站历史限制到最近最多99轮，避免压缩仍携带完整长历史而被上游轮数限制拒绝。

## 现状

运行配置已开启，但普通请求只在 /responses POST 上裁剪，带 compaction 元数据的请求在 history helper 中直接跳过，/responses/compact 端点也未进入裁剪。2026-12-06 15:50:13「微信机器人」压缩请求 HTTP 400，客户端记录 session_turn_limit_exceeded（105轮）；之前普通请求成功。原始出站正文未被记录，因此不声称已核对失败请求的具体历史组成。

## 设计范围

- 移除 history helper 对 compaction 元数据的豁免，所有可解析的 input 数组都可复用既有99轮裁剪。
- Codex 启用现有开关时，对 /responses 与 /responses/compact 的 POST 发送副本执行相同裁剪；其他协议/路径/方法及关闭开关时不改变原始字节。
- 保留系统/开发者约束、顶层压缩指令、当前问题、最近99轮及工具调用/结果配对；不改变客户端本地聊天记录、身份、上游模型或重试协议。
- 请求接收原文与出站裁剪正文的调试记录保持区分。压缩重试复用同一裁剪副本，开关仅对下一请求生效。
- 同步经典与现代设置说明，明确普通请求和压缩均受限制，旧历史不会进入压缩摘要；保留直接删除历史的风险说明。

## 非目标

不重构模型轮次估算，不增加上游私有会话重置或 previous_response_id 操作，不承诺解决不同供应商的服务端独立调用计数。无测试请求发往真实上游，不开启实际完整请求日志或自动重启用户进程，不发布。

## 兼容性

无接口、设置、默认值或数据库变更；修复已有开关在压缩路径的遗漏，选择 patch。关闭时保持完整历史；开启时超99轮的压缩仅能总结保留历史，这是现有裁剪选择带来的明确代价。

## 风险

压缩摘要缺少被裁去的早期工作内容；两套UI明确说明并始终保留约束和近99轮。复用现有工具配对与引用处理，回归覆盖跨截断配对与原始数据不变。只处理客户端显式 input 数组，服务端引用的隐藏历史无法由本地裁剪保证。

## 测试计划

先添加能复现105轮压缩拒绝的模拟上游回归，覆盖两个路由注册方式、/responses/compact 与 compaction 头/元数据、开关开关、99轮原样、约束和工具配对保留、压缩重试副本和调试原文/出站差异。执行来源及协议回归、前端说明检查、完整验证、Ruleset及精确HEAD PR合并。

## 结构化自审

- 用户已明确要求修复；原压缩豁免与99轮开关的实际目的冲突，移除两处遗漏。
- 修改仅限裁剪入口、豁免、说明和相关测试，复用配对逻辑；临时模拟数据验证，不操作用户聊天或上游。
- 开发前已同步主线和新建修复分支，说明先于产品修改。

## 实际改动

- `responses_history.py` 移除 compaction 元数据跳过逻辑，压缩与普通请求共享现有裁剪和工具配对处理。
- `core.py` 仅扩展历史裁剪入口到 /responses/compact POST，不扩展普通 Responses 的模型映射、协议转换、重试类型等其他处理。
- 经典与现代运行设置说明同步为普通/压缩均最多99轮，并明确压缩摘要无法保留已删除的早期历史。
- Python回归新增两种路由注册方式与4种压缩标记组合（8种路径）105轮拒绝重现/修复、99轮边界、约束/工具配对保留，并扩展原有重试与调试副本测试覆盖压缩；前端说明断言同步。

## 验证结果

- 修复前新增模拟上游回归确认：8种压缩路径开启开关仍携带105轮并返回400 session_turn_limit_exceeded，history helper同样不裁剪。
- 修复后 `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_conversation_turn_limit -q`：18项通过；同一回归关闭为105轮/400，开启为99轮/200，保留系统/开发者/顶层指令、最新问题与99对工具调用/结果。
- 历史限制/会话归因/DeepSeek转换协议共71项回归通过；`node --test tests/local_proxy_conversation_turn_limit.test.js`：3项通过。
- 压缩重试两次出站正文相同，重试中切换开关只影响下一请求；调试原文保持105轮，出站副本99轮，模型映射原有路径范围不变。
- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_conversation_turn_limit tests.test_responses_compatibility tests.test_session_attribution -q`：62项通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：完整验证通过，0项基线失败、0项新增失败；npm ci、生产构建、JS语法及Python/JS测试全套通过。
- `verify_ruleset`：agent-delivery-main（21697881）验证通过。测试仅用模拟上游与临时数据库，未触发用户聊天压缩、真实上游调用或服务重启。
- 实现准确提交 b9f77253a4e0d8b67722239ac7c54424765f10f2 的 pre-push 完整验证零失败；最终说明提交继续执行完整门禁。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/111
