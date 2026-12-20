+++
id = "2026-12-20-classic-masking-layout-fix"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 经典页面脱敏布局修正

## 目标

让经典控制台中的脱敏页面与既有设计图一致，页面内容在应用窗口的内容区域内完整显示，底部固定操作栏不再遮挡处理记录和处理详情。

## 现状

脱敏页面通过 Vue 组件挂载到经典页面的内容区域。当前页面高度和滚动边界没有完整继承经典壳层的可用高度，记录区或详情区内容会延伸到应用底栏后面，导致最后一部分信息无法查看。

## 设计范围

- 让经典脱敏宿主填满应用内容行，并建立明确的最小高度和溢出边界。
- 让脱敏页面使用可计算的内容高度；记录列表和详情区域在自己的区域滚动。
- 保留设计图中的标题、统计卡片、记录列表、详情面板和底部说明布局。
- 在实际运行页面中截图验证桌面尺寸和窄窗口尺寸，确认底栏不遮挡内容。

## 非目标

不改变脱敏规则、报告数据结构、请求转发、报告保留策略或其他控制台页面行为。

## 兼容性

只调整经典控制台的页面布局和 CSS。新版 Vue 控制台及脱敏接口保持兼容。

## 风险

经典页面不同窗口高度下可能出现滚动区域变化；通过固定宿主边界、内容区独立滚动和实际截图复核降低风险。

## 测试计划

执行 CSS/JS 语法检查、脱敏页面单测、经典控制台 UI 测试和前端构建；启动本地页面，在浏览器中进入脱敏页并保存截图，检查底栏、记录列表和详情面板的实际边界。

## 结构化自审

- 授权：用户已明确要求开始修改并手动重启，范围仅限本地页面代码和验证。
- 边界：不修改后端协议和脱敏规则，不提交远端。
- 数据：页面只使用现有报告数据，布局调整不改变数据内容。
- 故障：若截图仍有遮挡，继续以实际 DOM 边界修正，不以源码测试代替视觉验收。

## 实际改动

- `proxy_static/src/masking.css`：为脱敏页面、工作区、左右面板和详情正文建立明确的高度与滚动边界；桌面端在面板内部滚动，窄屏恢复页面滚动。
- `proxy_static/src/styles.css`：为新版内容面板补充最小高度和溢出边界，避免内容穿过应用底栏。
- `tests/masking_ui.test.js`：增加布局边界和内部滚动样式检查。

## 验证结果

- `node --test tests/masking_ui.test.js tests/local_proxy_console_ui.test.js tests/local_proxy_vue_ui.test.js`：38 项通过。
- `node --check proxy_static/classic/app.js`：通过。
- `npm run build --prefix proxy_static`：通过。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：通过，基线之外新增失败 0 项。
- 本地运行页面截图和 DOM 边界检查：脱敏标签已打开；页面底部为 `877`，应用底栏从 `877` 开始；详情面板底部为 `825`，详情正文在面板内滚动，没有穿过底栏。
- `git diff --check`：通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
