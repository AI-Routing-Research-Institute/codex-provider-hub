<template>
  <dialog ref="panel" :class="classic ? 'studio-page sheet' : 'rt-panel'" aria-labelledby="rt-title" @close="emit('close')" @click.self="panel.close()">
    <template v-if="classic">
      <div class="pop-top">
        <div><h2 id="rt-title">请求详情</h2>
          <small><template v-if="requestId">#{{ requestId }} · </template>{{ startLabel }}</small>
        </div>
        <button class="iconbtn" type="button" aria-label="关闭请求详情" autofocus @click="panel.close()"><StudioIcon name="close" /></button>
      </div>
      <div class="pop-content">
        <div class="pair reqname">
          <b :title="item.session_tooltip">{{ sessionTitle }}</b>
          <span class="tagstate" :class="stateTone">{{ stateText }}</span>
        </div>
        <div class="facts">
          <div class="pair"><span>调用来源</span><b>{{ item.source_name || '未标记来源' }}</b></div>
          <div class="pair"><span>请求模型</span><b :title="item.reasoning_tooltip">{{ item.model }} · {{ effort }}</b></div>
          <div class="pair"><span>映射模型 / 响应模型</span><b :class="{ gold: item.upstream_model_mismatch }">{{ modelLabel }}</b></div>
          <div class="pair" :title="timeInfo">
            <span>{{ view.waiting ? '下次尝试' : live ? '本次' : '末次' }} / 累计耗时</span>
            <b>{{ view.waiting ? view.countdown : duration(view.current) }} / {{ duration(view.total) }}</b>
          </div>
        </div>
        <p v-if="stopError" class="pink" role="alert">{{ stopError }}</p>
        <p v-if="error" class="pink" role="alert">{{ error }} <button type="button" class="link" @click="load()">重新读取</button></p>
        <p v-if="!data && !error" class="helper">正在读取尝试记录…</p>
        <template v-if="data">
          <div class="block-title">尝试时间线<span>{{ attemptInfo }}</span></div>
          <p v-if="failureCount < current.retry_count" class="helper">部分早期失败明细已过期或未记录。</p>
          <button v-if="data.before" class="link" :disabled="busy" @click="load(true)">加载更早的尝试</button>
          <div class="steps">
            <article v-for="group in chronological" :key="group.first.id" class="step">
              <span class="index">{{ group.events.at(-1).attempt }}</span>
              <div class="step-info">
                <div class="pair"><b>{{ group.first.provider_name }}</b><span>{{ eventTime(group.first) }}</span></div>
                <div class="gold">{{ errorName(group.first.kind) }}<template v-if="group.first.summary"> · {{ group.first.summary }}</template>
                  <button v-if="group.first.summary" type="button" class="mini-copy" :aria-label="copyLabel(group.first.id) + '失败原因'" @click="copy(group.first.summary, group.first.id)">
                    <StudioIcon :name="copied === group.first.id ? 'check' : 'copy'" />
                  </button>
                </div>
                <small v-if="group.first.delay_seconds > 0">计划等待 {{ duration(elapsed(group.first.delay_seconds * 1000)) }} 后重试</small>
                <details v-if="group.events.length > 1">
                  <summary>共 {{ group.events.length }} 次相同错误</summary>
                  <p v-for="event in [...group.events].reverse()" :key="event.id">第 {{ event.attempt }} 次 · {{ clock(event.recorded_at) }} · {{ detail(event) }}<br />{{ attemptTraffic(event) }}</p>
                </details>
              </div>
            </article>
            <article v-if="!terminalEvent" class="step">
              <span class="index">{{ view.waiting || cancelledDuringWait ? '…' : current.retry_count + 1 }}</span>
              <div class="step-info">
                <div class="pair"><b>{{ current.provider_name || item.provider_name }}</b><span>{{ view.waiting ? view.countdown : duration(view.current) }}</span></div>
                <div :class="stateTone">
                  {{ cancelledDuringWait ? '等待期间结束，未发起下一次尝试' : result }}{{ current.succeeded ? ' · 成功' : '' }}
                  <small v-if="view.progress" :class="{ gold: view.progress.idle }">{{ view.progress.detail }}</small>
                  <template v-if="!live && current.error_summary"> · {{ current.error_summary }}
                    <button type="button" class="mini-copy" :aria-label="copyLabel('last') + '失败原因'" @click="copy(current.error_summary, 'last')">
                      <StudioIcon :name="copied === 'last' ? 'check' : 'copy'" />
                    </button>
                  </template>
                </div>
              </div>
            </article>
          </div>
          <div class="block-title">流量与构成<span :title="trafficCaption">{{ partCaption }}</span></div>
          <div class="tiny-stats" :title="trafficCaption">
            <div><small>请求体</small><b>{{ byteLabel(current.request_body_bytes) }}</b></div>
            <div><small>累计发送</small><b>{{ byteLabel(data.traffic?.attempt_send_bytes) }}</b></div>
            <div><small>累计接收</small><b>{{ byteLabel(data.traffic?.response_read_bytes) }}</b></div>
          </div>
          <RequestCache :current="current" />
          <template v-if="partsTotal">
            <div class="segments" role="img" :aria-label="breakdownLabel">
              <i v-for="part in coloredParts" :key="part.key" :style="{width:partWidth(part.value), background:part.color}" :title="part.label + ' · ' + partShare(part.value)"></i>
            </div>
            <div class="breaks">
              <div v-for="part in coloredParts" :key="part.key">
                <span class="legend"><i :style="{ '--tint': part.color }"></i>{{ part.label }}</span>
                <span>{{ byteLabel(part.value) }} · {{ partShare(part.value) }}</span>
              </div>
            </div>
            <p v-if="legacyImages" class="helper">旧记录中的图像已计入会话内容。</p>
          </template>
          <p v-else class="helper">{{ !current.request_body_bytes ? (current.request_body_bytes === 0 ? '空请求体' : live ? '正在读取请求体…' : '此历史记录未保存流量数据') : '本次没有可用的正文构成数据' }}</p>
          <details class="more-info">
            <summary>各次流量与时间</summary>
            <p>{{ timeInfo }}</p>
            <p v-if="current.request_parts?.history_items != null">历史消息 {{ current.request_parts.history_items }} 条 · 用户消息 {{ current.request_parts.user_messages ?? '—' }} 条</p>
            <p v-for="(count, kind) in data.counts" :key="kind">{{ errorName(kind) }} · {{ count }} 次</p>
            <p v-for="event in [...data.events].reverse()" :key="event.id">
              第 {{ event.attempt }} 次 · {{ clock(event.recorded_at) }} · {{ detail(event) }}<br />{{ attemptTraffic(event) }}
            </p>
            <p v-if="!terminalEvent && !view.waiting && !cancelledDuringWait">第 {{ current.retry_count + 1 }} 次 · {{ clock(current.attempt_started_at) }} · {{ attemptTraffic(current) }}</p>
            <p>{{ trafficCaption }}。各项按 JSON 字段估算。累计发送按构建的请求体统计，实际送达量可能较少。接收只计已读取的正文。</p>
          </details>
        </template>
      </div>
      <div class="sheet-actions">
        <button type="button" class="plain" @click="panel.close()">关闭</button>
        <button type="button" class="action" :class="{ danger: live }" :disabled="!live || !current.timeline_key || isStopping(current)"
          aria-haspopup="dialog" :data-stop-key="live ? current.timeline_key : null" @click="endRequest">{{ isStopping(current) ? '结束中' : '结束请求' }}</button>
      </div>
    </template>
    <div v-else class="rt-content">
      <header>
        <div><h2 id="rt-title">请求详情</h2><p>{{ item.session_display_name || item.session_name }} · {{ item.model }}</p></div>
        <button type="button" class="request-stop" :disabled="!live || !current.timeline_key || isStopping(current)" @click="endRequest"
          aria-haspopup="dialog" :data-stop-key="live ? current.timeline_key : null">{{ isStopping(current) ? '结束中' : '结束' }}</button>
        <button aria-label="关闭请求详情" autofocus @click="panel.close()">×</button>
      </header>
      <div class="rt-body">
        <div class="rt-summary">
          <div>累计耗时<strong>{{ view.total }}</strong></div>
          <div>{{ view.waiting ? '下次尝试' : live ? '本次耗时' : '末次耗时' }}<strong>{{ view.waiting ? view.countdown : view.current }}</strong></div>
          <div>{{ live ? '当前阶段' : '最终结果' }}<strong :class="{ good: current.succeeded }">{{ result }}</strong></div>
        </div>
        <div class="rt-meta">
          <span>开始 {{ clock(current.started_at) }}</span>
          <span v-if="!live">结束 {{ clock(current.finished_at) }}</span>
          <span v-if="view.progress" :class="{ 'stream-idle': view.progress.idle }">{{ view.progress.detail }}</span>
          <span v-else-if="current.phase === 'receiving'">最近收包 {{ clock(current.last_activity_at) }}</span>
          <span v-if="data?.planned_delay_ms">计划等待合计 {{ elapsed(data.planned_delay_ms) }}</span>
        </div>
        <section v-if="data" class="rt-traffic">
          <h3>请求流量 <small>{{ trafficCaption }}</small></h3>
          <div class="rt-traffic-summary">
            <div><span>客户端请求体</span><strong>{{ byteLabel(current.request_body_bytes) }}</strong></div>
            <div><span>累计尝试请求体</span><strong>{{ byteLabel(data.traffic?.attempt_send_bytes) }}</strong></div>
            <div><span>上游响应已读取</span><strong>{{ byteLabel(data.traffic?.response_read_bytes) }}</strong></div>
          </div>
          <RequestCache :current="current" />
          <div v-if="current.request_parts?.parsed" class="rt-traffic-breakdown">
            <div class="rt-traffic-caption">
              <b>正文构成</b>
              <span>按字节估算</span>
              <span v-if="current.request_parts.history_items != null">{{ current.request_parts.history_items }} 个历史消息</span>
              <span v-if="current.request_parts.user_messages != null">{{ current.request_parts.user_messages }} 条用户消息</span>
            </div>
            <div class="rt-breakdown-bar" role="img" :aria-label="breakdownLabel">
              <i v-for="part in requestParts" :key="part.key" class="rt-breakdown-segment" :class="part.key"
                :style="{ width: partWidth(part.value) }" :title="`${part.label} · ${byteLabel(part.value)} · ${partShare(part.value)}`" />
            </div>
            <div class="rt-traffic-legend">
              <div v-for="part in requestParts" :key="part.key" class="rt-legend-item">
                <i class="rt-legend-swatch" :class="part.key" />
                <span>{{ part.label }}</span><b>{{ byteLabel(part.value) }}</b><small>{{ partShare(part.value) }}</small>
              </div>
            </div>
            <p v-if="legacyImages" class="rt-traffic-image-note">
              {{ current.request_parts.image_count }} 项图片内容计入会话内容。
            </p>
          </div>
          <p v-else-if="current.request_body_bytes == null" class="rt-traffic-empty">
            {{ live ? '读取请求体后开始统计。' : '此历史记录没有流量元数据。' }}
          </p>
          <p v-else-if="current.request_body_bytes === 0" class="rt-traffic-empty">空请求体，没有可分类的正文构成。</p>
          <p v-else-if="current.request_parts && !current.request_parts.parsed" class="rt-traffic-empty">请求体不是可解析的 JSON，未估算正文构成。</p>
          <p class="rt-traffic-note">分项按 JSON 字段估算；累计请求体按每次尝试构建的正文计算，不保证完整到达上游。响应值是代理已读取的正文，中断时可能只有部分数据。</p>
        </section>
        <p v-if="stopError" role="alert">{{ stopError }}</p>
        <p v-if="error" role="alert">{{ error }} <button @click="load()">重新读取</button></p>
        <p v-if="!data && !error">正在读取尝试记录…</p>
        <template v-if="data">
          <section v-if="failureCount">
            <h3>失败原因 <small>{{ failureCount }} 条记录</small></h3>
            <div v-for="(count, kind) in data.counts" :key="kind" class="rt-reason">
              <span>{{ errorName(kind) }}</span><div><i :style="{ width: (count / failureCount * 100) + '%' }" /></div><b>{{ count }} 次</b>
            </div>
          </section>
          <section>
            <h3>尝试时间线 <small>最近在前</small></h3>
            <p v-if="failureCount < current.retry_count">部分早期失败明细已过期或未记录。</p>
            <article v-if="!terminalEvent" class="rt-final" :class="{ good: current.succeeded }">
              <div class="rt-line">
                <b>{{ view.waiting ? '等待重试' : cancelledDuringWait ? '等待期间结束' : '第 ' + (current.retry_count + 1) + ' 次' }}</b>
                <time>{{ clock(current.finished_at || current.attempt_started_at) }}</time>
                <strong>{{ result }}</strong>
              </div>
              <p>{{ current.provider_name }} · {{ view.waiting ? view.countdown : cancelledDuringWait ? '未发起下一次尝试' : '单次耗时 ' + view.current }}</p>
              <p class="rt-attempt-traffic">{{ attemptTraffic(current) }}</p>
              <p v-if="!live && current.error_summary">{{ current.error_summary }}
                <button @click="copy(current.error_summary, 'last')">{{ copyLabel('last') }}</button>
              </p>
            </article>
            <article v-for="group in groups" :key="group.first.id">
              <div class="rt-line">
                <b>第 {{ group.first.attempt }} 次</b>
                <time>{{ clock(group.first.recorded_at) }}</time>
                <strong>{{ errorName(group.first.kind) }}</strong>
              </div>
              <p>{{ group.first.provider_name }} · {{ detail(group.first) }}</p>
              <p class="rt-attempt-traffic">{{ attemptTraffic(group.first) }}</p>
              <p>{{ group.first.summary }} <button @click="copy(group.first.summary, group.first.id)">{{ copyLabel(group.first.id) }}</button></p>
              <details v-if="group.events.length > 1">
                <summary>另有 {{ group.events.length - 1 }} 次相同错误</summary>
                <p v-for="event in group.events.slice(1)" :key="event.id">第 {{ event.attempt }} 次 · {{ clock(event.recorded_at) }} · {{ detail(event) }}</p>
              </details>
            </article>
            <button v-if="data.before" class="rt-more" :disabled="busy" @click="load(true)">加载更早的尝试</button>
          </section>
        </template>
      </div>
    </div>
  </dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { controlFetch } from '../api.js'
