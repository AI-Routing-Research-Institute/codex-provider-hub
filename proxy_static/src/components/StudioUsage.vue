<template>
  <section class="studio-page studio-usage" aria-labelledby="usage-title">
    <div class="title">
      <div class="page-heading">
        <h1 id="usage-title">用量趋势</h1>
        <button class="iconbtn" type="button" title="刷新用量" aria-label="刷新用量" :disabled="loading" @click="refresh"><StudioIcon name="rotate" /></button>
        <span class="page-description">已结束的请求计入 Token 用量</span>
      </div>
      <div class="tools">
        <StudioSelect data-pick="usage-provider" v-model="provider" label="供应商" :options="providerOptions" @change="refresh" />
        <StudioSelect :model-value="period" label="用量时间范围" :options="periodOptions" period custom :range="customRange"
          @change="setPeriod" @apply="setPeriod('custom', $event)" />
      </div>
    </div>
    <div v-if="error" class="tip warn" role="alert">
      <StudioIcon name="alert" />{{ error }}<button type="button" class="link" @click="refresh">重新读取</button>
    </div>
    <div class="panel stats overview five" aria-label="用量汇总" :aria-busy="loading">
      <div v-for="[key, label] in totals" :key="key">
        <span>{{ label }}</span>
        <b :title="number(total?.[key])">{{ total ? (key === 'request_count' ? number(total[key]) : formatTokenCount(total[key])) : '—' }}</b>
      </div>
      <div>
        <span>成功率</span>
        <b class="green" :title="total ? '成功 ' + number(total.successful_requests) + ' · 失败 ' + number(total.failed_requests) : ''">
          {{ total ? formatMetric('success', successRate(total)) : '—' }}
        </b>
      </div>
    </div>
    <div class="split usage-split">
      <div class="panel pad graph-card">
        <div class="pair chart-tools">
          <div v-if="hasMetric" class="tabs seg" role="group" aria-label="指标维度">
            <button v-for="option in metricOptions" :key="option.value" type="button" class="tab" :class="{ active: metric === option.value }"
              :aria-pressed="metric === option.value" @click="metric = option.value">{{ option.label }}</button>
          </div>
          <StudioSelect class="subtle" :model-value="chart" label="图表类型" :options="chartOptions" @change="setChart" />
        </div>
        <div v-if="!total || !total.request_count || (!hasMetric && !total.total_tokens)" class="empty" role="status">
          {{ loading ? '正在读取用量…' : error ? '用量数据暂不可用' : '这段时间暂无用量' }}
        </div>
        <template v-else>
          <div v-if="chart === 'waffle'" class="composition">
            <div class="waffle" role="img" aria-label="供应商 Token 构成，每格约为总用量的百分之一">
              <i v-for="(row, i) in cells" :key="i" :style="{ '--tint': row.color }" :title="row.name + ' · ' + row.percent.toFixed(1) + '%'"></i>
            </div>
            <div class="keylegend">
              <div v-for="item in legend" :key="item.id" class="pair">
                <span class="legend"><i :style="{ '--tint': item.color }"></i><span class="ell" :title="item.name">{{ item.name }}</span></span>
                <b>{{ item.percent.toFixed(1) }}%</b>
              </div>
            </div>
          </div>
          <div v-else-if="chart === 'punch' && !matrix.length" class="empty" role="status">{{ loading ? '正在读取时段节律…' : '暂无时段数据' }}</div>
          <div v-else-if="chart === 'punch'" class="punch" role="img" aria-label="各星期及小时的 Token 用量">
            <template v-for="(row, day) in matrix" :key="day">
              <div>周{{ days[day] }}</div>
              <div v-for="(cell, hour) in row" :key="hour" :title="punchTitle(day, hour, cell)">
                <i :style="{ '--level': cell.total_tokens ? Math.max(.22, Math.sqrt(cell.total_tokens / punchMax)) : .12 }"></i>
              </div>
            </template>
            <div></div><div v-for="i in 24" :key="i">{{ (i - 1) % 4 ? '' : i - 1 }}</div>
          </div>
          <StudioPlot v-else :chart="chart" :metric="metric" :points="points" />
          <div class="plot-tail">
            <span class="legend"><i style="--tint:var(--accent)"></i>{{ hasMetric ? metricOptions.find(item => item.value === metric).label : 'Token 用量' }}</span>
            <span>{{ hint }}</span>
          </div>
        </template>
      </div>
      <aside class="panel pad ranking-card">
        <div class="pair minihead">
          <h2>供应商用量</h2>
          <div v-if="pageCount > 1" class="pager">
            <button class="iconbtn" type="button" aria-label="上一页供应商" :disabled="page === 0" @click="page--"><StudioIcon name="back" /></button>
            <b>{{ page + 1 }} / {{ pageCount }}</b>
            <button class="iconbtn" type="button" aria-label="下一页供应商" :disabled="page + 1 >= pageCount" @click="page++"><StudioIcon name="arrow" /></button>
          </div>
          <span v-else class="sub">Token</span>
        </div>
        <div v-for="row in visibleRows" :key="row.id" class="ranking">
          <div class="pair">
            <div class="identity">
              <span class="avatar" aria-hidden="true" :style="row.avatar.style">{{ row.avatar.initial }}</span>
              <strong class="ell" :title="row.name">{{ row.name }}</strong>
            </div>
            <b :title="number(row.amount) + ' Token'">{{ formatTokenCount(row.amount) }}</b>
          </div>
          <div class="pair">
            <div class="meter"><i :style="{ '--amount': row.percent + '%', '--tint': row.color }"></i></div>
            <small>{{ row.percent.toFixed(1) }}%</small>
          </div>
        </div>
        <div v-if="!rows.length" class="empty">{{ loading ? '正在读取…' : '暂无数据' }}</div>
      </aside>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { controlFetch } from '../api.js'
