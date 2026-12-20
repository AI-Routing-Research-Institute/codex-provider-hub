+++
id = "2026-12-20-masking-original-preview"
type = "feature"
release_bump = "minor"
status = "verified"
+++

# 逐项查看临时保留的脱敏原值

## 目标

本机按需查看过去 24 小时新请求的命中值。

## 现状

现有报告只存占位符，请求结束后没有查看入口。

## 设计范围

显式开启、限量内存、按记录和标记读取；切换详情重新遮盖。

## 非目标

不回填旧记录，不保存请求正文。

## 兼容性

默认关闭，旧设置继续可读。新增可选控制台功能，选择 minor。

## 风险

自审：避免列表泄露、跨服务读取及异步串行显示；复用本机控制接口防护，切换时销毁详情。

## 测试计划

验证过期、容量、开关、服务隔离、远程访问、前端重置及构建。

## 实际改动

local_proxy/masking.py 增加按服务和记录隔离的限量内存缓存，server.py 增加本地控制接口。MaskingView.vue、OriginalPreview.vue 和 masking.css 增加独立保留开关与逐项查看；经典及新版共用。tests/test_masking.py 覆盖生命周期与接口访问。

## 验证结果

python -m unittest discover -s tests -p "test_*.py" 通过 821 项。node --test（tests/*.test.js 的展开文件列表）通过 158 项，包含切换后忽略迟到的原值响应。scripts.team_policy._syntax_check_commands() 对应的 node --check 全部通过。npm --prefix proxy_static ci 和 npm --prefix proxy_static run build 均成功。未重启用户实例。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
