+++
id = "2026-12-21-classic-provider-card-row-layout"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 修复经典供应商卡片行布局

## 目标

修复经典供应商页面在多行列表和管理模式下卡片内容溢出、行间重叠的问题，并避免管理态压缩供应商名称。

## 现状

经典供应商页面把卡片列表放在固定应用视口内的可收缩滚动区域。管理模式额外显示目录操作条和排序提示，进一步压缩列表空间。当前卡片网格在受限高度下允许收缩，截图中 Token、请求次数和最近调用信息越过卡片边框并与下一行重叠。管理模式增加拖动手柄、状态和操作菜单后，也会挤压较长的供应商名称。

## 设计范围

- 将左侧供应商卡片列表作为桌面布局的主要纵向滚动区域，右侧路由摘要保持固定。
- 让卡片行按完整内容自然定高，普通模式和管理模式使用一致的高度规则。
- 管理模式保留新增、导入、拖动和卡片操作菜单，精简额外提示对列表空间的占用。
- 调整卡片标题与状态的弹性布局，长名称可在自身区域省略或换行，不能覆盖统计信息。
- 保持现有路由侧栏、供应商选择、统计数据和管理操作行为。

## 非目标

- 不改变供应商数据、备用节点逻辑、API Key、统计口径或路由行为。
- 不修改 Vue 版供应商页面。
- 不调整窗口全局导航或页面配色。

## 兼容性

无 API、配置或数据迁移变更。仅调整经典版页面的布局与对应前端测试。

## 风险

调整工作区滚动容器可能影响小窗口布局和右侧路由摘要的可见方式。通过桌面多行布局、管理模式和窄窗口回归验证降低风险。

## 测试计划

- 更新或新增静态 UI 测试，覆盖统一工作区滚动、卡片自然行高和管理态结构。
- 运行经典 UI 相关 Node 测试和 JS 语法检查。
- 运行格式/构建检查，并对照 6 个与 8 个供应商状态验证普通态和管理态布局。

## 实际改动

- `proxy_static/classic/styles.css` 将桌面布局的滚动收进左侧卡片列表，卡片列表按内容自然定高，窄屏回退到页面自然滚动，并在管理态保留足够卡片高度。
- `proxy_static/classic/app.js` 将卡片管理态的认证状态放到卡片底部，减少状态徽标和菜单对供应商名称的挤压；修正普通态和管理态列表标题，并将排序说明合并到列表标题提示。
- `proxy_static/classic/index.html` 移除独立的管理提示条。
- `tests/local_proxy_console_ui.test.js` 增加滚动容器、卡片高度和管理态结构的回归断言。

## 验证结果

- `node --test tests/local_proxy_console_ui.test.js`：7 项通过。
- `node --check proxy_static/classic/app.js`：通过。
- `node --check tests/local_proxy_console_ui.test.js`：通过。
- `git diff --check`：通过。
- `node --test tests/local_proxy_console_ui.test.js tests/local_proxy_vue_ui.test.js tests/classic_usage_features.test.js tests/masking_ui.test.js`：58 项通过。
- `node --check proxy_static/classic/app.js`：通过。
- `git diff --check`：通过。
- 尚未做浏览器截图验证；等待用户手动重启后确认实际窗口尺寸下的布局。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/124

## 版本选择理由

`patch`，修复现有经典版布局，不引入接口或配置变化。
