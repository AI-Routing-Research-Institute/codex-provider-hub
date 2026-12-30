+++
id = "2026-12-30-codex-role-unicode"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 角色覆盖保留特殊 Unicode 字符

## 目标

角色覆盖遇到 JSON 中的孤立 Unicode 代理码位时仍能保留原文并转发，避免本地编码异常导致 500 或供应商模型映射失效。

## 现状

本地功能基点为 4584933。apply_role_model_settings 使用 ensure_ascii=False 后直接编码 UTF-8；包含转义孤立代理码位的请求重新编码会抛出 UnicodeEncodeError。未指定覆盖时相同正文可以透传。

独立审查发现，修复上述编码异常后，若仅指定推理强度，后续 _rewrite_request_model 在写入供应商模型映射时也会遇到同样的异常，异常被捕获后仍向上游传递未映射的模型。

## 设计范围

- 保持普通请求现有序列化行为；必要时使用 JSON ASCII 转义保留原始字符串语义，继续应用模型和强度覆盖。
- 覆盖特殊字符位于输入、嵌套结构或 JSON 键的情况，以及仅模型、仅强度和两者同时指定。
- 在 local_proxy/core.py 仅调整 _rewrite_request_model 的 JSON 编码点，保留原有映射匹配和优先级。其余改动限于 local_proxy/codex_role_settings.py、新增 tests/test_codex_role_unicode.py 和本说明。

## 非目标

不清洗或替换用户字符，不修复其他无关序列化入口，不修改 gzip 或并发保存。本次按用户后续指令仅本地提交，不推送、不合并或创建 PR。

## 兼容性

选择 patch，修复局部编码异常；不增加设置或数据库迁移。未指定覆盖时仍按原有供应商映射处理，无映射且未指定覆盖时原样透传。普通 Unicode 内容保持一致，特殊字符使用合法 JSON 转义表示。

## 风险

不能以字符替换或忽略方式掩盖编码错误，不能丢失嵌套字段。测试按 JSON 解码后的完整结构比较原文和实际发送内容。

映射失败也可能返回 200；回归测试必须核对实际发送给供应商的模型、强度及原文。模型重写逻辑为非角色请求共用，保持匹配条件与无匹配时的处理不变。

## 测试计划

添加高低孤立代理码位、配对代理码位、普通中文与 emoji、嵌套键值及未指定覆盖的单元回归；使用内存 ASGI 和模拟上游验证两个角色接口不再返回 500，模型和强度生效。运行相关 Python 测试和最终完整验证，并由独立子代理审查。

补充仅指定强度及未指定覆盖时的供应商模型映射回归，分别检查子代理和上下文压缩的明文及 gzip 请求，断言上游收到正确模型且保留原文。

## 结构化自审

- 用户明确授权先提交现有功能再并行修复和独立审查；完成后已停止等待测试，用户随后授权仅本地提交，不推送、不合并或创建 PR。
- 已安装 hooks、fetch origin/main，当前分支包含最新主线，规则集验证通过。
- 本说明在产品修改前从模板创建，初始状态 planned。独立审查发现映射问题后，先恢复 planned 再补充修复，仅调整 core.py 中模型重写的编码点，避开 gzip 处理逻辑。

## 实际改动

- local_proxy/codex_role_settings.py：在重新编码 JSON 时使用 UTF-8 的 backslashreplace，仅将无法直接编码的孤立代理码位转为 \uXXXX。中文、emoji 和原文中的反斜杠仍按原有规则处理，未覆盖时直接返回原始字节。
- local_proxy/core.py：仅在 _rewrite_request_model 的最终 JSON 编码处加入相同的 backslashreplace，使孤立代理码位不再阻止供应商模型映射。
- tests/test_codex_role_unicode.py：新增 4 个测试，覆盖嵌套键值、普通 Unicode、字面量反斜杠和部分覆盖；通过模拟上游检查子代理及上下文压缩同时指定模型和强度时，实际转发的完整 JSON 仍保留原文。另含 8 组组合检查，仅指定强度和未指定覆盖时，两个角色的明文/gzip 请求分别映射至供应商模型 6.3a 和 summary，且完整原文保持一致。

## 验证结果

- 修复前单独运行 tests.test_codex_role_unicode：两条请求均返回 HTTP 500，仅指定模型或强度的两组用例均抛出 UnicodeEncodeError，普通 Unicode 用例通过。
- 第一轮修复后运行以下命令，14 个测试全部通过。独立审查随后发现仅强度与供应商模型映射的组合仍存在问题，已补充修复和回归；再次执行相同命令，15 个测试全部通过（5.935 秒），两条接口均返回 HTTP 200，模拟上游收到的完整内容与预期一致。

~~~powershell
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -m unittest tests.test_codex_role_unicode tests.test_codex_role_model_settings
~~~

- gzip 修复完成后，在同一 Python 3.12.16 环境执行 `python -B -m unittest tests.test_codex_role_compressed_requests tests.test_codex_provider_roles tests.test_codex_role_model_settings tests.test_codex_role_unicode`，36 项全部通过（19.778 秒）。gzip 独立复核再次执行同一命令，36 项全部通过（20.189 秒）。
- Unicode 独立审查子代理复核通过：此前仅指定强度时供应商模型映射失效的问题已消除，未发现新问题。额外验证的 32 组 ASGI 场景、5,324 组 Unicode 覆盖组合及 3,993 组模型映射组合全部通过，实际模型、强度、请求头和原文符合预期。
- 主代理在所有产品修改及独立复核完成后执行以下完整验证，退出码 0：依赖安装、前端构建、全部 JS 语法检查及全部 Python/JS 测试均通过，忽略基线既有失败 0 项，无新增失败。执行时设置 `PYTHONDONTWRITEBYTECODE=1`、`npm_config_offline=true` 和 `npm_config_audit=false`。

~~~powershell
& "$env:TEMP/mobile-lab-roles-5c43537992e64a7482aba74951f767e5/env/Scripts/python.exe" -B -u -c "from scripts.team_policy import run_full_verification; run_full_verification()"
~~~

- 完整日志：`$env:TEMP/codex-role-model-settings-20261230/local-fixes-full.log`。用户已另行授权在当前分支本地提交本次修复；不推送、不合并或创建 PR。本次提交整理仅更新说明中的交付范围，产品代码与上述完整验证通过时一致。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/138
