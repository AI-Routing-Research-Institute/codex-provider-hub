+++
id = "2026-12-30-reasoning-effort-english"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 推理强度统一英文显示并对齐请求详情

## 目标

请求记录、请求详情及角色配置中的推理强度统一使用英文协议值，表格与详情展示同一条请求的实际有效设置。

## 现状

当前分支 feat/codex-global-provider-roles，基点 0ba16e9。请求表格将 none、minimal、low、medium、high、xhigh、max 映射为中文，将 persistent 模式显示为“持续 ∞”；角色配置直接显示英文。表格优先使用角色指定值，详情却遗漏 reasoning_effort_override，造成不一致。角色可选强度由后端按模型提供，与请求显示支持的值范围不同。

## 设计范围

- 共享英文格式化规则：固定档位使用小写英文；ultra 原值可显示，persistent 模式用英文标签与固定强度区分，缺失值显示 —，未知值安全保留。
- 为整条请求提供共享显示解析，统一角色指定 > configuration_update > 请求原值的优先级；角色指定固定强度时忽略原始 persistent 模式。
- 请求表格和 Vue 请求详情使用同一解析，保持模型审计信息、提示文字和已有模式区分。
- 角色弹窗选项文字和卡片摘要复用英文显示规则，可选范围继续以现有后端 role_model_options 为准，不改变选项 value。
- 由新子代理在少于 80 轮（含工具调用）内实施，主代理检查 diff、真实浏览器及全量验证；提前达到保守预算时整理上下文并新开代理接手。

## 非目标

不实现 ultra 自动任务分派或 persistent 模式切换，不在配置弹窗新增未经完整支持的高级模式，不把请求可记录值合并为可配置值。不改变后端强度能力表、校验、请求转发、数据库或保存行为。按用户最新授权沿用当前分支，仅作本地提交，不推送、不合并或创建 PR。

## 兼容性

选择 patch：修复显示语言和覆盖值一致性，无接口、持久化结构或数据迁移。旧记录直接通过新显示逻辑呈现；不指定仍表示跟随客户端，与显式 none 不同。disabled 只有被后端确认为 persistent 时才显示该模式，不由前端猜测。

## 风险

- 角色覆盖可能错误继承原始 persistent 标记；共享解析必须同时处理显示文字和模式。
- ultra 可能已由客户端转换为 max 等固定强度；仅显示实际接收到的值，不反推客户端模式。
- 多处测试通过 VM 截取脚本，新增共享依赖需在相关 fixture 中载入真实函数，避免测试与运行时脱节。
- 英文标签较长，须检查深浅主题和窄屏下表格、详情布局，复用现有 Studio 视觉规则。

## 测试计划

- 为英文标签、大小写、max、ultra、缺失及未知值、安全截断、disabled/persistent 区分补充相关测试。
- 回归角色指定、configuration_update、原始值优先级，以及角色固定强度覆盖原始 persistent 时表格与详情一致。
- 复核角色选项集合、按模型筛选、空值继承和配置保存行为不变。
- 在隔离数据及真实浏览器中检查请求列表、历史与活动记录、详情和两个配置弹窗的深浅色/窄屏显示，不使用用户数据库或写入真实配置。
- 运行相关 JS、后端角色回归、JS 语法检查和构建；最终按仓库 run_full_verification 完整验证，检查功能说明及完整 diff。

## 结构化自审

- 用户已批准英文统一和表格/详情一致性方案；实现与验证完成后，用户进一步授权仅作本地提交。
- 已读取仓库 AGENTS.md 与 git-commit-helper；已安装 hooks、fetch origin/main，当前功能分支包含最新主线，工作区起始干净。
- 已只读验证 agent-delivery-main Ruleset 通过，不进行远端写入。
- 本说明在产品编辑前创建，状态 planned；范围限于共享显示逻辑及直接相关回归验证。

## 实际改动

