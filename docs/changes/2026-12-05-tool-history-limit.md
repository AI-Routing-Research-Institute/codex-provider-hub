+++
id = "2026-12-05-tool-history-limit"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 限制历史工具调用为最近 85 组

## 目标

在运行设置的“限制历史 reasoning 项”下新增独立开关，启用后普通 Codex Responses 请求仅向上游发送最近 85 组已配对的历史工具调用及结果。

## 现状

已有历史 reasoning 的 300 项限制，但工具往返原样发送。黑盒实验中仅删除 reasoning 无法解除某上游的会话轮数限制；减少较早的完整工具往返可以通过。不能保证 85 组对所有上游和历史均足以避免限制。

## 设计范围

- 新增 Codex 协议设置 `tool_history_limit_enabled`，默认关闭，保存后对新请求生效；与 reasoning 开关独立。
- 经典和新版界面均在 reasoning 设置下展示“限制历史工具调用”，启用后保留最近 85 组。
- 一组为同一非空 `call_id` 的 `function_call` / `function_call_output` 或 `custom_tool_call` / `custom_tool_call_output`；按调用在历史中的位置保留最新组，同一组的所有调用和结果一起处理。
- 仅删除较早的完整组及指向已删除项的 `item_reference`；不改其他消息、历史 reasoning、本轮推理配置、工具声明和会话标识。未配对项及其他工具格式保留。
- 只处理普通 Codex POST `/responses` 的发送副本；`/responses/compact` 和通过头部/正文标识的 compaction 保留完整历史。
- 在模型映射、协议转换与 item-ID 修复前处理；同一逻辑请求的重试使用同一设置快照。原始入站日志保留原包，attempt 日志记录实际出站包。
- 设置持久化、严格布尔校验、能力声明、两套 UI 的保存和回读保持一致；Claude 不提供此开关。

## 非目标

不修改客户端本地历史，不生成历史摘要，不自动开启新开关，不改变上游限制，不自动重放真实用户请求，不将 web_search_call 等服务端内置工具当作客户端调用/结果对，不保证最终任务质量不受删减影响。

## 兼容性

默认关闭，既有请求字节保持原样。仅新增可选布尔设置与能力字段，无数据库迁移。选择 minor：新增用户可选功能，默认兼容原行为。

## 风险

删除旧工具结果可能丢失任务依据；UI 明示历史细节可能受影响。按完整调用/结果对删除并清理悬空引用，保留未配对记录。与 reasoning 限制组合时两种处理均以同一发送副本为基础。压缩例外复用统一判定，保证压缩能看到完整历史。

## 测试计划

- Python：0/85/86/97 组、混合工具类型、顺序、并行和倒序结果、重复 call_id、未配对记录、无效输入、引用清理、压缩例外及两个开关组合。
- 转发集成：默认关闭字节不变、API 开关/持久化与严格类型校验、统一路由和 Claude 隔离、重试快照、模型映射与 item-ID 修复、原始/出站日志差异。
- JS：两套 UI 开关保存、回读、能力不支持时不发送字段；构建并在隔离实例检查开关位置及保存状态。
- 执行仓库完整验证和 merge-base 基线对比，检查 diff 与远端 Ruleset，按准确 HEAD 交付 PR。

## 结构化自审

- 需求：独立开关、85 组、位于 reasoning 下方均纳入设计。
- 数据完整性：只删除完整历史对，不改变本轮工具参数、未配对项或本地历史。
- 兼容：默认关闭；旧配置无字段时读取为 false；Claude 不暴露该设置。
- 风险：85 是固定保留数量，不等价于上游模型轮数；不承诺彻底消除限制。

## 实际改动

- `local_proxy/protocols/responses_history.py`：新增 85 组配对工具历史裁剪，复用压缩例外与引用清理；不同工具类型分别配对，未配对项保留，重复 call_id 按最后调用位置成组保留。
- `local_proxy/core.py`、`local_proxy/server.py`：请求开始快照新开关，普通 Codex Responses 出站副本依次应用两个独立限制；保持重试、模型映射和索引修复一致。
- `local_proxy/shared_settings.py`、`local_proxy/codex_profile.py`：默认关闭、保存/回读、能力声明及修改共享状态之前的严格布尔校验。
- `proxy_static/classic/index.html`、`app.js`、`proxy_static/src/components/RuntimeView.vue`：在 reasoning 下新增开关、85 组说明和历史细节风险提示，两套 UI 支持持久化回读。
- `tests/test_tool_history_limit.py`、`tests/local_proxy_tool_history_limit.test.js`：新增算法、转发、重试修复、压缩、日志、API 及 UI 行为验证；更新已有 reasoning UI 测试的节点桩。

## 验证结果

- `.venv\Scripts\python.exe -m unittest tests.test_tool_history_limit tests.test_reasoning_history_limit tests.test_shared_settings tests.test_codex_profile tests.test_deepseek_runtime_conversion -q`：47 项通过。
- `node --test tests/local_proxy_reasoning_history_limit.test.js tests/local_proxy_tool_history_limit.test.js`：5 项通过。
- `.venv\Scripts\python.exe scripts/team_policy.py verify-ruleset --repo AI-Routing-Research-Institute/codex-provider-hub`：远端 `agent-delivery-main`（21697881）验证通过。
- `.venv\Scripts\python.exe -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：完整验证通过；`npm ci --prefix proxy_static`、`npm run build --prefix proxy_static`、全部 JS 语法检查和 21 个 JS 测试文件通过；Python 全量测试仅 4 项基线既有失败，无新增失败。日志：`%TEMP%/tool-history-limit-validation-20261205/full-verification.log`。
- Python 基线既有失败：`test_status_provider_upload.StatusProviderUploadTests` 的 `test_importer_rejects_duplicate_provider_without_overwriting`、`test_management_keeps_unlisted_source_order_with_partial_order_file`、`test_status_management_orders_providers_from_order_file`，以及 `test_team_policy.VerificationBaselineTests.test_baseline_cache_roundtrip_and_stale_cleanup`。
- 浏览器连接独立 `127.0.0.1:17992` 临时数据实例：经典界面默认关闭 → 开启并保存 → 新版读取为开启 → 关闭并保存 → 刷新仍关闭；两套界面均在 reasoning 下方展示新设置。未修改实际运行设置，临时实例已停止。
- `git -c url.https://github.com/.insteadOf=git@github.com: -c credential.helper= -c 'credential.helper=!gh auth git-credential' push -u origin feat/tool-history-limit`：pre-push 对准确 HEAD 重新完整验证通过，忽略基线既有失败 4 项，无新增失败。推送日志：`%TEMP%/tool-history-limit-validation-20261205/pre-push.log`。
- `git diff --check`：通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/102
