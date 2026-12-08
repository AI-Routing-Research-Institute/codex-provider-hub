+++
id = "2026-12-08-frozen-restart-runtime"
type = "fix"
release_bump = "patch"
status = "verified"
+++

# 修复独立EXE重启的解压目录生命周期并加强包验收

## 目标

修复用户另一台电脑运行/重启EXE出现No module named '_cffi_backend'与_MEI临时目录清理失败；替代实例使用独立解压目录，旧目录正常清理，冷启动完整初始化加密依赖。

## 现状

v1.16.0单文件重启继承PyInstaller私有环境，新实例可能复用旧_MEI；旧实例退出清理时新实例仍在引用，导致文件清理失败或后续动态导入缺失。正式包确有_cffi_backend.cp313-win_amd64.pyd，不能将截图直接认定为漏包；现有smoke没有实例化持久ClientSourceStore的Fernet路径，亦未覆盖真实冻结子进程自重启。

## 设计范围

- 冻结进程拉起独立替代实例时传入PYINSTALLER_RESET_ENVIRONMENT=1，环境复制不污染当前进程；保留原配置/数据、参数、隐藏窗口及父PID交接。
- Windows onefile交接等待实际旧bootloader退出（不只Python子PID），避免清理竞争；保留现有快速取消，不以环境修复增加旧请求等待。
- 双平台spec显式声明_cffi_backend；包烟测真实实例化持久客户端来源加密、Fernet往返，不仅import/Curl构造。
- 添加冻结EXE完整冷启动/自重启验收：独立HOME与合成数据库，验证不同_MEI、健康响应、旧目录被清理以及新实例正常退出；纳入两平台发版门禁。

## 非目标

不要求用户安装Python/cffi，不删除用户配置，不忽略清理警告，不混入curl_options传输协议修复、不重启当前用户服务。正式补丁发版遵循仓库发布确认规则。

## 兼容性

不改数据格式、端口和业务API；源码入口沿用原行为，冻结入口恢复为独立应用。用户重启逻辑修复选择patch，拟v1.16.1。

## 风险

重复解压有小幅启动成本；须验证Windows bootloader父进程与Mac onedir差异，不能误等shell/Python宿主。失败必须可诊断，禁止通过关闭警告掩盖生命周期缺陷。

## 测试计划

发布资产inventory核对；模拟冻结/源码启动参数与环境隔离；加密动态依赖smoke；真实下载v1.16.0冷启动与交接复现；修复内部包完整冷启动/重启、解压目录不同和清理、HTTP健康与关机；完整Python/JS/构建，干净双平台发布门禁。

## 结构化自审

已同步origin/main，从功能分支开发并先写说明；截图为故障证据。本次修复服务于已发布版本的可用性；实现、测试、PR与合并按仓库规则完成，正式发版确认遵循会话授权。只分析/运行隔离资产与合成数据，不触碰真实中转。

## 实际改动

- runtime_process模块复制环境并为独立冻结实例设置PYINSTALLER_RESET_ENVIRONMENT=1；原始进程环境不变。单文件Windows重启等待bootloader父PID结束，源码与Mac onedir等待自身。
- application的重启及独立更新helper都使用独立环境；保留父PID、时间戳、隐藏启动与保存配置。新增内部包烟测入口，用真实run_application、实例锁、实际托盘菜单回调、自重启launcher验证父子交接。
- Windows/Mac spec显式声明_cffi_backend；smoke_test真实创建/重新打开持久ClientSourceStore执行加密Key往返。
- scripts/smoke_packaged_restart.py以隔离HOME、临时目录、合成供应商库执行父子冻结程序，检查HTTP健康、加密Key跨实例读回、独立_MEI及双方目录清理，加入双平台release烟测。
- 新增环境复制/不污染父进程、源码兼容、Windows bootloader与Mac onedir PID选择、更新helper回归；扩充smoke断言。

## 验证结果

- 已下载并核对正式v1.16.0 Windows SHA256：1c03a4de3ea1e10db7724656eed365c15d7f5b70287bf9085304ea37c3c9c4c6。REA inventory确有_cffi_backend.cp313-win_amd64.pyd（180736字节，hash verified）：ev_4a0d5fcd9e97be6fb3715db6957bba588fc428bf95fe305c9af2fba512591e6e；完整证据留于本地.build/frozen-restart-rea-evidence.json，未提交生成文件。
- 正式旧包隔离首次启动和正常关机退出0，本机未复现用户另一台电脑纯冷启动的缺失模块；重启环境复用缺陷由源码与PyInstaller独立应用机制确认，不能以静态inventory宣称目标电脑完整故障已复现。
- `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_client_sources tests.test_runtime_process tests.test_windows_release tests.test_macos_release tests.test_startup tests.test_fast_restart tests.test_local_proxy_app -q`：80项通过（含启动缺失模块诊断）。
- `powershell.exe -NoProfile -File scripts/build_local_proxy_exe.ps1 -Version 1.16.1 -DistDirectory .build/frozen-restart-fixed`构建通过。
- `.venv\Scripts\python.exe -X utf8 scripts/smoke_packaged_restart.py --executable .build/frozen-restart-fixed/CodexLocalProxy-win-x64.exe`通过：health_ok、key_roundtrip_ok、independent_bundle、old_bundle_cleaned均true，旧、新解压目录均清理，父子冻结进程正常退出。托盘为无系统UI的适配器，但执行的是实际菜单回调、真实实例生命周期及同一EXE自重启，无源码重启冒充包重启。
- 最终代码完整Python discovery 729项通过；完整run_full_verification通过，0项基线失败/0项新增失败，依赖安装、生产构建、JS语法与JS测试全部通过；新增日志诊断和原子烟测报告后的最终包再次自重启验收通过。
- 完整门禁中间一次失败报告unittest.loader._FailedTest.test_proxy_core，单独模块148项及完整discovery729项均通过；无并行打包时重新执行原完整门禁通过，未绕过规则或修改基线。最终准确HEAD继续pre-push验证。
- Mac实际包验收由补丁发布的干净runner执行，当前不能声称Mac实际冻结包已通过。
- 启动日志增加冻结解压目录/owner PID；ModuleNotFoundError记录error_type与missing_module，便于另一台电脑区分冷启动缺失和旧目录交接问题，不记录凭据。

- 实现提交1f99c11fd175511a91e9d1fa2c47992e3786cacf完整pre-push通过，0项基线失败/0项新增失败；最终文档提交继续准确HEAD验证。

## PR

https://github.com/AI-Routing-Research-Institute/codex-provider-hub/pull/117
