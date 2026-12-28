+++
id = "2026-12-28-model-compatibility"
type = "feature"
release_bump = "major"
status = "verified"
+++

# Codex 模型预检、映射建议与拒绝诊断

## 目标

切换供应商时提醒已知不兼容，支持手动预检和修正映射；区分交互限制与模型失败。

## 现状

已有按供应商映射。模型拒绝在备用路径可能切换重试；测试模式受限易误判为供应商故障。

## 设计范围

供应商默认值参与 Responses 转发及 CC Switch 导入。通过近期请求与映射预览实际目标，提示不一致和成功候选；明确模型 404 终止 Hub 重试并给出修改位置；区分交互和非交互测试证据，提供观察真实客户端请求的检测窗口。

## 非目标

不在未配置默认值时改模型、不模拟客户端身份、不阻止客户端自行重发、不增加付费探测。

## 兼容性

major：2.0 将原有字面量 * 映射改为供应商默认值，升级前应检查该键；其他精确映射优先，未设默认值时继续透传。沿用映射表，无数据库迁移。

## 风险

自审：仅明确拒绝停止；普通路由 404 保持原行为。历史缺失或客户端标识不明显示未知，不将客户端限制当成模型不支持。

## 测试计划

验证默认映射、精确覆盖、空模型与导入；Python 模拟有无备用及普通 404、模式判断；JS 检查映射预览、切换提示、缺少证据与时序；全量门禁。

## 实际改动

- local_proxy/core.py、codex_profile.py、session_attribution.py：按本次路由选用默认值、记录显式客户端类型提示、明确模型拒绝保留状态和脱敏原因且不再重试。普通 404 及直通响应不改写。
- proxy_static/classic/app.js、index.html、styles.css：在供应商 → 模型映射中设置默认值，保存后对新请求生效；导入跟随当前默认值。切换后预检，展示最近成功建议、请求路径和 90 秒真实客户端请求观察，不主动探测或保证模型可用。
- tests/test_provider_failover.py、test_proxy_core.py、local_proxy_ccswitch_import.test.js、local_proxy_model_mapping.test.js：覆盖映射顺序、拒绝与直通、导入、预览和过期结果。

## 验证结果

- python -m unittest discover -s tests -p test_provider_failover.py：46 通过；python -m unittest discover -s tests -p test_proxy_core.py -k provider_default：4 通过。
- node --test tests/local_proxy_model_mapping.test.js tests/local_proxy_ccswitch_import.test.js：7 通过。

- `python -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：npm ci、构建、语法及 Python / JS 全量测试通过，基线忽略 0，新增 0。未使用发布产物实测。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/133
