<template>
  <section v-if="classic" class="studio-page studio-mask" aria-labelledby="masking-title">
    <div class="title">
      <h1 id="masking-title">脱敏报告</h1>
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
            <OriginalPreview v-for="group in previewGroups" :key="selected.id + group.token" :record="selected" :group="group" classic />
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
    <div class="page-note">
      <button type="button" class="link" :disabled="loading || saving" @click="resetAndLoad"><StudioIcon name="rotate" />刷新脱敏报告</button>
      <span>识别记录中可按类型筛选</span>
    </div>
  </section>
  <section v-else id="masking-view" class="masking-page masking-report-page" :class="{ 'mr-records-page': recordsOpen }" aria-labelledby="masking-title">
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
            <p v-if="selected.memory_warning" class="mp-notice warning">本地记忆读写受限，脱敏照常执行。重启后可能需要重新识别。</p>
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
import StudioIcon from './StudioIcon.vue'
import StudioSelect from './StudioSelect.vue'

const props = defineProps({ classic: Boolean })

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
  const rows = props.classic ? visibleRecords.value : items.value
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
const latestIssue = ref(null)
const recordList = ref(null)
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
function canRefresh() {
  return document.visibilityState === 'visible' && !loading.value && !saving.value &&
    !browsingHistory.value && !page.value && !selectedId.value && !recordList.value?.scrollTop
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
    latestIssue.value = payload.latest_issue || null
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
    retryNextPage = props.classic && more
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
  latestIssue.value = null
  issues.value = []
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
onMounted(() => {
  load()
  timer = window.setInterval(() => { if (canRefresh()) load(false, true) }, 15000)
})
onBeforeUnmount(() => { disposed = true; generation++; window.clearInterval(timer) })
</script>
