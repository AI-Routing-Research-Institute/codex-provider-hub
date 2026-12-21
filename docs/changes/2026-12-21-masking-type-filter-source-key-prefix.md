+++
id = "2026-12-21-masking-type-filter-source-key-prefix"
type = "feature"
release_bump = "patch"
status = "verified"
+++

# 脱敏记录类型筛选与通用来源 Key

## 目标

在识别记录列表中按敏感信息类型筛选请求，并让界面新生成的来源认证 Key 使用通用的 `sk-` 前缀。

## 现状

识别记录目前支持时间范围和处理状态筛选，但不能只查看命中某类敏感信息的请求。报告记录已保存每条请求的类型计数。来源管理页当前生成 `lp_` 前缀的 Key，后端校验允许通用 ASCII Key。

## 设计范围

- 识别记录列表增加类型下拉筛选，选项使用脱敏规则名称，默认显示全部类型。
- 类型筛选与处理状态筛选组合生效，并由报告 API 在分页前执行，支持准确分页和加载更多。
- 按已保存的 `counts` 过滤记录，不读取或持久化原始正文。
- 新生成来源 Key 改为 `sk-` 加 24 字节安全随机值的十六进制形式。
- 旧 `lp_` Key 和用户手动输入 Key 继续有效，更新测试和相关界面提示。

## 非目标

- 不增加按类型以外的记录字段或筛选方式。
- 不修改 Key 的认证方式、加密保存、权限范围或已有 Key。
- 不改变脱敏规则和报告保留策略。

## 兼容性

报告 API 增加可选 `kind` 查询参数。未提供时行为不变。仅允许已知脱敏规则类型。新 Key 仅改变生成格式，旧 Key 不迁移且持续可用。

## 风险

动态类型筛选需要避免将任意 JSON 路径拼入 SQL。服务端应将类型限制为已知规则，并确保过滤在分页前执行，避免较老命中项被错误遗漏。

## 测试计划

- 测试各类型过滤与状态过滤组合、分页和无效类型拒绝。
- 测试列表 UI 提交类型参数并在切换时重置列表分页。
- 测试生成的 Key 使用 `sk-` 前缀且旧格式的手动 Key 仍可保存。
- 运行相关 Python 和 Node 测试、前端构建、语法检查及 `git diff --check`。

## 实际改动

已完成 `local_proxy/masking.py`、`local_proxy/server.py`、`proxy_static/src/components/MaskingView.vue`、`proxy_static/src/components/SourcesView.vue`、`proxy_static/src/masking.css` 和相关测试修改。识别记录增加脱敏类型下拉框，类型筛选和状态筛选通过报告 API 组合执行。新生成 Key 使用 `sk-` 加 48 位十六进制随机字符，既有 Key 和手动输入仍兼容。

## 验证结果

- `python -m unittest discover -s tests -q`：828 项通过。
- `node --test (Get-ChildItem tests -Filter '*.test.js' | ForEach-Object { $_.FullName })`：162 项通过。
- `npm run build`（`proxy_static`）：通过。
- 相关 Python 单测 `test_masking.py` 与 `test_client_sources.py`：54 项通过。
- `git diff --check`：通过。
- 未重启本地中转；实际界面由用户手动重启后查看。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/124

## 版本选择理由

`patch`，增加可选报告筛选参数并调整新生成 Key 格式，旧客户端与现有 Key 保持兼容。
