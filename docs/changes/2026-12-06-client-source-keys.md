+++
id = "2026-12-06-client-source-keys"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 调用来源管理与局域网 Key 验证

## 目标

增加与供应商同级、位于用量趋势之后和重试设置之前的“调用来源”菜单，管理应用名称与本地来源 Key。局域网 API 请求必须使用有效来源 Key，本机 loopback 请求可不带；匹配来源时仅在请求的会话名称旁附加应用名称，保留 Codex 现有会话识别和所有会话行为。

## 现状

会话信息只支持 Codex 元数据与本地索引，非 Codex 请求通常显示未识别会话。之前的 LAN 功能尚在独立 stash 中未完成，主线仍默认仅监听本机。来源身份不能复用 thread_id，否则同一应用的并发聊天会互相取消。

## 设计范围

- Codex 与 Claude 共用一份调用来源管理，经典和现代界面均提供新增、编辑、生成 Key、启停、删除。
- 每条记录有独立 ID、名称、Key 摘要、启用状态；明文 Key 仅输入/生成时显示，不在列表、日志或持久存储保存。编辑可保留原 Key 或替换，禁止重复。
- 从 Authorization Bearer 或 x-api-key 匹配；两个认证头不一致时远程拒绝，loopback 不强制认证。未登记 Key 的本机调用保持可用。
- 恢复并完成默认关闭的局域网开关，开启后监听所有 IPv4 地址，仅接受私网与 loopback；远程 API 必须有效 Key，控制台、管理 API、健康与日志仍只允许本机。依据真实连接地址判断，不信任转发头。
- 来源名称随请求存储快照，只影响展示和搜索；没有真实会话也可显示应用名称。保持真实 thread_id、路由、请求取消、并发和 Codex 元数据逻辑。
- 来源 Key 在上游转发前剥离，供应商认证继续使用供应商配置；拒绝请求不进入上游和完整正文记录。
- 新功能保存即时生效，监听开关保存后重启生效；不改运行中的实际配置或自动重启。

## 非目标

不从 Key 推断真实会话，不读取聊天正文推测应用，不引入公网服务、远程控制台或强制本机认证，不发布或提交本地凭据。

## 兼容性

默认仍仅本机监听、本机可无 Key 调用；Codex 原有识别不变。新增来源注册表及用量展示字段需兼容旧数据；旧请求没有来源时保持原展示。新增功能按 minor 记录。

## 风险

loopback 与局域网需按实际连接来源区分，IPv4 映射地址统一规范化；转发代理默认关闭，伪造 X-Forwarded-For 不能绕过验证。禁止以来源 Key 作为会话 ID，防止并发互相取消。来源 key 摘要恒定时间匹配，管理仅本机且沿用写操作防护；来源 Key 改动立即生效，监听变更需重启。

## 测试计划

测试 Key CRUD、生成与更换、摘要存储、重复/非法/禁用、即时生效、认证头冲突、本机无 Key/错误 Key、私网正确/缺失/错误 Key、公网拒绝、远程控制/日志拒绝、伪造转发头、IPv4 映射 loopback；验证两个协议的上游认证替换、来源不泄露、并发不受影响、Codex 名称及真实会话 ID 不变、用量/历史/搜索快照与旧数据库迁移。覆盖两套 UI 并运行仓库完整验证。

## 结构化自审

- 用户已明确授权开发，局域网必须 Key、本机不用，沿用上轮已接受的来源管理方案。
- 仅恢复与本功能相关的 LAN 代码，旧 stash 保留，不恢复已停用的 reasoning/tool 两入口。
- 来源识别与会话标识保持独立；只提交源码、测试和说明，排除运行数据库、Key、构建产物。
- 独立最新主线功能分支，完整验证后准确 SHA PR squash 合并；本次不自动发布。

## 实际改动

- 新增 `local_proxy/client_sources.py`：共享来源注册表，管理名称、Key 摘要、指纹及启用状态；原子保存、重复校验、明文不落盘，管理写操作要求控制请求头。
- 新增 `local_proxy/network_access.py`：基于实际 peer/Host 校验的 ASGI 中间件；LAN API 必须有效 Key，loopback 可无 Key，远程控制台和日志拒绝。重复/冲突认证头拒绝，禁用转发头信任。
- `application.py`、`shared_settings.py`：接入默认关闭的 LAN 开关、重启状态和可复制地址；运行中不自动更改监听。
- `core.py`、`server.py`、`session_attribution.py`：两个协议共用来源管理；来源仅进入请求上下文快照、会话列展示与搜索，thread_id 不变。两个协议转发都剥离来源认证头，并使用供应商真实认证。
- `SourcesView.vue` 与独立 `client-sources.css`：两套界面复用来源管理，桌面列表/编辑器双栏、窄屏堆叠；菜单位于用量趋势与重试设置之间；支持生成、复制、编辑、启停、删除。读取失败与空列表分开，表单保存失败保留输入。
- 两套运行设置界面增加 LAN 开关及重启提示；保持已停用的历史两入口不恢复。
- 新增后端和前端测试，覆盖来源认证、并发、上游与日志不泄漏、来源快照和搜索、共享配置、Key 管理及菜单位置。

## 验证结果

- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_client_sources tests.test_local_proxy_app tests.test_shared_settings -q`：43 项通过（后续新增完整日志脱敏和监听验证后 source 测试共 10 项通过）。
- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_client_sources tests.test_session_attribution -q`：35 项通过，Codex 识别与并发回归通过。
- `node --test tests/client_sources_ui.test.js tests/classic_usage_features.test.js`：13 项通过。
- `npm run build --prefix proxy_static`：通过。
- 浏览器隔离预览（127.0.0.1:18767，内存来源库、模拟上游）：现代/经典来源新增、停用、编辑保存、两协议共享及菜单顺序验证通过；1440px 双栏无横向溢出，窄窗口正确堆叠。未更改实际运行服务的来源或网络配置。
- `verify_ruleset`：agent-delivery-main（21697881）通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：完整验证通过，0 项基线失败、0 项新增失败；npm ci、生产构建、JS 语法及 Python/JS 全套通过。
- 修复原有测试的 LAN 输入控件 fixture，并保持默认非回环监听拒绝提示兼容；完整验证未使用任何失败豁免。
- 实现提交 `877d801882c533009b2bddac644b98e4b6df520a` 的 pre-push 完整验证零失败；最终说明提交仍执行完整门禁。
- 实际运行端口 17890 的新来源接口返回 404，而隔离新版后端 18767 返回 200，确认需要重启更新后端才能与新前端匹配；没有自动停止用户运行中的中转。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/107
