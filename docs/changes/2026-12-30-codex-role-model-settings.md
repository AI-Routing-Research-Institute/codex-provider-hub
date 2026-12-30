+++
id = "2026-12-30-codex-role-model-settings"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# Codex 子代理与上下文压缩指定模型和推理强度

## 目标

在现有子代理、上下文压缩供应商设置上，分别增加可选的官方模型和推理强度。默认不指定，保持客户端请求及已有供应商模型映射；强度直接显示官方英文值。用户已追加授权先将当前功能提交到本地，作为后续三项边界修复的基点；不推送、不创建 PR。

## 现状

当前分支 feat/codex-global-provider-roles，HEAD ce4b218，包含相对于最新 origin/main 4e949e2 的供应商角色功能。本次是该功能的迭代，用户明确要求继续使用当前分支。角色配置只存供应商 ID；模型依赖供应商映射，推理强度仅用于记录和展示。角色识别目前只在配置了角色供应商时启用。

## 设计范围

- 两个角色独立保存供应商、模型和推理强度。模型、强度均可单独不指定；未绑定角色供应商也可以配置模型和强度。压缩优先于子代理，不继承子代理覆盖。
- 模型选项使用官方 Codex 当前通用模型，固定推理强度以官方模型能力为准。服务端提供统一选项，界面联动显示英文原值，拒绝无效组合。参考官方 Codex rust-v0.180.0 models.json 及官方 Responses 模型文档；不把 Ultra 和 Persistent 当作固定强度。
- 保留 provider_roles 兼容已有设置和控制请求，新增可选 role_model_settings。按角色原子保存，缺省字段保持，null 清除；保存失败不改变内存状态。取消供应商绑定保留模型配置，恢复默认清除整项。
- 角色显式模型优先于供应商映射，作为最终上游模型。显式强度覆盖请求根字段和生效的 configuration_update，并消除持续推理冲突。未指定的项目保持现有行为。
- 请求开始时固定覆盖设置；重试和备用切换继续使用该设置，每次从原始准备后的请求构造，不累计改写。原始模型和推理信息保留，活动请求、历史和提示展示实际发送的覆盖值。
- 复用供应商页右侧角色区域，增加配置弹窗、概要和恢复默认。支持深浅主题、窄屏、键盘访问、保存错误和供应商不可用。仅作用于 Codex。

## 非目标

不改变 Claude、客户端本地模型配置、密钥和用户真实数据；不新增任意模型规则编辑器或运行时联网更新；不拆分上游 Responses 内部的自动压缩；不实现 Ultra 自动委派和 Persistent 新模式；不触发远端交付和发布。

## 兼容性

选择 minor，新增可选能力，旧设置和旧接口调用保持有效。不指定时不新增模型或强度覆盖，已有供应商模型映射继续执行。官方选项为可选择的协议值，不代表第三方供应商一定提供对应模型。指定强度被上游拒绝时保留错误，不静默降档。

## 风险

- 顶层强度可能被历史 configuration_update 覆盖，必须对上游请求副本处理并验证实际发送内容，保留原始记录。
- 重试时配置变化、跨供应商和协议适配可能丢失覆盖；使用不可变请求快照并验证每次尝试。
- 专用压缩接口与普通 Responses 压缩请求均需要覆盖。专用压缩不注入 configuration_update；返回的压缩结果保持原样。
- 无供应商绑定时也必须识别角色，避免漏改或污染普通、自动审查及其他协议请求。

## 测试计划

扩展 Python 测试覆盖归一化、官方选项、接口权限与协议隔离、部分更新与清空、写入失败、重启恢复、原值记录、根字段与配置更新、持续推理、压缩优先级、仅模型或仅强度、映射优先级、重试和备用切换、并发及请求快照。扩展 JS 测试覆盖界面选项、联动、保存与失败、摘要和恢复默认。使用临时数据与模拟上游做界面和真实本地 HTTP 联调，不调用真实供应商。按仓库门禁执行 npm ci、构建、JS 语法检查、Python 和 JS 全量验证，并与 merge-base 比较。

## 结构化自审

- 用户已授权实现且明确要求在当前功能分支迭代，现已追加授权本地暂存和提交。当前分支非 main/master，已再次 fetch origin/main，主线为当前 HEAD 的祖先；提交范围限本功能的 14 个文件。
- 已安装仓库 hooks，并读取 git-commit-helper；本次只执行本地提交，继续遵守不推送、不创建 PR 和不发布的限制。
- 通过 verify_ruleset 验证远端 agent-delivery-main（21697881），verified 为 true，只读核验未改变远端状态。
- 两个角色、每个配置项及普通请求隔离；兼容性以原有供应商行为和接口测试为准。

