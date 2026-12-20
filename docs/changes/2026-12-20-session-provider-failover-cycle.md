+++
id = "2026-12-20-session-provider-failover-cycle"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 会话指定供应商参与备用轮转

## 目标

指定供应商的会话在一轮备用尝试结束后可重试指定供应商。

## 现状

池外绑定供应商只作为起点，切换后无法返回。

## 设计范围

为显式绑定会话的请求构造独立轮转顺序；已有池成员不重复。

## 非目标

保留全局路由、Key 顺序、协议过滤、熔断和次数限制。

## 兼容性

修正会话路由行为，无配置迁移，patch。

## 风险

验证不会把绑定节点加入其他会话的池子，或重新加入协议不兼容的节点。

## 测试计划

模拟上游连续失败后绑定供应商恢复，验证逐次请求去向；执行路由和完整回归。

## 结构化自审

使用请求级路由快照，保留跳过冷却节点和跨轮等待。

## 实际改动

local_proxy/core.py 按绑定构造本请求轮转顺序；tests/test_provider_failover.py 增加完整转发及去重、协议筛选回归。

## 验证结果

python -m unittest tests.test_provider_failover tests.test_provider_key_pool 通过 37 项；git diff --check 及 scripts.team_policy.run_full_verification() 通过。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/123
