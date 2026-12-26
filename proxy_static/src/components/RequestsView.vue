<template>
  <section id="requests-view" class="requests-view view-panel" aria-labelledby="requests-title">
    <div class="requests-heading">
      <div><h2 id="requests-title">请求记录</h2><p>{{ error || `${totalCount} 条记录 · 运行中 ${activeItems.length} 条 · 最多保留 7 天` }}
        <span v-if="summary && !error" class="cache-summary" :title="summary.title"> · 缓存命中率 <strong>{{ summary.rate }}</strong> · {{ summary.amount }}</span>
      </p></div>
      <div class="requests-heading-actions"><button v-if="config.features?.session_routing" ref="routeAnchor" class="icon-button" type="button" title="设置会话路由" aria-label="设置会话路由" @click="openSessionRoutes($event.currentTarget)"><UiIcon name="settings" /></button><button class="icon-button" type="button" title="刷新请求记录" aria-label="刷新请求记录" @click="loadRequests"><UiIcon name="refresh" /></button></div>
    </div>
    <div class="request-filters" aria-label="请求筛选">
      <label class="request-search"><UiIcon class="search-icon" name="search" /><input v-model="query" type="search" placeholder="搜索会话、模型或错误" autocomplete="off" @input="scheduleSearch" /></label>
      <TimeRangeSelect v-model="windowName" class="request-window-control" aria-label="时间范围" title="时间范围" :options="requestWindowOptions" :initial-range="customRange" @change="loadRequests" @apply="applyCustomRange" />
      <UiSelect v-model="statusFilter" aria-label="请求状态" :options="statusOptions" @change="loadRequests" />
      <UiSelect v-model="providerFilter" aria-label="供应商" :options="providerOptions" @change="loadRequests" />
      <UiSelect v-model="sourceFilter" aria-label="调用来源 Key" :title="sourceError" :options="sourceOptions" @change="loadRequests" />
    </div>
    <div class="request-table-shell">
      <div class="request-table-header" aria-hidden="true"><span class="request-column-status">状态</span><span class="request-column-time">开始 / 结束</span><span>会话</span><span>供应商</span><span>模型</span><span>映射模型</span><span>上游响应模型</span><span class="request-column-reasoning">推理强度</span><span class="request-column-duration">本次 / 累计</span><span class="request-column-token">{{ showCache ? 'Token / 缓存' : 'Token' }}</span><span class="request-column-result">阶段与结果</span><span class="request-column-stop">操作</span></div>
      <div class="request-list">
        <div v-for="(item, index) in combinedItems" :key="requestKey(item, index)" class="request-row" v-memo="[item, index, providerName(item.provider_id), isStopping(item)]" :class="[requestState(item), { retried: item.retry_count, waiting: item.phase === 'retrying' }]">
          <span class="request-state"><span class="request-state-dot" aria-hidden="true" /><span>{{ item.state === 'running' ? item.view.status : stateLabel(item) }}</span></span>
          <time class="request-time" :datetime="isoTime(item.started_at)" :title="formatTime(item.started_at)">{{ startTime(item.started_at) }}<small v-if="item.finished_at && item.duration_ms != null" :title="formatTime(item.finished_at)">{{ clock(item.finished_at) }}</small></time>
          <span class="request-session-cell" :title="item.session_tooltip || [item.session_display_name || item.session_name || '未知会话', item.session_label].filter(Boolean).join(' · ')">
            <strong class="request-session">{{ item.session_display_name || item.session_name || '未知会话' }}</strong>
            <small v-if="item.session_label" class="request-session-label">{{ item.session_label }}</small>
          </span>
          <span class="request-provider-cell"><strong>{{ providerName(item.provider_id || item.actual_provider_id) }}</strong><small v-if="item.requested_provider_id && item.requested_provider_id !== item.provider_id">请求 {{ providerName(item.requested_provider_id) }}</small></span>
          <span class="request-model" :class="{ mismatch: item.upstream_model_mismatch === true }"
            :data-route="modelRoute(item)"
            :title="[item.model, item.upstream_model, item.upstream_response_model].filter(Boolean).join(' → ')">{{ item.model || 'unknown' }}</span>
          <span class="request-upstream-model" :class="{ mapped: item.upstream_model }" :title="item.upstream_model ? `实际发送模型：${item.upstream_model}` : '未发生模型映射'">{{ item.upstream_model || '—' }}</span>
          <span class="request-response-model" :class="{ mismatch: item.upstream_model_mismatch === true }" :title="item.upstream_response_model ? `上游响应模型：${item.upstream_response_model}` : '上游未声明模型'"><span>{{ item.upstream_response_model || '—' }}</span><small v-if="item.upstream_model_mismatch === true">模型不一致</small></span>
          <span
            class="request-reasoning"
            :class="{ 'is-persistent': item.reasoning_mode === 'persistent' }"
            :title="item.reasoning_tooltip || item.reasoning_effort || '未指定推理强度'"
          >{{ reasoningLabel(item) }}</span>
          <span class="request-duration" :title="item.view.label === '—' && item.view.secondary ? '历史记录未保存本次耗时' : ''">{{ durationLabel(item) }}<small>{{ item.view.secondary }}</small></span>
          <span class="request-token" :tabindex="item.cache ? 0 : undefined"
            @mouseenter="item.cache && showTokenUsage($event.currentTarget, item)"
            @focus="item.cache && showTokenUsage($event.currentTarget, item)">
            {{ item.usage_source == null && !item.total_tokens ? '—' : formatTokenCount(item.total_tokens) }}
            <small v-if="showCache && (item.usage_source != null || item.total_tokens)" class="cache-rate" :data-tone="item.cache?.tone">缓存 {{ item.cache?.rate || '—' }}</small>
          </span>
          <button type="button" class="request-result" :data-stream="item.view.progress?.kind"
            :class="{ 'is-idle': item.view.progress?.idle }"
            :title="item.state === 'running' ? item.view.stageTitle : item.error_summary || (item.timeline_key ? '查看请求详情' : '')"
            :disabled="!item.timeline_key" aria-haspopup="dialog" @click="selectedRequest = item">
            <span v-if="item.state === 'running'" class="request-stage"><b>{{ item.view.stage }}</b><em>{{ item.view.attempt }}</em></span>
            <span v-else>{{ resultLabel(item) }}</span>
            <small v-if="item.view.progress" class="stream-traffic">
              <span>{{ item.view.progress.received }}</span>
              <span v-if="item.view.progress.idle">{{ item.view.progress.idle }}</span>
            </small>
            <small v-else>{{ item.state === 'running' ? item.view.previous : item.view.hint }}</small>
          </button>
          <button type="button" class="request-stop" :disabled="item.state !== 'running' || !item.timeline_key || isStopping(item)"
            aria-haspopup="dialog" :data-stop-key="item.state === 'running' ? item.timeline_key : null"
            :aria-label="'结束 ' + (item.session_display_name || item.session_name || '本次请求')"
            @click="endRequest(item, $event.currentTarget)">{{ isStopping(item) ? '结束中' : '结束' }}</button>
        </div>
      </div>
      <div v-if="!combinedItems.length" class="requests-empty">{{ loading ? '正在读取请求记录…' : (error || '当前筛选范围内没有请求记录') }}</div>
      <button v-if="nextCursor" class="usage-history-more" type="button" @click="loadMore">加载更早记录</button>
    </div>


    <RequestTimeline v-if="selectedRequest && active" :item="selectedRequest" @stopped="loadRequests" @close="selectedRequest = null" />
    <div v-if="routePopover" ref="routePopoverElement" class="session-route-popover" :style="routePopoverStyle">
      <div class="session-route-heading"><strong>设置会话路由</strong><button class="usage-history-close" type="button" aria-label="关闭会话路由设置" @click="routePopover = false"><UiIcon name="close" /></button></div>
      <label class="session-route-field"><span>会话</span><UiSelect v-model="selectedSession" aria-label="会话" :options="sessionOptions" /></label>
      <label class="session-route-field"><span>后续供应商</span><UiSelect v-model="selectedRoute" aria-label="后续供应商" :disabled="!selectedSession" :options="providerOptionsWithDefault" @change="saveSessionRoute" /></label>
      <p class="session-route-meta">只显示最近 7 天的 Codex 会话，活跃会话优先。</p>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
