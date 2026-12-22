+++
id = "2026-12-22-image-byte-breakdown"
type = "feature"
release_bump = "patch"
status = "verified"
+++

# 请求详情增加图像字节分类

## 目标

在请求详情的正文构成中，把结构化请求里的图像内容字节从“会话内容”拆成独立的“图像”项目，展示大小与占比，同时保留图片项数量提示。

## 现状

当前请求体分类包括系统指令、工具定义、会话内容和其他字段。代码单独统计图片项数量，但图像节点的字节仍计入会话内容，因此 UI 没有独立图像色段、大小和占比。

## 设计范围

- 在请求字节分类数据中新增 `images` 分项。
- 识别请求 JSON 中带图像类型或 `image_url` 的结构化节点，将该节点的 JSON 编码大小归入图像分项。
- UI 正文构成图例显示“图像”、字节大小与占比，并让进度条使用独立颜色。
- 图片项数量提示继续保留。
- 分类仍是 JSON 字节估算，不解码 base64、不声称是压缩后网络字节或图片文件二进制大小。

## 非目标

- 不更改请求详情其他布局、顶部摘要、来源展示或尝试时间线。
- 不改变请求转发、重试、日志和 Token 用量。
- 不处理未知会话名称或历史记录补采。

## 兼容性

请求分类 JSON 新增可选 `images` 数值项。旧记录或缺少该项时按零处理，既有接口其余字段不变。版本 bump 为 `patch`，原因是对已有诊断分类的兼容性展示修正。

## 风险

- JSON 字节分类是结构估算，不等同于图片解码后的二进制大小。
- 图片节点的包裹字段也会计入图像类别，界面文案和测试需固定此口径。
- 分类各项必须继续总和匹配客户端原始请求体大小。

## 测试计划

- Python 测试覆盖含图片请求的图像字节分类、图片数量、总和守恒，以及普通文本仍归入会话内容。
- Node 测试覆盖图像类别标签、图例和单独进度段。
- 运行相关测试、完整仓库门禁、前端构建、语法检查与 `git diff --check`。

## 实际改动

已在 `local_proxy/core.py` 的请求体结构估算中识别带图像类型或 `image_url` 的节点，并把该节点的 JSON 编码大小单独记入 `images`。已在 `proxy_static/src/components/RequestTimeline.vue` 增加“图像”分项，复用现有大小、占比和进度条渲染，并在 `proxy_static/src/request-timeline.css` 为图像分项增加独立蓝色。原图片数量提示保留。

图像字节口径包含图像节点及其字段包装的 JSON 编码估算大小，不对 base64 解码或声称是底层网络包大小。请求分类总和仍校准到原始请求体大小。

## 验证结果

专项验证通过：`python -m unittest tests.test_request_timeline -q` 共 14 项通过；`node --test tests/request_timeline.test.js` 共 9 项通过；`node --check proxy_static/src/request-timing.js` 通过。`python scripts/team_policy.py pre-push` 全量门禁通过，基线既有失败 0 项，本次无新增失败。`git diff --check` 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/125
