+++
id = "2026-12-25-request-cache-rate"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 在 Codex 请求记录展示单次与筛选范围的缓存命中率

## 目标

直接从 Codex 请求记录观察每次请求的上游缓存命中率，悬停查看用量明细，并能了解全部筛选结果的综合命中率。

## 现状

经典控制台的 Token 列只显示总量，详情中才有上游命中率。列表计数没有包含筛选范围缓存用量，已有缓存数值为零时可能是缺少统计。

## 设计范围

- 经典页保留九列和分页。Token 下方给出带颜色的命中率，悬停和键盘聚焦显示输入、输出、读取、未命中、总量和命中比例。适配明暗主题、小窗口和浮层边界。
- 使用同一筛选范围的缓存读取总量除以有有效统计的输入总量。与列表计数合并查询，排除运行中、估算和未提供用量的记录，保留上游明确返回的零。兼容仅有正数缓存量的历史记录。
- 共享请求列表数据和计算方式。保持原有请求详情、行点击、结束按钮与筛选行为。实测补充修正经典版详情缺少缓存行间距的问题。

## 非目标

不更改上游请求、脱敏、重试、用量计费或 Claude 的统计口径，不增加缓存率筛选、逐行进度条或请求详情轮询。

## 兼容性

请求列表接口只增补轻量字段，不迁移数据库、不新增配置，旧记录缺少依据时显示未知。面向用户新增查询能力，选择 minor。

## 风险

- 结构化自审已覆盖范围、隐私、性能和回退。浮层只接收数字统计，避免展示原文。保留已有缺失值语义，防止零值误导。
- 按全部筛选结果统计，游标只限制列表。避免遍历请求正文及额外接口调用。刷新时规避上一筛选条件的迟到响应和失效浮层。

## 测试计划

覆盖真实零、旧版正值、缺失值、无效值、重试、条件筛选与跨页汇总。用示例数据检查主题、浮层、分页和详情，运行仓库自动化验证。

## 实际改动

- `local_proxy/core.py` 在原有历史查询中给出逐条 `cache_reported` 和游标之前的筛选汇总 `cache_summary`，沿用旧数据去重规则，不读取请求正文、不改存储结构。
- `proxy_static/classic/index.html`、`proxy_static/classic/app.js`、`proxy_static/src/classic-features.js`、`proxy_static/src/classic-studio.css` 在经典版的 Token 列显示第二行命中率，页脚显示综合命中率与已缓存 Token。保留九列，适配小屏。
- `proxy_static/src/request-timing.js`、`proxy_static/src/request-cache.js` 统一校验与计算上游缓存数据。仅在悬停或聚焦有效记录时创建一个用量浮层，支持 Esc、失焦、滚动和翻页关闭。
- `proxy_static/src/components/RequestsView.vue`、`proxy_static/src/styles.css` 复用统计与浮层，新版控制台在原计数旁显示筛选汇总。两版均保持 Claude 只展示 Token。
- `proxy_static/src/components/RequestCache.vue`、`proxy_static/src/request-timeline.css` 把缓存详情排版放入两个入口都会加载的样式表，补充明暗主题样式。修复经典版详情缓存数字连在一起的问题。
- `tests/test_request_timeline.py`、`tests/test_server.py`、`tests/local_proxy_requests.test.js`、`tests/request_source_filter.test.js`、`tests/request_timeline.test.js` 覆盖汇总、筛选、分页、无效统计、分色边界、历史数据和经典版构建资源。
- `tests/local_proxy_vue_ui.test.js` 同步经典版脚本的资源版本号断言，检查 `app.js?v=46`。

## 验证结果

- `python -m unittest discover -s tests -p test_request_timeline.py` 通过 18 项。
- `node --test tests/local_proxy_vue_ui.test.js tests/request_timeline.test.js tests/request_source_filter.test.js tests/local_proxy_requests.test.js` 通过 68 项。
- `python "$env:TEMP/codex-request-cache-ui/server.py"` 启动隔离的本机服务，使用临时 SQLite 数据与模拟上游，通过 Playwright 调用 Chromium。访问经典和新版页面，校验 7.75% 的示例、零值和未知值、筛选汇总、翻页、自动刷新、键盘焦点、浮层关闭、结束按钮状态、原详情和 Claude 展示。经典版验证明暗主题和 320 至 1600 像素宽度，均通过。没有访问真实供应商。
- `python -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 首次发现经典入口版本断言仍检查 v45，同步到 v46 后重新全量运行，依赖安装、构建、语法检查、Python 与 JS 用例均通过，未忽略基线失败，无新增失败。
- `git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/128
