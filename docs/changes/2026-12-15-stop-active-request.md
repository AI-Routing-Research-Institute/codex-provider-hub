+++
id = "2026-12-15-stop-active-request"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 手动结束运行中的请求和展示当前尝试阶段

## 目标

在列表和详情中随时结束选中的运行中请求，同时显示每次尝试的阶段与次数。客户端自行决定是否发起新请求。

## 现状

阶段和尝试次数分布在两端，结果列仅显示次数。请求可被客户端断开或同会话接管，控制台尚不能单独结束请求。

## 设计范围

统一控制台和单服务支持按请求标识中断，覆盖响应前、等待重试和流式输出。两版界面同步显示结束状态及历史，结束后禁用按钮，保留已有明细。

## 非目标

不代客户端重发，不改变自动重试策略，不保证客户端重试，不改运行中的中转或触发发版。

## 兼容性

新增控制台 POST 接口和手动结束标识，复用既有历史字段。兼容旧记录，不要求修改客户端配置。新增用户功能选择 minor。

## 风险

按服务和精确请求键定位，避免同会话串扰。重复结束操作幂等，完成与取消竞态只结算一次。输出后中断须避免伪造正常完成。

## 测试计划

模拟请求覆盖连接、首包、首包检查、等待重试、输出中、并发及已结束请求。检查历史和下游结果，测试经典版和新版列表及详情，执行全量验证。

## 实际改动

- `local_proxy/core.py` 和 `local_proxy/server.py` 增加按请求键结束单条请求的 POST 接口。复用本地控制台权限和请求清理流程，在响应头发送前返回 HTTP 503，已输出时中断响应流。历史标记为手动结束，允许单独筛选。
- `proxy_static/classic/app.js`、`index.html`、`styles.css` 和 `proxy_static/src/components/RequestsView.vue`、`RequestTimeline.vue`、`src/styles.css` 在列表和详情增加结束按钮。阶段与尝试次数相邻展示，结束中的按钮防重复操作，已结束的按钮保持禁用。
- `proxy_static/src/api.js`、`classic-features.js`、`request-stop.js`、`request-timing.js`、`request-timeline.css` 负责单服务和统一入口请求地址、共享操作状态、计时与布局。
- `tests/test_request_timeline.py` 和 `tests/test_server.py` 模拟结束时的转发、历史、并发隔离和访问限制。`tests/local_proxy_requests.test.js`、`tests/local_proxy_vue_ui.test.js` 和 `tests/request_timeline.test.js` 检查新列、地址和状态展示。

## 验证结果

- `python -m unittest discover -s tests -p test_request_timeline.py` 10 项通过，`python -m unittest discover -s tests -p test_server.py -k stop_request` 1 项通过。
- `node --test tests/request_timeline.test.js tests/local_proxy_requests.test.js tests/classic_usage_features.test.js tests/request_source_filter.test.js tests/local_proxy_vue_ui.test.js` 65 项通过。
- `python -c "from pathlib import Path; import tempfile; from scripts.team_policy import run_full_verification; temp=Path.home()/'.codex'/'worktrees'; temp.mkdir(parents=True,exist_ok=True); tempfile.tempdir=str(temp); run_full_verification()"` 全量验证通过，基线豁免 0 项，无新失败。npm 安装报告依赖已有 1 项中危、4 项高危提示，本次未变更依赖。
- 使用隔离的 Uvicorn 本机随机端口和模拟上游验证，响应开始前返回 503，流式输出中断后下游检测到连接中断，日志明确显示用户手动结束，后续独立请求成功，中转没有额外发起请求。未调用真实供应商或验证特定客户端的自动重试。
- Chromium 对两版页面的模拟数据交互检查通过，包括详情和列表结束操作、禁用状态、保留其他活跃行及窄窗口显示。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/120
