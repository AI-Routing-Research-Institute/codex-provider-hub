+++
id = "2026-12-29-session-token-repair"
headline = "按轮次触发自动压缩后，代理可在 Codex 释放会话时核对并修正两处累计用量。"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 修正按轮次触发压缩造成的会话累计偏差

## 目标

仅在能证明偏差来自本代理且会话已释放时，一起修正 Codex 恢复会话使用的两个累计总数，在请求详情显示处理状态。

## 现状

为触发 Codex 自动压缩，代理会提高成功响应的总量。Codex 会分别累加普通会话用量和独立会话用量。请求详情已能只读比较分项和与日志总量。恢复会话后两份累计都会延续，单改一份会造成差异。

## 设计范围

- 只记录本次实际调整的响应凭据与差额，跟随七天请求历史过期。后台按到期顺序串行操作，每分钟最多尝试一个会话，合并同一会话的待处理项。首次等待一分钟，忙时依次间隔五分钟、十五分钟、之后一小时。
- 按 Codex 原生写入锁和恢复顺序检查普通累计与独立累计，支持后者来自压缩快照。核对会话、响应及两份分项，任一不符就放弃写入。
- 同目录临时文件校验后原子替换，仅更改两个累计总数。显示无需修正、等待修正、修正成功、修正失败或已跳过。

## 非目标

不改原始上游统计、单次用量、当轮累计、旧快照、上下文估算、Codex 状态库和用户配置。不追溯没有凭据的偏差，不更改 Claude 或代理转发策略。

## 兼容性

代理本地存储和请求详情可选扩展，旧数据保持可读。按数据结构和锁能力判断，未限定 Codex 版本。不支持的格式仅展示统计。增加向后兼容的自动修正能力，选择 minor。

## 风险

避免活跃会话并发写入、重复扣减、跨会话误修和临时副本泄漏。写入前核验原文件与锁，异常时保留原记录，后台操作与转发隔离。数据库索引由 Codex 在下次写入用量时更新，回滚到较早历史仍可能带回原偏差。

## 测试计划

用隔离的临时目录、模拟上游和 Codex 客户端验证压缩后恢复、重复压缩、压缩中断、过期、跨会话限频、重启续处理、互斥与失败保护。检查侧栏和新旧请求兼容性，执行全量验证及差异检查。

### 结构化自审

- 已安装钩子并同步主线。当前分支 `feat/session-token-reconciliation` 基于最新 `origin/main`（`5b79c98`），包含只读统计提交 `cd67f0a`。已通过 GitHub 公开接口按仓库策略核对启用的主线规则 `agent-delivery-main`（21697881）。
- 仅处理经代理证实的精确差额，不用七天请求求和。保留先前只读统计说明，另记本次新增的写入行为。
- 只用隔离数据验证写回，避免影响正在使用的代理和真实会话。禁止在请求处理或查看详情时直接写回日志。

## 实际改动

- `local_proxy/protocols/responses_compaction.py` 和 `local_proxy/core.py` 在成功提高下游总量且能核对原始分项时，记录响应 ID 的 SHA-256 摘要和精确差额，继续以原始用量计入代理统计。只有 Codex 的请求详情包含会话级修正状态。
- `local_proxy/codex_token_repair.py` 在既有七天请求历史中增加可空字段和部分索引。用短事务合并并认领到期会话，按同一代理库全局限频，先记录重试时间再释放事务执行文件操作。`local_proxy/core.py` 和 `local_proxy/server.py` 分别管理独立和统一代理的后台任务。
- `local_proxy/codex_session_tokens.py` 只读定位最新状态库中的活动日志，排除已知父子关系、归档和回滚文件。`local_proxy/codex_rollout_repair.py` 两次非阻塞检查 Codex 写入锁，逐条核对代理差额和相应原始记录。仅当两份最新累计相同且减去全部已证明的差额恰好等于输入加输出时，更新最新生效的 `total_token_usage.total_tokens` 和 `thread_token_usage.total_tokens`，包括独立累计来自压缩快照的情况。
- 保持日志字节长度和索引偏移不变，在同目录下的私有临时目录内校验副本，原子替换并回读。回读失败则回滚，若回滚也失败则保留原始副本 `.token-repair-*/rollout.original`。锁协议无法确认、缺少凭据、存在其他偏差、日志超过 256 MiB 或单行超过 16 MiB 时不写入。
- `proxy_static/classic/app.js` 补充自动压缩设置提示。`proxy_static/src/request-timing.js` 和 `proxy_static/src/components/RequestTimeline.vue` 在现有侧栏展示状态，等待中的已结束请求仅在页面可见时每分钟刷新一次。
- `tests/test_codex_token_repair.py`、`tests/request_timeline.test.js` 和 `tests/local_proxy_conversation_turn_limit.test.js` 覆盖限频、过期、重启、写入保护、接口隔离及界面文案。

## 验证结果

- `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_codex_token_repair tests.test_codex_session_tokens tests.test_codex_compaction tests.test_conversation_turn_limit tests.test_request_timeline` 通过 82 项。模拟十个会话同时到期、两个任务并发检查，确认相邻尝试至少间隔 60 秒。
- `node --test tests/request_timeline.test.js tests/local_proxy_conversation_turn_limit.test.js tests/local_proxy_requests.test.js` 通过 38 项。`npm run build --prefix proxy_static` 成功。临时代理配合 Chrome 检查五种状态、明暗主题及 320 至 1360 像素宽度下的显示，未发现横向溢出。
- 在临时 `CODEX_HOME` 和本地模拟上游中运行 `codex exec` 与 `codex exec resume`。会话占用时返回等待。正常压缩后后台约 60 秒将两份累计从 245848 改为 1572，代理统计始终为 1572。恢复会话后两份累计和索引均为 2096。压缩后紧接 HTTP 400 的场景中，独立累计来自压缩快照，两份累计从 245324 改为 1048，恢复后均为 1572。两种场景均核对了文件长度和其余 JSON 数据，重复执行不会重复扣减。

- 两个独立的临时 Codex 会话在约一秒内先后触发压缩。共六条请求先全部显示等待，第一批结束后只有对应会话的三条记录显示成功，两次实际认领间隔 60.0734 秒。分别恢复两个会话后，两处累计和各自的索引均为 2096，代理总量为 4192。
- `.venv/Scripts/python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过，包含 `npm ci`、构建、JavaScript 语法、Python 和 JavaScript 全量测试。对比 `origin/main` 基线 `5b79c98`，忽略既有失败 0 项，无新增失败。`git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/135
