+++
id = "2026-12-30-subagent-upstream-session"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 为指定供应商的子代理使用独立的上游会话编号

## 目标

仅在子代理设置中明确指定供应商时，使用子代理自身的 thread-id 作为发往上游的 session-id，并在子代理设置弹窗中说明这一行为。选择跟随主供应商时保持客户端会话字段不变。

## 现状

Codex 的主代理和后代默认共享 session-id，子代理拥有独立的 thread-id。中转目前原样转发这些字段，部分供应商可能把多个子代理归为同一个上游会话。角色设置已支持分别指定供应商、模型和推理强度。

## 设计范围

- 复用角色识别和不可变路由快照，仅对明确指定了子代理供应商的 Codex Responses 子代理请求启用。
- 只修改每次发送的请求副本：session-id 使用子代理自己的 thread-id；同步请求说明中的 session_id 和默认沿用主会话编号的 prompt_cache_key。
- 同一个子代理始终沿用自身的 thread-id，不生成随机编号，不替换 parent_thread_id、root_thread_id、消息内容或其他同值字符串。
- 跟随主供应商、仅指定模型或推理强度、普通主代理、上下文压缩和其他协议请求不启用这一行为。缺少可靠子代理 thread-id 时不猜测编号。
- 保留本地真实会话、父子归属、请求历史和响应分发逻辑。重试使用同一个编号，并覆盖 gzip 和现有传输路径。
- 在现有 Studio 子代理设置弹窗中说明启用条件、对外编号来源以及本地记录保持原有归属；上下文压缩弹窗不显示该说明。

## 非目标

不修改 Codex 本身，不隐藏父子关系，不改写响应，不提供每次请求随机换号，不保证改变供应商自行定义的调用次数限制，不推送、不合并。

## 兼容性

不新增持久化配置字段或数据库迁移，沿用是否指定子代理供应商的现有设置。未指定子代理供应商时保持现有行为。属于向后兼容的可选路由能力，选择 minor。

## 风险

- 上游缓存可能由主代理共享变为子代理独立；仅同步默认会话缓存键，保留显式自定义缓存键。
- 已运行子代理的上游连续状态可能依赖旧会话编号，验证请求字段、重试和响应透传，实际供应商兼容性建议从新建子代理测试。
- 元数据缺失、畸形或互相冲突时不得错误借用主会话编号，采用保守跳过并增加边界测试。
- 供应商可能按其他字段计数，界面说明不承诺解除其额度限制。

## 测试计划

- 验证独立供应商与跟随主供应商、仅模型/强度设置、主代理和压缩请求的条件边界。
- 验证请求头和正文元数据、默认/自定义缓存键、真实父子字段及正文内容的精确处理；覆盖缺失、畸形和冲突字段。
- 验证同一子代理的多次请求、重试、故障切换、gzip、现有 HTTP/curl 路径和响应保持。
- 验证本地请求历史仍按真实 thread-id 和父子关系归属。
- 验证子代理弹窗说明、切换到上下文压缩弹窗及现有设置保存行为；运行相关 Python/JavaScript 测试和仓库全量验证。

## 结构化自审

- 授权范围：沿用当前功能分支，用户后续授权本地提交，不推送、不合并。
- 前置门禁：已安装 hooks，fetch origin/main 成功，origin/main 是当前 HEAD 的祖先；通过公开只读 GitHub API 按仓库策略核对 Ruleset（agent-delivery-main，21697881）。
- 行为边界：独立供应商设置是唯一启用条件，模型和推理强度设置不扩大范围；不以 session-id 与 thread-id 是否相等判断代理类型。
- 数据边界：只改出站副本，保留原始请求和本地归属；无用户配置、数据库或凭据写入。
- 验证边界：自动化测试验证中转自身行为，实际供应商的计数规则留给用户测试。

## 实际改动

- `local_proxy/codex_subagent_session.py`：从请求头、请求说明和 client_metadata 取得一致的真实子代理 thread-id；缺失、畸形或冲突时保守跳过。为出站副本设置 session-id，同步两个位置的会话说明和默认会话缓存键，保留显式自定义缓存键及真实父子字段、其他正文和 Unicode。
- `local_proxy/core.py`：仅在角色为 subagent 且请求快照中明确指定供应商时捕获身份；每次上游尝试在现有请求转换流程中应用，重试和故障切换沿用原编号。原始请求记录、路由归属和接收响应流程保持。
- `proxy_static/classic/app.js`、`proxy_static/classic/index.html`：在现有 Studio 供应商帮助文字和提示框内说明启用条件、thread-id 来源和本地记录保持；上下文压缩弹窗恢复普通帮助文字。
- `tests/test_codex_subagent_session.py`：覆盖字段精确改写、原始对象不变、自定义和缺失缓存键、身份冲突、较大正文说明和 Unicode，以及实际中转的供应商条件、主代理/压缩/其他请求排除、稳定编号、重试/故障切换、gzip/curl、JSON/流式响应和请求记录归属。
- `tests/local_proxy_role_model_settings.test.js`：验证子代理供应商条件说明、跟随主供应商的提示，以及切换到上下文压缩时清除子代理说明，保留原有保存和继承测试。

## 验证结果

- `node --test tests/local_proxy_role_model_settings.test.js tests/local_proxy_provider_roles.test.js`：11/11 通过。
- `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -m unittest tests.test_codex_subagent_session tests.test_codex_provider_roles tests.test_codex_role_model_settings tests.test_codex_role_compressed_requests tests.test_codex_role_unicode`：初轮 49/49 通过；随后新增流式响应回归，已纳入最终全量验证。
- 设置 `PYTHONIOENCODING=utf-8`、`PYTHONDONTWRITEBYTECODE=1`、`npm_config_offline=true`、`npm_config_audit=false` 后，执行 `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：退出码 0。npm ci、Vite 构建、全部 JS 语法检查、完整 Python 单测及全部 JavaScript 测试通过；基线既有失败 0 项，无新增失败。完整日志：`$env:TEMP/codex-subagent-session-20261230/full-verification.log`。
- 执行 `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u "$env:TEMP/codex-subagent-session-20261230/subagent-session.py"`：退出码 0。使用隔离数据库、供应商目录、设置和会话索引运行真实后端与最新构建，通过 Playwright 驱动独立 Chrome，覆盖 dark/light 和 1366×900、360×740、360×600 三种窗口，共打开 18 次弹窗。
- 浏览器验证子代理说明的启用条件、thread-id 来源、本地记录/父子归属/返回结果说明，以及切换到上下文压缩后恢复通用文案、再次打开子代理后说明恢复。对话框和操作按钮在视口内，无横向溢出；较短窗口通过现有表单滚动显示提示，保留 Studio 风格。已人工查看桌面深色和窄屏浅色截图，无浏览器错误、无写请求，隔离持久化设置保持空对象，未接触用户真实配置或数据库。日志和截图：`$env:TEMP/codex-subagent-session-20261230/`。
- `git diff --check` 通过，已审查完整 staged/unstaged diff 和新增模块、测试与说明；暂存区为空，没有生成产物、凭据、用户配置或数据库改动。
- 状态为 verified；用户后续授权在当前功能分支本地提交，未推送、合并或创建 PR。后续编号说明和边界审查见 `2026-12-30-subagent-session-help-numbered.md`。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
