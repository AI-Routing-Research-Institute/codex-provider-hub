+++
id = "2026-12-25-stable-masking-prefix"
type = "fix"
headline = "同一会话内保持脱敏占位符稳定，减少历史内容变化造成的缓存失效。请求详情分别显示上游缓存命中率和本地脱敏复用情况。"
release_bump = "patch"
status = "verified"
+++

# 修复脱敏导致的缓存失效并在请求详情显示命中率

## 目标

同一会话连续发送、重试、压缩或重启后，同一敏感值保持稳定的替代文本。未改变的历史减少重复识别，用户能从请求详情判断上游缓存用量和本地脱敏影响。

## 现状

每个请求生成随机前缀并按发现顺序编号。重复发送历史时，旧消息从第一个命中处开始变化。工具参数即使没有变化也可能被重排。详情没有区分本地处理和供应商缓存。参考 yetone/magpie 主线 a248b5598b18745aef371e1d20c079ead51e0025 的稳定标签、按路由保留命中位置和协议字段保护机制。

## 设计范围

- 使用本机独立密钥和标准 HMAC，按服务、调用来源、会话和供应商路由隔离。无可靠会话标识时保留请求隔离。映射仅用于当前请求的回复还原。
- 按可识别文本和规则版本缓存有限数量的带密钥指纹及位置，限制有效期和空间，重启后可复用。存储异常继续脱敏并提示。保持已有重试复用、预览权限、原文预览过期与异常提醒策略。
- 保护 Responses 关联、签名、加密推理和工具协议字段，保留未改写内容。请求详情按上游实际用量计算缓存占比，分开显示本地脱敏变化及识别结果复用，不把本地复用当成上游命中。

## 非目标

不换模型、调整供应商与重试策略、引入本地识别模型或启用拦截，不上传历史原文，不替上游保证命中率，不保存完整聊天以换取复用。Claude 的已签名 assistant 回合整体保护仅留后续兼容注释，本次不实现，也不调整其缓存统计。

## 兼容性

保留开关与历史报告结构，兼容旧数据。首次使用新格式时前缀可能变化一次。新增本地状态可重建，损坏时不覆盖旧密钥。修复现有脱敏行为，接口向后兼容，选择 patch。

## 风险

- 结构化自审：按请求限制恢复范围，分离协议和工具参数语境，校验位置并限制缓存，避免原值落盘或串会话。
- 文件不可写、并发首次创建和缓存失效时继续检测。保持已有脱敏异常警告后继续发送策略，避免因记忆组件不可用而跳过脱敏。
- 不修改不透明字段。未提供真实用量时不推断命中率。完整调试日志仍沿用用户单独开启的既有行为。

## 测试计划

覆盖追加历史、重排、重启、会话和备用路由隔离、并发、持久化内容检查、存储故障、协议字段、工具 JSON、流式碎片和异常放行。通过隔离的本地模拟上游验证真实代理路径、请求详情及前端展示，运行仓库全量验证。

## 实际改动

- local_proxy/masking_memory.py 使用本机密钥生成稳定占位符，对文本前缀及规则版本做带密钥指纹，校验缓存位置。按会话保留有限工作集，磁盘最多 32,768 段，7 天失效。
- local_proxy/masking.py 仅重写发生变化的 JSON 字符串，区分 Responses 协议字段和工具自定义数据，复用历史位置，识别已知值回显。仅在保留开关开启时使用已有的同会话内存预览补充新文本识别，不新增明文持久化。记忆组件不可用时仍按规则处理。
- local_proxy/core.py 按服务、来源、会话和可达供应商集合确定隔离范围。相同供应商集合的重试共用脱敏正文，切到集合外时用原始正文重新生成并更新同一报告。在请求详情保留上游明确返回的缓存用量以及本地处理计数。
- proxy_static/src/request-timing.js、proxy_static/src/components/RequestCache.vue、RequestTimeline.vue 和 MaskingView.vue 在 Codex 两种控制台详情区分上游命中和本地复用，补充本地存储提醒。docs/codex-local-proxy.md 说明开关、数据存放及统计口径。
- tests/test_masking_prefix.py 和 tests/request_timeline.test.js 补充脱敏、缓存边界、流式还原、代理重试和详情展示用例。

## 验证结果

- python -m unittest tests.test_masking_prefix tests.test_masking tests.test_request_timeline tests.test_proxy_core -q 通过 230 项。调整工具输出数组与会话头兼容后再运行 python -m unittest tests.test_masking_prefix tests.test_masking -q 通过 56 项。
- node --test tests/request_timeline.test.js tests/masking_ui.test.js tests/classic_usage_features.test.js 通过 38 项。
- 首轮本机离线回放使用只读历史样本和隔离的临时目录。94 份请求的映射均可还原，91 对只追加历史的请求中，旧版前缀一致 0 对，初版修复后 91 对。未重新发送给实际供应商。后续以自动化用例验证，界面和实际上游缓存率由用户重启后确认。
- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 通过。依赖安装、Vite 生产构建、14 项 JS 语法检查、Python 全套用例和 28 个 JS 测试文件完成，既有失败和新增失败均为 0。npm 安装报告 5 项已有依赖风险，未变更依赖版本。
- `git diff --check` 与变更说明状态校验通过。按用户要求未启动实机页面或重启正在使用的中转。
- 交付时执行 `python scripts/team_policy.py verify-ruleset --repo AI-Routing-Research-Institute/codex-provider-hub` 和 `python scripts/team_policy.py validate-pr --base origin/main --head HEAD`，均通过。提交 `a065470` 的 pre-push 全量验证通过，既有失败和新增失败均为 0。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/127