import { isStopping, stopRequest } from '../request-stop.js'
import { confirmRequestStop } from '../request-stop-confirm.js'
import { clock, elapsed, errorName, formatBytes, groupEvents, shareLabel, shareWidth, timing } from '../request-timing.js'
import StudioIcon from './StudioIcon.vue'
import RequestCache from './RequestCache.vue'
const props = defineProps({ item: { type: Object, required: true }, classic: Boolean })
const emit = defineEmits(['close', 'stopped'])
const stopError = ref('')
const panel = ref(null)
const now = ref(Date.now())
const data = ref(null)
const busy = ref(false)
const error = ref('')
const copied = ref(null)
const sessionTitle = computed(() => {
  const { session_display_name, session_name, source_name } = props.item
  const title = session_display_name || session_name || '未知会话'
  const suffix = source_name && ' · ' + source_name
  return suffix && title.endsWith(suffix) ? title.slice(0, -suffix.length) : title
})
const current = computed(() => data.value?.current || props.item)
const live = computed(() => current.value.state === 'running')
const view = computed(() => timing(current.value, now.value))
const groups = computed(() => groupEvents(data.value?.events || []))
const failureCount = computed(() => Object.values(data.value?.counts || {}).reduce((a, b) => a + b, 0))
const trafficCaption = computed(() => {
  const attempts = Number(data.value?.traffic?.recorded_attempts || 0)
  return attempts ? `流量已记录 ${attempts} 次尝试 · 不含请求头` : '仅统计正文，不含请求头'
})
const requestParts = computed(() => {
  const labels = { system: '系统指令', tools: '工具定义', conversation: '会话内容', images: '图像', other: '其他字段' }
  return Object.entries(current.value.request_parts?.components || {})
    .filter(([key, value]) => key in labels && Number.isFinite(Number(value)))
    .map(([key, value]) => ({ key, label: labels[key], value: Number(value) }))
})
const partsTotal = computed(() => requestParts.value.reduce((sum, part) => sum + part.value, 0))
const breakdownLabel = computed(() => requestParts.value
  .map(part => `${part.label} ${byteLabel(part.value)} ${partShare(part.value)}`).join('；'))
