+++
id = "2026-12-21-classic-provider-editor-and-masking-controls"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 统一供应商目录滚动与编辑体验

## 目标

让经典版供应商页的目录在左侧卡片列表内滚动并保持右侧路由信息稳定；统一新增和编辑供应商的 Key 管理与弹窗操作；将脱敏原值保留开关放到报告页顶部并与脱敏开关并列。

## 现状

供应商页目前由整个工作区承担纵向滚动，导致左侧目录与右侧路由摘要一起移动。新增供应商和编辑供应商的 Key 输入入口不同，编辑框内容较多时标题和底部按钮不能固定。脱敏报告的原值保留复选框独立放在概览内容区，与“启用脱敏”分离。

## 设计范围

- 桌面布局下仅左侧供应商卡片列表承担主要纵向滚动，目录标题、工具栏、用量摘要和右侧路由摘要保持在工作区内固定位置。
- 窄屏布局保留自然页面滚动，避免卡片列表被压缩到不可用高度。
- 新增和编辑供应商使用相同的多 Key 管理入口、遮罩、显示、排序、移除和粘贴多条 Key 能力。
- 供应商编辑弹窗固定标题和底部操作区，仅中间表单区域滚动；关闭存在未保存修改的表单时提示确认。
- 脱敏报告顶部并列显示“启用脱敏”和“保留原值”开关，移除概览内容区重复的原值保留控件。原有 24 小时内存保留语义不变。

## 非目标

- 不改变供应商路由、备用节点、密钥存储或脱敏数据处理逻辑。
- 不调整新版 Vue 供应商目录的卡片布局。
- 不更改现有用户配置、运行状态或本地数据库。

## 兼容性

无 API、配置格式或数据迁移变更。创建和更新继续使用现有 `key_draft` 请求结构。

## 风险

固定弹窗区域和内部列表滚动可能在小窗口尺寸下压缩内容；通过窄屏自然滚动和响应式布局避免。关闭提示可能在保存成功后重复出现；保存和删除成功路径需明确绕过未保存提示。

## 测试计划

- 更新经典 UI 静态回归测试，覆盖左侧卡片区滚动、窄屏回退、共享新增/编辑 Key 表单、弹窗滚动分区和未保存提醒。
- 更新脱敏 Vue UI 测试，覆盖顶部两个开关及内容区控件移除。
- 运行相关 Node 测试、JS 语法检查、前端构建和 `git diff --check`。
- 不重启桌面程序；由用户手动重启检查实际窗口视觉效果。

## 实际改动

已完成 `proxy_static/classic/index.html`、`proxy_static/classic/app.js`、`proxy_static/classic/styles.css`、`proxy_static/src/components/MaskingView.vue`、`proxy_static/src/masking.css` 和对应测试修改。新增与编辑共用多 Key 管理入口，支持遮罩查看、排序、移除、清空和批量粘贴；编辑弹窗的内容区独立滚动并保留未保存关闭提醒；脱敏原值保留开关移动到顶部并列区域；供应商卡片滚动收进左栏，窄屏保留自然页面滚动。

## 验证结果

`node --test tests/local_proxy_console_ui.test.js tests/local_proxy_vue_ui.test.js tests/classic_usage_features.test.js tests/masking_ui.test.js`：58 项通过。
`node --check proxy_static/classic/app.js`：通过。
`git diff --check`：通过。
未重启桌面程序，未做真实窗口截图验证，待用户手动重启后检查。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/124

## 版本选择理由

`patch`，改进现有界面操作，不改变供应商数据格式或脱敏保留语义。
