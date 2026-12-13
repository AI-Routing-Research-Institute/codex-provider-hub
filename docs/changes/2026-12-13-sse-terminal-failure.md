+++
id = "2026-12-13-sse-terminal-failure"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 修正流式响应的空白预检和终止失败记录

## 目标

让没有可见正文的流式临时错误按已有策略重试，确保终止失败在客户端断开时仍可追踪。让请求列表同时呈现 HTTP 状态和流内失败原因。

## 现状

上游可能先以 HTTP 200 发送一个空格，再以 response.failed 结束。首个空格会让预检提前结束，客户端收到终止事件后立即断开还可能取消异步结算，导致历史记录显示成功和零用量。

## 设计范围

- 文本和拒绝增量仅含空白或零宽字符时继续有界预检，正常回复保留原始字节。
- 错误类别沿用现有判定。重试开关、次数上限与间隔完全由现有策略控制，拒绝访问文案只用于展示。
- 保护终止事件解析和记录，保留上游错误类别、摘要与真实 HTTP 状态。
- 请求列表显示流内错误，区分成功、失败、取消和同会话接管。

## 非目标

历史数据回填、修改上游访问权限和调整用户重试配置均在本次范围之外。

## 兼容性

沿用已有协议、数据表、错误字段和重试次数设置。选择 patch，修复现有行为且无需数据迁移。

## 风险

预检等待过长可能延迟首段输出，沿用现有字节和超时边界。取消与终止事件竞态可能干扰计费和错误归类，用确定性断开测试检查结果和记录次数。

## 测试计划

用合成事件覆盖分块空白、正常缩进、输出后失败、无限重试后恢复、有限次数耗尽、关闭重试和终止后断开。检查请求列表错误文案与正常状态。离线回放已保存的流式响应，运行仓库完整验证。

## 结构化自审

- 输入与边界覆盖空白、可见内容、明确终止事件及未完成流。
- 数据处理只使用已清洗的错误摘要，回归样例采用合成数据。
- 交付范围限定本地中转和请求列表，由用户手动重启服务。

## 实际改动

- `local_proxy/core.py` 继续预检空白文本和拒绝增量，在终止处理完成后传播取消信号，统一保存请求和调试结果。请求列表接口为上游拒绝访问提供简短标签。
- `proxy_static/src/components/RequestsView.vue`、`proxy_static/src/styles.css` 和 `proxy_static/classic/app.js` 展示失败标签和详细错误，适当加宽新版结果列。
- `tests/test_proxy_core.py` 和 `tests/local_proxy_requests.test.js` 覆盖空白预检、配置次数、断开竞态和两套请求列表。

## 验证结果

- 首轮完整检查发现旧连接关闭等待阻塞同会话接管，以及取消标签写法与界面测试不符。已将连接关闭移出取消保护，恢复既有标签映射并重新验证。
- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_proxy_core tests.test_request_debug tests.test_fast_restart -q` 通过 166 项。
- `node --test tests/local_proxy_vue_ui.test.js tests/local_proxy_requests.test.js` 通过 44 项。执行 `git diff --check` 通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过。依赖安装、构建、JS 语法和 Python、JS 测试全部通过，基线豁免零项。
- 使用 httpx.MockTransport 和临时 SQLite 离线回放。无限模式连续拦截六次失败，第七次模拟成功，记录六次间隔为五秒的重试调度。最大尝试次数设为三次和一次时均按上限返回 502。关闭重试时，正常结束、终止后断开和统计中断开均保留原始响应及一条失败记录。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/118
