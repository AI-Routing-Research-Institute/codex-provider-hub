+++
id = "2026-12-29-codex-global-provider-roles"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# Codex 全局子代理与上下文压缩供应商

## 目标

在供应商菜单分别指定或取消全局子代理供应商和上下文压缩供应商。供应商页右下方直接显示两项选择，切换主供应商不改变已指定的角色。

## 现状

基线 4e949e2。现有中转记录子代理归属、识别压缩请求，路由按会话、调用来源和当前供应商选择。备用池用于失败切换，不能按请求用途选择首个供应商。

## 设计范围

仅 Codex。两个角色各选一家，允许共用，独立保存、更新和取消。压缩优先于子代理，未指定压缩供应商的子代理压缩沿用普通路由。保留现有普通请求、手动指定会话、来源、模型映射和失败切换能力。供应商菜单和右侧底部摘要共用状态，删除供应商清理绑定，切换及刷新后保持一致。

## 非目标

不增加规则编辑器、额外模型或推理强度配置、流量统计面板，不改变 Claude 行为，不改用户的供应商或密钥。

## 兼容性

选择 minor，新增可选能力并兼容旧配置。只持久化供应商标识，空值保持原有路由，无数据库迁移。

## 风险

子代理首包可能缺少关系，通过明确元数据和本地只读关系补充识别。防止把普通分叉和自动审查误发给其他供应商。核对协议兼容性、映射和重试，避免污染主供应商或备用池。控件使用纯文本，处理长名称、无凭据、删除和保存失败。

## 测试计划

覆盖设置归一化、权限和协议隔离、菜单切换与取消、右侧展示、持久化、删除、主供应商切换、子代理和压缩交叉、映射、重试和并发隔离。用合成供应商检查界面，按仓库门禁执行 npm ci、构建、JS 语法、Python 和 JS 全量验证。

验证旧请求数按当前角色、会话、来源和主供应商判断，覆盖角色重设与取消。

## 结构化自审

- 范围与用户目标一致，沿用现有供应商页，仅增加两个全局选择。
- 回退和兼容性以空配置行为与现有测试为准，用户可随时取消。
- 使用独立临时配置和合成请求验证，不触碰实际服务和会话内容。
- 已同步主线并核验 agent-delivery-main 规则集，允许进入实现。
- 在途请求保留原来的尝试目标。计算旧请求数时使用最新角色绑定，无需修改用户保存的会话路由。

## 实际改动

- `local_proxy/session_attribution.py` 识别 Codex 的 `x-openai-subagent` 投影与 `subagent_kind`，区分普通派生、压缩和自动审查。对照 Codex `rust-v0.180.0` 的 `core/src/responses_metadata.rs` 核实 `collab_spawn` 和 `compact`。
- `local_proxy/core.py` 在启用角色时先检查 Responses 路径、请求头、限长读取的正文元数据和本地会话关系。压缩只匹配压缩角色。指定的角色优先于手动会话和来源绑定，未指定时使用原有普通路由。首选供应商随请求固定，普通重试保留选择，备用切换按原机制执行，每次尝试使用对应供应商的映射。
- `local_proxy/core.py`、`local_proxy/server.py` 为独立和统一 Codex 控制台提供单角色设置接口与状态。校验控制头、角色、供应商和认证。清除单个角色不影响另一项。
- `local_proxy/codex_profile.py`、`local_proxy/shared_settings.py` 保存和恢复角色标识，目录移除供应商后清理对应设置。写入失败保留旧配置。
- `proxy_static/classic/app.js`、`index.html`、`styles.css` 在快捷菜单与管理菜单提供两项操作，右侧当前路由的备用节点下显示绑定、跟随状态或不可用提示。复用现有列表和模型映射。更新 `README.md`、`README.en.md`。
- `tests/test_codex_provider_roles.py`、`tests/local_proxy_provider_roles.test.js` 覆盖设置、协议隔离、存储失败、嵌套归属、并发分流、压缩优先级、模型映射、重试、菜单和状态回显。
- `local_proxy/core.py` 在活跃请求中保留角色，按当前角色绑定计算「旧请求仍在完成」的数量。`tests/test_codex_provider_roles.py` 补测主供应商切换、角色重设、取消后恢复会话和来源绑定。

## 验证结果

- `python -B -m unittest tests.test_codex_provider_roles tests.test_session_attribution tests.test_codex_compaction` 48 项通过。另运行会话、轮数、设置、备用切换、供应商、统一服务、调试和来源相关的 9 个测试模块，173 项通过。
- `node --test tests/local_proxy_provider_roles.test.js` 2 项通过。前端构建和控制台、模型映射、界面配置等 29 项既有测试通过。
- 使用临时目录中的 Chrome 无头测试，控制台数据由合成供应商和 ASGI 接口生成，写操作使用模拟响应。深浅主题下点击两个菜单并刷新、取消，检查缺少认证时禁用及 Claude 隔离，1366、1024、820、435、360 像素窗口均无横向溢出。未向真实供应商发送请求。
- 临时 Python 3.12 环境安装 `requirements-status.txt` 后执行 `python -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`，npm ci、Vite 构建、JavaScript 语法、Python 和 JavaScript 全量测试通过。基线 `4e949e2740e41df72f1c37b33f2c00f4db3bc906`，忽略既有失败 0 项，无新增失败。
- `git diff --check` 通过。用仓库 `verify_ruleset` 核验远端 `agent-delivery-main`（21697881）返回 verified。
- 本地复测发现正常分流请求被误计为旧请求。新增用例 `test_draining_counts_follow_role_changes_and_restore_session_or_source` 修复前复现、修复后通过。`python -B -m unittest tests.test_codex_provider_roles tests.test_session_attribution tests.test_codex_compaction tests.test_proxy_core.UpstreamTimeoutTests tests.test_provider_failover` 114 项通过，`node --test tests/local_proxy_provider_roles.test.js tests/local_proxy_requests.test.js` 21 项通过。
- 通过临时脚本 `node "$testRoot\ui-test.cjs"` 复测两种主题、五种宽度。`python -B -u "$testRoot\local-roles.py"` 在回环地址启动统一控制台和模拟上游，Chrome 通过真实控制接口设置两项角色。主、子代理和压缩请求分别到达各自节点，模型分别为 `6.1sol`、`6.3a`、`summary`。并发时旧请求数为 0。流式响应、切换主供应商、重启恢复、单独取消、兼任后删除并重启、Claude 隔离均通过。测试使用临时目录和合成数据，未联调外部供应商。
- 计数修复后在本地工作区设置 `npm_config_offline=true` 和 `npm_config_audit=false`，重新执行 `python -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`。依赖安装、构建、语法检查和全量测试通过，忽略基线既有失败 0 项，无新增失败。
- 本地提交前复验（2026-12-29）：使用 Python 3.12.16 临时环境，设置 `npm_config_offline=true`、`npm_config_audit=false`、`PYTHONDONTWRITEBYTECODE=1`、`PYTHONIOENCODING=utf-8`，执行 `& "$env:TEMP\mobile-lab-roles-5c43537992e64a7482aba74951f767e5\env\Scripts\python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`。依赖安装、Vite 构建、JavaScript 语法检查及 Python/JavaScript 全量测试通过，忽略基线既有失败 0 项，无新增失败。`git diff --check` 通过；再次调用 `verify_ruleset` 核验远端 `agent-delivery-main`（21697881），返回 `verified: true`。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