const terminalEvent = computed(() => !live.value && current.value.outcome !== 'cancelled' && !current.value.succeeded && data.value?.events.length &&
  data.value.events[0].outcome !== 'retrying')
const cancelledDuringWait = computed(() => !live.value && !current.value.attempt_started_at &&
  current.value.outcome === 'cancelled' && data.value?.events[0]?.attempt === current.value.retry_count + 1)
const result = computed(() => live.value ? view.value.phase : current.value.error_kind === 'manual_stop' ? '手动结束' : current.value.succeeded
  ? 'HTTP ' + current.value.status_code : ({ cancelled: '已取消', interrupted: '已中断' })[current.value.outcome] || '失败')
const legacyImages = computed(() => current.value.request_parts?.image_count && current.value.request_parts.components?.images == null)
const partColors = { conversation: '#a6b6ff', images: '#69d3b6', tools: '#71bcff', system: '#b89bff', other: '#f4b975' }
const coloredParts = computed(() => Object.entries(partColors).flatMap(([key, color]) => {
  const part = requestParts.value.find(entry => entry.key === key && entry.value > 0)
  return part ? [{ ...part, color }] : []
}))
const partCaption = computed(() => {
  const parts = current.value.request_parts
  if (!parts?.parsed) return ''
  return [parts.user_messages != null ? parts.user_messages + ' 条用户消息' : '', parts.image_count ? parts.image_count + ' 项图像' : ''].filter(Boolean).join(' · ')
})
const requestId = computed(() => props.item.timeline_key?.match(/@(\d+)$/)?.[1])
const startLabel = computed(() => {
  const date = new Date(props.item.started_at)
  const two = n => String(n).padStart(2, '0')
  return two(date.getMonth() + 1) + '-' + two(date.getDate()) + ' ' + clock(props.item.started_at)
})
const effort = computed(() => window.requestReasoningEffortLabel(props.item.reasoning_effort_update || props.item.reasoning_effort, props.item.reasoning_mode))
const modelLabel = computed(() => {
  const { model, upstream_model: mapped, upstream_response_model: response } = props.item
  if ((!mapped || mapped === model) && response === model) return '与请求模型一致'
  return (mapped || model || '—') + ' / ' + (response || '未记录')
})
const stateText = computed(() => live.value ? view.value.status : current.value.succeeded ? '成功' : current.value.error_kind === 'manual_stop' ? '已结束' : current.value.outcome === 'cancelled' ? '已取消' : '失败')
const stateTone = computed(() => live.value ? (view.value.waiting ? 'gold' : 'blue') : current.value.succeeded ? 'green' : current.value.outcome === 'cancelled' ? 'ash' : 'pink')
const chronological = computed(() => [...groups.value].reverse())
const duration = value => window.studioElapsed(value)
const eventTime = event => event.attempt_started_at == null ? '耗时未记录' : duration(elapsed(event.recorded_at - event.attempt_started_at))
const timeInfo = computed(() => [
  '开始 ' + clock(current.value.started_at),
  !live.value && '结束 ' + clock(current.value.finished_at),
  view.value.progress?.detail || (current.value.phase === 'receiving' && '最近收包 ' + clock(current.value.last_activity_at)),
  data.value?.planned_delay_ms > 0 && '计划等待合计 ' + duration(elapsed(data.value.planned_delay_ms)),
].filter(Boolean).join(' · '))
const attemptInfo = computed(() => {
  const count = current.value.retry_count + (view.value.waiting || cancelledDuringWait.value ? 0 : 1)
  const providers = [...data.value.events].reverse().map(event => event.provider_id)
  if (!terminalEvent.value && !view.value.waiting && !cancelledDuringWait.value) providers.push(current.value.provider_id)
  const changes = providers.filter((id, i) => i && providers[i - 1] !== id).length
  return count + ' 次尝试' + (providers.length === count && changes ? ' · 切换 ' + changes + ' 次' : '')
})
let timer
let copyTimer
function detail(event) {
  const duration = event.attempt_started_at == null ? '耗时未记录' : elapsed(event.recorded_at - event.attempt_started_at)
  const status = event.response_status && event.kind !== 'http_' + event.response_status ? 'HTTP ' + event.response_status + ' · ' : ''
  return status + duration + (event.delay_seconds > 0 && event.kind !== 'request_item_id_repair' ? ' · 计划等待 ' + elapsed(event.delay_seconds * 1000) : '')
}
function copyLabel(id) { return copied.value === id ? '已复制' : '复制' }
function byteLabel(value) {
  if (value == null && live.value) return '等待中'
  return formatBytes(value)
}
function partWidth(value) { return shareWidth(value, partsTotal.value) }
function partShare(value) { return shareLabel(value, partsTotal.value) }
function attemptTraffic(attempt) {
  const sent = attempt.attempt_request_bytes
  const received = attempt.attempt_response_bytes
  if (sent == null && received == null) return '流量未记录'
  const receiveLabel = received == null
    ? '响应未记录'
    : `已读取 ${byteLabel(received)}${attempt.attempt_response_complete === false ? '（未完整）' : ''}`
  return `请求体 ${byteLabel(sent)} · ${receiveLabel}`
}
async function copy(text, id) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = id
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { copied.value = null }, 1600)
  } catch { error.value = '复制失败，请选中文字复制。' }
}
async function endRequest(event) {
  const key = props.item.timeline_key
  if (!await confirmRequestStop(event.currentTarget, props.item) || current.value.timeline_key !== key) return
  stopError.value = ''
  try {
    await stopRequest(current.value)
    emit('stopped')
    await load()
  } catch (e) { stopError.value = '结束请求失败，' + e.message }
}
async function load(older = false) {
  if (busy.value) return
  busy.value = true
  try {
    const suffix = older ? '?before=' + data.value.before : ''
    const next = await controlFetch('/api/requests/' + encodeURIComponent(props.item.timeline_key) + '/attempts' + suffix)
    const previous = data.value
    if (older) next.events = [...previous.events, ...next.events]
    else if (previous && next.events.some(row => row.id === previous.events[0]?.id)) {
      // Keep the expanded pages when polling a running request.
      const tail = previous.events.filter(row => row.id < next.events.at(-1).id)
      if (tail.length) {
        next.events.push(...tail)
        next.before = previous.before
      }
    }
    data.value = next
    error.value = ''
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
onMounted(() => {
  panel.value.showModal()
  load()
  timer = setInterval(() => {
    if (!document.hidden && live.value) { now.value = Date.now(); load() }
  }, 1000)
})
onBeforeUnmount(() => { clearInterval(timer); clearTimeout(copyTimer) })
</script>
