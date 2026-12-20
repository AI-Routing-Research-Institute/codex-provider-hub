+++
id = "2026-12-19-privacy-masking"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 请求正文脱敏与处理报告

## 目标

新增独立“脱敏”菜单，集中控制请求正文脱敏、查看汇总和单请求报告。处理失败继续按原文发送，并明确警告；用户手动重启后验证。

## 现状

当前只有日志摘要的凭据遮盖，没有发送前正文替换和可查询的脱敏报告。经典界面和 Vue 界面共用后端。

## 设计范围

- 经典及新版菜单在“请求”和“用量趋势”之间增加脱敏入口；支持持久化总开关，默认关闭。
- 处理 Responses、Chat Completions、Claude Messages 及压缩请求的可读文本；排除认证头、模型/会话/调用标识、图片、加密字段和需按原文精确计算的 Token 计数接口（后者明确提示）。规则覆盖常见 Key、访问 Token、私钥、密码赋值、邮箱、手机号。
- 用请求级稳定占位符替换正文，映射仅存内存；还原 JSON 回复及 SSE 文本/工具参数，覆盖网络块和事件之间拆分占位符。
- 处理异常继续发送原文；超过处理上限、非支持正文等明确记录警告。请求重试复用同一次处理结果。
- 报告显示检查数、已脱敏、提醒、异常、类型统计和可展开的请求记录；只保存安全元数据，不保存原始敏感值或完整正文。
- 数据保留最近 7 天且最多 5000 条，页面仅在可见时刷新，查询有界；关闭开关仍可查看旧报告。

## 非目标

不拦截请求，不修改上游认证信息；不识别图片/加密正文，不承诺识别所有个人信息；不迁移或改写既有完整调试日志；不自动重启、不发版。

## 兼容性

默认关闭，既有转发与重试行为保持；配置和报告使用独立本地文件，Codex 与 Claude 的报告按协议分别查看，共用总开关。选择 minor，因为增加向后兼容的可选功能。

## 风险

- 误识别或替换影响模型语义：规则限定正文文本，默认关闭，提供明确状态与类型。
- 流式占位符跨块导致还原错误：逐事件解析，按输出通道保留短尾，测试跨事件、并行工具和 JSON 转义。
- 脱敏失败造成原文外发：用户明确选择失败放行；异常报告显著展示，错误内容使用固定摘要，不泄露原值。
- 大正文/报告存储开销：处理长度、命中数、响应事件长度及报告保留均有限额；磁盘操作在线程池执行。
- 完整请求日志独立保留原文：页面明确说明此功能不清理既有调试日志，不让报告产生原值副本。

## 测试计划

Python 单测覆盖规则、结构字段保留、异常放行、设置持久化、报告上限/原值不落盘、JSON 和 SSE 还原、重试复用与两种协议端到端。JS 测试覆盖菜单与经典页挂载，运行 npm ci、前端构建、全部 JS 语法和 Python/JS 全量验证，对比主线基线。

## 结构化自审

- 授权：仅实现用户确认的脱敏开关和报告，不拦截、不重启。
- 边界：原值仅在本次请求内存映射中，供应商认证头不参与替换。
- 故障：处理失败放行且记录；报告存储失败不影响转发。
- 验证：模拟上游，不向真实供应商发送测试凭据。

## 实际改动

- `local_proxy/masking.py`：正文规则识别、请求内占位符映射、JSON 与三种 SSE 协议回复还原、失败放行、安全报告存储与有界查询。
- `local_proxy/core.py` / `server.py` / `application.py`：共用服务初始化、请求重试外的一次处理、回复还原和本机设置/报告 API。
- `proxy_static/src/components/MaskingView.vue` / `masking.css`：开关、汇总、类型条、请求筛选/分页、替换详情、异常与空状态、主题和窄屏布局。
- `App.vue` / `ViewTabs.vue` / `classic-features.js` / 经典页 `index.html` 与 `app.js`：两套界面相同菜单位置，仅打开页面时挂载和刷新。
- `tests/test_masking.py` / `tests/masking_ui.test.js` / `tests/classic_usage_features.test.js`：处理与还原、隐私、API、重试、竞态与挂载测试。

## 验证结果

- `python -m unittest tests.test_masking`：24 项通过，模拟上游，无真实供应商调用。
- `node --test tests/masking_ui.test.js tests/classic_usage_features.test.js`：14 项通过。
- `npm ci --prefix proxy_static`：成功，沿用现有锁文件，无依赖升级。
- `npm run build --prefix proxy_static`：成功。
- `python -m py_compile local_proxy/masking.py local_proxy/core.py local_proxy/server.py local_proxy/application.py`：通过。
- `node --check proxy_static/classic/app.js` 和 `node --check proxy_static/src/classic-features.js`：通过。
- `git diff --check`：通过。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：通过；包含 npm 安装/构建、全量 Python 与 JS 套件、语法检查。与 merge-base 基线相同的既有失败 2 项已按策略放行，没有新增失败。
- 生成包检查：`proxy_static/dist/static/assets/classic-features.css` 含脱敏页样式。4.8 MB 模拟正文：无命中约 47 ms，300 个匹配约 333 ms。
- 实际浏览器视觉检查未完成：Computer Use 安全检查未能验证本机页面 URL 是否允许访问，随后停止操作；由用户手动重启后检查实际界面。
- `npm ci` 报告当前锁定依赖树含 5 个审计告警（1 moderate、3 high、1 critical）；本次没有变更依赖或锁文件。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
