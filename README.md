# Codex Provider Hub

[简体中文](README.md) | [English](README.en.md)

<div align="center">

在一个本地程序中管理 Codex 与 Claude Code 的多个 API 供应商：网页一键切换、失败自动重试、请求记录与 Token 统计、六种用量趋势图表、今日战报分享卡片，以及远程健康监控。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab?style=flat-square)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-4b5563?style=flat-square)
[![License](https://img.shields.io/badge/License-AGPL--3.0--or--later-663399?style=flat-square)](LICENSE)
[![Release](https://img.shields.io/github/v/release/AI-Routing-Research-Institute/codex-provider-hub?style=flat-square)](https://github.com/AI-Routing-Research-Institute/codex-provider-hub/releases/latest)
[![Linux.do](https://img.shields.io/badge/社区-Linux.do-0088cc?style=flat-square)](https://linux.do/)

</div>

## 目录

- [适合谁](#适合谁)
- [功能特性](#功能特性)
- [五分钟快速开始](#五分钟快速开始)
- [推荐搭配 CC Switch](#推荐搭配-cc-switch)
- [配置 Codex](#配置-codex)
- [配置 Claude Code](#配置-claude-code)
- [管理和切换供应商](#管理和切换供应商)
- [请求传输方式](#请求传输方式)
- [重试、统计与监控](#重试统计与监控)
- [常见问题](#常见问题)
- [其他安装方式](#其他安装方式)
- [开发与部署](#开发与部署)
- [安全边界](#安全边界)
- [社区与支持](#社区与支持)
- [开源与商业授权](#开源与商业授权)

## 适合谁

Codex Provider Hub 适合以下用户：

- 同时使用多个 Codex API 或 Claude Code API 中转，希望在网页中即时切换。
- 已经使用 CC Switch 管理供应商，希望 Codex 与 Claude Code 共用一个本地程序。
- 需要输出前自动重试、请求记录、Token 统计、供应商监控和故障诊断。
- 部分供应商会拒绝普通 Python HTTP 客户端，需要单独启用 `curl_cffi` 兼容传输。

它不是 API 供应商，不提供 API Key，也不是用于公网多租户部署的通用网关。你需要准备自己的合法供应商地址和凭据。

程序默认只监听 `127.0.0.1:17890`。同一个进程提供两套独立控制台：

```text
Codex       http://127.0.0.1:17890/control/codex/
Claude Code http://127.0.0.1:17890/control/claude/
```

## 功能特性

**双协议本地中转**

- 同一进程同时服务 Codex（OpenAI Responses 协议）与 Claude Code（Anthropic Messages 协议），各自独立控制台与供应商目录。
- 只监听回环地址，客户端配置一次指向本地，之后切换供应商无需再动 `config.toml`。

**供应商管理与无缝切换**

- 网页一键切换供应商，只影响后续请求，正在输出的流不被中断。
- 与 CC Switch 联动：Codex 初始化导入后独立管理，Claude Code 实时读取数据源；支持"仅新增/覆盖已有"再同步。
- 拖拽排序、隐藏、新增、编辑（名称、Base URL、API Key、请求头、查询参数、传输方式）。
- "复制临时启动命令"可单次绕过本地中转直连某供应商。

**智能重试与会话接管**

- 建连失败、首字前流中断、HTTP 429/5xx 自动重试；支持固定/递增等待、熔断与无限重试策略。
- 已向客户端输出内容后不跨供应商重放，避免重复回答与计费。

**模型选择与映射**

- 每个供应商可配置"模型映射表"（本地模型名 → 上游模型名），切换供应商后请求模型自动翻译，CLI 无感。
- 只有精确命中的映射才会改写模型；没有映射或映射未命中时，Codex 选择的模型原样透传。
- 供应商配置中的单值模型是启动默认值，不会覆盖当前请求的显式模型。

**用量分析与战报分享**

- Token 统计优先使用上游 `usage`，缺失时 tiktoken 估算；请求历史含成功/失败、耗时、会话与映射模型。
- 用量趋势视图提供六种图表：时序趋势、GitHub 风格日历热力、累计冲击线、星期×小时时段节律、供应商构成点阵、发丝线条码；支持 Tokens/请求数/成功率指标切换与自动轮播，并遵循系统减少动态效果设置。
- "今日 Token 战报"一键生成终端风分享卡片（含时段分布与供应商构成），导出自带深色底板，粘贴到微信等即时通讯工具不会出现透明角变白。

**远程健康监控**

- 供应商可经受限 SSH 导入器上报独立状态服务；"监控管理"查看、排序、立即检测或删除监控项。
- 状态服务部署模板（systemd + Nginx）位于 `deploy/`。

**控制台与交付**

- Codex 与 Claude Code 共用经典控制台，支持浅色、深色和跟随系统。
- Windows/macOS 双平台安装包，托盘常驻、开机自启、在线检查并更新版本。

**安全边界**

- 本地中转不保存请求正文与回答正文；状态与编辑接口不回显完整 Key。
- 详见[安全边界](#安全边界)一节。

## 五分钟快速开始

### 1. 准备 CC Switch

推荐先安装并配置 CC Switch，至少添加一个 Codex 或 Claude Code 供应商。默认数据库位置为：

```text
~/.cc-switch/cc-switch.db
```

当前统一程序会同时构建 Codex 和 Claude Code 控制台，因此启动前应保证该数据库存在且可以读取。

### 2. 下载程序

Windows x64：

- [下载 CodexLocalProxy-win-x64.exe](https://github.com/AI-Routing-Research-Institute/codex-provider-hub/releases/latest/download/CodexLocalProxy-win-x64.exe)
- [下载 SHA-256 校验文件](https://github.com/AI-Routing-Research-Institute/codex-provider-hub/releases/latest/download/CodexLocalProxy-win-x64.exe.sha256)

macOS Apple Silicon：

- [下载 CodexLocalProxy-macos-arm64.zip](https://github.com/AI-Routing-Research-Institute/codex-provider-hub/releases/latest/download/CodexLocalProxy-macos-arm64.zip)
- [下载 SHA-256 校验文件](https://github.com/AI-Routing-Research-Institute/codex-provider-hub/releases/latest/download/CodexLocalProxy-macos-arm64.zip.sha256)

### 3. 启动程序

Windows 直接双击 EXE。程序静默启动并常驻通知区域，不会自动打开网页。右键托盘图标可以打开 Codex 控制台、Claude Code 控制台、设置开机自启或退出程序。

macOS 解压后得到 `.app`。当前发布包未进行 Apple 签名和公证，首次启动需要右键应用并选择“打开”。也可以移除隔离标记：

```bash
xattr -dr com.apple.quarantine /路径/到/CodexLocalProxy-macos-arm64.app
```

### 4. 检查供应商

打开 Codex 控制台，确认列表已经出现供应商。首次运行时，Codex 供应商会从 CC Switch 初始化导入到本地独立目录。

再打开 Claude Code 控制台。Claude Code 供应商直接来自当前 CC Switch 数据源，协议不兼容或缺少凭据的记录会显示但不能选择。

### 5. 配置客户端

在两个控制台中分别点击“导入到 CCS”，按照下面两节将本地中转注册为 Codex 和 Claude Code 供应商。之后切换供应商不需要重复修改客户端配置。

## 推荐搭配 CC Switch

CC Switch 负责集中维护供应商，本工具负责本地转发、切换、重试和统计，两者的关系如下：

- **Codex**：本地目录为空时从 CC Switch 初始化导入。导入后由 Codex Provider Hub 独立管理，网页编辑不会反向修改 CC Switch。
- **Claude Code**：继续从 CC Switch 数据源读取供应商。修改 Claude 供应商时，建议先在 CC Switch 中修改，再在控制台刷新。
- **再次同步 Codex**：进入“供应商”，点击“管理”，选择“仅新增”或“覆盖已有”，再点击“导入 CCS”。
- **仅新增**：保留本地已有供应商，只导入新的 CC Switch 记录。
- **覆盖已有**：用 CC Switch 中的同 ID 记录覆盖本地副本，本地单独修改的内容也会被覆盖。

如果只管理少量 Codex 供应商，也可以在本工具的管理模式中直接新增。批量维护 Codex 和 Claude Code 时仍建议搭配 CC Switch 使用。

## 配置 Codex

### 通过控制台导入 CC Switch

1. 打开 `http://127.0.0.1:17890/control/codex/`。
2. 点击页面底部“导入到 CCS”。
3. 在 CC Switch 中确认导入名称为“Codex 本地中转”、默认模型为 `gpt-5.6-sol` 的 Codex 供应商。
4. 在 CC Switch 中切换到该供应商；CC Switch 会更新 Codex 配置。

导入后的核心配置等价于：

```toml
model_provider = "local_cc_switch"

[model_providers.local_cc_switch]
name = "CC Switch Local Proxy"
base_url = "http://127.0.0.1:17890/v1"
wire_api = "responses"
requires_openai_auth = true
```

此后 Codex 始终连接本地地址，网页中选择的新供应商会立即用于新请求，不需要再次修改 `config.toml`。

“导入到 CCS”依赖 CC Switch 的自定义协议处理程序。若浏览器提示 CC Switch 未安装，请先安装或重新注册 CC Switch。指向当前本地中转端口的供应商会被本工具自动排除，不会作为上游再次导入。

### 临时绕过本地中转

Codex 供应商行中的“复制临时启动命令”会生成一条直接使用该供应商启动 Codex CLI 的单次命令，不修改 `config.toml`。该命令包含供应商认证信息，应按密钥处理，不要放入公共脚本、Issue 或共享终端历史。

## 配置 Claude Code

### 通过控制台导入 CC Switch

1. 打开 `http://127.0.0.1:17890/control/claude/`。
2. 点击页面底部“导入到 CCS”。
3. 在 CC Switch 中确认导入的 Claude Code 供应商，地址为 `http://127.0.0.1:17890`。
4. 在 CC Switch 中切换到该供应商；CC Switch 会更新 Claude Code 配置。

等价的 Windows PowerShell 配置为：

```powershell
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:17890"
$env:ANTHROPIC_API_KEY = "local-claude-proxy"
claude
```

等价的 macOS/Linux 配置为：

```bash
export ANTHROPIC_BASE_URL="http://127.0.0.1:17890"
export ANTHROPIC_API_KEY="local-claude-proxy"
claude
```

也可以合并到 `~/.claude/settings.json`：

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:17890",
    "ANTHROPIC_API_KEY": "local-claude-proxy"
  }
}
```

注意：

- `ANTHROPIC_BASE_URL` 后面不要手工添加 `/v1`，程序会转发 Claude Code 的 `/v1/messages`。
- `local-claude-proxy` 是非空的本地占位值，不是上游真实 Key。
- 不要把 `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN` 配置为空字符串，否则 Claude Code 可能直接提示登录。
- 本地中转会移除客户端认证头，并使用网页当前选择的 Claude 供应商认证信息。

## 管理和切换供应商

### 日常切换

在供应商列表中点击目标供应商。切换只影响后续请求，已经输出内容的流不会被中断或重新发送。

### 管理 Codex 供应商

在 Codex 控制台点击“管理”后，可以：

- 拖动调整顺序。
- 隐藏暂时不用的供应商。
- 新增本地供应商。
- 编辑名称、Base URL、API Key、请求头、查询参数和请求传输方式。
- 维护"模型映射"（本地模型名 → 上游模型名，逐条增删改）。
- 删除非当前供应商。
- 从 CC Switch 仅新增或覆盖导入。

编辑供应商并保存后会立即刷新路由。普通状态接口和页面不会返回已保存的完整 Key。

### 管理 Claude Code 供应商

Claude Code 供应商来自 CC Switch。请在 CC Switch 中维护地址、认证和协议格式，然后回到 Claude Code 控制台刷新。当前只允许选择兼容 Anthropic Messages 协议并且具有凭据的供应商。

## 请求传输方式

该设置位于 Codex 控制台的“供应商 → 管理 → 编辑 → 请求传输方式”。

- **标准模式（httpx）**：默认选项，适合正常供应商，保持原有网络行为。
- **兼容模式（curl_cffi）**：适合相同地址和 Key 在 Codex 中正常，但通过本地中转固定返回 Cloudflare HTML 403 的供应商。

只为确实受到客户端指纹拦截的供应商启用兼容模式。`curl_cffi` 不会修复真实的认证失败、额度不足或上游无可用渠道。

Claude Code 上游统一使用 `curl_cffi`，Claude 控制台没有这个选择项。

## 重试、统计与监控

### 自动重试

- 建连失败、首个输出前的流中断，以及 HTTP `429/500/502/503/504` 可以自动重试。
- Claude Code 另外覆盖 `408` 和 `529`。
- 支持固定等待、递增等待、最大等待、无限重试和熔断。
- 默认不会自动轮换到其他供应商。等待重试时，如果用户手动切换当前供应商，下一次尚未输出的尝试会跟随新供应商。
- 已经向客户端输出内容后不会跨供应商重放，避免重复回答、工具调用和计费。

### 请求与 Token 统计

- 请求页面显示运行中和最近 24 小时记录。
- Token 优先使用上游 `usage`，缺失时使用 `tiktoken` 估算。
- 支持今日、近 24 小时、近 7 日、近 30 日和自定义时间范围。
- 本地数据库不保存请求正文和回答正文。

### 用量趋势与战报卡片

- "用量趋势"视图提供六种可切换图表：**趋势**（输入/输出面积 + 合计线）、**日历**（GitHub 风格周×星期圆点热力，今天/24 小时为小时方格）、**累计**（冲击线 + 滚动大数字）、**节律**（星期×24 小时消耗点阵）、**构成**（供应商占比点阵）、**发丝线**（逐分桶条码）。
- 趋势与累计支持 Tokens / 请求数 / 成功率三种指标手动切换与自动轮播（悬停暂停）；所有图表带入场动画并遵循系统"减少动态效果"设置。
- 供应商页"分享卡片"一键生成"今日 Token 战报"：终端风卡片含当日汇总、昨日对比、时段分布与供应商构成，可下载或复制；导出图自带深色底板，粘贴到微信等工具不会出现透明角变白。

### Codex 子代理和上下文压缩供应商

在供应商卡片的快捷操作或管理列表的更多操作中，选择「设为子代理供应商」或「设为上下文压缩供应商」。每个角色全局指定一家，同一家可以兼任。右侧「当前路由」的备用节点下方显示两项选择。再次打开对应菜单可取消指定。

- 已指定的角色直接决定该类请求的首选供应商，切换主供应商不改变指定。备用节点仍按原来的故障切换设置工作。
- 压缩优先于子代理。即使是子代理发起的压缩，也先看压缩供应商。未指定时走普通路由，保留手动会话和调用来源设置，默认使用当前主供应商。
- 例如，主供应商接收 `6.1sol`，子代理供应商可在「模型映射」中把 `6.1sol` 映射到 `6.3a`。指定压缩供应商时，请确认它支持 Codex 使用的压缩接口。分流会将相应请求的上下文发给所选供应商。

点击右侧「子代理」或「上下文压缩」旁的「配置」，可分别选择官方模型与推理强度。两项默认都是「不指定（跟随客户端）」，可单独指定；强度使用 `low`、`medium`、`high`、`xhigh`、`max` 等官方值，随所选模型联动。未选择模型时也可单独指定强度，支持范围以客户端实际模型为准。

- 指定模型作为最终上游模型，优先于供应商模型映射；不指定时保持原有请求和映射。取消专用供应商仍保留模型与强度设置，可使用普通路由的供应商。
- 指定强度覆盖客户端初始值与 `configuration_update` 中的有效强度；未指定时保留客户端配置，包括持续推理。请求记录保留原值，并显示角色指定的强度。
- 配置对新请求生效，同一请求的重试和备用切换保留原有覆盖。点击「恢复默认」再保存可清除该角色的供应商、模型和强度设置。
- 压缩设置只作用于独立的压缩请求，无法单独改变普通 Responses 请求内部的服务端自动压缩。第三方上游是否提供官方模型和支持对应强度，由该供应商决定；不支持时显示原有错误，不自动降档。

### 模型映射

- 每个供应商可维护一张"模型映射表"：左列本地模型名，右列该供应商认识的上游模型名；请求转发时按当前供应商的表自动翻译，CLI 无需改动。
- 只有精确命中的映射才会改写模型；没有映射或映射未命中时，模型名都**原样透传**给上游。
- 供应商编辑页的"启动默认模型"保留配置中的默认值，但不会覆盖 Codex 当前请求的显式模型。
- 请求页"模型"列旁的"映射模型"列显示每条请求实际发送的上游模型名，便于核对翻译是否生效。

### 远程监控

Codex 供应商可以通过受限 SSH 导入器上传到独立状态服务，并在“监控管理”中查看服务器上的全部监控配置、排序、立即检测或删除。服务器部署模板位于 `deploy/`，公开示例位于 `config/providers.example.toml`。

该功能用于可用性监控，不代表当前本地目录使用的是同一份 Key，也不代表指定模型在本地请求时一定可用。

## 常见问题

### Claude Code 提示 `Not logged in · Please run /login`

1. 确认从配置了本地环境变量的同一个终端启动 Claude Code。
2. 确认 `ANTHROPIC_BASE_URL` 是 `http://127.0.0.1:17890`，不要追加 `/v1`。
3. 确认 `ANTHROPIC_API_KEY` 是非空占位值，不要同时留下空的 `ANTHROPIC_AUTH_TOKEN`。
4. 打开 Claude Code 控制台，确认当前供应商可选择且有认证信息。

### 返回 Cloudflare HTML 403

如果错误正文包含 `@font-face`、`cf-fonts` 或 Cloudflare 页面，而相同 Key 直接使用 Codex 正常，只为该 Codex 供应商启用 `curl_cffi` 兼容模式。

### 返回 HTTP 401

401 表示当前请求使用的认证未被上游接受。检查网页当前供应商、本地目录中保存的 Key、自定义 `Authorization`/`X-API-Key` 请求头以及 Base URL。服务器监控成功不等于本地当前记录一定使用相同凭据。

### 返回 HTTP 503 或“模型无可用渠道”

这是上游供应商的业务状态。切换 `httpx/curl_cffi` 不会解决真实的模型缺失、分组无渠道、额度不足或供应商维护。可以手动切换到支持该模型的供应商，再由原有重试逻辑接管尚未输出的请求。

如果报错是“模型名不被上游接受”（例如 `The supported API model names are ... but you passed ...`），说明客户端发送的模型名与当前供应商不匹配。请为该供应商配置明确的**模型映射**（本地模型名 → 上游模型名）；未命中的模型会原样透传。供应商配置中的启动默认模型不会隐式改写当前请求。

### 控制台页面打不开

1. 查看系统托盘或菜单栏中程序是否仍在运行。
2. 访问 `http://127.0.0.1:17890/healthz`。
3. 检查 `17890` 是否被其他程序占用。
4. 不要通过结束所有同名进程的方式排查，以免中断正在使用本地中转的会话。

### 修改后没有生效

- 确认使用的是最新 Release，而不是旧的临时测试包。
- 供应商编辑需要点击“保存”，必要时刷新页面。
- Codex/Claude 供应商使用独立的当前选择，不要在错误的控制台中切换。
- 端口修改需要退出并重新启动程序，然后重新复制两套客户端配置。
- Codex 首次配置后需要重启一次 Codex；之后切换供应商无需重启。

## 其他安装方式

### macOS Intel

当前 Release 只提供 Apple Silicon 包。Intel Mac 可以按“从源码运行”操作。

### Windows 桌面快捷方式

从源码检出仓库后可以安装当前用户快捷方式：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_local_proxy_shortcut.ps1
```

### 从源码运行

需要 Python 3.11 或更高版本。使用 `uv`：

```powershell
uv venv --clear .venv
uv pip install --python .venv\Scripts\python.exe -r requirements-status.txt
uv run --python .venv\Scripts\python.exe local_proxy_app.py
```

macOS/Linux：

```bash
uv venv --clear .venv
uv pip install --python .venv/bin/python -r requirements-status.txt
uv run --python .venv/bin/python local_proxy_app.py
```

使用原生 venv：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-status.txt
.\.venv\Scripts\python.exe local_proxy_app.py
```

追加 `--open-browser` 可以在启动时打开两套控制台。

## 开发与部署

### 供应商探测工具

```powershell
.\.venv\Scripts\python.exe probe_codex_cc_switch.py --list-providers
.\.venv\Scripts\python.exe probe_codex_cc_switch.py --current-only --json
```

### 状态服务

复制示例配置：

```bash
cp config/providers.example.toml config/providers.toml
```

单次运行 Worker：

```bash
./.venv/bin/python -m provider_status.worker \
  --config config/providers.toml \
  --control-database var/control/manual-probes.sqlite3 \
  --once
```

启动状态页：

```bash
./.venv/bin/python -m provider_status.web \
  --database var/public/status.sqlite3 \
  --control-database var/control/manual-probes.sqlite3 \
  --host 127.0.0.1 \
  --port 8000
```

生产用 systemd 和 Nginx 模板位于 `deploy/`。示例域名和供应商均为占位内容，不能直接用于生产。

### 项目结构

```text
.
├── local_proxy_app.py         统一启动入口
├── local_proxy/               本地中转、协议、供应商目录与应用生命周期
├── proxy_static/              Codex/Claude 共享的经典控制台与 Vue 功能组件
├── probe_tools/               供应商探测工具
├── provider_status/           健康监测 Worker、存储和状态页
├── config/                    公开示例配置
├── deploy/                    systemd 与 Nginx 模板
├── scripts/                   构建、快捷方式和仓库策略脚本
├── tests/                     Python、PowerShell 和 JavaScript 测试
└── docs/                      设计、变更记录和详细说明
```

### 测试

```powershell
npm ci --prefix proxy_static
npm run build --prefix proxy_static
python -m unittest discover -s tests
node --check proxy_static/classic/app.js
node --check provider_status/static/app.js
Get-ChildItem tests -Filter *.test.js | ForEach-Object { node --test $_.FullName }
```

## 安全边界

- 本地中转只允许监听回环地址。
- CC Switch SQLite 数据源使用只读连接；Codex 导入后的本地副本保存在 `~/.codex-local-proxy/codex-providers.sqlite3`。
- 普通状态、统计和供应商编辑接口不会返回完整上游 Key。
- “复制临时启动命令”会把当前 Codex 供应商认证写入剪贴板，应按密钥处理。
- 转发前移除客户端认证头，再应用当前供应商认证配置。
- Token 统计和请求记录不保存请求正文或回答正文。
- 私有配置、数据库、日志、探测报告、虚拟环境、证书和密钥默认不纳入版本控制。
- `config/providers.example.toml` 只包含示例域名，不包含真实供应商或凭据。

## 社区与支持

- **[Linux.do](https://linux.do/)**：欢迎在 Linux.do 社区讨论使用经验、反馈问题与分享供应商配置技巧。
- [GitHub Issues](https://github.com/AI-Routing-Research-Institute/codex-provider-hub/issues)：缺陷报告与功能建议。
- [Releases](https://github.com/AI-Routing-Research-Institute/codex-provider-hub/releases)：版本更新说明（通俗摘要格式）与双平台安装包。

## 开源与商业授权

Codex Provider Hub 采用 [GNU Affero General Public License v3.0 or later](LICENSE)，SPDX 标识为 `AGPL-3.0-or-later`。

- 个人和组织可以在包括商业场景在内的环境中使用、复制、修改和分发本项目。
- 分发或提供修改版网络服务时，需要按 AGPL 履行对应源码、许可证和版权义务。
- 二次开发和再分发必须保留 [NOTICE](NOTICE) 中的版权声明和原始项目出处。
- 如果希望闭源分发、闭源提供修改版网络服务，或把代码整合进无法遵守 AGPL 的专有产品，需要申请[闭源商业授权](COMMERCIAL-LICENSE.md)。
- 完整遵守 AGPL 的商业使用无需购买商业许可证。

商业授权说明文件不是商业合同本身。请按其中流程联系维护者并另行签署正式协议。
