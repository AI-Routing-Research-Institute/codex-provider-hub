+++
id = "2026-12-30-codex-role-dialog-styling"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 角色设置弹窗统一使用当前界面样式

## 目标

子代理和上下文压缩的设置弹窗与当前 Studio 界面保持一致，统一标题、间距、控件、操作区和深浅主题，并在窄屏和短屏上可用。

## 现状

当前基点为 d629cff，分支为 feat/codex-global-provider-roles，工作区干净。两个角色共用 provider-role-editor，但仍使用旧 provider-editor 表单样式和原生下拉框，与当前供应商窗口的 provider-studio 配色、尺寸、按钮和下拉控件不一致。

## 设计范围

- 复用当前 Studio 组件、设计变量和交互，重整角色弹窗的标题、表单、提示、错误和操作区域。
- 使用清晰的字段说明，模型和推理强度仍可分别不指定；推理强度保留英文名称。
- 优先复用现有下拉控件，保证选择回显、失效组合校验、焦点与键盘操作、恢复默认及失败草稿行为正确。
- 同时适配深色、浅色、窄屏与低高度窗口，避免弹窗及下拉菜单溢出。
- 产品改动限于 proxy_static/classic/index.html、proxy_static/classic/styles.css、proxy_static/src/classic-studio.css、必要的 proxy_static/classic/app.js 和 proxy_static/src/classic-picker.js；仅在行为变化需要时调整对应既有测试。
- 由子代理实施，主代理检查和统一验证。每个子代理包含工具调用在内最多 80 轮，采用更低预算并提前交接；未完成时由主代理整理上下文，另开新子代理接手。

## 非目标

不修改后端、供应商路由、模型清单或请求改写，不改变已有配置格式和部分保存语义，不添加依赖或生成产物。不切换分支；用户后续授权仅创建本地提交，不推送、不合并或创建 PR。

## 兼容性

选择 patch，仅修正已有弹窗的外观与必要的控件适配。保留原有 DOM 标识、设置接口、默认继承、显式恢复默认及英文推理强度；无需迁移。

## 风险

自定义下拉框可能出现程序赋值后未同步、隐藏选择框无法展示校验、弹窗关闭后菜单残留、焦点丢失、短屏滚动裁切等问题。使用共享控件并在真实浏览器中检查上述操作，避免扩散到其他表单。

## 测试计划

- 检查改动涉及的 JS 语法，运行角色配置、角色供应商、请求及模型映射的既有回归。
- 在临时配置和模拟供应商中验证两个角色、深浅主题、1366/1024/820/435/360 像素宽度与短屏；检查菜单位置、键盘、无修改保存、失败草稿、非法组合、恢复默认和重开回显。
- 检查现有供应商窗口及其他共享下拉控件不受影响。
- 产品修改完成后执行仓库完整验证，记录实际命令和结果。

## 结构化自审

- 用户授权使用子代理调整弹窗，并限制每个子代理包含工具调用在内的执行轮次；主代理负责预算和交接。
- 沿用用户明确指定的当前功能分支，已安装 hooks、fetch origin/main，并确认当前 HEAD 包含主线。
- 已只读验证 agent-delivery-main 规则集，通过；没有远端写入。
- 本说明先于产品修改创建，初始状态 planned；实施范围为角色弹窗及必要共享控件适配，保持上一轮修复行为。

## 实际改动

- proxy_static/classic/index.html：两个角色共用的弹窗改用 provider-studio，复用当前标题、图标、字段、提示、错误、按钮和底部操作样式；为三个选择项使用现有 data-picker 控件，保留原 DOM 标识及英文强度。
- proxy_static/src/classic-studio.css：增加局限于角色弹窗的尺寸、间距、下拉触发器、提示区及主题样式；适配窄屏和低高度，表单内部滚动，保持操作区可见。
- proxy_static/classic/styles.css：移除已不再使用的两条旧角色表单规则，不改动其他旧弹窗。
- proxy_static/classic/app.js：打开、切换模型和恢复默认后同步三个自定义下拉控件的选中回显与校验状态，不改变部分保存、失败草稿或路由逻辑。
- proxy_static/src/classic-picker.js：自定义触发器继承字段描述和无效状态；原生选择框校验失败时转移焦点至触发器，所属弹窗关闭时清理菜单，保留现有 Esc 键盘逻辑。
- tests/local_proxy_role_model_settings.test.js：补全既有夹具的 DOM 事件分发能力，使原有行为回归覆盖新控件同步调用。

## 验证结果

- 主代理已完成 hooks、fetch origin/main、当前分支包含主线、初始干净工作区与只读规则集检查。
- node --check proxy_static/classic/app.js：通过。
- node --check proxy_static/src/classic-picker.js：通过。
- node --test tests/local_proxy_role_model_settings.test.js tests/local_proxy_provider_roles.test.js tests/local_proxy_requests.test.js tests/local_proxy_model_mapping.test.js：32 项通过、0 失败。
- npm.cmd run build --prefix proxy_static：通过。
- 真实浏览器命令：`& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u "$env:TEMP/codex-role-dialog-styling-20261230/role-dialog-ui.py"`（设置 PYTHONIOENCODING=utf-8、PYTHONDONTWRITEBYTECODE=1），退出码 0。
- 浏览器覆盖两个角色 × 深浅主题 × 8 种视口（1366×900、1024×900、820×900、435×900、360×900、320×568、768×420、360×480），共 32 组外观及菜单检查通过；操作区可见，无横向溢出，下拉菜单位于视口内。
- 浏览器确认与既有供应商窗口的颜色、圆角和主按钮一致；既有供应商窗口和时间选择器正常。键盘选择、Esc、恢复默认回显、非法组合焦点、实际保存、失败草稿、重启恢复、部分清空、并发转发、历史记录及 Claude 隔离检查均通过。
- 完整验证命令：`& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"`（Python 3.12.16，设置 PYTHONIOENCODING=utf-8、PYTHONDONTWRITEBYTECODE=1、npm_config_offline=true、npm_config_audit=false），退出码 0。依赖安装、构建、全部 JS 语法检查及 Python/JS 测试通过，基线既有失败 0 项、无新增失败。
- git diff --check：通过。
- 子代理完成实施共 12 次工具调用（含嵌套调用），计入消息与返回后保守不超过 45 轮，低于用户要求的 80 轮，无需交接。主代理完成独立浏览器检查和完整验证后将状态改为 verified。
- 实施和验证阶段仅在当前分支保留本地修改，未暂存或提交；用户随后授权创建本地提交，仍不推送或合并。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
