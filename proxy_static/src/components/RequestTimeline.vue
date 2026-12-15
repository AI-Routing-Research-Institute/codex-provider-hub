<template>
  <dialog ref="panel" class="rt-panel" aria-labelledby="rt-title" @close="emit('close')" @click.self="panel.close()">
    <div class="rt-content">
      <header>
        <div><h2 id="rt-title">请求详情</h2><p>{{ item.session_display_name || item.session_name }} · {{ item.model }}</p></div>
        <button class="request-stop" :disabled="!live || isStopping(current)" @click="endRequest"
          :title="live ? '仅结束本次请求，是否重试由客户端决定' : '请求已结束'">{{ isStopping(current) ? '结束中' : '结束' }}</button>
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
          <span v-if="current.phase === 'receiving'">最近收包 {{ clock(current.last_activity_at) }}</span>
          <span v-if="data?.planned_delay_ms">计划等待合计 {{ elapsed(data.planned_delay_ms) }}</span>
        </div>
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
import { clock, elapsed, errorName, groupEvents, timing } from '../request-timing.js'
const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['close', 'stopped'])
const stopError = ref('')
const panel = ref(null)
const now = ref(Date.now())
const data = ref(null)
const busy = ref(false)
const error = ref('')
const copied = ref(null)
const current = computed(() => data.value?.current || props.item)
const live = computed(() => current.value.state === 'running')
const view = computed(() => timing(current.value, now.value))
const groups = computed(() => groupEvents(data.value?.events || []))
const failureCount = computed(() => Object.values(data.value?.counts || {}).reduce((a, b) => a + b, 0))
const terminalEvent = computed(() => !live.value && current.value.outcome !== 'cancelled' && !current.value.succeeded && data.value?.events.length &&
  data.value.events[0].outcome !== 'retrying')
const cancelledDuringWait = computed(() => !live.value && !current.value.attempt_started_at &&
  current.value.outcome === 'cancelled' && data.value?.events[0]?.attempt === current.value.retry_count + 1)
const result = computed(() => live.value ? view.value.phase : current.value.error_kind === 'manual_stop' ? '手动结束' : current.value.succeeded
  ? 'HTTP ' + current.value.status_code : ({ cancelled: '已取消', interrupted: '已中断' })[current.value.outcome] || '失败')
let timer
let copyTimer
function detail(event) {
  const duration = event.attempt_started_at == null ? '耗时未记录' : elapsed(event.recorded_at - event.attempt_started_at)
  const status = event.response_status && event.kind !== 'http_' + event.response_status ? 'HTTP ' + event.response_status + ' · ' : ''
  return status + duration + (event.delay_seconds > 0 && event.kind !== 'request_item_id_repair' ? ' · 计划等待 ' + elapsed(event.delay_seconds * 1000) : '')
}
function copyLabel(id) { return copied.value === id ? '已复制' : '复制' }
async function copy(text, id) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = id
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { copied.value = null }, 1600)
  } catch { error.value = '复制失败，请选中文字复制。' }
}
async function endRequest() {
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
