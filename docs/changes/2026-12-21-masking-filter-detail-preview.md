+++
id = "2026-12-21-masking-filter-detail-preview"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 让脱敏类型筛选同步作用于请求详情

## 目标

选择某种脱敏类型后，列表详情优先展示该类型的命中标记，避免记录符合筛选条件但详情只显示其他类型。

## 现状

列表筛选已按记录的类型计数返回请求。详情仍从最多 20 个历史命中中按原顺序取前三个标记，可能只显示 API Key 或密码而不显示所筛选的邮箱。原值不可用时，界面统一显示“原值未保留”，无法区分未建立缓存、缓存已清除和到期。

## 设计范围

- 类型筛选为具体类型时，详情只按该类型组织命中标记和数量，并优先展示该类型的前三个唯一标记。
- “全部类型”保持现有详情信息完整展示规则。
- 原值不可用时按已有安全元数据显示清晰状态。未建立缓存、缓存被清除和自然过期使用不同提示，不暴露原文。
- 不改动脱敏匹配、原值保留期限或存储方式。

## 非目标

- 不增加正文持久化或新的原值读取能力。
- 不改变请求列表筛选、分页和记录查询范围。

## 兼容性

无 API、数据库或配置变化。仅调整详情展示。

## 风险

历史记录最多保留 20 个命中详情。类型总数大于已保存命中数时，详情应明确提示报告的命中明细上限，不能暗示所有值均可显示。

## 测试计划

- 测试具体类型筛选时详情只展示该类型标记和计数。
- 测试全部类型模式沿用原详情行为。
- 测试原值未建立、缓存清除和过期状态文案。
- 运行 Python 与 Node 全量测试、JS 语法检查、前端构建和 `git diff --check`。

## 实际改动

已完成 `proxy_static/src/components/MaskingView.vue` 和 `proxy_static/src/components/OriginalPreview.vue` 的详情展示修正。具体类型筛选时，详情命中标记、计数和提示均限定为当前类型。原值预览根据记录元数据区分未建立缓存、缓存清除和自然过期。

## 验证结果

- `python -m unittest discover -s tests -q`：828 项通过。
- `node --test (Get-ChildItem tests -Filter '*.test.js' | ForEach-Object { $_.FullName })`：164 项通过。
- `npm run build`（`proxy_static`）：通过。
- `node --check`：`proxy_static/src` 下 JavaScript 文件全部通过。
- `git diff --check`：通过。
- 未重启本地中转；实际界面由用户手动重启后查看。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/124

## 版本选择理由

`patch`，修正现有筛选详情展示，不改变 API、数据库或配置。
