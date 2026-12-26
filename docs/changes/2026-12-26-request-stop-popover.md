+++
id = "2026-12-26-request-stop-popover"
headline = "在结束按钮旁核对会话和请求编号，列表刷新后仍锁定原请求，支持按 Esc 或点击外部取消"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 在请求的结束按钮旁确认操作

## 目标

按交互样例 B 在点击位置附近显示确认浮层。用户可以辨认要结束的会话和请求，在原处确认或取消，不必移动到浏览器顶部。

## 现状

经典版列表和详情使用浏览器原生确认框，位置不可控，按钮的悬停提示也会重复显示。新版列表和详情直接结束，操作行为不一致。列表会在轮询时更新或替换行，详情位于模态对话框内。

## 设计范围

- 经典版和新版的请求列表、详情使用同一种非阻塞确认浮层。展示会话名、可用的请求编号及客户端决定重试的提示。默认聚焦取消，支持点击外部、取消和 Esc。
- 浮层优先靠近按钮上方，位置不足时翻转，适配浅色、深色和窄屏。列表行高不变，突出当前行。
- 使用完整的 timeline_key 绑定本次操作。确认时核对最新对象，仅允许仍在运行且未在结束中的原请求调用一次既有停止逻辑。记录消失、结束或离开视图时清理浮层。

## 非目标

不增加样例切换器，不更改后端、路由、重试、超时或其他操作的确认逻辑。不重启用户运行中的中转服务。

## 兼容性

复用现有停止接口、错误展示和轮询，无配置、数据库或协议变更。新版也会多一次就近确认。此项为结束交互修复，采用 patch。

## 风险

- 目标自审：同名请求、列表重排、阶段切换及自动结束期间均按完整键核对，避免误停；保留原有防重入和错误恢复。
- 交互自审：浮层不能被表格或详情裁剪，首个 Esc 仅取消本次确认，列表与详情的焦点和滚动保持可用。
- 展示与性能自审：名称只按文本渲染，限制超长内容。仅在打开时监听定位和关闭事件，不增加轮询或请求。

## 测试计划

补充自动化测试，覆盖确认、取消、目标变化、重复点击与定位。使用隔离服务和 Chromium 对比样例，实测列表与详情、明暗主题、窄屏、滚动、刷新和终态。运行相关测试、仓库全量验证和差异检查。

## 实际改动

- `proxy_static/src/request-stop-confirm.js`、`proxy_static/src/request-timeline.css` 统一展示样例 B 的会话、请求编号、说明和操作。根据视口和触发位置在按钮上方或下方留 8 像素间距。浮层挂载在表格外或当前详情对话框内，默认聚焦取消。支持 Esc、外部点击和再次点击关闭，收起后清理监听和观察器。
- `proxy_static/src/classic-features.js`、`proxy_static/classic/app.js`、`proxy_static/classic/index.html` 为经典列表接入浮层并将脚本更新到 v48。原请求行被轮询替换后按完整键重新定位，确认后读取新行对应的请求。已结束、消失及正在停止的记录不再接受确认。
- `proxy_static/src/components/RequestsView.vue`、`proxy_static/src/components/RequestTimeline.vue` 在新版列表和两版详情接入同一确认流程，移除原生弹框和重复的悬停文案，保留原停止接口、刷新和错误展示。
- `tests/request_stop_confirm.test.js`、`tests/local_proxy_vue_ui.test.js` 覆盖定位、关闭、重新绑定、终态及资源版本。

## 验证结果

- `node --test tests/request_stop_confirm.test.js tests/request_timeline.test.js tests/local_proxy_requests.test.js tests/local_proxy_vue_ui.test.js tests/request_source_filter.test.js tests/classic_usage_features.test.js` 通过 84 项。
- `python -m unittest discover -s tests -p test_request_timeline.py` 通过 22 项，含等待、预检、部分流、重试等待期间停止和重复点击。
- `npm run build --prefix proxy_static` 成功。使用临时数据库、模拟上游和独立本地端口运行 `python -u "$env:TEMP/codex-stop-check-a120ce2c6/server.py"`。无头 Chromium 实测经典版与新版列表、详情，四个确认入口都只向选定请求发送一次停止操作，返回 202 并显示手动结束。取消、Esc、外部点击、同名请求、轮询换行、自动结束、失败恢复和深浅色检查通过。经典版 320 到 1600 像素的 12 种宽度均通过，间距 8 像素，顶部空间不足自动翻转。外部字体请求由测试环境拦截，未访问实际中转或供应商。

- `python -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 在基线 `5a06ffe` 上通过 npm ci、构建、JS 语法、Python 和 JS 全量测试。基线忽略 0 项，无新增失败。npm 报告现有依赖有 5 项安全提示，依赖及锁文件未修改。
- `git diff --check` 通过。已查看浏览器渲染截图，对照样例 B 核实浮层宽度、当前行标识、按钮对齐和窄屏翻转。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/129
