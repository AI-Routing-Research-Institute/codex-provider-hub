+++
id = "2026-12-30-codex-role-partial-save"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 角色配置只保存用户修改的字段

## 目标

角色配置弹窗只更新用户实际修改的供应商、模型或推理强度，保留其他窗口对未编辑字段的修改。

## 现状

本地功能基点为 4584933，分支为 feat/codex-global-provider-roles。保存时将弹窗旧供应商与轮询更新后的 latestStatus 比较，可能恢复旧供应商；模型与强度始终全量提交，也会覆盖并发更新。

## 设计范围

- 打开弹窗时记录三个选项的初值，以初值判断用户实际改动，只提交发生变化的字段。
- 未改动直接保存不发送无效空更新；取消、重开、保存失败后的重试正确维护编辑状态。
- 恢复默认表示明确清空供应商、模型和强度，保留现有校验及错误草稿。
- 修改范围为 proxy_static/classic/app.js、tests/local_proxy_role_model_settings.test.js、必要的既有前端角色测试和本说明。

## 非目标

不增加多人协同锁，不调整后端角色接口，不修改 gzip 或 Unicode 处理。本次按用户后续指令仅本地提交，不推送、不合并或创建 PR。

## 兼容性

选择 patch，修复保存行为。继续使用已有的部分更新接口：缺省字段保持、null 清空；不改变英文强度和默认继承语义。

## 风险

恢复默认、切换模型后的强度校验、不可用供应商和失败后重试可能误判修改项。以实际交互回归覆盖；显式默认操作不受旧快照限制。

## 测试计划

验证轮询或另一窗口改供应商、模型和强度时只保存本窗口编辑项，验证无改动保存、恢复默认、取消重开、保存失败和单字段清空。运行前端相关测试及最终完整验证，并由独立子代理审查。

## 结构化自审

- 用户授权先本地提交当前功能，再由三个修复子代理和三个独立审查子代理处理；用户随后授权将修复本地提交；不推送、不合并或创建 PR。
- 已安装 hooks、fetch origin/main，当前分支包含最新主线，规则集只读验证通过。
- 本说明在产品修改前从仓库模板创建，状态为 planned；文件归属与另外两项修复分开。

## 实际改动

- `proxy_static/classic/app.js`：打开角色弹窗时记录供应商、模型和推理强度的初值。保存只发送相对初值发生变化的字段，未改动时直接关闭弹窗；失败时保留草稿和初值，重新打开时重新取值。明确点击“恢复默认”后提交全部三个字段，允许清空其他窗口刚写入的值。
- `tests/local_proxy_role_model_settings.test.js`：覆盖后台轮询更新、只改一个字段、取消后重开、还原选择后保存、显式清空全部字段、保留不可用供应商及失败重试。

## 验证结果

- 修复前：`node --test tests/local_proxy_role_model_settings.test.js` 当时 6 项中 3 项失败，复现旧值覆盖和未修改仍发请求等问题。
- 修复后：`node --test tests/local_proxy_role_model_settings.test.js tests/local_proxy_provider_roles.test.js tests/local_proxy_requests.test.js tests/local_proxy_model_mapping.test.js` 共 32 项全部通过，其中角色配置弹窗测试 7 项。
- `node --check proxy_static/classic/app.js` 和 `git diff --check` 均通过。
- 独立审查子代理只读检查前后端的部分更新、最终组合校验和显式清空行为，复跑上述 32 项测试通过，未发现问题。
- 主代理使用临时配置、模拟上游和随机端口执行真实浏览器回归，暗色/亮色及 1366、1024、820、435、360 像素宽度均通过；保存、非法组合、并发转发、记录、失败保留草稿、重启持久化、单独清空供应商、恢复默认和 Claude 隔离通过。实际执行：

~~~powershell
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u "$env:TEMP/codex-role-model-settings-20261230/local-models.py"
~~~

- 主代理在所有产品修改及独立复核完成后执行以下完整验证，退出码 0：依赖安装、前端构建、全部 JS 语法检查及全部 Python/JS 测试均通过，忽略基线既有失败 0 项，无新增失败。执行时设置 `PYTHONDONTWRITEBYTECODE=1`、`npm_config_offline=true` 和 `npm_config_audit=false`。

~~~powershell
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"
~~~

- 浏览器与完整验证日志分别为 `$env:TEMP/codex-role-model-settings-20261230/local-fix-ui.log` 和同目录下的 `local-fixes-full.log`。用户已另行授权在当前分支本地提交本次修复；不推送、不合并或创建 PR。本次提交整理仅更新说明中的交付范围，产品代码与上述完整验证通过时一致。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
