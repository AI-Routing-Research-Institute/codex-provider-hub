+++
id = "2026-12-28-request-turn-counts"
headline = "请求记录新增“历史轮次”列，显示本次请求携带的历史模型回复轮数。"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 在请求记录中显示历史轮次

## 目标

在请求记录中直接看到客户端发送请求时携带了多少轮历史模型回复，方便对照上下文变化。

## 现状

列表的“本次 / 累计”与“Token / 缓存”相邻。项目已有历史对话轮次统计函数，但请求记录只保存了历史消息和用户消息的条目数，无法据此还原模型回复轮数。

## 设计范围

- 在两列之间增加单行“历史轮次”，让运行中和已完成的请求采用同一口径。
- 复用现有 `count_conversation_turns` 统计原始历史里的连续模型回复段。当前请求不加一，空历史显示“0 轮”。
- 复用已有请求元数据保存单个数字，列表只公开该轮次，旧记录缺少数据时显示“—”。

## 非目标

不统计用户消息序号或会话累计请求次数，不增加会话查询或推算，不改转发、历史裁剪、计费、路由和重试。

## 兼容性

请求列表只增加可选字段，不增加配置或数据库迁移。新增向后兼容的展示能力，选择 `minor`。

## 风险

历史可能已在客户端压缩或仅包含增量。仅显示请求实际携带的轮次，避免将其误解为会话总量。区分零值与缺失值，避免新列挤压操作区。

## 测试计划

覆盖首条消息、多轮对话、工具往返、重试、旧记录和缺失数据。验证表头和行的顺序、窄屏布局、主题、详情与结束操作，执行仓库全量验证。

### 开发前自审

- 分支和门禁：已安装钩子，从同步后的 `origin/main`（`3f831c0`）新建 `feat/request-turn-counts`，GitHub 主线规则 `agent-delivery-main`（21697881）处于启用状态，要求 PR 并支持 squash。
- 准确性和隐私：与已有历史对话轮次定义保持一致，基于请求原始输入计算，列表不返回消息正文。
- 性能和回退：复用已解析的请求和有界的元数据，保持分页、累计耗时与缓存统计的口径，旧数据不回填。

## 实际改动

- `local_proxy/core.py` 对原始 `input` 或 `messages` 数组调用已有的 `count_conversation_turns`，纯文本输入记为 0。用现有请求元数据保存 `history_turns`，在运行中和历史记录中只读出该数值。历史列表先分页再取元数据。
- `proxy_static/classic/index.html`、`proxy_static/classic/app.js` 和 `proxy_static/src/classic-studio.css` 在“本次 / 累计”与“Token / 缓存”间显示“历史轮次”，窄屏卡片保留文字标签。
- `tests/test_request_timeline.py` 与 `tests/local_proxy_requests.test.js` 覆盖同一会话历史变短、并行工具、重试、旧记录、零值和列顺序。

## 验证结果

- `python -m unittest tests.test_request_timeline tests.test_session_attribution tests.test_conversation_turn_limit` 通过 68 项。
- `node --check proxy_static/classic/app.js`、`node --test tests/local_proxy_requests.test.js`、`npm run build --prefix proxy_static` 和 `git diff --check` 均通过，前端专项测试 19 项。
- 本地临时数据库和无头 Chrome 实测顶部与侧边导航下的 27 种窗口宽度（320–1600 像素），共 54 组布局均无溢出或错列。零值、缺失值、详情弹窗和结束确认操作正常。
- `python -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过。依赖安装、构建、JavaScript 语法检查和 Python、JavaScript 全量测试均通过，基线豁免 0 项，无新增失败。
- 本地试用通过，提交 `0b82468` 的 pre-push 全量验证通过，基线豁免 0 项，无新增失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/132
