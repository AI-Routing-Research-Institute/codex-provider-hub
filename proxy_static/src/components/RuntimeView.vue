<template>
  <section id="runtime-view" class="settings-view view-panel" aria-labelledby="runtime-title">
    <div class="settings-heading">
      <div><h2 id="runtime-title">运行设置</h2><p>数据源和检测地址即时生效；端口在重新启动本地中转后生效</p></div>
      <span class="live-pill" :class="{ pending: settings.restart_required }"><span class="dot" />{{ settings.restart_required ? '等待重启' : '配置已生效' }}</span>
    </div>
    <form class="settings-form" @submit.prevent="saveSettings">
      <label class="setting-row"><span><strong>本地端口</strong><small>只监听 127.0.0.1；修改后需要重启并重新复制客户端配置</small></span><input v-model.number="settings.configured_port" type="number" min="1024" max="65535" step="1" inputmode="numeric" required /></label>
      <div class="setting-row"><label for="runtime-database-path"><strong>供应商数据源</strong><small>默认只读加载 CC Switch 数据库</small></label><div class="setting-control-with-action"><input id="runtime-database-path" v-model.trim="settings.database_path" type="text" spellcheck="false" autocomplete="off" required /><button class="secondary-button setting-action-button" type="button" @click="validateDatabase">验证</button></div></div>
      <div class="setting-row"><label for="runtime-health-url"><strong>服务器检测地址</strong><small>公开只读检测接口；留空则不显示服务器检测数据</small></label><div class="setting-control-with-action"><input id="runtime-health-url" v-model.trim="settings.health_status_url" type="url" inputmode="url" spellcheck="false" autocomplete="off" placeholder="https://status.example.com/api/status" /><button class="secondary-button setting-action-button" type="button" @click="testHealthUrl">测试</button></div></div>
      <div class="setting-row"><span><strong>上游响应头超时</strong><small>等待上游返回响应头；永不表示不限制等待时间</small></span><div class="timeout-control" :class="{ custom: responseHeadersTimeoutSelection === 'custom' }"><UiSelect v-model="responseHeadersTimeoutSelection" aria-label="上游响应头超时" :options="timeoutOptions" /><input v-if="responseHeadersTimeoutSelection === 'custom'" v-model.number="responseHeadersTimeoutMinutes" class="timeout-custom-input" type="number" min="1" max="10080" step="1" inputmode="numeric" aria-label="上游响应头自定义分钟数" /></div></div>
      <div class="setting-row"><span><strong>SSE 流空闲超时</strong><small>两次上游数据之间允许的空闲时间；永不表示不限制等待时间</small></span><div class="timeout-control" :class="{ custom: streamIdleTimeoutSelection === 'custom' }"><UiSelect v-model="streamIdleTimeoutSelection" aria-label="SSE 流空闲超时" :options="timeoutOptions" /><input v-if="streamIdleTimeoutSelection === 'custom'" v-model.number="streamIdleTimeoutMinutes" class="timeout-custom-input" type="number" min="1" max="10080" step="1" inputmode="numeric" aria-label="SSE 流空闲自定义分钟数" /></div></div>
      <div class="setting-row"><span><strong>控制台界面</strong><small>保存后刷新页面生效，不影响中转请求</small></span><div class="setting-segmented" role="radiogroup" aria-label="控制台界面"><label><input v-model="settings.console_ui" type="radio" value="classic" /><span>经典界面</span></label><label><input v-model="settings.console_ui" type="radio" value="modern" /><span>新版界面</span></label></div></div>
      <label v-if="config.features?.provider_launch_command" class="setting-row setting-toggle"><span><strong>供应商临时启动命令</strong><small>在供应商配置列显示“临时启动”按钮</small></span><input v-model="settings.show_provider_launch_command" type="checkbox" /></label>
      <label v-if="config.features?.status_upload" class="setting-row setting-toggle"><span><strong>供应商上传检测</strong><small>在供应商配置列显示“上传检测”按钮</small></span><input v-model="settings.show_status_upload" type="checkbox" /></label>
      <label v-if="config.features?.deepseek_compatibility" class="setting-row setting-toggle"><span><strong>DeepSeek 兼容转换</strong><small>修复请求历史、工具调用和回复显示；关闭后停止这些转换。保存后对后续转发生效，模型映射独立生效</small></span><input v-model="settings.deepseek_compatibility_enabled" type="checkbox" /></label>
      <label v-if="config.features?.reasoning_history_limit" class="setting-row setting-toggle"><span><strong>限制历史 reasoning 项</strong><small>普通对话仅转发设定数量的最近历史推理，默认 260 项；压缩请求保留完整历史。本轮继续思考，可能影响历史推理连续性。保存后对新请求生效</small></span><input v-model="settings.reasoning_history_limit_enabled" type="checkbox" /></label>
      <label v-if="config.features?.reasoning_history_limit" class="setting-row"><span><strong>reasoning 保留数量（项）</strong><small>1 至 100000 的整数；关闭限制时保留此设置</small></span><input v-model.number="settings.reasoning_history_limit_count" type="number" min="1" max="100000" step="1" :disabled="!settings.reasoning_history_limit_enabled" required /></label>
      <label v-if="config.features?.tool_history_limit" class="setting-row setting-toggle"><span><strong>限制历史工具调用</strong><small>普通对话仅转发设定数量的最近历史工具调用及对应结果，默认 85 组；压缩请求保留完整历史。可能影响历史细节，保存后对新请求生效</small></span><input v-model="settings.tool_history_limit_enabled" type="checkbox" /></label>
      <label v-if="config.features?.tool_history_limit" class="setting-row"><span><strong>工具调用保留数量（组）</strong><small>1 至 100000 的整数；调用及对应结果成组保留</small></span><input v-model.number="settings.tool_history_limit_count" type="number" min="1" max="100000" step="1" :disabled="!settings.tool_history_limit_enabled" required /></label>
      <label v-if="config.features?.full_request_logging" class="setting-row setting-toggle"><span><strong>完整请求日志</strong><small>调试时开启，后台保存请求头、正文及完整响应（敏感请求头脱敏）。默认关闭以减少开销；请求列表和 Token 统计始终保留，保存后对新请求生效</small><small v-if="settings.request_debug_status?.last_error" role="status">{{ settings.request_debug_status.last_error }}</small></span><input v-model="settings.full_request_logging_enabled" type="checkbox" /></label>
      <div class="setting-row setting-readonly-row"><span><strong>本地数据目录</strong><small>共享设置与两套协议数据均保存在此，不保存供应商 Key</small></span><div class="setting-path-value"><code>{{ settings.data_directory || '—' }}</code><button class="secondary-button setting-action-button" type="button" @click="copyPath">复制路径</button></div></div>
      <div class="setting-row setting-readonly-row"><span><strong>{{ config.config_location_label || '客户端配置文件' }}</strong><small>{{ config.config_location_hint || '配置片段的默认位置' }}</small></span><code>{{ settings.codex_config_file || config.config_location || '—' }}</code></div>
      <div v-if="settings.restart_required" class="setting-notice">{{ config.restart_config_text || '端口将在退出并重新启动本地中转后生效。' }}</div>
      <div v-if="message" class="setting-notice">{{ message }}</div>
      <div class="settings-actions"><span>{{ runtimeSummary }}</span><button class="primary-button" type="submit" :disabled="saving">{{ saving ? '保存中...' : '保存设置' }}</button></div>
    </form>
    <div class="settings-form update-panel">
      <div class="setting-row setting-readonly-row"><span><strong>版本与更新</strong><small>{{ update.hint || '检测最新发布版本' }}</small></span><div class="setting-control-with-action"><code>{{ update.current_version || '—' }}</code><span class="update-actions"><button class="secondary-button setting-action-button" type="button" @click="checkUpdate">检查更新</button><a class="secondary-button setting-action-button" href="https://github.com/AI-Routing-Research-Institute/codex-provider-hub" target="_blank" rel="noreferrer noopener">GitHub</a><button v-if="updateAvailable && update.supported" class="primary-button setting-action-button" type="button" @click="applyUpdate">更新并重启</button></span></div></div>
      <div v-if="updateMessage" class="setting-notice">{{ updateMessage }}</div>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
