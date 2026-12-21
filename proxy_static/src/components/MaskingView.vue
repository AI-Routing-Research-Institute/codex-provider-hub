<template>
  <section id="masking-view" class="masking-page masking-report-page" :class="{ 'mr-records-page': recordsOpen }" aria-labelledby="masking-title">
    <div class="mr-shell">
      <header class="mp-heading mr-topbar">
        <div class="mr-heading"><span class="mr-mark" aria-hidden="true"><UiIcon name="shield" :size="21" /></span><div><h2 id="masking-title">{{ recordsOpen ? '识别记录' : '脱敏报告' }}</h2><p v-if="!recordsOpen">查看敏感信息识别与替换结果</p></div></div>
        <div class="mp-actions mr-actions">
          <button v-if="recordsOpen" type="button" class="mr-action" @click="showOverview">返回概览</button>
          <span v-if="!recordsOpen" class="mp-status mr-live" :class="{ enabled: settings.enabled }">{{ settings.enabled ? '脱敏已开启' : '脱敏已关闭' }}</span>
          <label v-if="!recordsOpen" class="mp-switch-label mr-toggle"><span>启用脱敏</span><input type="checkbox" role="switch" :checked="settings.enabled" :disabled="saving || !ready" @change="toggle($event.target.checked)" /><i aria-hidden="true" /></label>
          <label v-if="!recordsOpen" class="mp-switch-label mr-toggle mr-retention-toggle" title="命中原值仅保存在本机内存 24 小时，重启或关闭开关即清空"><span>保留原值<small>24 小时</small></span><input type="checkbox" role="switch" :checked="settings.retain_originals" :disabled="saving || !ready" @change="saveSettings({ retain_originals: $event.target.checked })" /><i aria-hidden="true" /></label>
          <select v-model="period" class="mr-period" aria-label="报告时间范围" @change="resetAndLoad"><option value="24h">最近 24 小时</option><option value="7d">最近 7 天</option></select>
          <button type="button" class="mr-button icon-button" aria-label="刷新脱敏报告" title="刷新脱敏报告" :disabled="loading" @click="load()"><UiIcon name="refresh" /></button>
        </div>
      </header>

      <div v-if="error" class="mp-error" role="alert">{{ error }}<button type="button" class="secondary-button" @click="load()">重新读取</button></div>
      <div v-if="settings.storage_warning" class="mp-notice warning" role="status"><UiIcon name="info" :size="16" /><p>脱敏报告写入异常，部分记录可能缺失。请求仍会继续发送，请检查本地磁盘。</p></div>

      <template v-if="!recordsOpen">
        <div class="mp-summary mr-stats" :aria-busy="loading">
          <button type="button" v-for="(metric, index) in metrics" @click="showRecords(metric.id === 'checked' ? 'all' : metric.id)" :key="metric.id" :class="['mr-stat', metric.id, { warn: metric.id === 'warning', fail: metric.id === 'failed' }]">
            <div class="mr-stat-top"><span>{{ metric.label }}</span><span class="mr-stat-symbol"><UiIcon :name="index === 0 ? 'search' : index === 1 ? 'shield' : index === 2 ? 'warning' : 'info'" :size="15" /></span></div>
            <strong class="mr-stat-number">{{ ready ? number(summary[metric.id]) : '—' }}</strong><small>{{ metric.note }}</small>
          </button>
        </div>

        <aside class="mp-notice mr-notice" role="note"><UiIcon name="info" :size="16" /><p>脱敏失败时仍会发送请求，并在对应记录中提示原因。</p></aside>
        <section class="mr-panel mr-distribution">
          <header class="mp-toolbar mr-panel-head">
            <h3>命中类型分布</h3>
            <button ref="recordsButton" type="button" class="mr-action" @click="showRecords('all')">查看记录 <UiIcon name="arrowRight" /></button>
          </header>
            <div class="mp-types mr-type-list" aria-label="命中类型统计">
              <div v-for="type in typeStats" :key="type.id" class="mp-type mr-type-row"><span class="mr-type-name">{{ type.label }}</span><div class="mp-track mr-track"><i :style="{ width: `${100 * type.count / maxType}%` }"></i></div><b class="mr-type-count" :title="type.requests == null ? '命中次数' : '命中次数，涉及 ' + number(type.requests) + ' 个请求'">{{ number(type.count) }}</b></div>
              <span v-if="!typeStats.length" class="mp-muted mr-empty">{{ settings.enabled ? '等待检查新请求' : '开启后，新请求的处理记录将显示在这里' }}</span>
            </div>
        </section>
        <div v-if="latestIssue" class="mr-last-issue">
          <strong>最近{{ latestIssue.state === 'failed' ? '异常' : '提醒' }}</strong>
          <time>{{ recordTime(latestIssue.at) }}</time>
          <span>{{ latestIssue.warning }}</span>
          <button type="button" class="mp-text-button mr-link" @click="showRecords(latestIssue.state)">查看记录</button>
        </div>
      </template>

      <div v-else class="mr-records-workspace">
        <section class="mp-registry mr-panel" aria-labelledby="mp-records-title">
          <header class="mp-toolbar mr-panel-head"><h3 id="mp-records-title">请求列表</h3><div class="mr-record-filters"><div class="mp-tabs mr-tabs" role="group" aria-label="处理状态筛选"><button v-for="option in filters" :key="option.id" class="mr-tab" type="button" :aria-pressed="filter === option.id" @click="filter = option.id; resetAndLoad()">{{ option.label }}</button></div><select v-model="kindFilter" class="mr-period mr-kind-filter" aria-label="脱敏类型筛选" @change="resetAndLoad"><option value="all">全部类型</option><option v-for="option in typeOptions" :key="option.id" :value="option.id">{{ option.label }}</option></select></div></header>
          <div ref="recordList" class="mp-records mr-table-wrap">
            <table class="mr-record-table"><thead><tr><th>时间</th><th>会话 / 供应商</th><th>状态</th><th>命中</th><th>耗时</th></tr></thead><tbody>
              <tr v-for="item in items" :key="item.id" class="mp-record" :class="{ selected: selected?.id === item.id }" :aria-selected="selected?.id === item.id" tabindex="0" @click="selectedId = item.id" @keydown.enter.prevent="selectedId = item.id" @keydown.space.prevent="selectedId = item.id"><td class="mp-record-time">{{ recordTime(item.at) }}</td><td class="mp-record-origin"><strong :title="item.session_name || item.client">{{ item.session_name || item.client }}</strong><small>{{ item.provider }}</small></td><td><span class="mp-badge mr-pill" :class="item.state">{{ stateLabel(item.state) }}</span></td><td class="mp-record-count">{{ hitLabel(item) }}</td><td class="mr-num">{{ item.duration_ms ?? '—' }} ms</td></tr>
            </tbody></table>
            <p v-if="!items.length" class="mp-empty mr-empty" role="status">{{ loading ? '正在读取处理记录…' : '此范围暂无处理记录' }}</p>
          </div>
          <div class="mp-list-footer mr-footer"><span>已显示 {{ items.length }} 条 · 最多保留 7 天 / 5,000 条</span><button v-if="cursor" type="button" class="mp-text-button mr-link" :disabled="loading" @click="load(true)">加载更多</button></div>
        </section>

        <aside class="mp-detail mr-panel mr-detail" aria-labelledby="mp-detail-title">
          <header class="mp-detail-heading mr-panel-head"><div><h3 id="mp-detail-title">请求详情</h3><small v-if="selected">请求 #{{ selected.request_id }} · {{ selected.session_name || selected.client }}</small></div><span v-if="selected" class="mp-badge mr-pill" :class="selected.state">{{ stateLabel(selected.state) }}</span>
          </header>
          <div v-if="selected" :key="selected.id" class="mp-detail-body mr-detail-content">
            <div class="mr-detail-meta"><span>客户端 <strong>{{ selected.client }}</strong></span><span>供应商 <strong>{{ selected.provider }}</strong></span><span>处理 <strong>{{ selected.duration_ms ?? '—' }} ms</strong></span></div>
            <p v-if="selected.state === 'clean'">本次检查未命中，按原文发送。</p>
            <div v-if="selected.state === 'warning' || selected.state === 'failed'" class="mp-detail-warning" :class="selected.state" role="status">
              <strong>{{ selected.state === 'failed' ? '检查未完成' : selected.warning?.startsWith('回复') ? '回复还原提醒' : '已跳过检查' }}</strong>
              <span>{{ selected.warning }}</span>
            </div>
            <template v-if="hits(selected)">
              <section v-if="previewGroups.length">
                <div class="mr-detail-label"><span>本地识别内容</span><span>{{ kindFilter === 'all' ? '默认隐藏' : `仅显示${ruleLabel(kindFilter)}` }}</span></div>
                <div class="mr-code"><OriginalPreview v-for="group in previewGroups" :key="group.token" :group="group" :record="selected" /></div>
              </section>
              <section v-if="previewGroups.length">
                <div class="mr-detail-label"><span>发送给供应商的内容</span><span>替换后的标记</span></div>
                <div class="mr-code"><div v-for="group in previewGroups" :key="group.token">{{ group.label }} <code>{{ group.token }}</code></div></div>
              </section>
              <div v-if="previewGroups.length < uniqueFindings.length || displayHits > detailFindings.length" class="mr-preview-note">
                展示 {{ previewGroups.length }} 个标记，{{ kindFilter === 'all' ? '报告最多保留前 20 处命中。' : `${ruleLabel(kindFilter)} 共命中 ${number(displayHits)} 处。` }}
                <button v-if="previewGroups.length < uniqueFindings.length" type="button" class="mr-link mp-text-button" @click="expandedId = selected.id">展开本条全部标记</button>
              </div>
              <div><div class="mr-detail-label">命中信息</div>
                <div class="mr-findings"><span v-for="(count, kind) in displayCounts" :key="kind" class="mr-finding">{{ ruleLabel(kind) }} × {{ count }}</span><span class="mr-finding">共 {{ number(displayHits) }} 处</span></div>
              </div>
            </template>
            <div class="mp-detail-note mr-footer"><span>报告仅存替换信息，原始正文不保存</span><button type="button" class="mr-link mp-text-button" @click="copyRequestId">{{ copiedId === selected.id ? '已复制' : '复制请求 ID' }}</button></div>
          </div>
          <p v-else class="mp-empty" role="status">{{ loading ? '正在读取详情…' : '暂无记录可显示' }}</p>
        </aside>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
