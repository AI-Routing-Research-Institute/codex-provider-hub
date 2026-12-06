+++
id = "2026-12-07-source-token-units"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 调用来源 Token 单位与供应商页统一

## 目标

调用来源的 Token 计数采用供应商页已有的 K/M/B 等千进制单位。

## 现状

供应商页复用 token-format.js 的 formatTokenCount，而来源页单独使用中文 compact 格式，显示万/亿，造成跨页面读数不一致。

## 设计范围

来源页直接复用供应商 Token 格式化函数，覆盖顶部 Token 总量、卡片累计 Token、输入/输出和近24小时趋势总量，两套控制台共享。保留悬停精确数字及调用次数格式。

## 非目标

不修改后端统计、数据存储、共享单位规则、趋势图计算或来源管理交互；不自动发布或重启服务。

## 兼容性

仅展示变化，无接口/配置/数据库迁移。既有格式化函数支持 K/M/B，跟随其单位、精度与舍入规则；选择 patch。

## 风险

旧测试夹具移除了导入语句，需加载真实共享函数，确保来源测试继续执行实际实现。数字缩写精度沿用供应商规则，精确值仍可悬停查看。

## 测试计划

更新既有来源格式断言，运行共享格式/来源UI/经典挂载测试及生产构建，按仓库要求执行完整门禁、Ruleset验证与精确HEAD合并。

## 结构化自审

- 用户明确要求与供应商一致，直接复用已有函数避免维护两套规则。
- 只改展示与对应测试夹具，不更改实际计数。
- 已同步远端主线并新建修复分支，说明先于产品修改。

## 实际改动

- `SourcesView.vue` 直接导入供应商页同一个 `formatTokenCount`，替换顶部累计、卡片累计/输入/输出及近24小时 Token 的调用，删除来源页单独的中文 compact 函数。
- `client_sources_ui.test.js` 夹具加载真实共享格式化函数，既有来源断言由12.35万改为123.46K；无需新增格式化规则或测试。

## 验证结果

- `node --test tests/client_sources_ui.test.js tests/token_format.test.js tests/classic_usage_features.test.js`：21项通过，含K/M/B边界、来源交互与经典挂载回归。
- `git diff --check`：通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：完整验证通过，0项基线失败、0项新增失败；依赖安装、生产构建、JS语法及Python/JS全套通过。
- `verify_ruleset`：agent-delivery-main（21697881）验证通过。

- 实现提交170e6c035193d767948007c5000197fc7fc9e412的pre-push完整验证零失败，最终提交继续执行完整门禁。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/112
