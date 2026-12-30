+++
id = "2026-12-30-codex-role-config-buttons"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 角色配置入口统一使用 Studio 按钮

## 目标

将右侧路由卡片中子代理和上下文压缩的两个“配置”入口显示为当前 Studio 风格的按钮，保证操作入口清晰且外观一致。

## 现状

当前分支为 feat/codex-global-provider-roles，基点为 4a200fb。角色配置弹窗已统一为 Studio 样式，入口原先使用 text-button，需要对照项目同类入口改为明确的操作按钮。

## 设计范围

- 以同一路由卡片内“管理备用节点”的 mini 按钮为直接参照，复用其强调色文字、浅底背景、圆角、悬停及共享键盘焦点，保持操作层级一致。
- 两个入口使用现有 gear 图标和“配置”文字，仅对 mini 覆盖行内尺寸及外边距，保留原有无障碍描述和点击事件选择器。
- 仅修改 proxy_static/classic/index.html 和 proxy_static/classic/styles.css 中相关标记与尺寸规则。
- 子代理实施少于 80 轮，包含工具调用；主代理统一验证，接近预算时整理上下文并转交新代理。

## 非目标

不修改弹窗、配置读写、供应商路由、模型清单或后端逻辑，不添加依赖、永久测试或生成产物。沿用用户指定的当前分支，按用户最新要求仅本地提交，不推送、不合并或创建 PR。

## 兼容性

选择 patch，修正既有入口外观，无接口、配置或数据迁移。保留原有 button 类型、data-configure-role、aria-label 和 aria-haspopup。

## 风险

路由 mini 按钮默认全宽且有顶部外边距，直接套用会破坏行内布局。仅对角色入口覆盖宽度、外边距和紧凑尺寸，背景及交互由同一卡片共享规则提供，并通过真实浏览器检查窄屏布局与键盘操作。

## 测试计划

- 在真实浏览器中检查两个角色、深浅主题及桌面/窄屏布局，确认按钮与同一卡片“管理备用节点”的背景、文字、圆角及悬停样式一致，齿轮图标、键盘焦点清晰。
- 验证点击与键盘激活仍能打开正确角色弹窗，取消关闭正常，不改动保存的配置。
- 执行 git diff --check、功能说明校验和仓库完整验证，记录实际命令与结果。

## 结构化自审

- 用户授权调整两个配置入口的样式；继续使用当前功能分支和本地修改范围。
- 已安装 hooks、fetch origin/main，确认当前 HEAD 包含最新主线，且起始工作区干净。
- 已只读验证 agent-delivery-main 规则集，通过；没有远端写入。
- 本说明先于产品修改创建，初始状态为 planned；根据用户反馈在再次产品编辑前恢复 planned、修订设计，并采用同一卡片实际组件为参照，不增加业务行为。

## 实际改动

- proxy_static/classic/index.html：两个角色入口复用同一路由卡片现有 mini 类，使用现有 gear 图标配合“配置”文字，保留全部原有行为和无障碍属性。
- proxy_static/classic/styles.css：移除 text-button 旧规则，针对角色入口覆盖 mini 的 width:auto、margin-top:0、30px 高度、10px 水平内边距、不收缩和 12px 字号；背景、文字、圆角、悬停及键盘焦点均来自现有 Studio 规则。

## 验证结果

- hooks 安装、fetch origin/main、当前分支包含主线、起始干净工作区和只读规则集检查均通过。
- node --test tests/local_proxy_provider_roles.test.js tests/local_proxy_role_model_settings.test.js：9 项通过、0 失败。
- 真实 Chrome / Playwright：两个角色 × 深浅主题 × 8 种视口，共 32 组全部通过。视口为 1366×900、1024×900、820×900、435×900、360×900、320×568、768×420、360×480。检查普通与悬停样式和同一卡片 mini 按钮一致，图标可见、按钮不溢出或挤压标签，点击及 Enter/Space 打开正确弹窗，取消与 Esc 关闭并返回焦点，键盘焦点清晰。无浏览器异常、无角色配置写入，隔离数据库中的持久化配置保持为空。
- 已查看深浅主题下 1366px、360px 的四张路由卡片截图，确认两个紧凑按钮与“管理备用节点”的视觉一致。
- 仓库完整验证：npm ci、Vite 构建、全部 JS 语法检查、Python 单元测试和 JS 测试通过；输出“忽略基线既有失败 0 项，无新增失败”。针对最终 mini 方案重新运行，未复用旧方案结果。
- git diff --check：通过；已检查完整 staged/unstaged diff，提交范围仅两个入口标记、一条局部尺寸规则和本说明。功能说明结构校验通过。
- 本地提交前重新安装 hooks、fetch origin/main，确认当前 HEAD 包含最新主线，产品改动与已通过上述全量验证的版本一致。
- 子代理 /root/restyle_role_buttons_1 在预算内完成：15 次工具调用（7 次 exec、7 次嵌套工具、1 次进度消息），保守总轮数不超过 50，包含工具调用，少于 80 轮；未触发交接。

主代理复核所用命令（浏览器脚本和日志均位于系统临时目录，不加入仓库）：

```powershell
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:npm_config_offline = 'true'
$env:npm_config_audit = 'false'
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u "$env:TEMP/codex-role-config-buttons-20261230/role-config-buttons.py"
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -c "from pathlib import Path; from scripts.team_policy import parse_change_record, validate_change_record; validate_change_record(parse_change_record(Path('docs/changes/2026-12-30-codex-role-config-buttons.md')), required_status='verified')"
git diff --check
```

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