import OriginalPreview from './OriginalPreview.vue'
import UiIcon from './ui/UiIcon.vue'
import '../masking.css'

const settings = ref({ enabled: false, rules: {} })
const summary = ref({})
const types = ref({})
const typeRequests = ref({})
const items = ref([])
const period = ref('24h')
const filter = ref('all')
const cursor = ref(null)
const selectedId = ref('')
const kindFilter = ref('all')
const loading = ref(false)
const saving = ref(false)
const ready = ref(false)
const error = ref('')
const browsingHistory = ref(false)
const recordsOpen = ref(false)
const selected = computed(() => {
  if (!recordsOpen.value) return null
  return items.value.find(item => item.id === selectedId.value) || items.value[0] || null
})
const filters = [{ id: 'all', label: '全部' }, { id: 'masked', label: '已脱敏' }, { id: 'warning', label: '提醒' }, { id: 'failed', label: '异常' }]
const metrics = [
  { id: 'checked', label: '检查请求', note: '当前时间范围内的处理记录' },
  { id: 'masked', label: '已脱敏请求', note: '检测到内容并完成替换' },
  { id: 'warning', label: '处理提醒', note: '跳过检查或回复还原提醒' },
  { id: 'failed', label: '脱敏异常', note: '检查失败后按原文发送' },
]
const typeStats = computed(() => Object.entries(types.value).map(([id, count]) => ({ id, count, requests: typeRequests.value[id], label: ruleLabel(id) })).sort((a, b) => b.count - a.count))
const typeOptions = computed(() => Object.entries(settings.value.rules || {}).map(([id, label]) => ({ id, label })))
const displayCounts = computed(() => {
  const counts = selected.value?.counts || {}
  return kindFilter.value === 'all' ? counts : Object.hasOwn(counts, kindFilter.value) ? { [kindFilter.value]: counts[kindFilter.value] } : {}
})
const displayHits = computed(() => Object.values(displayCounts.value).reduce((sum, count) => sum + count, 0))
const latestIssue = ref(null)
const recordList = ref(null)
const recordsButton = ref(null)
function showRecords(state) {
  recordsOpen.value = true
  filter.value = state
  return resetAndLoad()
}
function showOverview() {
  recordsOpen.value = false
  filter.value = 'all'
  resetAndLoad()
  nextTick(() => recordsButton.value?.focus())
}
const expandedId = ref('')
const copiedId = ref('')
const detailFindings = computed(() => {
  const findings = selected.value?.findings || []
  return kindFilter.value === 'all' ? findings : findings.filter(finding => finding.kind === kindFilter.value)
})
const uniqueFindings = computed(() => {
  const groups = new Map()
  for (const finding of detailFindings.value) {
    if (!groups.has(finding.placeholder)) groups.set(finding.placeholder, { label: finding.label, token: finding.placeholder, count: 0 })
    groups.get(finding.placeholder).count++
  }
  return [...groups.values()]
})
const previewGroups = computed(() => selected.value?.id === expandedId.value ? uniqueFindings.value : uniqueFindings.value.slice(0, 3))
function hitLabel(item) {
  const kinds = Object.entries(item.counts || {}).sort((a, b) => b[1] - a[1])
  if (!kinds.length) return item.state === 'clean' ? '0 处' : '—'
  const [kind, count] = kinds[0]
  return ruleLabel(kind) + ' × ' + count + (kinds.length > 1 ? ' 等' : '')
}
async function copyRequestId() {
  const item = selected.value
  if (!item) return
  try {
    await navigator.clipboard.writeText(String(item.request_id))
    copiedId.value = item.id
  } catch {
    window.prompt('复制请求 ID', String(item.request_id))
  }
}
const maxType = computed(() => Math.max(1, ...typeStats.value.map(item => item.count)))
const ruleLabel = kind => settings.value.rules?.[kind] || kind
const stateLabel = state => ({ masked: '已脱敏', warning: '处理提醒', failed: '处理异常', clean: '未命中' })[state] || state
const number = value => Math.max(0, Number(value) || 0).toLocaleString('zh-CN')
const hits = item => Object.values(item.counts || {}).reduce((sum, count) => sum + count, 0)
function recordTime(value) {
  const date = new Date(value * 1000)
  const time = date.toLocaleTimeString('zh-CN', { hour12: false })
  return period.value === '7d' ? date.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) + ' ' + time : time
}
let generation = 0
let timer
let disposed = false
async function load(more = false) {
  if (disposed) return
  const sequence = ++generation
  loading.value = true
  try {
    const query = new URLSearchParams({ window: period.value, state: filter.value, kind: kindFilter.value })
    if (more && cursor.value) query.set('before', cursor.value)
    const payload = await controlFetch(`/api/masking/report?${query}`)
    if (sequence !== generation) return
    if (!saving.value) settings.value = payload.settings
    latestIssue.value = payload.latest_issue || null
    summary.value = payload.summary
    typeRequests.value = payload.type_requests || {}
    types.value = payload.types
    const merged = more ? [...items.value, ...payload.items] : payload.items
    browsingHistory.value = more
    items.value = Array.from(new Map(merged.map(item => [item.id, item])).values())
    cursor.value = payload.next_cursor
    if (!items.value.some(item => item.id === selectedId.value)) selectedId.value = ''
    ready.value = true
    error.value = ''
  } catch (reason) { if (sequence === generation) error.value = `读取脱敏报告失败：${reason.message}` }
  finally { if (sequence === generation) loading.value = false }
}
function resetAndLoad() {
  selectedId.value = ''
  expandedId.value = ''
  cursor.value = null
  items.value = []
  latestIssue.value = null
  browsingHistory.value = false
  if (recordList.value) recordList.value.scrollTop = 0
  return load()
}
function toggle(enabled) { return saveSettings({ enabled }) }
async function saveSettings(update) {
  if (saving.value || !ready.value) return
  saving.value = true
  generation++
  loading.value = false
  let saveError = ''
  try { settings.value = await controlFetch('/api/masking/settings', jsonOptions('PUT', update)); error.value = '' }
  catch (reason) { saveError = `保存脱敏设置失败：${reason.message}` }
  finally { saving.value = false; await load(); if (saveError && !disposed) error.value = saveError }
}
onMounted(() => { load(); timer = window.setInterval(() => { if (document.visibilityState === 'visible' && !loading.value && !saving.value && !browsingHistory.value && !selectedId.value && !recordList.value?.scrollTop) load() }, 15000) })
onBeforeUnmount(() => { disposed = true; generation++; window.clearInterval(timer) })
</script>
