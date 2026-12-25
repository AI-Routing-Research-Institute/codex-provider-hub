+++
id = "2026-12-23-classic-provider-studio"
type = "feature"
release_bump = "minor"
status = "verified"
headline = "供应商支持搜索和筛选，管理列表可调整顺序。新增与编辑共用表单，可批量添加和排列多个 Key。"
+++

# 经典控制台供应商管理列表与密钥表单

## 目标

在经典 Codex 供应商页实现已选定的深色交互样例。日常模式用卡片切换供应商，管理模式集中维护顺序、备用节点和配置，新增与编辑使用同一份表单。

## 现状

管理模式与日常模式共用数据卡片，操作分散，多行卡片易被截断。弹窗中已保存密钥、空状态及新增输入区并存，视觉与操作重复。

## 设计范围

- 对照样例调整供应商页导航、统计、当前路由、筛选及布局。进入管理后改用独立列表，保留搜索、排序、隐藏、模型映射、导入等现有操作。
- 将新增和编辑集中到一份弹窗，支持默认遮罩、逐条查看、批量粘贴、顺序、移除、备用开关和折叠的高级设置。
- 在真实服务入口验证有数据、空列表、弹窗及菜单，保持其他页面可用。

## 非目标

不更改重试策略、发版流程、真实供应商数据或新版控制台设计。不使用演示统计或演示密钥作为产品数据。

## 兼容性

沿用已有配置与受控的密钥读取接口，保留经典页浅色主题和非本地目录模式。无需手工迁移。新增列表筛选与编辑体验为向后兼容的功能更新，选择 minor。

## 风险

轮询可能导致菜单错位、误操作或覆盖输入。按供应商标识绑定动作，在菜单和拖动期间保护列表。密钥明文仅在用户主动查看时展示，关闭后清除。将样式限制在目标页以避免影响其他视图。

## 测试计划

补充前端行为及必要的接口回归测试，运行仓库全量验证。在隔离配置的本地中转上通过无头 Chrome 访问经典页，使用相同尺寸检查日常、管理、新增和编辑画面，验证保存、筛选、备用节点、排序、菜单和多密钥行为。

## 实际改动

- `proxy_static/classic/index.html`、`proxy_static/classic/styles.css` 和 `proxy_static/classic/app.js` 实现日常卡片、当前路由、管理列表、筛选、拖动及菜单排序。保留主题、两种 CCS 导入方向、模型映射、用量和恢复记录入口。菜单打开时锁定目标供应商，轮询不会改变操作对象。
- 搜索或筛选没有结果时可以点“查看全部”复位。空目录依据本地目录和 CC Switch 的可用操作分别提示。管理页不显示日常用量的估算说明。
- 新增和编辑共用弹窗，支持批量粘贴、逐条查看、首选顺序、清空确认、未保存提醒和备用节点开关。展开高级设置时显示只读接口协议、请求传输方式、启动默认模型、请求头和查询参数。供应商已写入而备用设置失败时单独提示，避免重复创建。
- `local_proxy/codex_profile.py` 在状态中补充接口协议。`local_proxy/provider_catalog.py` 支持可选的 `key_draft.order`，以索引混排新旧 Key，保留旧客户端默认追加行为。
- `tests/local_proxy_console_ui.test.js`、`tests/local_proxy_vue_ui.test.js`、`tests/classic_usage_features.test.js`、`tests/test_provider_key_pool.py` 和 `tests/test_codex_profile.py` 覆盖界面结构、菜单绑定、筛选、排序和状态兼容性。

## 验证结果

- `node --test tests/local_proxy_console_ui.test.js tests/local_proxy_vue_ui.test.js tests/local_proxy_requests.test.js tests/local_proxy_ui_config.test.js tests/local_proxy_time_range.test.js tests/local_proxy_status_upload.test.js tests/local_proxy_model_mapping.test.js tests/classic_usage_features.test.js` 通过 82 项。
- `python -m unittest discover -s tests -p test_provider_key_pool.py` 和 `python -m unittest discover -s tests -p test_codex_profile.py` 分别通过 4 项和 3 项。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过依赖安装、前端构建、JS 语法检查、Python 与 JS 全量测试。相对 `0eefa1cd` 基线，忽略 0 项，无新增失败。npm 报告 5 项依赖安全提示，未更改依赖。
- 构建后使用无头 Chrome 打开经典控制台和同尺寸 HTML 样例。1366×768、1440×960、1280×800、1024×768 下对比日常页、管理页、新增和编辑窗口的关键区域位置和尺寸，最大差异 0.016 CSS 像素。390×844、360×740 另查窄屏溢出，复核浅色主题及高级设置。
- 在临时目录运行隔离服务，使用测试数据检查 0、8、26 家供应商，覆盖搜索复位、菜单打开时轮询、拖动、隐藏恢复、删除保护、切换、编辑校验、批量粘贴、首选排序、保存重载、主动查看、清空取消和 12 条 Key 的浮动菜单。模拟备用设置返回 422，确认已保存供应商不重复创建。
- 仅用 GET 访问运行中的 `/control/codex/?ui=classic` 检查日常、管理、列表滚动和打开及取消新增，确认经典样式和脚本返回 200。未修改用户目录或重启主服务。`git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/126
