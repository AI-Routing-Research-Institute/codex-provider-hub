+++
id = "2026-12-05-background-request-logging"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 完整日志开关与后台批量记录

## 目标

完整请求日志默认关闭，需要排查时开启；开启后后台批量追加完整日志，不让数据库写入和容量清理阻塞流转发。减少普通 GPT Responses 流兼容处理的事件级开销。

## 现状

所有请求始终记录正文；流转发在 yield 之前 await 数据库flush，所有会话共用锁。响应正文反复拼接、容量清理反复读取正文大小，导致I/O与锁等待。隔离三并发730KB响应实测完整日志模式18.28秒，无正文调试日志3.49秒。普通GPT也被拆为逐事件并经过兼容转换多层JSON解析。

## 设计范围

- Codex和Claude运行设置新增独立布尔字段 `full_request_logging_enabled`，默认false，位于历史限制下方；两套UI支持保存、回读、严格类型校验。常规请求列表、usage、错误/重试统计继续保留。
- 每个逻辑请求开始快照开关；已开始的请求按原选择完成日志。关闭不删除已有记录。
- 实际Profile使用后台日志写入器：转发仅将数据放入有界内存队列；后台批量追加、定期提交，优雅关闭刷完队列。日志API读取已提交快照，不阻塞转发等待日志同步完成。
- 新响应块用BLOB分块表追加，容量按字节元数据维护，清理在后台批量进行，不反复全表读取正文，不在转发共用锁中清理。旧格式记录继续可读。
- 队列与单正文均有上限；超限/写入失败明确报告日志不完整或后台异常，不无限占内存，不以日志I/O卡住模型流；正常容量内原始入站、出站、上游响应、转发正文按顺序完整保留。
- 原有同步RequestDebugStore显式调用保持可用；客户端请求无显式运行设置的测试/嵌入兼容性保持，实际运行Profile默认关闭。
- 普通GPT流减少重复JSON解析与逐事件线程切换；保留DSML/Chat桥接识别、DeepSeek消息phase、错误和终止事件的现有兼容行为，不只靠模型名盲目跳过识别。

## 非目标

不改变模型参数/路由/历史限制，不删除实际已有日志，不自动重启线上实例，不改变发布流程，不宣称修复全部14/18分钟等待或客户端工具等待。

## 兼容性

新增可选开关，旧配置缺字段时默认关闭；仅完整调试记录默认行为改变，基础统计不变。日志schema向前迁移并保留旧记录读取；不触碰供应商凭据。minor：新增可选功能并优化日志内部实现。

## 风险

后台写入会让调试页短暂滞后；异常退出可能丢失尚未提交的尾部。通过批量定期提交和优雅关闭降低风险，已有重启恢复处理继续保留。有界队列压力须可见报告，不允许静默称日志完整。兼容流优化要避免漏掉晚出现的DSML或更改普通GPT字节。

## 测试计划

- 日志：完整收发字节、分块/中文字节上限、旧库迁移、并发顺序、容量清理、关闭刷尾、慢写不挡转发、队列超限与写失败可见。
- 设置：默认关闭、两协议独立、保存回读、无效类型不更改共享设置、请求快照、重试和取消；关闭时不调用任何正文存储。
- 协议：普通GPT多块逐字节一致、流式首包不等结束、晚出现DSML、Chat桥接、DeepSeek phase与工具转换现有测试。
- 两套UI隔离实例检查；同一保存响应对照日志开关和并发性能；全量验证与基线比较、Ruleset及准确HEAD PR交付。

## 结构化自审

- 范围：用户要求的开关、异步批量日志、后台清理与GPT流优化均覆盖。
- 数据：默认不开正文日志；开启正常容量内完整保留，压力异常明确告知；不清理实际数据库。
- 流正确性：终止事件与usage继续准确；兼容识别保留；日志失败不使上游请求失败。
- 验证：性能对照必须验证响应字节和日志内容，不以少记录换取开启状态下提速。

## 实际改动

- 新增 `local_proxy/background_debug.py`：64MiB/4096事件有界队列、单写入线程、批量事务、退出刷尾、压力/失败状态。队列满即在后台保存不完整标记；事务回滚后停止该请求后续日志操作，避免继续使用失效记录，新的请求仍可恢复记录。上游尝试的开始、结束时间在入队前采集，避免把后台等待误计为网络耗时。
- `local_proxy/request_debug.py`：BLOB分块追加，字节计数元数据与批量容量清理；旧正文兼容读取，读端WAL快照不持有写锁。
- `local_proxy/core.py`、`server.py`：每请求快照开关，后台入队避免转发等磁盘，退出等待后台刷尾；小SSE事件直接capture，减少线程往返。
- `local_proxy/codex_profile.py`、`claude_profile.py`、`shared_settings.py`：两协议独立默认关闭、保存回读、严格校验与后台状态。
- `local_proxy/protocols/deepseek_dsml.py`：去除重复JSON观察解析，原生delta跳过phase重解析，SSE分块拆解改为单次split并及时输出首块。
- 经典HTML/JS与Vue运行设置加入开关和日志异常提示。
- 新增后台日志、慢写转发、边界/旧schema迁移、失败恢复、两种应用退出刷尾与设置API测试；前端保存回读测试及已有节点桩同步。协议错误保留已发出的Chat桥接响应ID和事件序号。

## 验证结果

- 针对性 `.venv\Scripts\python.exe -m unittest tests.test_background_debug tests.test_request_debug tests.test_shared_settings tests.test_codex_profile tests.test_claude_profile tests.test_deepseek_dsml tests.test_deepseek_runtime_conversion tests.test_reasoning_history_limit tests.test_tool_history_limit -q`：80项通过。
- `node --test tests/local_proxy_full_request_logging.test.js tests/local_proxy_reasoning_history_limit.test.js tests/local_proxy_tool_history_limit.test.js`：7项通过。
- 隔离UI（127.0.0.1:17993、临时数据目录、无真实凭据）：经典界面默认关闭→开启保存→新版回读开启→关闭保存→刷新仍关闭；Claude独立默认关闭→开启保存。测试服务已退出，端口停止监听。
- 离线性能对照：同一3,759,523字节请求、730,451字节响应（2342个SSE事件），模拟上游立即送出已保存响应，不执行工具、不访问真实上游。执行临时基准脚本 `codex-proxy-latency-benchmark-20261205.py new`：关闭日志单请求0.5607秒、三并发1.5827秒；开启后台日志单请求回复0.5719秒（含刷盘1.1962秒）、三并发回复1.6925秒（含刷盘3.7446秒）。此前同机旧实现三并发完整日志18.2831秒。所有返回字节与夹具一致，开启时所有原始/转发日志字节也完全一致。单次隔离测量，仅说明本地开销，不保证真实网络耗时。
- Ruleset `agent-delivery-main`（21697881）已通过 `scripts.team_policy.verify_ruleset` 验证。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：通过。`npm ci`、前端构建、全部JS语法检查通过，Python/JS完整测试与merge-base基线比较无新增失败；放行4项基线已有失败（3项StatusProviderUploadTests、1项VerificationBaselineTests）。完整输出保存在本机临时验证目录；不提交生成物或私有夹具。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/103
