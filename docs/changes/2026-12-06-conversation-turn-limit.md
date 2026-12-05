+++
id = "2026-12-06-conversation-turn-limit"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 统一历史对话 99 轮限制开关

## 目标

将 Codex 设置中的 reasoning 和工具调用两个历史限制入口替换为一个默认关闭的开关。开启后，普通 Responses 请求仅发送最近最多 99 个模型回复段，直接删除较早历史，不生成摘要。

## 现状

两个独立的数量限制不能可靠控制回复段数量，删除工具调用后残留的 reasoning 仍可能形成模型回复段。已有请求对照表明 100 个回复段会触发上游轮次限制，但该计数是本地估算，未获得上游实现。

## 设计范围

- 固定 99 轮，默认关闭；旧开关开启也不自动启用新开关。
- 按连续 assistant 项计数，reasoning、模型消息及工具调用属于模型输出；用户消息和工具结果等切分回复段。
- 超限删除旧历史前缀，保留系统/developer 约束和当前用户问题；工具调用与结果成组删除，清理已删除项的引用，避免留下孤立工具结果。
- 只修改发往上游的副本，不回写客户端历史。关闭或未超限保持原始字节；压缩请求保持原有跳过行为。
- 两套设置界面移除旧入口，转发链路停止旧裁剪，Codex 单独生效，Claude 不受影响。重试使用同一开关快照。

## 非目标

不实现摘要、客户端原生压缩联动、上游限额修改或局域网功能；不操作运行中的实际开关或重启服务。

## 兼容性

旧历史开关和数量字段不再控制转发，旧配置缺少新字段时默认关闭。新增可选布尔设置，不改变 API 路由与请求格式。新增功能选择 minor；旧功能被统一入口替代且默认关闭，需用户主动开启。

## 风险

直接删除会让模型失去旧上下文，界面明确说明。按完整回复段和工具依赖处理，避免旧 reasoning 残段或调用结果失配。上游计数规则可能变化，不承诺消除所有限制错误。未知历史项保守保留并作为边界，不能假装理解其语义。

## 测试计划

覆盖 99/100 边界、连续 reasoning/消息、并行与交错工具、旧用户历史删除、最新用户和系统/developer 保留、引用、重复标识、未完成工具、未知项、compaction、关闭不变；验证设置持久化/默认值/旧配置/非法值、Codex 与 Claude 隔离、单服务和统一路由、重试快照和真实出站日志。运行前端相关测试与仓库全量验证。

## 结构化自审

- 授权：用户已明确要求修改并指定默认关闭、删除前面的历史和停用旧入口。
- 范围：仅新开关、历史转换、设置界面和相关测试；未完成 LAN 改动已单独 stash 保存。
- 数据：不读取或提交私有历史、凭据和本地数据库。
- 交付：独立功能分支，完整验证后通过 PR 准确 SHA squash 合并；发布另行征求同意。

## 实际改动

- `local_proxy/protocols/responses_history.py`：统一 99 个连续 assistant 回复段计数，从原始历史删除旧段和旧用户消息；保留系统/developer、最近关联问题和当前用户消息，成对删除跨边界工具结果并清理引用；每次删除后重新计数，处理重复 ID 导致引用角色变化。覆盖 function/custom/computer/shell/apply_patch/MCP 及托管工具；未知项保留为边界。
- `local_proxy/core.py`、`local_proxy/server.py`：普通 Codex POST Responses 只执行新限制，重试保持快照，压缩及 Claude 路由跳过；旧两个裁剪路径移除。
- `local_proxy/shared_settings.py`、`local_proxy/codex_profile.py`：新增默认 false 的 `conversation_turn_limit_enabled`，严格布尔校验和持久化；忽略旧开关和数量字段，不自动迁移为开启。
- `proxy_static/classic/app.js`、`index.html`、`proxy_static/src/components/RuntimeView.vue`：一个默认关闭的固定 99 轮开关，移除旧开关及数量输入，说明直接删除会丢失上下文。
- `tests/test_conversation_turn_limit.py` 和前端统一开关测试替代旧功能测试；完整日志测试更新设置控件桩。

## 验证结果

- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_conversation_turn_limit -q`：16 个测试通过，包括真实转发副本、日志、重试及 input ID 修复。
- `node --test tests/local_proxy_conversation_turn_limit.test.js tests/local_proxy_full_request_logging.test.js`：5 个测试通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：最终完整验证通过；`npm ci`、Vite 构建、全部 JS 语法检查通过，Python/JS 全套与 merge-base `0fae3456326a03f6a65c73eacd58e9eef585a3c4` 比较仅有 4 项基线既有失败，无新增失败。
- `verify_ruleset('AI-Routing-Research-Institute/codex-provider-hub', token=...)`：`agent-delivery-main`（21697881）验证通过；凭据仅内存读取。
- `git diff --check`：通过。实现提交 `53f1da5e636f8f32f53d92ee0c45b182300b95e6` 的 pre-push 全量验证通过（4 项基线既有失败，无新增失败）；补齐本 PR 链接后，最终准确 HEAD 继续由 pre-push 完整验证，不跳过 hooks。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/105
