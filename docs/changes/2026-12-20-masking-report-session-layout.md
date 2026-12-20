+++
id = "2026-12-20-masking-report-session-layout"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 脱敏报告参考布局与会话名称

## 目标

报告使用参考图的浅色卡片、分布条和替换对照，记录显示对应会话标题。

## 现状

报告继承深色主题，分布默认折叠，列表只显示客户端，详情重复展示内部占位符。

## 设计范围

恢复浅色报告，合并相同占位符；共享请求标题来源，历史记录仅在可确认身份时补全。

## 非目标

原始正文不进入报告。

## 兼容性

扩展可选报告字段并兼容旧记录，本次为展示修正。

## 风险

请求编号重用时按时间范围校验；缺失时显示客户端。

## 测试计划

临时数据验证会话匹配；构建并在经典控制台检查浏览器布局和交互。

## 结构化自审

使用本地元数据，隔离样例与真实报告，保留筛选与分页。

## 实际改动

MaskingView.vue、masking.css 和 UiIcon.vue 实现浅色面板、命中分布和按替换标记聚合的对照。core.py、server.py 和 masking.py 复用请求标题，并按请求生命周期补全可唯一匹配的旧记录。

## 验证结果

- `python scripts/team_policy.py install-hooks`：通过。
- `git fetch origin main`：通过；验证时功能分支基于最新 `origin/main`。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：通过；`npm ci`、生产构建、JS 语法检查以及 Python/JS 套件基线对比均通过，基线既有失败 0 项、新增失败 0 项。
- `git diff --check`：通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
