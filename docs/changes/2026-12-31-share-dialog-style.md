+++
id = "2026-12-31-share-dialog-style"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 统一今日战报弹窗样式

## 目标

让今日战报的标题栏、遮罩、操作区和提示与控制台其他弹窗一致，保留居中的海报预览。

## 现状

战报使用独立的旧版遮罩、小圆角面板、等宽字体和青绿色按钮，和当前控制台的深浅主题及其他弹窗有差异。

## 设计范围

复用控制台的弹窗布局和主次按钮，保持预览居中。窄屏和短窗口下保证关闭、下载和复制操作可见，提示文字可换行。

## 非目标

不调整海报的内容、配色、字体、尺寸、绘制逻辑或图片格式。不改变统计口径、取数、复制和下载逻辑，不修改后端。

## 兼容性

仅修正前端弹窗显示，选择 patch。沿用控制台已使用的原生对话框，接口、配置和数据格式不变，无需迁移。

## 风险

通用弹窗默认靠右，应用到战报时需保持居中。检查短窗口中的滚动、键盘关闭和焦点恢复，用同一组数据比对修改前后的 PNG。

## 测试计划

运行战报及弹窗相关前端测试和仓库全量验证。在隔离环境检查深浅主题、桌面、窄屏与横屏，覆盖加载、空数据、失败、关闭、复制和下载。

## 结构化自审

已安装 hooks、fetch origin/main 并只读核验 agent-delivery-main 规则集。本地功能分支 feat/collapsible-app-shell 基于最新主线 592a4b0，初始工作区干净。范围限定在弹窗外层、相关前端样式、测试及本说明。

## 实际改动

- `proxy_static/src/components/ShareCardDialog.vue` 使用原生对话框、通用标题栏、关闭图标和主次按钮。操作结果显示在标题下方，空数据说明放在操作区。保留原有画布、绘制与导出代码。
- `proxy_static/src/classic-features.css` 移除旧面板与按钮配色，沿用通用弹窗的深浅主题。常规窗口居中预览，短横屏将操作区放在预览右侧。
- `tests/local_proxy_vue_ui.test.js` 检查弹窗结构、关闭事件、下载和复制按钮绑定及禁用状态，保留海报主题和绘制检查。

## 验证结果

- `npm.cmd run build --prefix proxy_static` 构建通过。`node --test tests/local_proxy_vue_ui.test.js tests/classic_usage_features.test.js tests/share_card.test.js` 通过 28 项。
- `$env:PYTHONUTF8='1'; .\.venv\Scripts\python.exe -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 全量验证通过。首次运行卡在 Python 模拟断连用例，终止后完整重跑，依赖安装、构建、语法检查、Python 和 JS 测试均通过，忽略基线失败 0 项，新增失败 0 项。
- `$suites = (Get-ChildItem -File tests -Filter '*.test.js').FullName; node --test @suites` 通过 198 项，无失败、无跳过。
- 在仓库外的 Chrome 隔离环境运行 `node "$qa\share-dialog.cjs" before codex`、`node "$qa\share-dialog.cjs" after codex`，并用 `claude` 重复两次检查。在相同时间和统计数据下，两个入口修改前后下载的 PNG 均逐字节一致，模拟剪贴板接收的 PNG 与对应下载文件一致。图片均为 768 × 1328 像素，Codex 为 201726 字节，Claude 为 195636 字节。
- `node "$qa\share-sizes.cjs"` 通过 13 种视口下的深浅主题、预览比例、操作位置、关闭方式和焦点恢复检查。`node "$qa\share-states.cjs"` 通过 25 组加载、长错误、空数据、拒绝复制及不支持复制时的下载回退检查。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/167
