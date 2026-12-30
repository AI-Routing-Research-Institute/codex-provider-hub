+++
id = "2026-12-30-subagent-session-help-numbered"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 将子代理设置说明整理为编号条目

## 目标

审查当前未提交的子代理出站会话修改，并把设置弹窗的说明拆分为清晰的编号条目，方便区分模型设置与出站会话行为。

## 现状

子代理设置弹窗已说明独立供应商、thread-id 来源和本地记录归属，但提示框将不同主题连成一段。当前工作区还包含已验证但未提交的出站会话功能，需要保留并检查其边界。

## 设计范围

- 新建不继承聊天历史的子代理，审查当前出站会话改动，报告具有证据的问题。
- 沿用 Studio 弹窗样式，把相关说明拆成有序条目；明确供应商未指定时不改写会话编号。
- 子代理、上下文压缩弹窗来回切换时显示各自准确说明，保持可访问性与窄屏可读性。
- 仅本地修改与提交；若审查发现需要另行修复的后端问题，先报告，不擅自扩大修改范围。

## 非目标

不改变供应商路由、会话改写条件、模型或推理强度选项；不调整脱敏规则，不重放真实请求，不操作真实配置或数据库，不推送或合并。

## 兼容性

仅调整说明呈现，不更改配置、接口或数据结构，无迁移；属于兼容的可读性修正，选择 patch。

## 风险

动态文案可能残留上次角色的内容，编号可能增加窄屏高度。通过角色切换回归与深浅色、窄屏浏览器检查缓解，复用现有滚动与操作区样式。

## 测试计划

- 检查当前完整 diff 与出站会话模块，执行相关 Python 回归。
- 调整现有弹窗测试，验证编号内容、角色切换与原有配置行为。
- 检查修改的 JavaScript 语法，运行仓库完整验证。
- 使用隔离环境检查深浅色、桌面及窄屏弹窗，保持真实配置不变。

## 结构化自审

- 授权：用户要求新开干净上下文子代理执行原审查和编号任务，随后授权本地提交，不推送、不合并。
- 前置：已安装 hooks 并 fetch origin/main；当前 feat/codex-global-provider-roles 分支包含最新 origin/main，沿用用户指定分支。
- 边界：保留已有未提交功能；本次产品改动限弹窗说明及必要样式，后端发现先报告。
- 执行：子代理不继承历史，工具调用计入轮次，保守预算低于 80 轮，接近阈值即停止并交接。
- 验证：按真实执行结果记录，完整验证完成前不标记 verified。

## 实际改动

- `proxy_static/classic/index.html`、`proxy_static/classic/app.js`：在原 Studio 提示框中使用原生有序列表，保留弹窗和供应商选择的描述关联。子代理列出模型与推理强度、模型优先级、指定供应商时的出站编号、本地归属与返回结果四条说明；供应商字段注明不指定时保留原会话编号。每次打开重建条目，压缩角色仅显示前两条和普通路由说明。推理强度英文名称和保存行为不变。
- `proxy_static/src/classic-studio.css`：沿用主题颜色，设置数字缩进、条目间距和窄屏换行。
- `tests/local_proxy_role_model_settings.test.js`：检查原生编号结构、描述关联、角色切换时说明的移除和恢复，覆盖已指定和跟随主供应商的情况。
- 审查 `local_proxy/codex_subagent_session.py`、`local_proxy/core.py` 和 `tests/test_codex_subagent_session.py`。确认重复且冲突的线程请求头未保守跳过；另外记录会话编号来源不一致时的缓存键处理建议。具体证据见下方审查结论，本次未修改后端。

## 审查结论与后续建议

- 已确认的异常请求边界：`local_proxy/codex_subagent_session.py` 中将请求头名称 casefold 后存入字典，会覆盖重复的 thread-id。当其他位置没有 thread_id 可供比对时，冲突不会被发现。使用真实 Starlette Headers 以及隔离 ASGI 中转均复现：两个 thread-id 分别为 first、second，原 session-id 为 root，出站 session-id 仍被改为 second。建议在折叠请求头前检查多值身份字段，值冲突时跳过会话改写，新增实际多值请求头回归。本次仅报告，未修改后端。
- 需要明确的保守策略：各位置 session_id 不一致时，当前会将所有值都当作默认缓存键候选。合成请求头 session-id=root、正文 client_metadata.session_id=other、prompt_cache_key=other，出站缓存键为 child。此结果证明候选值范围较宽，不能单凭它断言已误改真实自定义缓存键；相等的键也可能就是客户端的默认键。建议将会话来源冲突统一视为不可靠身份而跳过，或另行明确权威来源后补测。本次未修改后端。
- 常规明确供应商、跟随主供应商、模型和强度设置、主代理/压缩排除、重试、gzip/curl 和响应透传路径的现有回归全部通过。上述异常输入问题与测试通过分别记录，不以绿灯代替边界审查。

## 验证结果

- `node --test tests/local_proxy_role_model_settings.test.js`：9 项通过，含英文强度名称及子代理 → 压缩 → 子代理切换。
- `node --check proxy_static/classic/app.js`、`node --check tests/local_proxy_role_model_settings.test.js`：通过。
- `git diff --check -- proxy_static/classic/app.js proxy_static/classic/index.html proxy_static/src/classic-studio.css tests/local_proxy_role_model_settings.test.js`：通过，仅有 CRLF 转 LF 提示。
- `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -m unittest tests.test_codex_subagent_session tests.test_codex_provider_roles tests.test_codex_role_model_settings tests.test_codex_role_compressed_requests tests.test_codex_role_unicode`：50/50 通过。
- 设置 `PYTHONIOENCODING=utf-8`、`PYTHONDONTWRITEBYTECODE=1`、`npm_config_offline=true`、`npm_config_audit=false` 后，执行 `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：退出码 0，npm ci、Vite 构建、全部 JS 语法检查、完整 Python 单测及全部 JavaScript 测试通过，基线既有失败 0 项，无新增失败。日志：`$env:TEMP/codex-subagent-session-help-20261230/full-verification.log`。
- `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u "$env:TEMP/codex-subagent-session-help-20261230/numbered-session-help.py"`：退出码 0。隔离配置、数据库和会话索引，使用真实后端、最新构建及独立 Chrome 验证 dark/light、1366×900、360×740、360×600，共打开 18 次弹窗。原生有序列表、编号样式、四条/两条说明切换、视口和操作按钮均正常，无横向溢出、浏览器错误或写请求，隔离配置保持不变。已人工查看桌面深色和窄屏浅色截图。日志和截图：`$env:TEMP/codex-subagent-session-help-20261230/`。
- 使用同一 Python 解释器以 `-B -` 从 stdin 运行隔离 `Diagnostic.test_wire_conflicts`：1/1 通过，得到上述重复线程头和不同 session_id 来源的真实转发结果；全部采用合成数据，未访问真实配置、数据库或上游服务。
- 通过公开只读 GitHub API 对照 `build_ruleset_payload()` 校验 `agent-delivery-main`（21697881），target、enforcement、conditions 与必需规则类型均通过。
- `git diff --check` 通过；已检查完整修改及新增模块、测试和说明，暂存区为空，无生成产物、凭据、用户配置或数据库变更。
- 新子代理使用 `fork_turns="none"`，已完成编号修改与审查交接。此前报告的 45 为混合保守估算，未作为准确会话轮次验证。用户随后授权本地提交；不推送或合并，后端审查建议等待用户决定。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
