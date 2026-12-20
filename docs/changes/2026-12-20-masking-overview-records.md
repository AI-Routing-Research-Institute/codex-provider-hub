+++
id = "2026-12-20-masking-overview-records"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 脱敏概览与识别记录分屏

## 目标

概览常用窗口一屏展示，识别记录可独立滚动并打开详情。

## 现状

报告和长列表在同一屏产生嵌套滚动。

## 设计范围

时间范围贯通两层；指标按状态打开列表，列表保留分页加载，非模态详情支持关闭与键盘操作。

## 非目标

不改变脱敏和请求转发策略。

## 兼容性

现有报告返回可选的最近提醒或异常摘要，无需迁移；新增页面导航，建议 minor。

## 风险

小窗口允许概览滚动，列表限定滚动区域，分页、筛选和关闭详情避免串记录。

## 测试计划

构建并在浏览器验证两层导航、筛选、详情和滚动位置，执行仓库全量验证。

## 结构化自审

复用已有报告和聚合遍历，输出既有安全字段；不引入独立主题或全局快捷键。

## 实际改动

MaskingView.vue、masking.css 拆分概览和列表，详情按需打开。local_proxy/masking.py 在原聚合遍历中提取最近提醒或异常。tests/masking_ui.test.js、tests/test_masking.py 覆盖导航、筛选及跨分页异常摘要。

## 验证结果

- `node --test tests/masking_ui.test.js` 5 项通过；`python -m unittest tests.test_masking` 28 项通过。
- Edge headless 加载经典页面构建产物，以模拟报告验证概览、状态跳转、时间范围、详情切换与关闭、加载更多和滚动保持。1440×900、1280×720 验证概览无需纵向滚动，两档窄屏窗口验证详情覆盖与返回列表。
- `scripts.team_policy.run_full_verification()` 全量通过，无基线既有失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
