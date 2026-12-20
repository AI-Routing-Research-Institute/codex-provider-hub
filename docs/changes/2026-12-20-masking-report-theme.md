+++
id = "2026-12-20-masking-report-theme"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 脱敏报告跟随控制台主题

## 目标

经典和新版控制台的脱敏报告随当前主题即时切换。

## 现状

报告固定浅色方案，原生控件、卡片及对照区与深色控制台冲突。

## 设计范围

复用控制台配色和系统控件主题，常驻说明使用中性色；异常记录继续使用警示色。

## 非目标

不改变脱敏策略、报告查询和会话匹配方式。

## 兼容性

仅调整呈现，兼容历史数据，无迁移，版本建议 patch。

## 风险

检查控件和详情是否残留固定浅色，避免切换主题时重建页面。

## 测试计划

构建共享组件，检查经典页面启动及切换主题时的颜色、选中记录和滚动位置，运行仓库验证。

## 结构化自审

两个入口都有主题变量；沿用现有主题切换，不增加持久状态。

## 实际改动

masking.css 继承控制台主题并使用主题颜色绘制卡片、选中行和替换标记。MaskingView.vue 用普通说明展示发送策略，详情按真实处理状态显示异常。

## 验证结果

- `node --test tests/masking_ui.test.js` 通过 5 项。
- `scripts.team_policy.run_full_verification()` 完整通过，基线既有失败 0 项。
- Edge headless 加载经典页面构建产物，使用 50 条模拟记录，在深色、浅色、深色之间切换。已验证卡片、原生控件、详情、常驻说明及失败提示颜色，选中记录和滚动位置均保持。
- `git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
