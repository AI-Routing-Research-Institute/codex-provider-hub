+++
id = "2026-12-20-classic-provider-editor-and-report"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 经典供应商编辑与脱敏报告

## 目标

供应商凭据一次保存，报告准确区分处理结果。

## 现状

Key 操作即时落盘、弹窗样式失效，报告误将未检查显示为未命中。

## 设计范围

按确认样例统一新增编辑，回包绑定目标。报告跟随主题，优先展示记录。

## 非目标

不改路由策略。

## 兼容性

批量编辑使用可选字段，兼容旧客户端，修正已有功能选 patch。

## 风险

校验旧 Key 顺序防止覆盖并发修改。仅按记录展示，不恢复原文。

## 测试计划

测试保存、取消、冲突和报告状态，构建两套入口。

## 结构化自审

以草稿隔离编辑，检查当前供应商身份及能力，测试仅用临时数据。

## 实际改动

classic/app.js、index.html 和 styles.css 调整供应商编辑弹窗，使多个 Key 在保存时一起生效。后端校验原始 Key 顺序。MaskingView.vue 区分未命中、处理提醒及异常。

## 验证结果

- `python scripts/team_policy.py install-hooks`：通过。
- `git fetch origin main`：通过；验证时功能分支基于最新 `origin/main`。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：通过；`npm ci`、生产构建、JS 语法检查以及 Python/JS 套件基线对比均通过，基线既有失败 0 项、新增失败 0 项。
- `git diff --check`：通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
