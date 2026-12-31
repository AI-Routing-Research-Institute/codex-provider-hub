+++
id = "2026-12-31-collapsible-app-shell"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 控制台侧栏折叠、工作区布局与请求分页

## 目标

让侧栏贴左、可折叠，品牌与导航同步收起且分区清楚。各页面在同一窗口中共用稳定、宽松的工作区。把分散在页尾的提示和操作放到相关内容旁，补全请求分页，统一保存通知和恢复记录浮层的样式。

## 现状

当前外层网格给侧栏也留了居中边距，正文宽度受页面内容、布局和滚动条影响。供应商页页尾混放卡片说明、统计和服务操作，其他页面也存在游离的刷新按钮和说明。请求表固定每页 8 条，前后翻页只按需要再读一批。通知和恢复记录仍用旧配色与字号。

## 设计范围

- 在现有侧栏模式下让品牌、右侧标题区、左导航、正文分区，品牌收起只留图标。顶部导航保留上下布局和完整品牌，不显示折叠按钮。保留窄屏菜单和深浅主题。
- 供应商头像保留原配色，以名称首字或首字母代替抽象图案。检查卡片与滚动条间距、数字对齐和长名称。
- 统一各视图的可用宽度、边距和响应式布局，适度扩大宽屏工作区。整理各页底部操作和说明，保留属于列表的分页和统计。
- 请求表支持每页条数选择和跳页，沿用已有游标、筛选、运行中优先、轮询和错误处理。
- 右下通知保留文案、位置和关闭方式。恢复记录保留原有触发、内容、滚动及关闭行为。复用当前 Studio 设计变量。

## 非目标

不修改后端、存储结构或接口，不更改业务语义，不重做无关页面和弹窗。本次合并不发版。

## 兼容性

选择 minor，因为新增可折叠导航、请求跳页和每页条数选择，保留原有导航模式和默认分页条数。无需配置或数据迁移。

## 风险

- 长文本、滚动条和缩放可能挤压导航、表格及操作区。通过统一容器、合理换行和小屏布局验证。
- 跨批跳页期间筛选、请求完成和轮询可能让旧数据覆盖新结果。按查询序列丢弃过期结果，验证边界、错误与恢复。
- 调整控件位置可能影响条件显示、焦点和现有事件。保留原标识、服务差异、键盘与触屏交互，检查管理和普通模式。

## 测试计划

- 运行请求分页、页面切换、供应商、用量与设置的前端回归，补充跳页、调整条数和并发场景。
- 使用本地隔离数据在浏览器检查各页宽度、导航折叠、不同视口和缩放、深浅主题、提示浮层、操作可达性和分页。
- 执行仓库完整验证、变更说明解析和 diff 检查。

## 结构化自审

- 已安装 hooks 并 fetch origin/main，初始工作区干净。已从 c71817b 创建本地 feat/collapsible-app-shell 分支。
- 本地提交前使用 `git rebase --autostash origin/main` 同步至 592a4b0，核对同步前后 11 个文件内容一致。
- 已使用公开只读 GitHub API 和仓库的校验逻辑核验 agent-delivery-main 规则集，通过。
- 本说明在产品修改之前创建。范围限于前端源码、相关前端测试及本说明。现有游标接口足以按需补读，远距离跳转可能需多次请求。

## 实际改动

- `proxy_static/classic/index.html` 和 `proxy_static/classic/styles.css` 把品牌、标题工具、侧边导航和正文分区，桌面侧栏贴左并可收至 72px，窄屏使用抽屉，顶部模式保持完整品牌。各页共用最大宽度为 1560px 的自适应正文，并预留滚动条空间。
- `proxy_static/classic/app.js` 管理折叠状态、图标提示和本地偏好。供应商卡片、管理列表、备用节点和编辑框共用彩色首字头像，卡片与滚动条之间预留 10px。右下通知与恢复记录浮层沿用原有内容及操作，样式适配深浅主题和窄屏。
- 供应商操作就近摆放。今日战报放在日期旁，接入地址和 CCS 操作放进当前路由，管理模式时移至工具区。退出入口放在标题工具区，保留确认。刷新与说明放到各页标题或相关控件旁，保留表格内的统计和分页。
- `proxy_static/src/classic-studio.css`、`proxy_static/src/components/MaskingView.vue`、`proxy_static/src/components/SourcesView.vue`、`proxy_static/src/components/StudioUsage.vue` 同步调整说明、统计、长文本、小屏排列与排行头像。监控管理页沿用共用正文宽度。
- 请求表保留默认 8 条，可选 10、20、50 条并在本地记忆，支持输入页码回车或点击跳转。沿用游标接口按需补读、去重，阻止重复游标循环及过期响应覆盖新查询。只有轮询首批末尾与已有记录衔接时才复用缓存，否则补齐当前页再更新列表，避免一次新增超过 50 条时出现缺口。切换视图停止后续补读。
- `tests/local_proxy_requests.test.js`、`tests/request_source_filter.test.js`、`tests/local_proxy_console_ui.test.js` 覆盖分页、加载失败与重试、筛选重置、轮询缓存衔接、首字显示与配色稳定性、折叠菜单提示与运行告警。

## 验证结果

- 同步至 592a4b0 后再次执行 `$env:PYTHONUTF8='1'; .\.venv\Scripts\python.exe -c "from scripts.team_policy import run_full_verification; run_full_verification()"`，本地全量验证通过。npm ci、Vite 构建、JS 语法检查、Python 和 JS 测试全部通过，忽略基线既有失败 0 项，新增失败 0 项。
- `node --check proxy_static/classic/app.js`、`npm.cmd run build --prefix proxy_static` 成功。`$suites = (Get-ChildItem -File tests -Filter '*.test.js').FullName; node --test @suites` 共 196 项通过，0 项失败。
- 在仓库外使用临时数据库和模拟数据启动回环地址服务，通过 Chrome 和 Playwright 分别执行 Codex 与 Claude Code 的 `interact.cjs`、`nav-mini.cjs`、`pagination.cjs` 和 `rich-widths.cjs`。验证了菜单切换和记忆、深浅主题、管理模式、保存通知、恢复记录滚动及关闭、翻页和跳页、页长切换、空结果和筛选。每个服务检查 51 种窗口宽度（320px 至 2560px），8 个视图及供应商管理共 1062 组，同一窗口宽度及导航模式下正文起点和宽度稳定，未发现整页横向溢出。
- `node short-window.cjs` 在强制显示系统滚动条的 27 种窗口和布局组合下检查两个控制台各 8 个视图，通过。`node card-menus.cjs` 卡片操作菜单检查通过。
- `node actual.cjs` 分别对两个控制台临时 SQLite 中的 173 条请求和筛选后的 86 条记录验证跨批跳页、顺序和完整性，通过。`node changing.cjs` 模拟轮询间隔内新增 62 条记录，核对当前页、继续跳至第 30 页及翻页时滚动位置，通过。
- `node zoom-limit.cjs` 在 80%、100%、125%、150%、175%、200% 的 Chrome 显示缩放下检查断点与键盘操作，通过。复测 125% 缩放下 1090.4px 的分数宽度通过。
- 测试只验证 CCS 入口及退出确认取消，未实际调起外部应用或退出中转。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/167