## 实际改动

- `local_proxy/codex_role_settings.py` 提供八个官方 Codex 通用模型及对应固定强度选项，校验和归一化配置，并在上游副本中覆盖模型、强度及历史配置更新，保留其他配置和未指定字段。
- `local_proxy/core.py` 扩展现有角色接口与状态，供应商、模型和强度可以独立更新或清除，统一原子持久化。模型配置也能启用角色识别，覆盖设置固定在请求快照中；显式模型跳过供应商映射，重试和备用切换不累计改写。
- `local_proxy/shared_settings.py`、`local_proxy/codex_profile.py` 读写 role_model_settings，保持 provider_roles 及旧控制请求兼容。删除供应商只移除供应商绑定，独立模型配置继续可用。
- `local_proxy/request_reasoning.py`、`local_proxy/core.py` 以可空 reasoning_effort_override 列保存实际覆盖强度，原始值、configuration_update 和原始持续推理模式保留。活动、历史及中断恢复记录提供覆盖字段和提示。
- `proxy_static/classic/app.js`、`index.html`、`styles.css` 增加两项配置入口、原生选择框弹窗、联动校验、错误保留、摘要和恢复默认。强度选项与指定后的请求记录均显示英文值，普通记录维持现状。
- `tests/test_codex_role_model_settings.py`、`tests/local_proxy_role_model_settings.test.js` 和既有角色测试覆盖接口、转发、持久化、原值、重试及界面交互；README.md 与 README.en.md 同步用法和边界。

## 验证结果

- 使用临时 Python 3.12.16 环境执行 `python -B -m unittest tests.test_codex_role_model_settings tests.test_codex_provider_roles tests.test_proxy_core.RequestReasoningTests tests.test_proxy_core.UsageTests tests.test_codex_compaction tests.test_shared_settings tests.test_response_models`，79 项通过。之后补充的中断恢复用例及默认模型映射场景已包含在最终全量验证中。
- `node --test tests/local_proxy_provider_roles.test.js tests/local_proxy_role_model_settings.test.js tests/local_proxy_requests.test.js tests/local_proxy_model_mapping.test.js`，28 项通过。
- `python -B -u "$env:TEMP/codex-role-model-settings-20261230/local-models.py"` 通过。临时目录、回环地址和模拟上游配合 Chrome 无头浏览器，真实保存供应商/模型/强度，检查不兼容选项、原值记录、并发分流、保存失败保留草稿、两次服务重建后的恢复和清空、Claude 隔离。深浅主题分别检查 1366、1024、820、435、360 像素窗口，弹窗在视口内且无横向溢出，未访问外部供应商。
- 最终全量验证使用 Python 3.12.16 临时环境，设置 `PYTHONIOENCODING=utf-8`、`PYTHONDONTWRITEBYTECODE=1`、`npm_config_offline=true`、`npm_config_audit=false` 后执行 `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`，退出码 0。npm ci、Vite 构建、JS 语法检查、Python 和 JS 全量测试通过；与 merge-base `4e949e2740e41df72f1c37b33f2c00f4db3bc906` 对比，忽略基线既有失败 0 项，无新增失败。日志位于 `$env:TEMP/codex-role-model-settings-20261230/full-verification.log`。
- `git diff --check` 通过。`parse_change_record` / `validate_change_record` 检查功能说明结构通过。远端规则集验证返回 `{"name": "agent-delivery-main", "id": 21697881, "verified": true}`。
- 本地提交前重新执行上述 `run_full_verification()` 完整命令（Python 3.12.16 与相同环境变量），退出码 0，忽略基线既有失败 0 项、无新增失败；日志为 `$env:TEMP/codex-role-model-settings-20261230/pre-fix-snapshot-full.log`。再次 fetch 后相对 `origin/main` 为领先 1、落后 0，并再次只读验证规则集通过。
- 所有实现位于用户指定的当前功能分支，本地提交前 HEAD 为 ce4b218。本次提交保存现有功能；后续并发保存、gzip 请求和特殊 Unicode 字符修复分别使用新功能说明记录。以上联调仅使用临时数据和模拟上游，无推送、PR 或发版操作。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
