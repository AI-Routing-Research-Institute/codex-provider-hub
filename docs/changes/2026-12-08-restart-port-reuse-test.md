+++
id = "2026-12-08-restart-port-reuse-test"
type = "chore"
release_bump = "none"
status = "verified"
+++

# 重启端口复用测试与实际监听策略保持一致

## 目标

双平台发版前，使端口释放回归在Windows和macOS使用与Uvicorn相同的SO_REUSEADDR设置。

## 现状

新增快速重启测试直接用默认socket重新bind，服务实际监听启用SO_REUSEADDR。测试不应将正常TCP连接的TIME_WAIT与监听端口未释放混为一谈。

## 设计范围

只给测试中的重新绑定socket设置SO_REUSEADDR，仍对同一端口执行真实bind断言，不跳过任何平台测试。

## 非目标

不更改服务网络、安全策略、重启实现或用户数据。

## 兼容性

仅修正跨平台测试环境，运行逻辑无变化，版本bump选择none；待发布功能仍由既有说明决定v1.16.0。

## 风险

必须保留真实bind，防止掩盖旧监听未关闭；测试设置仅匹配现有服务选项。

## 测试计划

快速重启回归、完整Python/JS/构建门禁；发版时由干净Windows和macOS runner再次完整验证。

## 结构化自审

已fetch主线并验证规则集；功能说明先于修改。范围仅测试，未修改生产代码。

## 实际改动

`tests/test_fast_restart.py`重新绑定端口前设置SO_REUSEADDR，与Uvicorn一致；真实bind和所有取消/状态/端口断言保留。

## 验证结果

- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_fast_restart -q`：10项通过。
- `.venv\Scripts\python.exe -X utf8 -c "from scripts.team_policy import run_full_verification; run_full_verification()"`：全量门禁通过，无新增失败，基线共有既有失败1项按仓库规则放行；依赖安装、构建和JS语法检查通过。发布runner仍须全部通过，无基线豁免。
- `git diff --check`及规则集验证通过，最终准确HEAD继续执行pre-push。

- 实现提交7f75347b9eac9475105bc52449b6cfed347ab1ea完整pre-push通过，0项基线失败/0项新增失败；最终准确HEAD继续验证。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/116
