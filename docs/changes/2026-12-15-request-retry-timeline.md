+++
id = "2026-12-15-request-retry-timeline"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 请求重试时间线与分段计时

## 目标

在请求列表中区分本次和累计耗时，展示当前阶段及成功前的失败，按请求查看重试原因和每次尝试。

## 现状

成功记录只显示 HTTP 状态，重试时阶段被次数遮盖。请求保留七天，恢复事件仅保留一天，旧记录缺少精确的单次耗时。

## 设计范围

经典和新版界面提供阶段、重试倒计时、总耗时、结束时间、筛选与可复制的详情时间线。保留轻量元数据七天，按需读取详情，复用已有事件，减少列表刷新造成的干扰。

## 非目标

不调整转发、重试次数、退避或计费策略，不记录额外正文，不重启运行中的中转。

## 兼容性

采用附加字段和只读查询兼容旧库，保留原恢复面板的 24 小时口径。新增可选筛选和详情功能，选择 minor。

## 风险

按请求唯一标识关联，避免并发串行。旧数据缺失时明确标注，避免推算时长。摘要沿用清理规则，长时间重试限制单次读取量。

## 测试计划

隔离数据库与模拟上游测试成功、重试、超时、切换、取消、七天清理和历史检索。验证两版界面的计时、刷新和详情，运行项目全量门禁。

## 实际改动

- `local_proxy/core.py` 和 `local_proxy/server.py` 给单服务及统一控制台增加按请求读取尝试记录的接口。用请求起始时间和序号关联，旧记录只在唯一匹配时展示明细。保存单次开始时间、实际状态码和清理后的失败摘要，不依赖完整日志。关联明细保留七天，恢复面板仍只查最近一天。
- `proxy_static/classic/app.js`、`index.html`、`styles.css` 和 `proxy_static/src/components/RequestsView.vue`、`proxy_static/src/styles.css` 更新两版请求列表、状态筛选、历史错误检索、窄窗口模型显示和运行计时，保留已加载的历史页。
- `proxy_static/src/request-timing.js`、`request-timeline.css`、`components/RequestTimeline.vue` 和 `classic-features.js`、`classic-features.css` 复用计时和详情抽屉。展示等待倒计时、最近收包、原因分布和逐次明细，连续相同错误折叠，按需加载更早的尝试。
- `tests/test_request_timeline.py`、`tests/test_server.py` 和 `tests/request_timeline.test.js` 覆盖等待到成功、有限重试超时、供应商切换、历史兼容、时间线分页、同时间并发隔离和显示逻辑。

## 验证结果

- `python -m unittest discover -s tests -p test_request_timeline.py` 和 `python -m unittest discover -s tests -p test_server.py -k request_timeline` 共 5 项通过。
- `node --test tests/request_timeline.test.js tests/local_proxy_requests.test.js tests/classic_usage_features.test.js tests/request_source_filter.test.js tests/local_proxy_vue_ui.test.js` 共 64 项通过。
- 只读复制旧库后在临时副本核对，历史查询可检索到重试后成功的记录，92 条失败均关联正确，缺失的末次耗时保持为空。
- 运行 `python -c "from pathlib import Path; import tempfile; from scripts.team_policy import run_full_verification; temp=Path.home()/'.codex'/'worktrees'; temp.mkdir(parents=True,exist_ok=True); tempfile.tempdir=str(temp); run_full_verification()"`。依赖安装、构建、JS 语法检查与全套 Python、JS 测试均通过，基线豁免 0 项。npm 报告依赖存在 1 项中危和 4 项高危问题，未调整依赖版本。
- 隔离 Chromium 模拟请求，经典版与新版在 1550×820 和 1180×740 下均完成交互检查。验证运行计时、请求完成刷新、重试后成功、展开相同错误、加载更早尝试和两种关闭方式。未重启运行中的中转服务。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/120
