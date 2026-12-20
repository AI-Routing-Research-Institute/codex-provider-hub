+++
id = "2026-12-19-provider-key-pool-and-masking-layout"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 供应商多 Key、备用切换与脱敏页面优化

## 目标

让同一供应商可以保存多条 API Key，并把这些 Key 纳入现有的重试和备用节点切换流程；同时整理供应商操作菜单和编辑表单，并修复脱敏管理页的布局遮挡与信息层级问题。

## 现状

供应商配置只保存一条 API Key。请求重试以供应商为单位，无法在同一供应商的多条 Key 之间切换。删除供应商入口位于编辑弹窗底部，编辑表单把所有高级字段全部展开。脱敏页的底栏可能覆盖最后一条记录，首屏信息密度和空状态不够清晰。

## 设计范围

- 兼容旧的 `OPENAI_API_KEY` 配置，并支持多条带 ID、标签、启用状态和创建时间的 Key。
- API 返回 Key 的掩码、ID、顺序和优先标记；完整 Key 只通过本机控制请求按需查看，不落入列表接口或前端持久状态。
- 在当前供应商内按 Key 顺序重试；当前供应商所有可用 Key 用尽后再进入备用供应商。总尝试上限仍由现有配置控制。
- 失败记忆和冷却按供应商与 Key 维度隔离；全部候选处于冷却时遵循现有等待/无限重试配置。
- 运行时重试状态保留当前 Key 索引，并在控制状态中暴露该索引；请求详情和供应商统计仍按现有供应商维度展示，完整 Key 内容不进入详情或统计。
- 将删除供应商移到操作菜单并保留当前供应商后端保护；经典和新版编辑弹窗都默认展示基础字段和 Key 管理，高级字段收进可展开区域，并按协议隐藏不适用项。
- 脱敏页使用独立滚动区和独占底栏，整理记录列、空状态、详情标题和窄屏布局。

## 非目标

不改变现有重试总次数、无限重试开关、供应商认证协议或上游请求格式；不把完整 Key 写入报告、日志或浏览器存储；不修改既有脱敏规则和失败放行策略；不提交、推送或发版。

## 兼容性

旧配置只有 `OPENAI_API_KEY` 时自动视为第一条 Key，并继续写入兼容字段。现有供应商 ID、备用节点设置和请求详情接口保持兼容，新增字段为可选。选择 `minor`，因为增加向后兼容的供应商配置与管理能力。

## 风险

多 Key 可能增加单供应商的实际尝试数量，因此必须服从现有请求总上限。Key 查看接口可能泄露凭据，必须限制为本机控制请求并避免缓存。前端菜单和高级设置折叠可能影响旧的操作路径，需要保留清晰的保存反馈。脱敏页布局调整不能改变转发路径，报告存储失败不得阻塞请求。

## 测试计划

补充 Python 单测覆盖旧配置迁移、多 Key 保存/掩码/删除/排序、路由 Key 切换、冷却记忆和总尝试上限；补充 JS 测试覆盖菜单、编辑高级设置、Key 管理和脱敏页布局标记。执行 `npm ci`、前端构建、JS 语法检查、全部 Python 单测和全部 JS 测试，并运行 `git diff --check`。

## 结构化自审

- 授权：用户已明确要求开始修改，范围仅限本地代码与本地验证。
- 边界：不发送真实供应商请求，不改变已有无限重试语义，不提交远端。
- 数据：完整 Key 只在后端运行时使用，API 默认返回掩码；旧配置保持可读写。
- 故障：Key 切换失败继续走现有重试逻辑；脱敏页面只改展示与布局。
- 验证：优先使用模拟供应商和现有测试夹具，不使用真实凭据。

## 实际改动

- `local_proxy/provider_catalog.py`：兼容旧 `OPENAI_API_KEY`，新增多 Key 规范化、掩码、按需查看、添加、删除、排序和设置优先 Key 的存储操作。
- `local_proxy/codex.py`、`local_proxy/core.py`：将 Key 列表加载到运行时；每个供应商先按 Key 顺序重试，耗尽后再进入备用供应商；熔断状态按供应商和 Key 索引隔离；保留供应商级统计。
- `local_proxy/server.py`：增加本机控制用的 Key 管理 API，完整 Key 只在 reveal 请求中返回。
- `local_proxy/codex_profile.py`：公开当前供应商的 Key 数量，不暴露 Key 内容。
- `proxy_static/src/components/ProvidersView.vue`、`proxy_static/src/styles.css`：删除移入操作菜单；当前供应商隐藏删除项；编辑页默认显示基础字段和 Key 管理，高级字段折叠；支持多行添加、查看/隐藏、优先级、上下移动和删除。
- `proxy_static/classic/index.html`、`proxy_static/classic/app.js`、`proxy_static/classic/styles.css`：经典页面同步操作菜单、删除保护、折叠高级设置和多 API Key 管理。
- `proxy_static/src/components/MaskingView.vue`、`proxy_static/src/masking.css`：处理类型分布折叠、记录区独立滚动、详情标题补充请求信息，避免底栏遮挡并改善空状态布局。
- `tests/test_provider_key_pool.py`：覆盖旧 Key 迁移、多 Key 管理和路由顺序。
- `tests/local_proxy_console_ui.test.js`：覆盖经典页面操作菜单、删除位置、多 Key 编辑入口和高级设置折叠。


## 验证结果

- `python -m unittest tests.test_provider_key_pool tests.test_provider_catalog tests.test_provider_failover tests.test_proxy_core`：205 项通过。
- `python -m unittest discover -s tests -p "test_*.py"`：812 项通过。
- `npm ci --prefix proxy_static`：成功；锁定依赖报告 5 条既有审计告警（1 moderate、3 high、1 critical），本次未修改依赖。
- `npm run build --prefix proxy_static`：成功。
- `node --test tests/*.test.js`：逐文件全部通过。
- `node --check proxy_static/classic/app.js`、`proxy_static/src/*.js`、`provider_status/static/app.js`：通过。
- `python -m py_compile local_proxy/provider_catalog.py local_proxy/codex.py local_proxy/core.py local_proxy/server.py local_proxy/codex_profile.py`：通过。
- `git diff --check`：通过。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：通过，基线之外新增失败 0 项。
- `node --test tests/local_proxy_console_ui.test.js`：5 项通过，包含经典页面操作菜单和多 Key 管理检查。
- 未发送真实供应商请求；未提交、推送或发版。


## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
