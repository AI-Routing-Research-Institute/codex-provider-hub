+++
id = "2026-12-07-fast-tray-restart"
type = "performance"
release_bump = "patch"
status = "verified"
+++

# 托盘手动重启主动取消请求并记录完整恢复耗时

## 目标

用户明确允许中断长请求。手动重启无需等待模型生成结束，快速取消转发，短暂本地收尾后恢复服务，并能测量点击重启到新实例ready的总耗时。

## 现状

托盘重启先令Uvicorn退出再移除图标；stop只join线程5秒，没有服务退出期限或明确取消所有活动转发。线程超时后引用被清空，生命周期收尾不明确。近200条请求时长中位37秒、p90约93秒；等待自然完成不符合手动重启意图。

## 设计范围

- 手动重启显示正在重启、禁止重复触发，立即停止接受新的转发并取消进行中的上下游请求；普通退出/自动更新保持既有意图。
- 对手动重启设置短收尾预算；正常清理释放端口后启动新实例。若进程内任务无法在预算内结束，以受控重启兜底终止本实例，子实例等待旧PID退出后接管，禁止并发使用同一数据目录或端口。
- 请求记录以process_restarted/中断归因，不当作供应商故障；流已开始时中断连接，未提交响应时可返回503和Retry-After，不伪造成功SSE终止。
- 维护短预算内的本地事务和状态；剩余inflight由现有启动恢复补记。不得等待上游生成完成或把Token估算、大日志排空变成重启瓶颈。
- 保留原桌面快捷方式、参数和便携入口；轻量参数传递重启起点，记录点击、旧服务结束/超时、新实例托盘和服务ready的全链路耗时。

## 非目标

不保证客户端无损续接或必然重试、不重新播放已输出内容、不杀其他进程、不修改或压缩用户真实数据库、不触发正式发布。本次使用隔离服务和合成慢流验证，不中断当前工作中转。

## 兼容性

不改变正常转发/重试协议与Token统计定义。仅用户主动重启时允许取消；新内部参数向后兼容并不暴露凭据。修复退出等待与状态归因，选择patch。

## 风险

流中断可能触发客户端重新生成；取消任务必须关闭上游并避免供应商熔断处罚；DB忙或日志阻塞时采用硬预算和inflight恢复；兜底结束仅限当前进程，子实例须等待旧进程实际退出且锁/端口释放。重启失败保持可见，不启动两个实例。

## 测试计划

慢响应头、已输出SSE、同会话与并发跨协议请求、重启归因、客户端重试接入；DB/日志清理阻塞与强制兜底；锁/PID交接、双击重启、启动失败；带30秒/120秒合成请求的真实托盘路径总计时；源代码与内部便携包、全量Python/JS/构建/规则集门禁。

## 结构化自审

- 已读取仓库约束并fetch主线，功能分支与说明先于产品修改。
- 用户明确允许取消旧请求；仅手动重启进入快取消/受控兜底。
- 重点验证资源和数据交接，保留真实冷/热测量口径，不以图标出现替代服务ready。

## 实际改动

- 新增shutdown模块，ASGI外层只跟踪转发任务，手动重启拒绝新转发并取消活动请求；明确区分响应头前503和输出后流中断。
- core生命周期增加手动重启信号，记录process_restarted/interrupted，避免供应商故障归因和中断时昂贵Token估算；LocalProxyServer绑定实际事件循环并保留未退出线程引用。
- 手动重启收尾预算0.8秒，外层1秒后仍未结束时只结束当前实例；先拉起带父PID等待参数的替代实例，确认旧PID退出才读库并取得互斥锁。正常完成先释放旧服务，再交接新进程。
- 托盘保持正在重启/中断旧请求状态，禁止重复触发；bootstrap独立停止事件协调UI和服务，传递重启起点，startup.log写入点击、退出/超时、子实例托盘和ready累计耗时。
- 后台完整日志close支持短预算，统一/兼容应用生命周期均在快重启时有界清理，普通退出仍使用原默认排空行为。
- 新增快重启的真实本地慢响应/SSE、双协议取消、并发、PID、超时和恢复归因测试；更新原托盘状态与服务工厂测试。

## 验证结果

- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_fast_restart tests.test_startup tests.test_local_proxy_app tests.test_background_debug tests.test_request_debug tests.test_client_sources -q`：86项通过。覆盖等待响应头、输出后SSE、统一Claude、跨协议并发取消、503/Retry-After、中断归因、上游关闭、端口复用、锁与PID等待、超时保留引用、强制兜底和资源清理预算。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：完整验证通过，0项基线失败/0项新增失败；依赖安装、生产构建、Python与JS全量、语法检查通过。
- `git diff --check`通过；最终准确HEAD继续执行pre-push完整门禁。
- 隔离HOME、17995端口、真实托盘菜单回调→新进程ready：30秒SSE场景2023.2ms（新托盘800.0ms）、120秒等待响应头2045.5ms（新托盘801.3ms）；均正常清理退出，客户端分别流中断/503，新实例重试200，旧记录interrupted/process_restarted。
- 人为BEGIN IMMEDIATE锁住统计库：2878.4ms恢复（新托盘1636.2ms），触发1秒受控退出兜底，子进程等待旧PID退出后恢复inflight为中断，新请求200，无同库并发。
- 原生Claude端到端补测遇到当前环境既有curl_cffi不接受curl_options参数的500，未混入传输层修改；真实长请求压力用Codex通道，统一Claude取消与归因用HTTPX受控传输回归覆盖。
- verify_ruleset通过：agent-delivery-main（21697881）；真实用户进程和数据库未更改或重启。

- 内部Windows便携包构建通过（`.build/fast-restart-package-smoke`）；`--version`、`--smoke-test`退出0，携带父PID等待和重启起点参数的实际托盘服务启动成功、记录完整耗时、正常关闭退出0。此项为参数与启动兼容性烟测，不声称便携包菜单全链路计时。

- 实现提交3883782132be2fd54b020c3c5575399730f49aff完整pre-push门禁通过，0项基线/新增失败；最终说明提交继续验证准确HEAD。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/115