import { formatTokenCount } from '../token-format.js'
import { buildPoints, chartOptions, composition, formatMetric, metricOptions, periodOptions, rankUsage, successRate } from '../studio-usage.js'
import StudioIcon from './StudioIcon.vue'
import StudioPlot from './StudioPlot.vue'
import StudioSelect from './StudioSelect.vue'

const totals = [['total_tokens', 'Token 总量'], ['input_tokens', '输入'], ['output_tokens', '输出'], ['request_count', '请求次数']]
const storagePrefix = 'local-proxy-usage-trend-'
function saved(key) {
  try { return localStorage.getItem(storagePrefix + key) } catch { return null }
}
function store(key, value) {
  try {
    if (value == null) localStorage.removeItem(storagePrefix + key)
    else localStorage.setItem(storagePrefix + key, value)
  } catch { /* A preference is optional on restricted browsers. */ }
}
function readRange() {
  try {
    const range = JSON.parse(saved('range'))
    if (range && Number.isFinite(range.startAt) && Number.isFinite(range.endAt) && range.startAt < range.endAt) return range
  } catch { /* Ignore old or invalid values. */ }
  return null
}
const customRange = ref(readRange())
const savedWindow = saved('window')
const period = ref(periodOptions.some(item => item.value === savedWindow) || (savedWindow === 'custom' && customRange.value) ? savedWindow : '7d')
const chart = ref(chartOptions.find(item => item.value === saved('chart'))?.value || 'trend')
const metric = ref('tokens')
const provider = ref('')
const providers = ref([])
const providerOptions = computed(() => [{ label: '全部供应商', value: '' }, ...providers.value.map(item => ({ label: item.name, value: item.provider_id }))])
const hasMetric = computed(() => !['waffle', 'punch'].includes(chart.value))
const matrix = ref([])
const days = '一二三四五六日'
const punchMax = computed(() => Math.max(1, ...matrix.value.flat().map(cell => cell.total_tokens)))
const number = n => n == null ? '' : n.toLocaleString('zh-CN')
const punchTitle = (day, hour, cell) => '周' + days[day] + ' ' + hour + ':00 · ' + number(cell.total_tokens) + ' Token'
const timeline = ref(null)
const total = computed(() => timeline.value?.total)
const points = computed(() => buildPoints(timeline.value?.buckets ?? [], timeline.value?.granularity, metric.value, chart.value === 'cumulative'))
const rows = ref([])
const page = ref(0)
const compactWindow = window.matchMedia('(min-width:921px) and (max-height:680px)')
const perPage = ref(compactWindow.matches ? 5 : 7)
function resizeRanking() {
  perPage.value = compactWindow.matches ? 5 : 7
  page.value = 0
}
const pageCount = computed(() => Math.max(1, Math.ceil(rows.value.length / perPage.value)))
const visibleRows = computed(() => rows.value
  .slice(page.value * perPage.value, (page.value + 1) * perPage.value)
  .map(row => ({ ...row, avatar: window.providerAvatarData(row.id, row.name) })))