import UiSelect from './ui/UiSelect.vue'
const props = defineProps({ config: { type: Object, required: true } })
const emit = defineEmits(['launch-command-visibility-change', 'status-upload-visibility-change'])
const settings = ref({ configured_port: 17890, active_port: 17890, database_path: '', health_status_url: '', console_ui: 'modern', show_provider_launch_command: true, show_status_upload: true, deepseek_compatibility_enabled: false, reasoning_history_limit_enabled: false, tool_history_limit_enabled: false, reasoning_history_limit_count: 260, tool_history_limit_count: 85, full_request_logging_enabled: false })
const timeoutOptions = [{ value: 60, label: '1 分钟' }, { value: 120, label: '2 分钟' }, { value: 300, label: '5 分钟' }, { value: 600, label: '10 分钟' }, { value: 1800, label: '30 分钟' }, { value: 3600, label: '1 小时' }, { value: 'custom', label: '自定义分钟' }, { value: 0, label: '永不' }]
const timeoutPresetValues = new Set(timeoutOptions.filter(option => typeof option.value === 'number' && option.value > 0).map(option => option.value))
const responseHeadersTimeoutSelection = ref(120)
const responseHeadersTimeoutMinutes = ref(2)
const streamIdleTimeoutSelection = ref(120)
const streamIdleTimeoutMinutes = ref(2)
const update = ref({})
const saving = ref(false)
const message = ref('')
const updateMessage = ref('')
const activeConsoleUi = 'modern'
const runtimeSummary = computed(() => Number(settings.value.configured_port) !== Number(settings.value.active_port) ? `当前使用 ${settings.value.active_port}，重启后切换到 ${settings.value.configured_port}` : '数据源和检测地址保存后即时生效')
function setTimeoutEditor(selection, minutes, seconds) { if (seconds === null) { selection.value = 0; return }; const numeric = Number(seconds); if (timeoutPresetValues.has(numeric)) { selection.value = numeric; minutes.value = numeric / 60 } else { selection.value = 'custom'; minutes.value = numeric / 60 } }
function timeoutSeconds(selection, minutes, label) { if (selection === 0) return null; if (selection === 'custom') { const value = Number(minutes); if (!Number.isInteger(value) || value < 1 || value > 10080) throw new Error(`${label}必须是 1 到 10080 之间的整数分钟`); return value * 60 }; return Number(selection) }
const updateAvailable = computed(() => update.value.update_available ?? update.value.has_update ?? false)
function syncButtonVisibility() { emit('launch-command-visibility-change', settings.value.show_provider_launch_command !== false); emit('status-upload-visibility-change', settings.value.show_status_upload !== false) }
async function loadSettings() { try { settings.value = { ...settings.value, ...(await controlFetch('/api/runtime-settings')) }; settings.value.health_status_url ||= ''; setTimeoutEditor(responseHeadersTimeoutSelection, responseHeadersTimeoutMinutes, settings.value.upstream_response_headers_timeout_seconds); setTimeoutEditor(streamIdleTimeoutSelection, streamIdleTimeoutMinutes, settings.value.upstream_stream_idle_timeout_seconds); syncButtonVisibility() } catch (error) { message.value = `读取失败：${error.message}` }; try { update.value = await controlFetch('/api/update') } catch {} }
async function validateDatabase() { try { const result = await controlFetch('/api/runtime-settings/validate-database', jsonOptions('POST', { database_path: settings.value.database_path })); settings.value.database_path = result.database_path; message.value = `数据来源可用，已读取 ${result.provider_count} 个供应商。` } catch (error) { message.value = `数据来源不可用：${error.message}` } }
async function testHealthUrl() { if (!settings.value.health_status_url) { message.value = '检测地址为空，保存后将关闭服务器检测数据。'; return }; try { const response = await fetch(settings.value.health_status_url, { cache: 'no-store', mode: 'cors' }); if (!response.ok) throw new Error(`HTTP ${response.status}`); const payload = await response.json(); if (!Array.isArray(payload.providers)) throw new Error('检测数据格式无效'); message.value = `检测地址可用，接口返回 ${payload.providers.length} 个供应商状态。` } catch (error) { message.value = `检测地址不可用：${error.message}` } }
function historyLimitCount(value, label) {
  const count = Number(value)
  if (!Number.isInteger(count) || count < 1 || count > 100000) throw new Error(`${label}必须是 1 到 100000 之间的整数`)
  return count
}
async function saveSettings() {
  saving.value = true
  message.value = ''
  try {
    const payload = {
      port: Number(settings.value.configured_port),
      database_path: settings.value.database_path,
      health_status_url: settings.value.health_status_url || null,
      console_ui: settings.value.console_ui || 'modern',
      upstream_response_headers_timeout_seconds: timeoutSeconds(responseHeadersTimeoutSelection.value, responseHeadersTimeoutMinutes.value, '上游响应头超时'),
      upstream_stream_idle_timeout_seconds: timeoutSeconds(streamIdleTimeoutSelection.value, streamIdleTimeoutMinutes.value, 'SSE 流空闲超时'),
      ...(props.config.features?.provider_launch_command ? { show_provider_launch_command: settings.value.show_provider_launch_command } : {}),
      ...(props.config.features?.status_upload ? { show_status_upload: settings.value.show_status_upload } : {}),
      ...(props.config.features?.deepseek_compatibility ? { deepseek_compatibility_enabled: settings.value.deepseek_compatibility_enabled } : {}),
      ...(props.config.features?.reasoning_history_limit ? { reasoning_history_limit_enabled: settings.value.reasoning_history_limit_enabled, reasoning_history_limit_count: historyLimitCount(settings.value.reasoning_history_limit_count, 'reasoning 保留数量') } : {}),
      ...(props.config.features?.tool_history_limit ? { tool_history_limit_enabled: settings.value.tool_history_limit_enabled, tool_history_limit_count: historyLimitCount(settings.value.tool_history_limit_count, '工具调用保留数量') } : {}),
      ...(props.config.features?.full_request_logging ? { full_request_logging_enabled: settings.value.full_request_logging_enabled } : {})
    }
    settings.value = await controlFetch('/api/runtime-settings', jsonOptions('POST', payload))
    settings.value.health_status_url ||= ''
    setTimeoutEditor(responseHeadersTimeoutSelection, responseHeadersTimeoutMinutes, settings.value.upstream_response_headers_timeout_seconds)
    setTimeoutEditor(streamIdleTimeoutSelection, streamIdleTimeoutMinutes, settings.value.upstream_stream_idle_timeout_seconds)
    syncButtonVisibility()
    if (settings.value.console_ui !== activeConsoleUi) {
      const nextUrl = new URL(window.location.href)
      nextUrl.searchParams.delete('ui')
      if (nextUrl.toString() === window.location.href) window.location.reload()
      else window.location.href = nextUrl.toString()
      return
    }
    message.value = settings.value.restart_required ? '设置已保存，重启后使用新端口。' : '运行设置已保存。'
  } catch (error) {
    message.value = `保存失败：${error.message}`
  } finally {
    saving.value = false
  }
}
async function copyPath() { await navigator.clipboard.writeText(settings.value.data_directory || '') ; message.value = '本地数据目录已复制。' }
async function checkUpdate() { try { update.value = await controlFetch('/api/update/check', { method: 'POST' }); const hasUpdate = update.value.update_available ?? update.value.has_update ?? false; const newer = update.value.newer_available ?? false; const latest = update.value.latest_version || ''; if (hasUpdate) updateMessage.value = `发现新版本 ${latest}`; else if (newer) updateMessage.value = `发现新版本 ${latest}，当前平台请手动下载安装。`; else updateMessage.value = '当前已经是最新版本。' } catch (error) { updateMessage.value = `检查失败：${error.message}` } }
async function applyUpdate() { try { await controlFetch('/api/update/apply', { method: 'POST' }); updateMessage.value = '更新已开始，完成后将自动重启。' } catch (error) { updateMessage.value = `更新失败：${error.message}` } }
onMounted(loadSettings)
</script>
