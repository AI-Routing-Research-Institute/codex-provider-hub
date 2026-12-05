+++
id = "2026-12-06-release-version-baseline"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 修复分叉历史中的发布版本基线

## 目标

通过 GitHub 发布当前主线，生成 Windows exe 和 macOS 程序；最新版本从所有有效语义版本标签计算，历史分叉也不降级或重复计入已发布说明。

## 现状

用户已同意发布 v1.14.0。远端 v1.13.1（1933467483eb50f705ca6deed97f744a330f6a13）与主线分叉；git describe 只能看到祖先标签，现有三点 diff 又会从共同祖先重复收录说明。本地同名标签与远端的指向也不同，不能以本地标签指向推断 GitHub 结果。

## 设计范围

- 发布工作流从严格 vMAJOR.MINOR.PATCH 标签选择数值最高版本，发布说明选择低于目标版本的最高版本。
- 版本仍按新增 verified 说明的最高 bump 自动计算，重复标签继续阻止发布，只有 GitHub 工作流创建和推送标签。
- 发布说明按两个版本的文件快照比较新增说明，PR 的 merge-base 校验保持现有规则。
- 发布工作流检出触发时的准确 SHA；Windows 发布说明沿用同一版本选择规则。
- 使直接相关的发布策略测试不依赖本地缓存和外部 DNS；不减弱运行时校验。

## 非目标

不修改或删除既有远端标签，不手工创建标签，不跳过发布全量测试，不恢复暂停的 LAN 功能。

## 兼容性

版本依然由 verified 功能说明决定；连续历史的版本计算与说明范围不变。新命令仅供工作流查询基线，修复按 patch 记录；本次含 99 轮等新增功能，整批拟定 minor v1.14.0。

## 风险

标签排序必须按数字而非文本；无有效标签时明确失败。分叉比较仅纳入目标快照中新增加的说明，避免把已发布记录重新发布。平台构建可能暴露额外失败，需修复后重新完整验证，禁止豁免。

## 测试计划

测试无效标签、数字排序、无基线、目标版本边界、分叉 Git 历史的说明选择；运行策略测试和完整验证。合并后触发 release.yml，跟踪 Windows/macOS 全量测试、打包、冒烟及 Release 资产。

## 结构化自审

- 授权：用户已明确要求发版并由 GitHub 生成两个平台程序；此修复处理已确认的版本计算阻塞，无需再次确认。
- 范围：仅发布脚本、工作流与相应测试；不改应用运行设置、凭据或既有标签。
- 门禁：最新 origin/main 的独立分支；先说明后实现，完整验证及准确 SHA PR 合并。
- 发布：用户本次授权持续有效，修复合并后继续执行已授权发布。

## 实际改动

- `scripts/team_policy.py`：新增 `release-base [--before]`，按严格 SemVer 数字排序选择标签；发布说明使用两个快照的新增说明比较，PR 检查仍采用三点 diff。
- `.github/workflows/release.yml`：检出触发 SHA，使用新命令选择版本基线；Windows 工作流以目标版本之前的最高标签生成说明。
- `tests/test_release_baseline.py`：覆盖标签排序、非法/缺失基线、CLI 输出及真实分叉 Git 仓库的说明选择；临时仓库隔离调用者的 GIT_* 环境和用户配置。
- `tests/test_status_provider_upload.py`：三个排序/重复导入测试通过已有 resolver 注入固定公网解析，消除环境 DNS 干扰；运行时代码未变。
- `tests/test_team_policy.py`：缓存 roundtrip 的首次读取也进入临时目录 mock，避免读取真实 .git 缓存；校验工作流选择与 SHA 固定。

## 验证结果

- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_release_baseline tests.test_team_policy tests.test_status_provider_upload -q`：55 项通过。
- `scripts/team_policy.py release-base` 输出 v1.13.1；`--before v1.13.1` 输出 v1.13.0。
- `git diff --check`：通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：最终完整验证通过，0 项失败，未使用基线豁免；npm ci、构建、JS 语法及 Python/JS 全套通过。
- `verify_ruleset(...)`：agent-delivery-main（21697881）验证通过。
- 用实际远端标签快照 `origin/release-baseline` 与主线比较，6 条新增 verified 说明计算为 minor v1.14.0；本修复的 patch 说明不会改变该版本。
- 实现提交 e5140bd45505cb737d5fdd890db19bfe7dbc2083 的 pre-push 完整验证通过，0 项失败；最终说明提交继续执行完整门禁。GitHub 发布结果在工作流和最终交付回复中提供；用户授权已获得。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/106
