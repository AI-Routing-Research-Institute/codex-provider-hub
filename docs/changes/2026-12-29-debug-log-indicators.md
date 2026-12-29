+++
id = "2026-12-29-debug-log-indicators"
type = "style"
release_bump = "patch"
status = "verified"
+++

# 完整请求日志的菜单提醒位置与告警颜色

## 目标

让日志提醒只出现在需要引导的一级菜单或分类上，进入日志面板后直接查看原因。

## 现状

运行设置与转发分类同时挂红点，侧栏的点靠在箭头上方。已有日志占用较大但仍可正常工作时也显示红色，容易误认为写入失败。

## 设计范围

一级菜单和转发分类的提醒紧跟文字、垂直居中。按所在页面只显示一个引导点，进入日志面板后只保留具体提示。用橙色表示容量和磁盘余量预警，红色表示暂停或写入故障。

## 非目标

不修改数据库、日志清理与采集策略、重试、转发或其他菜单功能。不操作运行中的用户服务。

## 兼容性

沿用现有存储状态字段与开关，无配置或数据迁移。仅修正显示和导航行为，按 patch 记录。

## 风险

检查菜单位置变化、窄屏更多菜单、异步状态刷新和同时发生多种提醒的情况，避免误报、重复或残留。

### 结构化自审

- 入口覆盖顶部导航、左侧导航与转发分类。
- 权限边界仅限前端，无新增请求或写入。
- 兼容明暗主题、选中状态、图标和现有菜单文字。

## 测试计划

使用自动化用例覆盖提醒级别、页面切换、状态恢复和异步更新，构建后用临时中转在浏览器检查深浅色、桌面和窄屏的实际渲染，最后运行仓库全量验证。

## 实际改动

- `proxy_static/classic/index.html` 和 `proxy_static/classic/app.js` 将提示绑定到菜单文字。主页面显示在“运行设置”，进入运行设置后移到“转发与日志”，进入日志面板后隐藏引导点。切页、刷新和清空时同步更新文字提示和无障碍描述。
- `proxy_static/src/classic-studio.css` 和 `proxy_static/src/classic-picker.js` 将 6 像素提示点与文字居中排列，预留空间防止菜单跳动。窄窗口“更多”展开后只在对应菜单项显示。日志占用达到 10 GiB 或触发磁盘余量提醒时用橙色引导，暂停和写入错误用红色。1、5 GiB 提醒仍在详情内显示。
- `tests/local_proxy_full_request_logging.test.js` 覆盖提醒级别、不同页面互斥显示、延迟响应、错误和恢复。没有改动日志存储或清理逻辑。

## 验证结果

- `node --check proxy_static/classic/app.js` 和 `node --check proxy_static/src/classic-picker.js` 通过。首次静态资源引用测试发现版本参数与既有模块路径不匹配，恢复模块路径后重新执行 `node --test --test-reporter=dot tests/local_proxy_full_request_logging.test.js tests/local_proxy_console_ui.test.js tests/local_proxy_conversation_turn_limit.test.js tests/local_proxy_requests.test.js tests/local_proxy_vue_ui.test.js tests/classic_usage_features.test.js`，62 项通过。`npm --prefix proxy_static run build` 通过。
- 在临时双协议中转中通过 Chromium 验证深浅色、顶部与左侧菜单、容量和余量预警、暂停、写入错误、恢复及窄屏折叠。使用模拟存储状态，检查监控菜单开关两种布局下 26 个窗口宽度以及 16 个分类导航宽度，未发现溢出。通过切换前后的文字坐标确认“监控管理”“转发与日志”和“更多”没有跟随提示点跳动。
- 额外用隔离的真实 SQLite 和模拟上游验证清空范围。Codex 完整日志清空后，供应商库、用量库和 Claude 调试库的数据保持一致，同一条先 503 再 200 的请求仍能查看失败时间线和 15 个 Token 的统计。未使用用户数据库。
- 在 Chromium 中取消清空时没有发出清空请求，确认后只清空 Codex 完整日志，Claude 日志仍在，切换页面后没有多余提示点。
- 首次执行 `python -u scripts/team_policy.py pre-push` 时复跑报 `unittest.loader._FailedTest.test_proxy_core`。执行 `python -m unittest discover -s tests -p "test_proxy_core.py" -f`，159 项通过。原样重新执行 `python -u scripts/team_policy.py pre-push`，基于 `origin/main` 的 `24016de3482a507c30d99e22c24f6bf08a191d58` 通过 npm ci、构建、JavaScript 语法检查、Python 与 JavaScript 全量验证，忽略基线失败 0 项，无新增失败。npm 报告现有依赖告警 5 条，本次未改依赖。
- `git diff --check` 和 `git diff --cached --check` 均通过。只在本地修改和验证，未提交或推送，未重启用户服务。

- 本轮整合最新 `origin/main`（`dd5b2618b8c09107a126a3e40622255f5f25eb57`）后，执行 `python -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过 npm ci、前端构建、JavaScript 语法检查及 Python、JavaScript 全量验证，忽略基线既有失败 0 项，无新增失败。仅整理本地提交和同步主线，未推送、发版或重启用户服务。

- 提交 `4d43f577568e83948db69e67c9ac086a51f843c2` 的实际推送前检查通过，忽略基线既有失败 0 项，无新增失败。PR #137 关联本次功能说明。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/137