const legend = computed(() => {
  if (rows.value.length <= perPage.value) return rows.value
  const other = rows.value.slice(perPage.value - 1).reduce((sum, item) => sum + item.percent, 0)
  return [...rows.value.slice(0, perPage.value - 1), { id: 'others', name: '其他供应商', percent: other, color: '#8995b2' }]
})
const cells = computed(() => composition(legend.value))
const hint = computed(() => {
  if (chart.value === 'waffle') return '每格约占总用量的 1%'
  if (chart.value === 'punch') return '圆点越大，该时段的消耗越高'
  const cumulative = chart.value === 'cumulative'
  const top = cumulative ? points.value.at(-1) : points.value.reduce((peak, point) =>
    point.value != null && (!peak || point.value > peak.value) ? point : peak, null)
  return top ? (cumulative ? '累计至 ' : '峰值出现在 ') + top.time + ' · ' + formatMetric(metric.value, top.value) : ''
})

const loading = ref(false)
const error = ref('')
let sequence = 0
let timer
let loadedRange = ''
function setPeriod(name, range = null) {
  period.value = name
  customRange.value = range
  store('window', name)
  store('range', range ? JSON.stringify(range) : null)
  refresh()
}
function setChart(value) {
  chart.value = value
  store('chart', value)
  if (value === 'punch' && !matrix.value.length) refresh()
}
async function refresh() {
  if (document.hidden) return
  const ticket = ++sequence
  const params = new URLSearchParams({ usage_window: period.value })
  if (period.value === 'custom') {
    params.set('start_at', customRange.value.startAt)
    params.set('end_at', customRange.value.endAt)
  }
  const range = params.toString()
  if (provider.value) params.set('provider_id', provider.value)
  const key = params.toString()
  if (key !== loadedRange) {
    loadedRange = ''
    timeline.value = null
    matrix.value = []
    rows.value = []
    page.value = 0
  }
  loading.value = true
  error.value = ''
  try {
    const [data, status, hours] = await Promise.all([
      controlFetch('/api/usage-timeline?' + key),
      controlFetch('/api/status?' + range),
      chart.value === 'punch' ? controlFetch('/api/usage-weekday-hour?' + key) : null,
    ])
    if (sequence !== ticket) return
    window.registerProviderColors(status.providers)
    providers.value = status.providers
    timeline.value = data
    rows.value = rankUsage(status, provider.value, data.total)
    matrix.value = hours?.matrix || []
    page.value = Math.min(page.value, pageCount.value - 1)
    loadedRange = key
  } catch (reason) {
    if (sequence === ticket) error.value = '读取用量失败，' + reason.message
  } finally {
    if (sequence === ticket) loading.value = false
  }
}
onMounted(() => {
  compactWindow.addEventListener('change', resizeRanking)
  document.addEventListener('visibilitychange', refresh)
  refresh()
  timer = window.setInterval(() => { if (!loading.value) refresh() }, 30000)
})
onBeforeUnmount(() => {
  sequence++
  compactWindow.removeEventListener('change', resizeRanking)
  document.removeEventListener('visibilitychange', refresh)
  window.clearInterval(timer)
})
</script>
