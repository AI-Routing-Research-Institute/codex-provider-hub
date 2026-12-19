+++
id = "2026-12-15-request-byte-breakdown"
type = "feature"
release_bump = "patch"
status = "verified"
+++

# 请求详情中的字节构成

## 目标

在请求详情中展示客户端请求体大小、请求体构成、每次上游尝试的请求体与读取到的响应体字节数，帮助用户判断大请求来自何处及重试累计流量。

## 现状

请求列表和详情已有请求体大小（活跃请求）及重试时间线，但已完成历史记录没有常规字节统计，失败/成功的逐次尝试也没有独立的流量计数。完整请求日志能存正文，但默认关闭且不是轻量用量指标的合适依赖。

## 设计范围

- 读取请求正文时计算精确原始字节数，并基于已解析 JSON 结构估算系统提示、工具定义、会话内容及其他字段的分布；图片数量单独提示并计入会话内容。总和校准到原始正文大小，无法解析时标记未解析。
- 每次尝试累计构建的上游请求体字节数，以及代理实际读取到的上游响应体字节数；标注失败尝试可能只读到部分响应。
- 活跃请求显示原始包大小和当前尝试的实时计数；请求完成后把仅含计数和类别的紧凑元数据保留在请求历史中。
- 在请求详情摘要之后、失败原因和时间线之前加入流量卡片；把逐次大小放入现有尝试时间线，避免再建重复列表。
- 统计不依赖完整请求日志，不保存新的请求/响应正文，不增加每个数据块的数据库写入。

## 非目标

- 不推算或替代 Token 用量，不将字节数称作 Token。
- 不计算 HTTP 头、TLS、TCP/IP 包头或网络层压缩后的实际网卡流量。
- 不更改重试、供应商切换、完整日志保存策略或请求转发字节。
- 不回填旧历史记录中未采集的分项。

## 兼容性

在现有请求历史和活跃请求 SQLite 表中新增可空/默认值计数元数据列，启动时兼容迁移；旧历史显示“未记录”。API 新增可选字段，旧客户端忽略即可。请求和响应正文仍不进入常规用量历史；估算按结构迭代遍历，字符串按有界块计算 UTF-8 长度，不重新序列化整份正文。

版本 bump 选择 `patch`：这是兼容的诊断信息补充，不改变代理转发、重试或既有 API 的必填字段。

## 风险

- JSON 解析和分类增加随正文大小线性增长的 CPU 工作；复用已解析请求树，不创建额外的整份正文副本。
- 结构化分类按 JSON 语义估算，不能包含实际网络头/传输协议开销；显示“估算构成”。
- 取消或上游中断时响应体可能只读到部分，明确标示已读取字节而非声称完整响应大小。
- 数据库迁移或保存失败不得影响请求转发；缺少元数据时界面显示未记录。

## 测试计划

- Python 测试覆盖字段分类、不可解析正文、分项求和、重试累计、逐次收发量、重试交接后的重启恢复以及旧记录缺少元数据。
- 请求转发测试覆盖两次模拟上游尝试的正文大小和响应读取量，并确认常规历史表只保存数字和分类、不保存正文。
- JS 测试覆盖字节单位显示；执行专项和全量 Python/JS 测试、Python 编译、前端依赖安装与构建、`git diff --check` 和仓库 pre-push 基线验证。

## 结构化自审

- 从已 fetch 的 `origin/main` 所在功能分支继续；保留工作区既有请求错误摘要和供应商重试改动，不将其混入本说明范围。
- 新增数据仅为有界整数字节计数、小型 JSON 类别汇总和有限尝试列表，不写请求/响应正文。
- 本说明先以 `planned` 建立，完成实现后改为 `implemented`；全量验证通过后标记为 `verified`。

## 实际改动

- `local_proxy/core.py`：为用量历史、活动请求和重试记录增加可空字节元数据及启动迁移；分类请求正文构成并只保存分类数字；累计每次尝试构建的请求体字节和代理读取的响应体字节。重试开始时清除活动记录中的上一尝试大小，避免重启恢复后重复累计；活动流量按首块、64 KiB 或 250 ms 更新内存状态，不逐块写 SQLite。
- `proxy_static/src/components/RequestTimeline.vue`、`proxy_static/src/request-timeline.css`、`proxy_static/src/request-timing.js`：在请求详情摘要下显示客户端请求体大小、累计尝试请求体、上游响应读取量、正文分类估算和每次尝试的收发大小；同时显示历史消息数、用户消息数和图片数；旧记录显示未记录，空请求体和非 JSON 正文分别说明。
- `tests/test_request_timeline.py`、`tests/test_proxy_core.py`、`tests/request_timeline.test.js`：覆盖分类估算、重试累计、逐次流量字段、正文不落库、重启恢复去重、旧库迁移和单位格式。

## 验证结果

- `python -m unittest discover -s tests -p test_request_timeline.py`：13 项通过。
- `python -m unittest discover -s tests -p test_proxy_core.py`：155 项通过。
- `node --test tests/request_timeline.test.js`：7 项通过；`node --check proxy_static/src/request-timing.js` 与 `node --check tests/request_timeline.test.js` 通过。
- `python -m py_compile local_proxy/core.py` 与 `git diff --check` 通过。
- `python scripts/team_policy.py pre-push`：依赖安装、前端构建、语法检查及全量 Python/JS 基线验证通过；基线既有失败 0 项，无新增失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/122
