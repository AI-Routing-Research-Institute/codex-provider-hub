<template>
  <section class="studio-page studio-mask" aria-labelledby="masking-title">
    <div class="title">
      <div class="page-heading">
        <h1 id="masking-title">脱敏报告</h1>
        <button type="button" class="iconbtn" title="刷新脱敏报告" aria-label="刷新脱敏报告" :disabled="loading || saving" @click="resetAndLoad"><StudioIcon name="rotate" /></button>
      </div>
      <div class="tools">
        <StudioSelect v-model="period" label="报告时间范围" :options="periods" period @change="resetAndLoad" />
        <span class="rule"></span>
        <label class="toggle-label" data-toggle="mask">启用脱敏
          <input type="checkbox" class="switch" role="switch" :checked="settings.enabled" :disabled="saving || !ready" @change="toggle($event.target.checked)" />
        </label>
        <label class="toggle-label" data-toggle="retain" title="命中原值仅在本机内存中保留 24 小时，重启或关闭保留开关即清空">
          保留原值 24 小时
          <input type="checkbox" class="switch" role="switch" :checked="settings.retain_originals" :disabled="saving || !ready" @change="saveSettings({ retain_originals: $event.target.checked })" />
        </label>
      </div>
    </div>
    <div class="pair mask-nav">
      <div class="tabs" role="group" aria-label="脱敏视图">
        <button type="button" class="tab" :class="{active: !recordsOpen}" :aria-pressed="!recordsOpen" @click="recordsOpen && showOverview()">概览</button>
        <button type="button" class="tab" :class="{active: recordsOpen}" :aria-pressed="recordsOpen" @click="!recordsOpen && showRecords('all')">识别记录</button>
      </div>
      <StudioSelect v-if="recordsOpen" v-model="kindFilter" label="脱敏类型筛选" :options="kinds" @change="resetAndLoad" />
      <span v-else class="page-description">识别记录中可按类型筛选</span>
    </div>
    <div v-if="error" class="tip warn" role="alert">{{ error }}<button type="button" class="link" :disabled="loading || saving" @click="retryReport">重新读取</button></div>
    <div v-if="settings.storage_warning" class="tip warn" role="status"><StudioIcon name="alert" />脱敏报告写入异常，部分记录可能缺失，请检查本地磁盘。</div>
    <div v-if="ready && !settings.enabled" class="tip warn"><StudioIcon name="info" />已暂停检查新请求，历史记录仍可查看。</div>
    <template v-if="!recordsOpen">
      <div class="panel stats overview four mask-stats" :aria-busy="loading">
        <div v-for="metric in metrics" :key="metric.id">
          <button type="button" :title="metric.note" @click="showRecords(metric.id === 'checked' ? 'all' : metric.id)">
            <span>{{ metric.label }}</span>
            <b :class="tones[metric.id]">{{ ready ? number(summary[metric.id]) : '—' }}</b>
          </button>
        </div>
      </div>
      <div class="split cols-mask">
        <div class="panel pad types">
          <div class="pair minihead">
            <h2>命中类型分布</h2>
            <button ref="recordsButton" class="link" @click="showRecords('all')">查看记录<StudioIcon name="arrow" /></button>
          </div>
          <div class="type-total"><strong>{{ ready ? number(totalHits) : '—' }}</strong>处命中<span>共 {{ typeStats.length }} 种类型</span></div>
          <button v-for="(type, i) in typeStats" :key="type.id" type="button" class="type-line"
            :title="type.label + ' · ' + number(type.requests) + ' 个请求'" @click="showRecords('all', type.id)">
            <span><StudioIcon :name="kindIcons[type.id] || 'shield'" />{{ type.label }}</span>
            <span class="meter"><i :style="{ '--amount': percent(type.count), '--tint': colors[i % colors.length] }"></i></span>
            <b>{{ number(type.count) }}</b><small>{{ percent(type.count) }}</small>
            <span class="next"><StudioIcon name="right" /></span>
          </button>
          <div v-if="!typeStats.length" class="empty">{{ !ready && loading ? '正在读取报告…' : settings.enabled ? '所选时段内没有命中' : '启用脱敏后，这里将显示新请求的命中类型' }}</div>
        </div>
        <div class="panel pad alerts">
          <div class="pair minihead"><h2>最近提醒与异常</h2></div>
          <button v-for="issue in issues" :key="issue.state" type="button" class="issue" @click="showRecords(issue.state, 'all', issue.id)">
            <span class="tagstate" :class="tones[issue.state]">{{ shortState(issue.state) }}</span>
            <span><b>{{ issue.warning || stateLabel(issue.state) }}</b><small>{{ recordTime(issue.at) }}<template v-if="issue.session_name || issue.request_id"> · {{ issue.session_name || '#' + issue.request_id }}</template></small></span>
            <span class="next"><StudioIcon name="right" /></span>
          </button>
          <div v-if="!issues.length" class="empty">{{ loading ? '正在读取…' : '所选时段内没有提醒或异常' }}</div>
          <div class="tip warn"><StudioIcon name="alert" /><span>脱敏失败时仍会发送原文，详情中会显示原因。</span></div>
        </div>
      </div>
    </template>
    <div v-else class="split mask-split">
      <div class="panel" :aria-busy="loading">
        <div class="bar">
          <div class="tabs" role="group" aria-label="处理状态筛选">
            <button v-for="option in filters" :key="option.id" type="button" class="tab" :aria-pressed="filter === option.id"
              :class="{active:filter === option.id}" @click="filter = option.id; resetAndLoad()">{{ option.label }}</button>
          </div>
        </div>
        <div class="mask-row labelrow"><span>时间</span><span>会话 / 供应商</span><span>状态</span><span class="mcount">命中</span><span class="mdur">耗时</span></div>
        <button v-for="item in visibleRecords" :key="item.id" type="button" class="mask-row" :aria-pressed="item.id === selected?.id"
          :class="{chosen:item.id === selected?.id}" @click="selectRecord(item.id)">
          <span class="mtime" :title="recordTime(item.at)">{{ recordTime(item.at).split(' ').at(-1) }}</span>
          <span class="twice ell"><span class="ell" :title="recordName(item)">{{ recordName(item) }}</span><small>{{ item.provider || '—' }}</small></span>
          <span class="tagstate" :class="tones[item.state]">{{ shortState(item.state) }}</span>
          <span class="mcount" :title="hitLabel(item)">{{ number(visibleHits(item)) }} 处</span>
          <span class="mdur">{{ item.duration_ms ?? '—' }} ms</span>
        </button>
        <div v-if="!visibleRecords.length" class="empty" role="status">
          {{ loading ? '正在读取记录…' : '没有符合条件的记录' }}
          <button v-if="!loading && (filter !== 'all' || kindFilter !== 'all')" type="button" class="link" @click="showRecords('all')">清空筛选</button>
        </div>
        <div class="foot pair">
          <span>{{ filteredCount == null ? '已加载 ' + number(items.length) : '共 ' + number(filteredCount) }} 条记录</span>
          <div class="pager">
            <button class="iconbtn" aria-label="上一页" :disabled="loading || saving || !page" @click="movePage(-1)"><StudioIcon name="back" /></button>
            <b aria-live="polite">{{ loading ? '读取中…' : pageCount == null ? '第 ' + (page + 1) + ' 页' : (page + 1) + ' / ' + pageCount }}</b>
            <button class="iconbtn" aria-label="下一页" :disabled="loading || saving || (!cursor && (page + 1) * pageSize >= items.length)" @click="movePage(1)"><StudioIcon name="arrow" /></button>
          </div>
        </div>
      </div>
      <aside ref="details" class="panel pad mask-focus">
        <div class="pair minihead"><h2>请求详情</h2><span v-if="selected" class="tagstate" :class="tones[selected.state]">{{ shortState(selected.state) }}</span></div>
        <template v-if="selected">
          <div class="context-name">
            <button type="button" class="mask-request" title="复制请求 ID" @click="copyRequestId">
              #{{ selected.request_id }} · {{ recordName(selected) }}<StudioIcon :name="copiedId === selected.id ? 'check' : 'copy'" />
            </button>
            <small>{{ recordTime(selected.at) }}　{{ selected.provider || '—' }}　{{ selected.duration_ms ?? '—' }} ms</small>
          </div>
          <div v-if="selected.warning" class="tip warn"><StudioIcon name="alert" /><span>{{ selected.warning }}</span></div>
          <div v-if="selected.memory_warning" class="tip warn"><StudioIcon name="alert" /><span>本地记忆读写受限，脱敏照常执行。重启后可能需要重新识别。</span></div>
          <template v-if="displayHits">
            <div class="block-title">本地识别内容<span>共 {{ number(displayHits) }} 处</span></div>
            <OriginalPreview v-for="group in previewGroups" :key="selected.id + group.token" :record="selected" :group="group" />
            <div v-if="!previewGroups.length" class="helper">此项未包含在报告保留的前 20 处命中内。</div>
            <template v-if="previewGroups.length">
              <div class="block-title">发送给供应商的内容</div>
              <div v-for="group in previewGroups" :key="group.token" class="masked-row"><small>{{ group.label }}{{ group.count > 1 ? ' × ' + group.count : '' }}</small><code>{{ group.token }}</code></div>
              <button v-if="uniqueFindings.length > previewGroups.length" type="button" class="link" @click="expandedId = selected.id">展开全部标记</button>
            </template>
            <div class="helper">
              <template v-if="kindFilter !== 'all'">仅显示「{{ ruleLabel(kindFilter) }}」 · </template>
              {{ settings.retain_originals ? '默认隐藏原值，切换记录后自动隐藏' : '当前不保留新请求的原值' }}
              <template v-if="detailFindings.length < displayHits && previewGroups.length"> · 报告最多保留前 20 处命中</template>
            </div>
          </template>
          <div v-else-if="!selected.warning" class="tip"><StudioIcon name="info" />未命中敏感内容，已按原文发送。</div>
        </template>
        <div v-else class="empty" role="status">{{ loading ? '正在读取详情…' : '暂无记录可显示' }}</div>
      </aside>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
