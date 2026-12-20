+++
id = "2026-12-20-classic-provider-key-menu-overlay"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 经典供应商 Key 操作浮层

## 目标

Key 操作菜单覆盖显示，不改变编辑框高度；单条 Key 的不可用排序操作保持可见并置灰。

## 现状

Key 操作菜单作为网格内容插入列表，打开时撑高编辑对话框；单条 Key 时菜单只有移除一项。

## 设计范围

沿用查看与三个点入口；菜单浮在 Key 行上方或下方。设为首选、上移、下移在单条 Key 时置灰，移除可用。

## 非目标

不改供应商凭据保存、路由和密钥池逻辑。

## 兼容性

无接口、配置或数据格式变化。选择 patch。

## 风险

自审检查菜单开关、键盘关闭、单条 Key 禁用状态及靠近对话框边缘的浮层位置。

## 测试计划

运行经典供应商编辑相关 Node 测试、JavaScript 语法检查和前端构建。

## 实际改动

proxy_static/classic/app.js 将供应商 API Key 操作改为行内浮层，补充点击外部关闭、Escape 与方向键操作。单条 Key 的设为首选和上下移动保持可见但置灰，移除可用。proxy_static/classic/styles.css 增加浮层样式和靠近编辑框底部时向上展开。tests/local_proxy_console_ui.test.js 覆盖菜单浮层和单条 Key 禁用状态。

## 验证结果

node --test tests/local_proxy_console_ui.test.js tests/local_proxy_vue_ui.test.js 通过 38 项。node --check proxy_static/classic/app.js 与测试文件通过。npm.cmd --prefix proxy_static run build 成功。git diff --check 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
