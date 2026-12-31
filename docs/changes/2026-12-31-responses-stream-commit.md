+++
id = "2026-12-31-responses-stream-commit"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 分离 Responses 的实时进度、禁止重播和推理提交边界

## 目标

修复 #164、#160、#165、#166。保留实时输出和安全自动重试，消息中断、不可执行的残缺调用和缺失成功终态不再使 Codex 持久化悬空推理；上游有真实进度时不制造空闲超时。

## 现状

#159 把“不可重播”当作“可写入历史”，首个文本片段、任意工具 done 以及 [DONE] 都会提前释放推理；摘要增量却被整体扣留。真实 CLI 重连和 resume 会回传孤立的 reasoning。原生 Responses 的传输结束也可能被误记成生成成功。

## 设计范围

- 在 `local_proxy/protocols/responses_reasoning.py` 拆分可见输出、可确认的完整产出与非持久化进度。保留逐次尝试的有界暂存和取消清理。文本流式交付不授权提前保存推理，即使进度或最终消息已完成也要等成功终态或不可回滚工具边界再提交，已完成项按原顺序交付。
- 仅对明确不完整且不可执行的函数调用保留安全重试；有效、状态缺失或可能有副作用的调用禁止重放。失败时不让这次未确认的推理通过终态重新出现。
- 在 `local_proxy/core.py` 对原生 Responses SSE 区分协议终态和传输结束，按是否已输出决定预检恢复或记录失败。转发真实进度，不模拟定时心跳。

## 非目标

不改重试次数、限额、路由、全局配置、Claude 或其他协议的终态语义，不接入生产上游，不读写在用会话。旧历史只有推理内容而无失败来源时不能安全区分，保留原输入，不猜删、不落盘新增跨会话状态。

## 兼容性

patch：纠正失败流与进度处理，无新接口、配置、数据迁移。为维持正文实时输出，待定推理完成帧可以晚于后续正文增量下发，但必须在有效消息或工具完成帧之前交付，成功历史不丢不重。

## 风险

结构化自审：提前重播会重复输出或执行工具，故单独检查可见边界和可能有副作用的工具；乱序可能影响成功历史，完整消息后仍可能报错，须用 4 MiB × 5 真实 CLI 续聊对照；分包、超大流和取消可能绕开隔离，须覆盖临时文件与关闭路径；不能用无流量时的假进度隐藏真实超时。所有新状态限于单次转发。

## 测试计划

1. `python -B -m unittest tests.test_responses_retry_inflation` 先复现首字、工具、异常结束和进度故障，再实现并复跑；覆盖分包、合包、重试开关、超限缓冲、成功和触发失败后的下一轮。
2. 独立临时目录、数据库、客户端环境和随机回环端口，真实 Codex CLI + 真实代理 + 合成上游，核对每次请求字节、自动恢复、resume、正常历史、旧历史不被改写、并发隔离和真实空闲对照。
3. 定向回归协议、请求历史与故障转移；`python -B -c "from scripts.team_policy import run_full_verification; run_full_verification()"` 以及准确提交的 pre-push 全量验证。

## 实际改动

- `local_proxy/protocols/responses_reasoning.py`：可见增量阻止代理重播，但不授权保存推理。当有待定推理时，即使进度或最终消息已经完整，也将其完成帧一并暂存到成功终态或不可回滚的工具边界，再按顺序交付。失败时清理待定内容和终态快照，必要时重排序号。摘要和文本仍实时交付；有新推理进度且已开始下发时，间隔至少 0.5 秒才发送非持久化进度，不模拟空闲心跳。
- 明确未完成且参数无法解析的函数调用不下发；保留可能执行的调用，避免代理重播。`local_proxy/core.py`：原生流式 Responses 的空流、单独 `[DONE]` 和提前 EOF 不再当作成功。安全时在预检阶段恢复；已有输出时只记录错误，不重播。
- `tests/test_responses_retry_inflation.py`：回归进度、成功与失败快照、完整和截断消息、函数调用、异常结束、分包、取消和落盘。

## 验证结果

- `python -B -m unittest tests.test_responses_retry_inflation tests.test_codex_subagent_session tests.test_codex_retry_budget tests.test_codex_legacy_recovery tests.test_proxy_core tests.test_request_timeline tests.test_responses_compatibility tests.test_request_debug tests.test_codex_compaction tests.test_provider_failover tests.test_server tests.test_deepseek_runtime_conversion tests.test_claude`：382 项通过，其中请求膨胀模块 27 项。
- `python -B "$qa/chain.py"`（`$qa` 为工作树外临时测试目录；真实 Codex CLI 0.180.0、独立客户端目录和数据库、本地代理及模拟上游）：每次 4 MiB 推理后完整进度或部分正文再失败，连续 5 次，第 6 次成功，两组请求都稳定为 42,828 字节；续聊 43,173 字节，均无失败推理。绕过代理的 128 KiB 对照组仅 3 次失败就从 42,828 增至 436,809 字节。
- `python -B -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：基于 `origin/main` 的 `6efb846`，`npm ci`、前端构建、`node --check`、Python 和 JS 测试均通过，基线豁免 0 项，无新增失败。
- `git push --set-upstream origin HEAD:refs/heads/fix/codex-retry-recovery`：`a41d779` 的 pre-push 全量验证通过，基线豁免 0 项。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/168
