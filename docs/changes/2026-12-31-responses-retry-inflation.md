+++
id = "2026-12-31-responses-retry-inflation"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 隔离失败流的未提交推理，避免 Codex 重试放大下一轮请求

## 目标

修复 #139。失败的连续推理不进入客户端历史；尚未交付正文时沿用原策略自动重试，同一路由和配置下再次发送同一份输入，无需手动删历史。

## 现状

8 MiB 预检上限把缓冲区大小当作了已输出的证据。连续 reasoning 跨过上限后，失败帧是否另起一个网络块决定了能否恢复；已有简短正文时，后续失败推理也会直接下发。客户端回传这些 output_item.done 才使下一轮请求膨胀。

## 设计范围

仅在 Responses SSE 的上游读取与协议预检之间，按完整事件隔离尚未关联有效输出的连续推理。保留原始字节与顺序；有有效输出或成功终态时释放，失败、断流、取消时丢弃悬空推理。大段暂存使用随尝试关闭的临时文件，分块回放。实际读入量与转发量分别统计，出字后的流继续保护但不重放已交付结果。

## 非目标

不改 Claude、普通 JSON、重试次数、故障切换规则、用量算法、空响应成功判定或其他体检项。不提高预检阈值，不猜测删除旧会话中无法确认来源的加密历史。

## 兼容性

patch：恢复已有的安全重试语义，无新设置、数据库迁移或 API 变更。成功流保留原协议数据；失败不再下发待定的推理项。已交付正文或工具后仍可能收到真实上游错误。

## 风险

分包可能切在事件名、数据或换行中；覆盖 CR/LF/CRLF 与合包。大量临时数据可能拖慢事件循环，限制内存并分段执行磁盘 I/O，取消或重试时释放。不得把等待推理当作已交付，也不得重复交付正文或工具。

### 结构化自审

- 范围：只修复 #139，输入转换和客户端文件保持不变。
- 可逆性：隔离限于单次尝试，不跨请求缓存，不新增持久化诊断内容。
- 验收：同时检查客户端收到的事件、上游实际请求体和模拟客户端下一轮；以分块对照排除仅改变触发阈值。

## 测试计划

1. 在 tests/test_responses_retry_inflation.py 用合成 SSE 和真实代理入口复现跨 8 MiB 失败、短正文后的失败尾段、同包/分包和下一轮回传，先验证红灯。
2. 在 local_proxy/protocols 中实现隔离，在 local_proxy/core.py 接入真实尝试生命周期。验证超限成功流、断流、终态、重试开关、兼容协议、关闭及进度统计。
3. 运行定向 unittest、合成大流量回放和 scripts.team_policy.run_full_verification()，在最新主线之上的准确 HEAD 再完整验证。

## 实际改动

- `local_proxy/protocols/responses_reasoning.py`：按 SSE 事件边界隔离连续推理和伴随的空白、心跳等事件。正文、拒绝、完成的工具或成功终态放行，失败清除待定段及失败快照尾部重复推理；内存暂存超过 8 MiB 后转临时文件，按 128 KiB 回读，收尾关闭。单帧仍需完整解析。
- `local_proxy/core.py`：在原始流量、完整日志捕获之后，协议预检、兼容转换之前接入；同一次尝试的预检和后续响应共用隔离器，保留活动状态及原重试策略。重试前关闭上次迭代器；完成的工具与仅有 done 的正文均不重放。
- `tests/test_responses_retry_inflation.py`：通过单服务和统一入口模拟客户端回传，覆盖跨阈值成功与失败、分块、关闭重试、兼容适配器、断流、取消、工具边界、失败快照和流量统计。

## 验证结果

- 修复前 `python -m unittest tests.test_responses_retry_inflation` 首批 5 项测试有 5 处断言失败；1,021 个加密推理项跨预检上限后，分包失败可把模拟客户端下次请求从 74 B 放大到 8,342,576 B。
- `npm ci --prefix proxy_static`、`npm run build --prefix proxy_static` 后执行 `python -m unittest tests.test_responses_retry_inflation tests.test_proxy_core tests.test_request_timeline tests.test_responses_compatibility tests.test_request_debug tests.test_codex_compaction tests.test_provider_failover tests.test_server`：302 项通过，包括新增 13 项。分包、合包均重试 74 B，模拟下一次仍为 74 B。
- 使用仓库外一次性脚本 `python -B replay.py`，基于上述测试的统一入口，生成 10,087 个 `reasoning(i, 5500)` 后接失败事件。56,718,313 B 流自动恢复，两次上行各 74 B；加正文前缀的 56,718,388 B 流只尝试一次并保留错误。两者下行均无失败密文。
- `python -B -c "from scripts.team_policy import run_full_verification;run_full_verification()"`：依赖安装、构建、JS 语法、Python 与 JS 测试全量通过，基线豁免 0 项。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/159
