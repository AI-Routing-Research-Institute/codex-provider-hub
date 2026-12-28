+++
id = "2026-12-28-history-auto-compact"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# Codex 历史轮次上限和自动压缩

## 目标

在 Codex 转发设置中保留开关，允许用户设置历史轮次上限并选择自动压缩或自动删除。尽量在供应商拒绝长历史前让 Codex 自己生成摘要并继续执行任务。

## 现状

现有开关固定保留最近 99 轮模型回复，普通和压缩请求都会移除更早的历史。长工具调用链可能先达到供应商轮次限制，客户端按 Token 用量自动压缩时已经太晚。

## 设计范围

- 复用请求列表的原始历史轮次口径。自动删除只裁剪发送副本，保留指令、当前问题和工具配对规则。
- 自动压缩在普通 Responses 请求的历史轮次达到上限前一轮时，按客户端原始模型和本机配置计算触发值，仅在成功回复中提高发给客户端的总 Token 数。压缩请求免触发。
- 只在接近上限时读取 Codex 用户配置。随 Windows 和 macOS 包提供官方模型参数，运行时离线解析。
- 开关、轮次和模式按 Codex 协议持久化。请求开始时读取一次，重试沿用相同策略。

## 非目标

不修改请求列表、轮次统计、Claude 行为或用户的 Codex 配置。不连接 App Server，不联网查询模型，不由代理生成摘要，不在自动压缩模式下自动删历史。

## 兼容性

在现有运行设置中增加可选上限和模式。旧配置保留开关状态，缺省为 99 轮自动删除。无需迁移数据库。新增可选能力，保留原有行为，选择 minor。

## 风险

客户端显示的用量可能上升，代理先采集原始用量。客户端版本、启动参数、动态模型目录及缺失用量可能影响触发，不能保证客户端发起压缩。排除压缩请求和失败事件，避免重复触发。分块处理保留事件边界和非目标数据。

## 测试计划

覆盖配置校验与重载、协议隔离、历史边界、重试、模型映射、离线回退、压缩识别、分块 SSE、真实用量和设置联动。验证模型数据来源及两端打包条目，运行仓库全量验证。

### 结构化自审

- 范围与兼容性已核对。仅变更设置和转发行为，旧配置和关闭状态不改变请求语义。
- 数据与隐私已核对。只读配置，不记录配置内容，历史副本和用量采集各自独立。
- 验证与回退已核对。用模拟上游验证触发边界和压缩后续请求，关掉开关即可恢复原始转发。

## 实际改动

- `proxy_static/classic/app.js`、`index.html` 和 `proxy_static/src/classic-studio.css` 在 Codex 的「运行设置 → 转发与日志」中保留开关，增加轮次上限和处理方式，并说明触发时机和数据影响。
- `local_proxy/shared_settings.py`、`codex_profile.py`、`server.py`、`core.py` 和 `protocols/responses_history.py` 保存并校验设置。开关默认关闭，旧配置使用 99 轮自动删除；删除仅修改发送副本，保留既有计数和裁剪规则。重试沿用请求开始时的设置。
- `local_proxy/codex_compaction.py`、`codex_sessions.py`、`codex_model_limits.json` 和 `protocols/responses_compaction.py` 优先读取 `$CODEX_HOME/config.toml`，默认路径为 `~/.codex/config.toml`。未配置阈值时使用随包分发的模型参数，未知模型使用离线回退。模型参数基于 Codex 官方模型目录，运行时无需联网，无客户端版本限制。
- 自动压缩在普通请求带有上限减一轮历史时即可触发。达到条件且上游成功返回用量时，提高客户端收到的 `usage.total_tokens`，由 Codex 自行压缩。排除压缩请求和失败回复，代理继续记录原始用量。触发失败时保留历史。
- `packaging/CodexLocalProxy.spec` 和 `packaging/CodexLocalProxy.macos.spec` 将模型参数纳入打包。`tests/test_conversation_turn_limit.py`、`tests/test_codex_compaction.py` 和 `tests/local_proxy_conversation_turn_limit.test.js` 覆盖转发、阈值、设置和兼容性。

## 验证结果

- `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_conversation_turn_limit tests.test_codex_compaction tests.test_provider_failover` 的 79 项测试通过。
- `node --test tests/local_proxy_conversation_turn_limit.test.js tests/local_proxy_model_mapping.test.js tests/local_proxy_ccswitch_import.test.js` 的 9 项测试通过。
- `.venv/Scripts/python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 在同步当时最新 `origin/main`（`afc6dfc`）后通过。`npm ci`、前端构建、全部 JS 语法检查及 Python 和 JS 全量测试通过，基线忽略 0 项，新增失败 0 项。
- 本机 Codex 连接模拟上游完成 99 轮验证。普通请求带 98 轮历史时收到压缩信号，随后提交 99 轮历史进行压缩，再携带摘要继续执行。101 次请求均成功，代理用量为上游实际的 13,332 Tokens。另验证了配置阈值、内置回退和开关关闭的对照。未做跨客户端版本测试。
- Chrome 在 320 至 1440 像素的 8 种宽度下验证了设置界面，并检查输入校验、切换模式、保存、刷新和撤销。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/134
