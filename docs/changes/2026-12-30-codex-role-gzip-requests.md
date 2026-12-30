+++
id = "2026-12-30-codex-role-gzip-requests"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# gzip 请求正确应用角色模型与强度

## 目标

经过 gzip 传输压缩的角色请求正确使用指定模型和推理强度，请求记录与实际发送内容一致。

## 现状

本地功能基点为 4584933。角色覆盖直接对字节执行 JSON 解析，gzip 正文解析失败后原样透传，而记录已带覆盖强度，实际发送和显示不一致。

## 设计范围

- 在角色识别及覆盖之前识别请求编码，对 gzip 正文执行有大小限制的解压，供后续 JSON 解析和改写使用。
- 正确处理转发正文、Content-Encoding、Content-Length，保持重试和备用切换的请求快照一致。
- 保留候选解压结果至 begin_request 取得配置快照后，再据快照内的角色供应商和模型/强度设置选择解压正文；分块上传期间新增或清空配置不会误拒绝或改写应当透传的请求。
- 请求构成以原始传输正文长度为基准，使用已解析对象提供内容类别，再用原始字节数约束各部分合计，避免把解压大小当作实际接收流量。
- 不支持的编码、损坏压缩、超限或不能执行覆盖的正文给出明确错误，不静默声称已覆盖。
- 覆盖子代理和独立压缩接口，并保持不相关请求和 Claude 协议兼容。
- 仅修改 local_proxy/core.py、新增专用请求编码模块（如有必要）、新增 tests/test_codex_role_compressed_requests.py 和本说明；不修改 codex_role_settings.py 的序列化实现。

## 非目标

不新增其他压缩算法，不修改上游响应解压，不改变角色模型清单和 UI，不操作真实供应商或运行中的本地服务。本次按用户后续指令仅本地提交，不推送、不合并或创建 PR。

## 兼容性

选择 patch。维持原有未压缩请求及默认继承语义；在需要识别或覆盖角色时，不能处理的编码明确失败，避免错误路由和错误记录。

## 风险

解压后正文超限、残留压缩头、重试重复解压、路由前仅有正文角色信息和错误覆盖记录。采用现有请求限制，检查真实模拟上游收到的字节和头，并验证活动和历史记录。独立审查另发现上传期间设置变化导致候选解压被提前丢弃，以及构成统计使用解压长度；用路由快照决定实际转发正文，并显式断言构成合计等于原始传输大小。

## 测试计划

使用 ASGI 与模拟上游验证两类角色、两种请求路径、元数据在头或正文、模型与强度覆盖及默认继承、重试和切换、非法编码、损坏和超限 gzip。检查实际正文、头和记录。新增异步分块上传回归，读取中新增压缩角色设置应正常覆盖、读取中清空设置应保留原始 gzip；对高压缩率正文验证各构成项之和等于 wire 字节数。运行相关 Python 测试和最终完整验证，并由独立子代理审查。

## 结构化自审

- 用户明确授权此修复，本地基点已提交；继续在当前功能分支工作，不推送或创建 PR。
- 已安装 hooks、fetch origin/main，当前分支包含最新主线，规则集验证通过。
- 本说明在产品修改前从模板创建，状态 planned。与 Unicode 修复分开处理；共享 core.py 的修改先由主代理协调。
- 独立审查后恢复 planned，先补说明与回归，再在主代理协调的文件修改窗口内更新 core.py，避免和 Unicode 序列化修复同时写入。

## 实际改动

- `local_proxy/core.py`：Codex POST Responses 在需要识别角色时先有界读取并解压 gzip（含 x-gzip），各压缩成员合计解压上限与原始请求上限均为 64 MiB。支持正文角色元数据，独立 compact 和标准 Responses 均保留压缩任务的优先级。命中配置角色后，使用解压正文执行模型映射和覆盖；每次请求尝试均移除旧编码和长度，由 httpx 或 curl 根据最终正文设置长度。调试和接收流量仍按客户端原始字节记录；未命中角色的正常 gzip 请求保留原始编码和正文。
- `local_proxy/core.py`：需识别角色但遇到不支持或叠加的请求编码时返回 415；损坏 gzip、无法解析为 JSON 对象的 gzip 或无法执行指定覆盖的正文返回 400，超限返回 413。复用拒绝请求的清理和历史记录流程，不记录未应用的强度。
- `local_proxy/core.py`：上传期间保留候选解压与解析结果，等待路由快照后再据角色供应商/模型/强度决定是否转发解压正文。请求构成在正文替换之前按原始传输字节数计算，并保留正常请求先完成 JSON 解析的顺序。
- `tests/test_codex_role_compressed_requests.py`：新增 9 项 ASGI 模拟上游测试，覆盖两种上游传输、角色识别、模型及强度的独立配置、历史与流量、重试和备用切换、透传、异常拒绝与多成员累计大小边界；包含分块上传中新增/清空压缩角色配置和高压缩率正文的构成合计断言。

## 验证结果

- 独立审查后先补回归，复现了上传期间新增配置误报 400、清空配置仍解压，以及构成合计超过原始传输大小的问题；修复后均通过。
- 在临时 Python 3.12.16 环境中执行 `python -B -m unittest tests.test_codex_role_compressed_requests tests.test_codex_provider_roles tests.test_codex_role_model_settings tests.test_codex_role_unicode`，36 项全部通过（19.778 秒）。独立审查子代理再次执行同一命令，36 项全部通过（20.189 秒），确认上传期间的设置变化、流量构成、重试、备用切换、异常拒绝和请求清理均符合预期，未发现新的实质问题。
- `git diff --check -- local_proxy/core.py tests/test_codex_role_compressed_requests.py docs/changes/2026-12-30-codex-role-gzip-requests.md` 通过。
- 主代理在所有产品修改及独立复核完成后执行以下完整验证，退出码 0：依赖安装、前端构建、全部 JS 语法检查及全部 Python/JS 测试均通过，忽略基线既有失败 0 项，无新增失败。执行时设置 `PYTHONDONTWRITEBYTECODE=1`、`npm_config_offline=true` 和 `npm_config_audit=false`。

~~~powershell
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"
~~~

- 完整日志：`$env:TEMP/codex-role-model-settings-20261230/local-fixes-full.log`。用户已另行授权在当前分支本地提交本次修复；不推送、不合并或创建 PR。本次提交整理仅更新说明中的交付范围，产品代码与上述完整验证通过时一致。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
