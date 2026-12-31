+++
id = "2026-12-31-session-token-format"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 请求详情中的会话 Token 统计使用统一缩写

## 目标

让请求详情中的真实累计、日志累计和差额与控制台其他 Token 数值使用相同的 K、M、B 单位，便于在窄弹窗内阅读和比较。

## 现状

会话统计使用带千分位的完整整数，较大累计值会占用过多空间。控制台已有统一的 Token 格式化函数。

## 设计范围

三项统计复用现有格式化函数。差额用原始整数计算并保留正负号。悬停时在原有说明中展示完整数值。

## 非目标

不改变统计口径、修正状态、请求缓存和流量展示，不修改后端或数据。

## 兼容性

仅修正前端数字显示，选择 patch。接口、配置和数据格式不变，无需迁移。

## 风险

两个累计值可能缩写为相同文本。用整数计算差额和状态，提供精确数值供核对。区分零、无效和缺失记录。

## 测试计划

测试 K、M、B、单位边界、正负差额、相同缩写下的微小差异、零和缺失状态。在本机隔离的请求详情中检查窄屏、桌面和悬停说明，运行前端及仓库全量验证。

## 结构化自审

已安装 hooks 并 fetch origin/main，当前本地功能分支 feat/collapsible-app-shell 基于最新主线 592a4b0，初始工作区干净。已只读核验 agent-delivery-main 规则集。修改范围限定为弹窗、前端辅助函数、对应测试和本说明。

## 实际改动

- `proxy_static/src/request-timing.js` 使用 `formatTokenCount` 显示真实累计、日志累计和差额，保留精确值，正差额显示加号。
- `proxy_static/src/components/RequestTimeline.vue` 在三项统计的悬停说明中加入千分位完整数值。
- `tests/request_timeline.test.js` 覆盖缩写、正负号、完整数值和两个累计值缩写相同时的差额及修正状态。

## 验证结果

- `node --test tests/request_timeline.test.js tests/token_format.test.js` 通过 20 项，无失败。
- `$env:PYTHONUTF8='1'; .\.venv\Scripts\python.exe -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过。依赖安装、构建、语法检查、Python 和 JS 测试通过，忽略既有失败 0 项，新增失败 0 项。
- `$suites = (Get-ChildItem -File tests -Filter '*.test.js').FullName; node --test @suites` 通过 197 项，无失败。
- 在仓库外运行 `node "$qa\session-tokens.cjs"`，用临时数据库和模拟会话数据打开请求详情。Chrome 下 1440px、390px 和 320px 三种宽度共 24 组检查通过，覆盖深浅主题、完整数值提示、差额、零、缺失数据、关闭弹窗及水平溢出。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/167
