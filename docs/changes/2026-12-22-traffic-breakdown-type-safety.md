+++
id = "2026-12-22-traffic-breakdown-type-safety"
type = "fix"
release_bump = "patch"
status = "verified"
headline = "修复部分请求因扩展字段为数组或对象而在转发前失败的问题，开启完整日志后也能保留统计失败时的正文。"
+++

# 请求流量统计兼容非字符串类型字段

## 目标

避免合法 JSON 中的数组或对象类型字段让入站请求在元数据统计阶段抛出 `TypeError`；并确保请求体在后续解析或统计失败时仍可从已启用的完整请求日志中检查。

## 现状

图片构成统计直接将 JSON 对象的 `type` 值与字符串集合比较。若该值为数组或对象，集合成员判断会抛出 `TypeError`。此外，完整请求日志要等流量统计成功后才写入请求体，导致统计阶段失败的请求正文丢失。

## 设计范围

- 仅对字符串类型的 `type` 值进行图像类型匹配，其他 JSON 类型按普通内容继续统计。
- 请求体读取成功后、任何 JSON 元数据和流量统计前，先设置已读字节数并写入完整日志。
- 增加不规则 `type` 值的流量统计回归测试。
- 增加后续统计异常时完整请求日志仍保留请求体的回归测试。

## 非目标

- 不改变请求转发体、供应商路由、模型参数和重试策略。
- 不记录正文到普通诊断日志。
- 不修改用户当前运行配置，不重启本地中转。

## 兼容性

无 API 或配置变更。普通请求的转发字节保持不变，流量分类对非字符串 `type` 字段更宽容。版本 bump 选择 `patch`，修复请求准备阶段的异常。

## 风险

非字符串 `type` 字段可能是上游扩展数据，按普通 JSON 字节计入正文构成可避免错误拦截；图片识别仍限于现有字符串标记和 `image_url` 字段。

## 测试计划

- 使用对象和数组作为 JSON `type` 值，确认流量统计成功且分类字节总和正确。
- 注入统计阶段异常，确认完整请求日志已保存正文、捕获状态为 complete，并记录异常类型。
- 运行相关 Python 单测和 `python scripts/team_policy.py pre-push`。

## 实际改动

- `local_proxy/core.py` 仅在 `type` 是字符串时执行图像节点标记集合判断；数组/对象类型值作为普通 JSON 继续统计。请求体读完后立即更新已读字节并写入启用的完整请求日志，然后才解析元数据和统计正文构成。
- `tests/test_request_timeline.py` 覆盖 `type` 为数组、对象以及正常图片节点时统计不抛错且字节总量守恒。
- `tests/test_request_debug.py` 注入统计阶段 `TypeError`，确认上游尚未收到请求，但完整日志已经保留原始正文、完整捕获状态和异常类型。

## 验证结果

`python -m unittest tests.test_request_timeline.RequestTimelineTests.test_non_string_type_fields_do_not_break_image_size_estimation tests.test_request_debug.RequestDebugEndpointTests.test_body_is_saved_before_metadata_statistics_run tests.test_request_debug tests.test_server.UnifiedProxyAppTests.test_unified_request_forwards_diagnostic_log_to_request_handler` 通过，共 12 项。`python scripts/team_policy.py pre-push` 通过，前端构建及完整 Python/Node 基线对比无新增失败。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/126
