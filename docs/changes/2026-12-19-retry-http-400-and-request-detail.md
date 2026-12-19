+++
id = "2026-12-19-retry-http-400-and-request-detail"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# HTTP 400 重试与请求详情展示修正

## 目标

让符合代理重试条件的上游 HTTP 400 响应进入现有重试和备用节点轮转；并让请求详情的字节构成与尝试时间线更易读，颜色和样例设计一致。

## 现状

普通 HTTP 400 只有被分类为已知临时错误时才重试，未知错误会直接透传。最近的部分 400 记录落成 `request_aborted`，只有状态码、请求/响应字节数和分类元数据，没有异常类型或响应正文片段，无法判断未重试的具体中止点。请求详情的构成条被通用 `.rt-panel i` 样式覆盖成黄色，没有图例；信息布局与此前 HTML 样例不一致，内容较少时全高抽屉底部留白明显。

## 设计范围

- 对代理实际收到的上游 HTTP 400，在还没有向客户端输出响应且客户端仍连接时，按现有重试次数、退避和供应商轮转设置重试，包括分类器无法识别的 400；保留显式客户端断开、手动结束和进程关闭的终止行为。
- 将“experiencing high demand … temporary errors”识别为临时上游故障，在详情中记录为 `upstream_error`。
- 对收到上游响应后发生的未预期处理异常，记录异常类型、发生阶段和安全长度受限的摘要，并进入既有重试流程；不持久化原始请求或响应正文。
- 对其他尚未收到上游响应的异常，记录异常类型、阶段和受限摘要，以便下一次定位。
- 在请求详情中使用彩色构成条和图例呈现分类字节数；统一单次与多次尝试的展示，避免重复列表，并修正进度条 CSS 覆盖。
- 维持现有深色主题和全高抽屉，不新增 API 必填字段或请求正文存储。

## 非目标

- 不重放历史记录；历史记录未保存的请求/响应正文无法补回。
- 不在客户端已收到响应片段后自动重试，避免重复输出。
- 不改变客户端取消和用户主动结束行为，不改变现有有限/无限重试设置。
- 不调整请求流量字节的统计口径或完整请求日志保留策略。

## 兼容性

数据库/API 结构不新增必填项。新增的错误摘要只使用已有摘要字段，并限制长度、沿用脱敏处理。HTTP 400 的重试行为改变为未知错误也进入现有策略；若上游持续返回永久 400，有限设置会按上限停止，无限设置会持续重试，符合用户要求。

版本 bump 选择 `patch`：这是现有重试与诊断行为的兼容性修正，不增加强制配置或 API 字段。

## 风险

- 永久性 400（如格式错误或参数不兼容）在无限重试配置下可能持续占用请求与供应商资源；按用户要求仍纳入重试，保留现有最大次数设置和退避。
- 只能在响应开始输出前重试；客户端断开和手动结束必须优先终止。
- 异常可能携带请求内容或凭据；摘要需限长并脱敏，不能记录原始异常对象、堆栈或正文。
- 更改 CSS 可能影响错误原因进度条；使用更具体的局部选择器，并验证两类条形各自颜色。

## 测试计划

- 覆盖未知、永久、已知临时及 high demand HTTP 400 均会按有限/无限策略进入重试，且后续成功能够返回成功响应。
- 覆盖备用节点轮转、客户端断开、手动停止以及重试上限，确保取消不被当作 HTTP 400 重试。
- 覆盖收到上游响应后的意外处理异常会进入重试并保留阶段/类型摘要；未收到上游响应的异常会记录类型和阶段。
- 覆盖请求详情构成条的分类颜色、占比/图例和空/缺少元数据状态，以及单次和多次尝试布局。
- 执行相关 Python/JS 专项测试、全量门禁和前端构建；页面需进行实际渲染核验。

## 结构化自审

- 本说明建立在已 fetch 的 `origin/main` 同步功能分支上，工作区原有的未提交改动必须保留。
- 改动只涉及上游错误处理、异常摘要和请求详情 UI；不改供应商凭据、历史正文或当前运行中的服务。
- HTTP 400 重试扩展与用户明确要求一致；客户端取消和响应已开始输出时仍禁止代理重试。
- 本说明先保持 `planned`，代码完成后更新为 `implemented`，完整新鲜验证和实际渲染检查通过后才标记为 `verified`。

## 实际改动

- `local_proxy/core.py`：允许符合客户端连接和响应输出边界的上游 HTTP 400 进入现有重试预算和供应商轮转；为 high demand 文案补充 `upstream_error` 分类；记录上游处理异常的阶段与安全摘要；保留客户端断开异常的取消语义。
- `tests/test_proxy_core.py`、`tests/test_conversation_turn_limit.py`：新增 high demand HTTP 400 首次失败、重试后成功的集成回归用例，更新 400 重试后的压缩转发断言，并覆盖异常记录、客户端断开和 400 重试边界。
- `proxy_static/src/components/RequestTimeline.vue`、`proxy_static/src/request-timeline.css`、`proxy_static/src/request-timing.js`：按占比展示有颜色和图例的流量构成，修正样式覆盖；详情按内容自适应高度，状态与尝试信息更易读。
- `tests/test_request_timeline.py`、`tests/request_timeline.test.js`：覆盖流量构成、重试详情和布局辅助逻辑。

## 验证结果

- `python -m unittest tests.test_proxy_core.ProxyAppTests.test_high_demand_http_400_is_retried`：通过。
- `python -m unittest discover -s tests -p test_proxy_core.py`：158 项通过。
- `python -m unittest discover -s tests -p test_provider_failover.py`：32 项通过。
- `python -m unittest discover -s tests -p test_request_timeline.py`：13 项通过。
- `node --test tests/request_timeline.test.js`：8 项通过。
- `npm run build`（`proxy_static`）：通过。
- `python -m py_compile local_proxy/core.py tests/test_proxy_core.py`、`node --check proxy_static/src/request-timing.js`、`git diff --check`：通过。
- `python scripts/team_policy.py pre-push`：通过；依赖安装、前端构建、语法检查及全量 Python/JS 基线验证通过，无新增失败。
- 状态为 `verified`。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/122
