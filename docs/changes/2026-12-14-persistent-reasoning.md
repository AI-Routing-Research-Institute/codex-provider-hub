+++
id = "2026-12-14-persistent-reasoning"
type = "feature"
release_bump = "patch"
status = "verified"
+++

# 识别持续推理档位

## 目标

请求记录能区分 GPT-6.3 Astra 持续推理会话与固定 reasoning effort，并以中文标注。

## 现状

请求记录保存 reasoning.effort 字符串，但当前档位标签只识别 low、medium、high 和 xhigh，新版界面还将未知值显示为空白。持久模式在官方 Codex 客户端中会序列化成 disabled，需要根据可信 Codex 请求和模式上下文区分。

## 设计范围

读取初始 reasoning effort 和 Responses API input 中的 configuration_update，按输入顺序解析会话的有效档位；识别确认的 Codex Persistent 模式为“持续 ∞”；支持 max 和超高标签；hover 显示原始值；保留其他客户端 disabled 为原始/未知语义，不推断为 Persistent。为活动请求和历史记录保存必要的模式来源信息。

## 非目标

不修改上游请求，不重写模型配置，不推断客户订阅和模型执行内部行为。

## 兼容性

请求记录 API 保留原始 reasoning_effort，新增可选的配置更新值和模式字段。SQLite 使用幂等迁移。选择 patch，因为这次修正已有推理强度列的显示和兼容性，沿用现有转发协议和客户端配置。

## 风险

禁止仅凭 disabled 将任意客户端识别为 Persistent。未能证明来源或上下文特征时保留 disabled。只处理结构化配置，不解析聊天文本。

自审确认识别限定在 Responses 请求，来源线索只用于展示。历史记录只根据保存的信息展示。验证覆盖切换回固定档位、无效更新和请求中断恢复。

## 测试计划

测试固定档位、持续档位、第三方 disabled、无档位、中途配置更新、活动请求和历史重开读取、两版前端和版本迁移。运行相关 Python/JS 测试、完整仓库门禁、npm ci/build 与 node --check。

## 实际改动

- `local_proxy/request_reasoning.py` 解析 Responses 的初始档位、最后一条有效的推理配置更新和显式持续配置。根据 Codex 发起方、客户端标识或结构化元数据解释嵌套的 `disabled`，无来源的记录保留原值。
- `local_proxy/core.py` 在解析模型时一并读取推理设置，活动列表和历史 API 提供原值、更新值、模式和悬停文案。两张 SQLite 表增加可空字段，重试和重启恢复保留档位信息。
- `proxy_static/classic/app.js`、`proxy_static/src/components/RequestsView.vue`、`proxy_static/classic/styles.css`、`proxy_static/src/styles.css` 在两版请求列表展示紫色“持续 ∞”、最大档和原值提示，并适配深色主题。
- `tests/test_proxy_core.py`、`tests/local_proxy_requests.test.js` 覆盖来源判定、切回固定档位、转发正文一致性、历史恢复、数据库迁移和双版页面。

## 验证结果

- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_proxy_core.RequestReasoningTests tests.test_proxy_core.UpstreamTimeoutTests.test_active_request_exposes_reasoning_effort tests.test_proxy_core.UsageTests tests.test_proxy_core.ProxyAppTests.test_reasoning_update_survives_forwarding_and_history_reopen tests.test_response_models` 通过 38 项测试。
- `node --test tests/local_proxy_requests.test.js tests/local_proxy_vue_ui.test.js tests/request_source_filter.test.js` 通过 49 项测试。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 完成 npm ci、Vite 生产构建、node --check、Python 与 JavaScript 全量测试。忽略基线失败 0 项，新增失败 0 项。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/119
