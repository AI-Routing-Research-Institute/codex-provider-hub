+++
id = "2026-12-26-live-reasoning-progress"
headline = "请求列表和详情可查看推理、工具调用、正文输出及已接收数据量，连续 45 秒无新数据时显示提醒"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 显示 Codex 请求的推理进度和本次接收量

## 目标

让用户在请求记录中区分等待首包、收到明确推理事件和已开始正文输出，看到本次尝试的接收量及长时间无新数据的提示。

## 现状

当前首包预检会暂存推理事件。列表一直显示检查首包，用户无法区分仍在收到推理事件的请求和长时间没有新数据的请求。详情已有流量统计，列表已有本次和累计耗时。

## 设计范围

- 在已有 Codex 流式响应处理过程中识别明确的推理及正文事件，按本次尝试提供轻量状态、已读响应字节数和最近接收时间。
- 在经典及新版控制台的阶段区域显示进度并复用现有耗时。长时间没有收到新数据时提示空闲时长，收到新数据后恢复。首次等待、重试、换节点和结束时正确重置。
- 保持请求详情、结束操作、历史结果与流量统计的语义一致。无需启用完整日志。

## 非目标

不调整请求内容、推理档位、预检转发时机、超时、重试策略、备用节点或 RD-Agent。不记录推理文本或改变 Claude 协议行为。

## 兼容性

只增加兼容的运行时信息，沿用当前刷新方式，旧数据可回退。无数据库迁移和配置变更。新增可见能力，选择 minor。

## 风险

- 结构化自审覆盖准确性、实时性、性能和隐私。只根据明确事件判断，心跳和初始化不能误判推理。正文及终态优先，重试不沿用前次进度。
- 复用已有事件处理与流量计数，限制高频更新，不把响应原文带入控制台，不为每条记录发起额外请求。检查窄屏换行与明暗主题。
- 空闲提示仅用于展示，避免造成误重试或当作失败。

## 测试计划

使用模拟上游验证分块事件、等待、推理、正文、无正文结束、重试和取消，断言字节一致及现有预检不变。测试列表与详情的时间、单位、回退及显示切换，检查实际渲染，最后运行仓库全量验证。

## 实际改动

- `local_proxy/core.py` 在上游流读取处按本次实际读取的响应体字节计数，在内存中更新最近收包时间。预检及转发阶段复用已有 SSE 解析结果，通过活动请求列表和详情返回 `stream_activity` 和本次接收量。重试时清空上一次状态，避免累计接收重复计算。保留原有阶段、错误判断、超时与提交边界。
- `proxy_static/src/request-timing.js`、`proxy_static/classic/app.js`、`proxy_static/classic/index.html`、`proxy_static/src/components/RequestsView.vue` 在两版列表中区分检查首包、模型推理、生成工具调用及正文输出，显示本次已收数据，连续 45 秒没有收到新字节则提醒。沿用原耗时与刷新机制，经典入口脚本更新至 v47。
- `proxy_static/src/components/RequestTimeline.vue`、`proxy_static/src/classic-studio.css`、`proxy_static/src/request-timeline.css` 在详情显示当前进度、接收量、最近收包时间并适配主题及窄屏。
- `tests/test_request_timeline.py`、`tests/request_timeline.test.js`、`tests/local_proxy_requests.test.js`、`tests/local_proxy_vue_ui.test.js` 覆盖分块、重试、备用切换、完整日志开关、详情计数、空闲恢复、历史回退及资源版本。

## 验证结果

- `python -m unittest discover -s tests -p test_request_timeline.py` 通过 22 项。
- `node --test tests/request_timeline.test.js tests/local_proxy_requests.test.js tests/local_proxy_vue_ui.test.js tests/request_source_filter.test.js` 通过 69 项。
- `python -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过依赖安装、控制台构建、JS 语法、Python 和 JS 全量测试。忽略基线失败 0 项，无新增失败。npm 提示已有 5 项依赖风险，本次未改依赖。
- `python "$env:TEMP/codex-live-progress-ui-mwd2__2m/server.py"` 使用独立端口、模拟状态与临时库，通过无头 Chromium 访问两版控制台。检查深浅色、详情、空闲恢复、阶段切换、结束按钮焦点及非 Codex 回退。经典版 320 至 1600 像素共 11 种宽度，无阶段文本裁切或页面横向溢出。
- `python -` 通过只读 SQLite 离线回放 6 条已完成的 Responses 流，重新按 257 字节切块，每条均识别出推理与正文，计数和转发内容与原记录一致，未调用外部供应商。
- `git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/129
