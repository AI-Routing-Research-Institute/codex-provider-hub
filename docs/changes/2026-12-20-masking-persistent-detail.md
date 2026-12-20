+++
id = "2026-12-20-masking-persistent-detail"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 识别记录默认展示详情

## 目标

打开脱敏菜单直接查看列表与首条记录详情。

## 现状

列表原需手动打开抽屉。

## 设计范围

详情常驻，选择记录就地切换；窄屏上下排列。

## 非目标

不调整报告接口和脱敏处理。

## 兼容性

页面交互修正，patch，无数据迁移。

## 风险

空结果清除详情，自动选中不阻碍定时更新。

## 测试计划

测试进入、筛选、刷新与选择更新，运行浏览器及仓库验证。

## 结构化自审

复用现有查询和记录 ID，移除抽屉关闭行为，保留概览入口。

## 实际改动

MaskingView.vue 默认进入记录并派生当前详情；masking.css 设定常驻双栏及窄屏双行。tests/masking_ui.test.js 覆盖空列表、默认和手动选择。

## 验证结果

- `node --test tests/masking_ui.test.js` 通过 6 项。
- Edge headless 1440×900 与 800×860 模拟数据验证默认详情、记录切换、滚动位置和概览筛选。
- 首次全量验证停在既有断连测试，结束该测试进程后重新运行 `scripts.team_policy.run_full_verification()`，构建和完整验证通过，无基线既有失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
