+++
id = "2026-12-29-debug-log-storage"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 完整请求日志的存储预警、磁盘保护和手动清理

## 目标

让排障记录持续保留到用户手动清理。在运行设置中展示各协议的日志占用和写入状态，剩余空间过低时暂停抓取，恢复后自动记录新请求。

## 现状

旧实现按 300 条或 512 MiB 正文淘汰主记录，包括尚在重试的请求。后续重试可遗留没有主请求的尝试，重复保存相同正文。日志初始化后外部删除文件可能导致空库缺表。设置只有完整日志开关和通用错误提示，用户无法安全地在线释放磁盘空间。

## 设计范围

- 产品取消条数和总正文自动淘汰，保留有界分页和单份正文、后台队列保护。按同一请求内的实际内容复用重复的上游请求正文，逐次保留响应和结果。
- 统计数据库和 SQLite 附属文件占用，按 1、5、10 GiB 提示。实际日志卷剩余 10 GiB 以内警告，低于 5 GiB 暂停完整日志，回升至 8 GiB 恢复。处理写满错误、记录暂停时间和跳过数量，标记已截断的采集，保留用户设置。
- 控制台展示存储、时间、余量与状态。按服务确认清空，隔离旧请求和待处理写入，清理完成后从新请求继续。文件被外部移走后支持重新初始化。

## 非目标

不改变中转、路由、重试策略及普通请求历史、用量、供应商和脱敏记录。不自动清除历史数据，不将原始请求内容放入存储状态或告警，不实际清理用户数据库。

## 兼容性

按 minor 发布，新增本地控制功能和状态字段。兼容现有开关与历史库，旧正文仍可读取。Codex 和 Claude 独立管理。保留原有摘要和单次尝试的读取语义。

## 风险

- 隐私和磁盘增长。明确提示长期保存的风险，按真实卷检测剩余空间，后台写入故障与转发隔离。
- 清理与并发读写冲突。只允许受保护的本地确认操作，串行化文件切换，防止清理前的任务回写。发生占用时返回可理解的错误。
- 大库扫描、重试正文复制和详情展开可能导致内存增长。状态走文件元数据，避免全库加载或重写，分页限制单次查询。

### 结构化自审

- 范围：共用控制台及两个协议的独立调试库，覆盖独立代理和统一代理入口。
- 数据：利用隔离临时目录跑真实 SQLite 和模拟上游，保留原有数据和用户开关。
- 边界：包括残留大库、日志关闭、低空间、队列溢出、正在重试、手动清理、外部删库和重启。

## 测试计划

使用临时文件和模拟余量覆盖阈值、恢复、SQLITE_FULL、超出原限制、重复及变化正文、分页、历史库、异步清理、接口权限与协议隔离。运行相关 Python/JS 测试及仓库全量验证，使用临时代理检查浏览器显示、确认与取消交互。

## 实际改动

- `local_proxy/request_debug.py` 去除 300 条和 512 MiB 自动淘汰，按请求复用重复上游正文，检查主记录，分页读取请求与尝试，兼容旧结构。增加安全清空、缺失文件重建、暂停标记和空库识别。
- `local_proxy/background_debug.py` 和 `local_proxy/debug_storage.py` 在后台检查实际卷的余量及日志文件占用。低于 5 GiB、写满或无法读取余量时暂停，达到 8 GiB 且可写后恢复。用代次隔离旧请求、排队事件和晚到的重试。状态只返回计数和文件元数据，大库无需打开，小空库在首次查询时检查是否有数据。
- `local_proxy/debug_control.py`、`local_proxy/core.py` 和 `local_proxy/server.py` 为单协议和统一代理注册共用本地控制接口，限制清理范围，并验证请求头和显式确认。
- `proxy_static/classic/index.html`、`proxy_static/classic/app.js`、`proxy_static/src/classic-studio.css` 和 `docs/codex-local-proxy.md` 增加存储状态、分级提醒、菜单标记、按协议确认清空和使用说明。状态刷新不覆盖未保存的设置。
- `tests/test_request_debug.py`、`tests/test_background_debug.py`、`tests/test_debug_storage.py` 和 `tests/local_proxy_full_request_logging.test.js` 覆盖保留、迁移、去重、磁盘暂停与恢复、转发、清理隔离和控制台交互。

## 验证结果

- `python -B -m unittest tests.test_debug_storage` 14 项通过，含 SQLite 限制最大页数触发写满、临时文件外部删除、独占锁冲突和两个协议的接口隔离。
- `node --check proxy_static/classic/app.js`、`npm --prefix proxy_static run build` 通过。运行 `node --test --test-reporter=dot tests/local_proxy_full_request_logging.test.js tests/local_proxy_console_ui.test.js tests/local_proxy_conversation_turn_limit.test.js tests/local_proxy_requests.test.js tests/local_proxy_vue_ui.test.js` 共 49 项通过。
- 临时库合成 2 个请求、8,838 次尝试、每次 2 MiB 的重复请求正文，实际存储 2 份正文和 8,836 个引用。库大小 8,400,896 字节，末次正文还原正确，SQLite 快速检查通过，清空后 73,728 字节。压力测试使用合成数据，未操作用户库。
- 临时双协议代理与 Chromium 无头浏览器验证深浅主题、435 像素窄窗口、确认与取消、跨协议隔离、保留未保存的开关和错误检测。大库和低余量展示使用模拟状态。
- 临时库并发压力检查使用 8 个写入任务，交错执行清空、低空间暂停及恢复。后台队列排空，写入失败与队列溢出均为零，无孤立尝试、正文引用或响应分块，SQLite 快速检查通过。
- `python -u scripts/team_policy.py pre-push` 基于 `origin/main` 的 `5b79c98` 通过，包含 npm ci、构建、JavaScript 语法检查、Python 及 JavaScript 全量测试，忽略基线失败 0 项，无新增失败。npm 安装时报告既有依赖告警 5 条，本次未修改依赖。
- `git diff --check` 和 `git diff --cached --check` 通过。当前仅本地实现和验证，未提交、推送或创建 PR。

- 本轮整合最新 `origin/main`（`dd5b2618b8c09107a126a3e40622255f5f25eb57`）后，执行 `python -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过 npm ci、前端构建、JavaScript 语法检查及 Python、JavaScript 全量验证，忽略基线既有失败 0 项，无新增失败。仅整理本地提交和同步主线，未推送、发版或重启用户服务。
- 拆分后的存储功能暂存内容通过 `git checkout-index` 导出到临时目录，`node --check proxy_static/classic/app.js`、`node --test --test-reporter=dot tests/local_proxy_full_request_logging.test.js tests/local_proxy_requests.test.js`（23 项）和 `python -B -m unittest tests.test_debug_storage tests.test_background_debug tests.test_request_debug`（36 项）均通过。未使用用户数据库。

- 提交 `4d43f577568e83948db69e67c9ac086a51f843c2` 的实际推送前检查通过，忽略基线既有失败 0 项，无新增失败。PR #137 关联本次功能说明。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/137
