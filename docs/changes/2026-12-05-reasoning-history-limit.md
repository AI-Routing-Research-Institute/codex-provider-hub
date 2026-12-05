+++
id = "2026-12-05-reasoning-history-limit"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 可选限制历史 reasoning 项

## 目标

在 Codex 运行设置增加默认关闭的开关。开启后，普通 Responses 请求只向上游发送最近 300 项历史 reasoning，减少历史推理重放；保存后对新请求生效。

## 现状

代理完整转发历史 reasoning。部分供应商依据历史状态返回 100 轮上限；真实请求保留 300 项曾成功，但无法保证该数量适用于所有供应商。

## 设计范围

- 经典与 Vue 界面共用 Codex 独立设置；持久化、严格布尔校验，旧配置默认关闭。
- 普通 POST /responses 请求按原顺序保留最近 300 个 type=reasoning 条目；清理指向已删除条目的 item_reference。
- 保留全部其他消息、工具调用、输出、本轮 reasoning 参数和会话标识；仅修改转发副本。
- 压缩请求（元数据 request_kind=compaction）及 /responses/compact 保留完整历史。
- 每个逻辑请求开始时固定开关状态，重试一致；与模型映射、DeepSeek 转换和输入 ID 修复兼容。
- 原始入站调试记录完整，出站尝试记录真实裁剪结果。

## 非目标

不改客户端本地历史、不自动压缩、不关闭本轮思考、不改 Claude Messages、不增加可调数量，不承诺消除所有供应商的轮数限制。

## 兼容性

新增可选布尔设置，缺失时保持现有行为；minor 版本，因为增加用户可选功能且兼容旧配置与接口。

## 风险

历史推理连续性可能降低，默认关闭并在界面说明。直接删除完整条目并处理引用，避免损坏加密内容。处理放在 ID 修复索引计算之前且重试稳定，避免索引漂移。压缩请求不裁剪。异常 JSON、非列表 input 原样通过。

## 测试计划

- 覆盖 0/300/301/514 项、最近项顺序、其他项保留、引用清理、异常格式、幂等性。
- 覆盖设置默认值、持久化与重载、API 布尔校验、两套 UI 保存与读取、Claude 隔离。
- 集成验证普通请求、压缩请求、重试中切换开关、输入 ID 修复、入站/出站日志差异。
- 执行仓库全量验证（Python/JS/语法、npm ci、构建）和 Ruleset 验证；基线既有失败按仓库规则对比。

## 结构化自审

- 范围：仅 Codex 上游历史副本与运行设置；开关关闭保持逐字节原样。
- 数据：不记录新敏感信息，不修改会话文件，调试保留原始与最终正文。
- 并发：逻辑请求固定设置，不在重试时重新读取。
- 协议：在输入 ID 修复前裁剪，保留工具配对及本轮参数，压缩绕过。
- 验收：单元、API、UI 与转发集成验证必须通过，完整检查遵循基线对比。

## 实际改动

- `local_proxy/protocols/responses_history.py`：新增转发副本裁剪，保留最近 300 项，清理被删条目的引用，识别压缩元数据并绕过。
- `local_proxy/core.py`、`server.py`：逻辑请求开始时固定开关；先记录原始正文，再裁剪上游副本；映射、协议转换、重试及 ID 修复基于稳定副本。
- `local_proxy/shared_settings.py`、`codex_profile.py`：持久化默认关闭的 Codex 专属设置，接口严格校验布尔值并声明 UI 能力。
- `proxy_static/classic/index.html`、`app.js` 与 `proxy_static/src/components/RuntimeView.vue`：两套运行设置增加开关、读取回填、保存与适用范围说明。
- `tests/test_reasoning_history_limit.py`、`tests/local_proxy_reasoning_history_limit.test.js`：覆盖边界、引用、协议例外、API 保存、重载、两套 UI 与出入站证据。

## 验证结果

- `python -m unittest tests.test_reasoning_history_limit tests.test_deepseek_runtime_conversion tests.test_shared_settings tests.test_codex_profile -q`：37 项通过（使用 `.venv/Scripts/python.exe`）。
- `node --test tests/local_proxy_reasoning_history_limit.test.js`：2 项通过。
- `npm ci --prefix proxy_static`：通过。
- `python scripts/team_policy.py verify-ruleset --repo AI-Routing-Research-Institute/codex-provider-hub`：远端 `agent-delivery-main`（21697881）验证通过。
- `.venv/Scripts/python.exe` 调用 `scripts.team_policy.run_full_verification()`（附加 `_run_capture` 日志包装）：全量门禁通过，耗时 188.81 秒；执行 `npm ci --prefix proxy_static`、`npm run build --prefix proxy_static`、全部 `node --check`、Python discover（654 项）与全部 20 个 JS 测试文件。Python 4 项失败与 merge-base 基线相同，无新增失败；JS 全部通过。日志位于本机临时目录 `reasoning-history-limit-validation-20261205`，不提交。
- 隔离测试实例 `127.0.0.1:17991`（临时配置与数据库）：浏览器确认经典界面初始关闭，开启保存后新版界面读取为开启；新版关闭保存并刷新后仍关闭。未修改当前运行中转配置。
- `git diff --check`：通过。
- 提交 `d2042a2` rebase 到最新 `origin/main` 后，由 `git push` 触发 `.githooks/pre-push` 再次执行完整门禁：通过，忽略基线既有失败 4 项，无新增失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/101
