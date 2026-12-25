+++
id = "2026-12-24-classic-console-studio"
type = "feature"
release_bump = "minor"
status = "verified"
headline = "统一时间选择和设置页，新增按请求 ID 搜索和用量图表，修复识别记录翻页时总页数跳变。"
+++

# 经典控制台统一时间选择、请求、脱敏、用量、来源和设置

## 目标

按已确认的 console-studio.html 在经典控制台落地深色界面、统一时间菜单和六个业务页。通过真实控制台路由验证布局和操作。

## 现状

供应商视图已改版，原生日期菜单与触发按钮脱节。请求和设置沿用旧布局，脱敏、用量、来源使用经典入口挂载的共享 Vue 组件，导航和内容区缺乏统一的视觉层级。

## 设计范围

- 日期按钮整体可点，浮层在视口内定位，保留预设、独立范围、自定义时间、键盘和外部关闭。
- 请求按状态、供应商和来源过滤，支持按请求 ID 搜索，展示阶段、耗时、结束与详情。脱敏概览下钻记录，保留原值保护。用量汇总、图表与供应商排行联动。来源按启用状态和名称查找并管理。
- 在现有报告汇总时附带筛选总数、最近各一条提醒和异常的安全摘要，沿用原值单条读取和到期清除。
- 识别记录按每页 6 条显示，接口分批读取 50 条。旧服务使用已有汇总推算总数，不能准确计算组合筛选时只显示当前页。翻页时固定本次浏览的总数，避免轮询抢占点击。时间相同时按记录 ID 稳定翻页，保留旧时间游标。读取下一批失败时保留当前页、选中行和详情，允许直接重试刚才的翻页。
- 重试按逻辑分组并预览等待与切换，运行设置拆成四组。适配浅色主题、不同窗口宽度、空状态和真实数据。

## 非目标

不重写转发、脱敏、鉴权或重试策略，不把样例数据或假操作带入产品，不更改新版控制台的信息架构。

## 兼容性

复用现有接口、配置字段、取值范围及持久化入口，保留旧功能和监控入口。经典版增加可交互筛选及设置预览，向后兼容，选择 minor。

## 风险

共享组件的样式需限制在经典入口。定时更新可能打断输入和弹层，需检查未保存状态、焦点和滚动。预览需遵守真实参数含义，保留未展现在演示稿中的配置。使用隔离目录测试写操作，默认隐藏敏感内容。

## 测试计划

- 增加面向经典版的行为回归并执行针对性测试，运行仓库全量验证、检查差异。
- 无头 Chrome 在隔离服务中访问经典路由，同尺寸截图对照样例，实测筛选、弹层、详情、图表、来源及设置保存。检查窄屏、浅色、空数据及异常提示。只读检查运行中的本机入口。
- 自审已核对主线、功能分支、原有未提交范围，确认涉及传统 HTML 和 Vue 两个入口，隔离演示数据与实际用户配置。

## 实际改动

- 在已有供应商改版基础上调整 `proxy_static/classic/index.html`、`app.js`、`styles.css`，统一导航、时间范围和请求列表，保留主题、监控、会话及来源路由。请求列表允许继续翻页优先于轮询。重试页按实际策略、次数和多 Key 顺序预览，运行设置分四组，两页支持撤销和保存。
- `proxy_static/src/classic-features.js`、`classic-features.css`、`classic-picker.js`、`classic-studio.css` 和 `components/StudioSelect.vue`、`StudioIcon.vue` 统一经典入口的下拉菜单、键盘操作、浮层定位、深浅色和窄屏布局。
- `proxy_static/src/components/RequestTimeline.vue` 在经典入口显示详情抽屉、尝试时间线和请求构成。`local_proxy/core.py` 对纯数字或带 # 的请求 ID 同时检索运行中及历史记录。`SourcesView.vue` 支持状态和名称筛选、来源卡片、遮罩和编辑操作。
- `proxy_static/src/studio-usage.js`、`components/StudioUsage.vue`、`StudioPlot.vue` 实现六种图表、指标切换、供应商过滤和排行分页。用量趋势在桌面视口内适配高度，窄屏自然纵向排列。成功率区分无请求与成功率为零。
- `local_proxy/masking.py` 和 `local_proxy/server.py` 在报告汇总时提供筛选总数、提醒与异常摘要以及时间和 ID 组合游标，兼容旧时间游标。`proxy_static/src/components/MaskingView.vue` 和 `OriginalPreview.vue` 提供概览、每页六条记录和选中详情。按 50 条分批读取，翻页保持总数，忽略过期轮询，失败可重试刚才的翻页，切换记录自动隐藏原值。
- `tests/classic_studio.test.js`、`classic_usage_features.test.js`、`client_sources_ui.test.js`、`local_proxy_requests.test.js`、`local_proxy_vue_ui.test.js`、`local_proxy_conversation_turn_limit.test.js`、`local_proxy_full_request_logging.test.js`、`monitor_menu_visibility.test.js`、`request_source_filter.test.js`、`masking_ui.test.js`、`test_masking.py` 和 `test_request_timeline.py` 覆盖界面集成、计算、兼容、查询与分页并发边界。

## 验证结果

- `node --test tests/masking_ui.test.js` 通过 16 项。`npm --prefix proxy_static run build` 构建成功。
- 在隔离服务用无头 Chrome 检查两种路由的显式保存、重新加载和恢复跟随，模拟脱敏、用量和调用来源空数据及读取失败。第 8 页跨批读取失败时保持原列表，重新读取后进入第 9 页。
- `node --test tests/*.test.js` 通过 180 项。`python -m unittest discover -s tests -p test_masking.py` 通过 35 项，`python -m unittest discover -s tests -p test_request_timeline.py` 通过 16 项。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 退出码 0，依赖安装、构建、JS 语法、Python 与 JS 全量测试通过，基线 `0eefa1cd`，忽略 0 项，无新增失败。npm 提示 5 项依赖安全问题，未调整依赖版本。
- 临时目录的 Playwright 脚本 `node compare.cjs <样例目录>` 对照 `console-studio.html` 和经典实页。覆盖 1366×768、1426×822、1440×900、1280×720、1024×768、390×844 各 10 个状态，无页面脚本错误。常规桌面主要区域与样例对齐，记录内容、命中类型数量、重试策略和额外产品入口存在差异。`node matrix.cjs full` 及 `node matrix.cjs short light` 分别检查 104 和 24 个页面状态，检查项无横向溢出，用量趋势无内层滚动条。
- 在隔离的 `/control/codex/?ui=classic` 执行 `node flow.cjs`，依次覆盖 period、route、session、requests、mask、maskretry、empty、usage、sources、settings 等场景，检查下拉与键盘、路由保存及恢复、请求筛选与详情、取消终止、脱敏原值保护、图表和排行、来源增删改和设置持久化。请求记录 146 条共 19 页无重漏。`node flow.cjs pages 1426 822` 逐页核对 84 条识别记录，按 50 和 34 条分两批，14 页无重漏，组合筛选 29 条共 5 页。`node gallery.cjs <样例目录>` 验证本地对照页的 24 张截图和页面切换。
- `node live.cjs after` 对运行中的旧服务只读检查。首批返回 50 条且无 `filtered_count`，当时汇总共 1,628 条，第 1、8、9、11 页均为 272 页，跨过 15 秒自动刷新后仍在第 11 页。用量趋势在 1862×823 下无内层滚动条。未重启主服务，未改动用户配置。`git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/126
