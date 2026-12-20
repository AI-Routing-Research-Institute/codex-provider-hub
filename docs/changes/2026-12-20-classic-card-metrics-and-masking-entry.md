+++
id = "2026-12-20-classic-card-metrics-and-masking-entry"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 经典供应商指标与脱敏概览入口

## 目标

使供应商卡片统计容易横向比较，脱敏菜单默认进入概览。

## 现状

运行请求插在统计列内，刷新脱敏组件时默认展开记录。

## 设计范围

对齐标签和数值，运行状态移至头部，保留交互。调整脱敏组件初始视图。

## 非目标

不改变请求计数或路由。

## 兼容性

仅改显示，无迁移，patch。

## 风险

覆盖当前节点、备用节点、管理模式和禁用历史的状态。

## 测试计划

验证卡片状态变化和概览导航，运行仓库完整验证。

## 结构化自审

保留活动会话弹层、选中标识与记录详情。

## 实际改动

classic/app.js、styles.css、index.html 更新卡片布局、活动按钮及资源版本。MaskingView.vue 调整默认入口。

## 验证结果

前端专项测试 49 项通过。Edge 加载经典页面并验证概览导航、详情及活动数 0/1/3/0 时的卡片高度和数字位置。scripts.team_policy.run_full_verification() 与 git diff --check 均通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