import OriginalPreview from './OriginalPreview.vue'
import StudioIcon from './StudioIcon.vue'
import StudioSelect from './StudioSelect.vue'

const settings = ref({ enabled: false, rules: {} })
const summary = ref({})
const types = ref({})
const typeRequests = ref({})
const items = ref([])
const period = ref('24h')
const filter = ref('all')
const cursor = ref(null)
const cursorId = ref(null)
const selectedId = ref('')
const kindFilter = ref('all')
const loading = ref(false)
const saving = ref(false)
const ready = ref(false)
const error = ref('')
const browsingHistory = ref(false)
const recordsOpen = ref(false)
const issues = ref([])
const details = ref(null)
const page = ref(0)
const pageSize = 6
const filteredCount = ref(null)
const pageCount = computed(() => filteredCount.value == null ? null : Math.max(1, Math.ceil(filteredCount.value / pageSize)))
// Older services only expose totals by state and by type, not their intersection.
function reportCount(payload) {
  if (payload.filtered_count != null) return payload.filtered_count
  if (kindFilter.value === 'all') return payload.summary?.[filter.value === 'all' ? 'checked' : filter.value]
  if (filter.value === 'all') return payload.type_requests?.[kindFilter.value]
  return null
}
const visibleRecords = computed(() => items.value.slice(page.value * pageSize, (page.value + 1) * pageSize))
const selected = computed(() => {
  if (!recordsOpen.value) return null
  const rows = visibleRecords.value
  return rows.find(item => item.id === selectedId.value) || rows[0] || null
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
const recordsButton = ref(null)
const periods = [{ value: '24h', label: '近 24 小时' }, { value: '7d', label: '近 7 天' }]
const kinds = computed(() => [{ value: 'all', label: '全部类型' }, ...typeOptions.value.map(item => ({ value: item.id, label: item.label }))])
const colors = ['#a6b6ff', '#69d3b6', '#71bcff', '#f4b975', '#bf9aff', '#f091ad']
const tones = { masked: 'green', clean: 'ash', warning: 'gold', failed: 'pink' }
const kindIcons = { key: 'key', token: 'shield', password: 'lock', private_key: 'file', email: 'mail', phone: 'phone' }
const totalHits = computed(() => typeStats.value.reduce((sum, type) => sum + type.count, 0))
const percent = count => (100 * count / Math.max(1, totalHits.value)).toFixed(1) + '%'
const shortState = state => ({ warning: '提醒', failed: '异常' })[state] || stateLabel(state)
const recordName = item => item.session_name || item.client || '未知会话'
const visibleHits = item => kindFilter.value === 'all' ? hits(item) : item.counts?.[kindFilter.value] || 0
let retryNextPage = false
function retryReport() {
  return retryNextPage ? movePage(1) : load()
}
async function movePage(direction) {
  if (loading.value || saving.value) return
  const next = page.value + direction
  if (next < 0) return
  if (cursor.value && (next + 1) * pageSize > items.value.length) {
    const pending = load(true)
    const expected = generation
    await pending
    if (expected !== generation || error.value) return
  }
  if (next * pageSize >= items.value.length) return
  if (retryNextPage) {
    retryNextPage = false
    error.value = ''
  }
  page.value = next
  selectedId.value = items.value[next * pageSize].id
  expandedId.value = ''
}
function selectRecord(id) {
  selectedId.value = id
  expandedId.value = ''
  if (window.matchMedia('(max-width: 920px)').matches) {
    nextTick(() => details.value?.scrollIntoView({ block: 'nearest' }))
  }
}
async function showRecords(state, kind = 'all', id = '') {
  kindFilter.value = kind
  recordsOpen.value = true
  filter.value = state
  const pending = resetAndLoad()
  const expected = generation
  await pending
  if (id && expected === generation) {
    const index = items.value.findIndex(item => item.id === id)
    if (index >= 0) {
      page.value = Math.floor(index / pageSize)
      selectedId.value = id
    }
  }
}
function showOverview() {
  recordsOpen.value = false
  kindFilter.value = 'all'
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
  if (kindFilter.value !== 'all') return ruleLabel(kindFilter.value) + ' × ' + visibleHits(item)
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
function canRefresh() {
  return document.visibilityState === 'visible' && !loading.value && !saving.value &&
    !browsingHistory.value && !page.value && !selectedId.value
}
async function load(more = false, background = false) {
  if (disposed) return
  const sequence = ++generation
  loading.value = !background
  if (!background) {
    retryNextPage = false
    error.value = ''
  }
  try {
    const query = new URLSearchParams({ window: period.value, state: filter.value, kind: kindFilter.value })
    if (more && cursor.value) {
      query.set('before', cursor.value)
      if (cursorId.value) query.set('before_id', cursorId.value)
    }
    const payload = await controlFetch(`/api/masking/report?${query}`)
    // A click or page turn while polling must not jump the list back to the latest record.
    if (sequence !== generation || (background && !canRefresh())) return
    if (!saving.value) settings.value = payload.settings
    issues.value = payload.latest_issues || (payload.latest_issue ? [payload.latest_issue] : [])
    summary.value = payload.summary
    typeRequests.value = payload.type_requests || {}
    types.value = payload.types
    const merged = more ? [...items.value, ...payload.items] : payload.items
    browsingHistory.value = more
    items.value = Array.from(new Map(merged.map(item => [item.id, item])).values())
    cursor.value = payload.next_cursor
    cursorId.value = payload.next_cursor_id
    // Keep a stable count while browsing older batches. Newer rows are outside this cursor.
    if (!more) filteredCount.value = reportCount(payload) ?? null
    if (!cursor.value) filteredCount.value = items.value.length
    else if (filteredCount.value != null && filteredCount.value <= items.value.length) filteredCount.value = null
    const selectedIndex = items.value.findIndex(item => item.id === selectedId.value)
    if (selectedIndex < 0) selectedId.value = ''
    if (!more) page.value = selectedIndex < 0 ? 0 : Math.floor(selectedIndex / pageSize)
    ready.value = true
    error.value = ''
  } catch (reason) {
    if (sequence !== generation || (background && !canRefresh())) return
    retryNextPage = more
    error.value = (retryNextPage ? '读取下一页失败：' : '读取脱敏报告失败：') + reason.message
  } finally {
    if (sequence === generation) loading.value = false
  }
}
function resetAndLoad() {
  page.value = 0
  filteredCount.value = null
  copiedId.value = ''
  selectedId.value = ''
  expandedId.value = ''
  cursor.value = null
  cursorId.value = null
  items.value = []
  issues.value = []
  browsingHistory.value = false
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
onMounted(() => {
  load()
  timer = window.setInterval(() => { if (canRefresh()) load(false, true) }, 15000)
})
onBeforeUnmount(() => { disposed = true; generation++; window.clearInterval(timer) })
</script>