import TimeRangeSelect from './TimeRangeSelect.vue'
import UiSelect from './ui/UiSelect.vue'
import UiIcon from './ui/UiIcon.vue'
import RequestTimeline from './RequestTimeline.vue'
import { isStopping, stopRequest } from '../request-stop.js'
import { confirmRequestStop } from '../request-stop-confirm.js'
import { timing, clock, modelRoute } from '../request-timing.js'
import { cacheSummary, requestCache, showTokenUsage } from '../request-cache.js'
import { formatTokenCount } from '../token-format.js'
const props = defineProps({ active: { type: Boolean, default: true }, config: { type: Object, required: true }, navigationProviderId: { type: String, default: '' } })
const emit = defineEmits(['count'])
const activeItems = ref([])
const historyItems = ref([])
const providers = ref([])
const totalCount = ref(0)
const showCache = computed(() => props.config.service_id !== 'claude')
const cacheTotals = ref(null)
const summary = computed(() => showCache.value && cacheSummary(cacheTotals.value))
const nextCursor = ref(null)
const windowName = ref(localStorage.getItem('local-proxy-request-window') || '24h')
const customRange = ref(null)
const statusFilter = ref('all')
const providerFilter = ref('')
const sourceFilter = ref('')
const sources = ref([])
const sourceError = ref('')
let sourcesReadAt = 0
let sourcesLoading = false
const query = ref('')
const loading = ref(false)
const error = ref('')
const routePopover = ref(false)
const sessions = ref([])
const selectedSession = ref('')
const selectedRoute = ref('')
const routeAnchor = ref(null)
const routePopoverElement = ref(null)
const routePopoverStyle = ref({})
let timer
let searchTimer
let reloadAfterCurrent = false
const requestWindowOptions = [{ value: '1h', label: '近 1 小时' }, { value: '6h', label: '近 6 小时' }, { value: '24h', label: '近 24 小时' }, { value: '7d', label: '近 7 天' }]
const statusOptions = [
  { value: 'all', label: '全部状态' }, { value: 'running', label: '运行中' },
  { value: 'succeeded', label: '成功' }, { value: 'first_success', label: '一次成功' },
  { value: 'recovered', label: '重试后成功' }, { value: 'retried', label: '发生过重试' },
  { value: 'retrying', label: '正在重试' }, { value: 'slow', label: '累计超过 60 秒' },
  { value: 'failed', label: '最终失败' }, { value: 'cancelled', label: '已取消' }, { value: 'stopped', label: '手动结束' },
]
const selectedRequest = ref(null)
const now = ref(Date.now())
const completedRows = computed(() => historyItems.value.map(item => ({
  ...item, view: timing(item), cache: showCache.value && requestCache(item),
})))
const combinedItems = computed(() => [
  ...activeItems.value.map(item => ({ ...item, view: timing(item, now.value) })), ...completedRows.value,
])
let lastFilter = ''
let paged = false
const providerNames = computed(() => new Map(providers.value.map(provider => [provider.provider_id, provider.name])))
const providerOptions = computed(() => [{ value: '', label: '全部供应商' }, ...providers.value.map(provider => ({ value: provider.provider_id, label: provider.name }))])
const sourceOptions = computed(() => [
  { value: '', label: '全部调用来源' },
  { value: '__none__', label: '未标记来源' },
  ...sources.value.map(source => ({ value: source.id, label: `${source.name} · ${source.fingerprint}${source.enabled ? '' : '（已停用）'}` })),
  ...(sourceFilter.value && sourceFilter.value !== '__none__' && !sources.value.some(source => source.id === sourceFilter.value)
    ? [{ value: sourceFilter.value, label: '已移除的来源' }] : [])
])
async function loadSources() {
  if (sourcesLoading || Date.now() - sourcesReadAt < 60_000) return
  sourcesLoading = true
  sourcesReadAt = Date.now()
  try { const payload = await controlFetch('/api/client-sources'); sources.value = payload.items || []; sourceError.value = '' }
  catch { sourceError.value = '来源列表读取失败，稍后自动重试；请求记录仍可正常读取' }
  finally { sourcesLoading = false }
}
const providerOptionsWithDefault = computed(() => [{ value: '', label: '跟随全局路由' }, ...providers.value.map(provider => ({ value: provider.provider_id, label: provider.name }))])
const sessionOptions = computed(() => {
  const groups = new Map()
  for (const session of sessions.value) {
    const name = String(session.name || '未知会话').trim() || '未知会话'
    const group = groups.get(name.toLocaleLowerCase()) || []
    group.push(session)
    groups.set(name.toLocaleLowerCase(), group)
  }
  return [{ value: '', label: '请选择会话' }, ...sessions.value.map(session => {
    const name = String(session.name || '未知会话').trim() || '未知会话'
    const duplicateCount = groups.get(name.toLocaleLowerCase())?.length || 0
    const duplicateRank = duplicateCount > 1
      ? groups.get(name.toLocaleLowerCase()).findIndex(item => item.session_key === session.session_key) + 1
      : 0
    const duplicateSuffix = duplicateCount > 1 ? ` · 会话 ${duplicateRank}/${duplicateCount}` : ''
    const activePrefix = session.active ? '● ' : ''
    const updated = session.updated_at ? ` · ${formatTime(session.updated_at)}` : ''
    return { value: session.session_key, label: `${activePrefix}${name}${duplicateSuffix}${updated}` }
  })]
})
function providerName(id) { return providerNames.value.get(id) || id || '—' }
function requestKey(item, index) { return item.timeline_key || `${item.request_id || item.started_at || 0}-${item.provider_id || 'unknown'}-${index}` }
function requestState(item) { return item.state === 'running' ? 'running' : item.error_kind === 'manual_stop' ? 'stopped' : ['client_disconnected', 'session_superseded'].includes(item.error_kind) ? 'cancelled' : item.succeeded === true ? 'succeeded' : 'failed' }
function stateLabel(item) { return ({ running: '运行中', succeeded: '成功', cancelled: '取消', stopped: '手动结束', failed: '失败' })[requestState(item)] }
function runningResultLabel(item) { if (item.outcome === 'retrying' || item.phase === 'retrying') return `第 ${Number(item.retry_count || 0) + 1} 次尝试`; return ({ connecting: '连接上游', waiting_first_chunk: '等待首包', receiving: '接收中' })[item.phase] || (item.outcome === 'receiving' ? '接收中' : '处理中') }
function retryErrorLabel(item) { return ({ connection_timeout: '等待上游响应超时', stream_idle_timeout: '上游长时间无数据' })[item.error_kind] || '' }
function timestamp(value) { const number = Number(value || 0); return number < 10_000_000_000 ? number * 1000 : number }
function isoTime(value) { try { return new Date(timestamp(value)).toISOString() } catch { return '' } }
function startTime(value) {
  return new Date(timestamp(value)).toDateString() === new Date().toDateString() ? clock(value) : formatTime(value)
}
function formatTime(value) { return value ? new Date(timestamp(value)).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '—' }
function reasoningLabel(item) {
  if (item.reasoning_mode === 'persistent') return '持续 ∞'
  const raw = item.reasoning_effort_update || item.reasoning_effort
  if (!raw) return '—'
  const labels = { none: '关闭', minimal: '极低', low: '低', medium: '中', high: '高', xhigh: '超高', max: '最大' }
  const key = raw.toLowerCase()
  return Object.hasOwn(labels, key) ? labels[key] : raw.slice(0, 40)
}
function durationLabel(item) { return item.view.label }
function resultLabel(item) {
  if (requestState(item) === 'running') return runningResultLabel(item)
  if (item.succeeded) return item.status_code ? `HTTP ${item.status_code}` : '已完成'
  const cancelledLabel = { manual_stop: '用户主动结束', client_disconnected: '客户端断开', session_superseded: '同会话新请求接管' }[item.error_kind]
  if (cancelledLabel) return cancelledLabel
  return item.failure_label || item.error_summary || retryErrorLabel(item) || item.error_kind || (item.status_code ? `HTTP ${item.status_code}` : '失败')
}
async function endRequest(item, button) {
  if (!await confirmRequestStop(button, item)) return
  const current = activeItems.value.find(row => row.timeline_key === item.timeline_key)
  if (!current) return
  try {
    await stopRequest(current)
    await loadRequests()
  } catch (requestError) { error.value = '结束请求失败，' + requestError.message }
}
function scheduleSearch() { window.clearTimeout(searchTimer); searchTimer = window.setTimeout(loadRequests, 250) }
function requestParams(includeCursor = false) {
  const params = new URLSearchParams({ window: windowName.value, status: statusFilter.value })
  if (windowName.value === 'custom' && customRange.value) {
    params.set('start_at', String(customRange.value.startAt))
    params.set('end_at', String(customRange.value.endAt))
  }
  if (includeCursor && nextCursor.value) params.set('cursor', nextCursor.value)
  if (providerFilter.value) params.set('provider_id', providerFilter.value)
  if (sourceFilter.value) params.set('source_id', sourceFilter.value)
  if (query.value.trim()) params.set('query', query.value.trim())
  return params
}
async function loadRequests() {
  if (props.active === false || document.hidden) return
  if (loading.value) { reloadAfterCurrent = true; return }
  if (windowName.value === 'custom' && !customRange.value) return
  void loadSources()
  loading.value = true; error.value = ''; localStorage.setItem('local-proxy-request-window', windowName.value)
  try {
    const params = requestParams()
    const [payload, status] = await Promise.all([controlFetch(`/api/requests?${params}`), controlFetch('/api/status')])
    if (params.toString() !== requestParams().toString()) { reloadAfterCurrent = true; return }
    activeItems.value = payload.active || []
    if (lastFilter !== params.toString()) paged = false
    lastFilter = params.toString()
    const incoming = payload.items || []
    if (paged && payload.next_cursor) {
      const ids = new Set(incoming.map(requestKey))
      incoming.push(...historyItems.value.filter((item, index) => !ids.has(requestKey(item, index))))
      incoming.length = Math.min(incoming.length, Math.max(0, payload.total_count - activeItems.value.length))
    } else {
      paged = false
      nextCursor.value = payload.next_cursor || null
    }
    if (JSON.stringify(historyItems.value) !== JSON.stringify(incoming)) historyItems.value = incoming
    totalCount.value = Number(payload.total_count || 0)
    cacheTotals.value = payload.cache_summary || null
    providers.value = status.providers || []
    emit('count', Number(status.active_requests || 0))
  } catch (requestError) { error.value = requestError.message } finally {
    loading.value = false
    if (reloadAfterCurrent) { reloadAfterCurrent = false; void loadRequests() }
  }
}
async function loadMore() {
  if (!nextCursor.value) return
  const params = requestParams(true).toString()
  try {
    const payload = await controlFetch(`/api/requests?${params}`)
    if (params !== requestParams(true).toString()) return
    paged = true
    historyItems.value.push(...(payload.items || []))
    nextCursor.value = payload.next_cursor || null
  } catch (requestError) { error.value = requestError.message }
}
function applyCustomRange(range) { customRange.value = range; windowName.value = 'custom'; loadRequests() }
function positionRoutePopover() {
  const anchor = routeAnchor.value
  const popover = routePopoverElement.value
  if (!anchor || !popover) return
  const margin = 12
  const anchorRect = anchor.getBoundingClientRect()
  const popoverRect = popover.getBoundingClientRect()
  const left = Math.min(window.innerWidth - popoverRect.width - margin, Math.max(margin, anchorRect.right - popoverRect.width))
  const below = anchorRect.bottom + 8
  const above = anchorRect.top - popoverRect.height - 8
  const top = below + popoverRect.height <= window.innerHeight - margin ? below : Math.max(margin, above)
  routePopoverStyle.value = { left: `${Math.round(left)}px`, top: `${Math.round(top)}px` }
}
async function openSessionRoutes(anchor) {
  routeAnchor.value = anchor || routeAnchor.value
  routePopover.value = true
  await nextTick()
  positionRoutePopover()
  try { const payload = await controlFetch('/api/sessions'); sessions.value = Array.isArray(payload) ? payload : (payload.items || payload.sessions || []); await nextTick(); positionRoutePopover() } catch (requestError) { error.value = requestError.message }
}
async function saveSessionRoute() { if (!selectedSession.value) return; await controlFetch(`/api/session-routes/${encodeURIComponent(selectedSession.value)}`, jsonOptions('POST', { provider_id: selectedRoute.value || null })) }
watch(() => props.navigationProviderId, (providerId) => {
  if (!providerId) return
  providerFilter.value = providerId
  sourceFilter.value = ''
  query.value = ''
  statusFilter.value = 'all'
  loadRequests()
})
watch(() => props.active, active => { if (active) void loadRequests(); else selectedRequest.value = null })
onMounted(() => { document.addEventListener('visibilitychange', loadRequests); loadRequests(); let tick = 0; timer = window.setInterval(() => {
  if (!props.active || document.hidden) return
  now.value = Date.now()
  if ((activeItems.value.length || ++tick % 5 === 0) && !loading.value) void loadRequests()
}, 1000); window.addEventListener('resize', positionRoutePopover) })
onBeforeUnmount(() => { document.removeEventListener('visibilitychange', loadRequests); window.clearInterval(timer); window.clearTimeout(searchTimer); window.removeEventListener('resize', positionRoutePopover) })
</script>