- `proxy_static/classic/app.js`：`requestReasoningEffortLabel` 将已知强度（含 ultra）的大小写归一为小写英文；显式 persistent 模式显示 `persistent ∞`；空值显示 `—`，未知字符串保留原文并截断至 40 字符。收到 max 时只显示 max，不反推 ultra；裸 persistent 字符串可显示，disabled 不推断为模式。
- `proxy_static/classic/app.js`：新增接收完整请求的 `requestReasoningEffortView`，统一非空字符串 override > update > original；已记录的 override 清除原始 persistent 模式，不在显示层复制后端能力白名单。请求表格使用解析结果的文字与模式，保留 textContent、安全提示及模型映射/不一致审计。
- `proxy_static/src/components/RequestTimeline.vue`：请求详情使用同一完整记录解析，补齐角色 override，详情与列表复用 `request-reasoning` / `is-persistent` 及现有深浅色规则。
- `proxy_static/classic/app.js`：角色选项（含已失效选项）文字与卡片摘要复用基础英文 formatter；选项 value、按模型筛选、空值继承及中文“不指定”提示保持原有行为，不增加 ultra/persistent 选项。
- `tests/local_proxy_requests.test.js`：覆盖英文标签、大小写、缺失/未知/截断、安全 textContent、ultra/max、解析优先级、覆盖后的模式与实际请求单元格的模型审计行为。
- `tests/request_timeline.test.js`：执行组件实际 computed 绑定并加载真实共享解析，回归详情的 override、update、persistent、minimal、disabled 及空值显示。
- `tests/local_proxy_provider_roles.test.js`、`tests/local_proxy_role_model_settings.test.js`：VM fixture 加载真实 formatter，验证摘要归一、选项文字/value 分离与原有过滤、继承和保存流程。

## 验证结果

- 开发门禁与结构化自审由主代理在编辑前完成；实施阶段仅本地修改，未暂存、提交、推送、切换分支或创建 PR。
- `node --test tests/local_proxy_requests.test.js tests/local_proxy_provider_roles.test.js tests/local_proxy_role_model_settings.test.js tests/request_timeline.test.js tests/local_proxy_vue_ui.test.js`：修正新增 DOM fixture 的右花括号后完整重跑，54/54 通过，无跳过。
- `node --check proxy_static/classic/app.js`、`node --check tests/local_proxy_requests.test.js`、`node --check tests/local_proxy_provider_roles.test.js`、`node --check tests/local_proxy_role_model_settings.test.js`、`node --check tests/request_timeline.test.js`：全部通过。
- `git diff --check`：通过；已检查本子任务完整产品与测试 diff，无后端、配置保存、依赖或生成产物改动。
- 主代理使用 Python 3.12.16 执行 `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`，设置 UTF-8、禁止字节码、npm offline/audit=false：退出码 0。npm ci、Vite 构建、全部 JS 语法检查、Python 单测（含角色配置后端回归）及全部 JS 测试通过；基线既有失败 0 项，无新增失败。日志：`$env:TEMP/codex-reasoning-english-20261230/full-verification.log`。
- 主代理执行 `& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u "$env:TEMP/codex-reasoning-english-20261230/reasoning-english.py"`：退出码 0。临时独立数据库、配置、供应商目录及会话索引运行真实服务和最新构建，Playwright 使用真实 Chrome；仅 GET 请求列表与尝试详情使用可控 fixtures，其余界面与角色能力选项来自真实后端。
- 浏览器覆盖 Codex/Claude、dark/light、1366/360 像素共 8 组：18 种请求数据合计 144 个列表单元格、66 次详情，验证活动/历史记录、分页、override/update/original 优先级、persistent 模式及固定覆盖、ultra 与 max 区分、none/minimal、缺失、未知值、大小写、安全文本和截断。深浅色模式颜色正确，窄屏详情无横向溢出；窄屏列表沿用现有强度副行隐藏规则。人工查看桌面列表和深浅色详情截图，布局正常。
- 两个角色弹窗共检查 8 次：空选项、Astra/Terra 能力过滤、英文选项文字及原始 value 正确，仍无 ultra/persistent 可选项。浏览器无 pageerror、无写请求，隔离持久化 provider_roles / role_model_settings 均保持空对象；未接触用户配置或数据库。日志和截图位于 `$env:TEMP/codex-reasoning-english-20261230/`。
- 实施子代理完成后自报保守计 24 次工具调用（含嵌套与消息），在预设少于 80 轮的预算内停止交接；主代理独立完成 diff 检查、完整验证和浏览器验证。
- 提交前重新运行 `python scripts/team_policy.py install-hooks`、`git fetch origin main` 和 `git merge-base --is-ancestor origin/main HEAD`：均通过，主线仍为 4e949e2740e41df72f1c37b33f2c00f4db3bc906；只读 `verify_ruleset` 再次返回 agent-delivery-main / 21697881 / verified=true。产品与测试内容未变，以上全量和浏览器验证仍覆盖本次提交内容。
- 状态为 verified；按用户后续授权仅在当前功能分支作本地提交，不包含构建产物，不推送、不合并或创建 PR。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
