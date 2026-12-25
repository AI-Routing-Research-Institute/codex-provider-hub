<template>
  <div v-if="codex && (cache || masking || pending || unavailable)" class="rt-cache">
    <div v-if="cache" class="rt-cache-row" :title="'未命中 ' + cache.uncached + ' 个输入 Token'">
      <span>上游缓存命中</span>
      <b>{{ cache.rate }}</b>
      <span>{{ cache.read }} / {{ cache.total }} 输入 Token</span>
    </div>
    <div v-else-if="pending || unavailable" class="rt-cache-row">
      <span>上游缓存命中</span>
      <span>{{ pending ? '等待上游统计' : '未提供有效统计' }}</span>
      <span v-if="!pending && actualInput">{{ actualInput }} 输入 Token</span>
    </div>
    <div v-if="masking" class="rt-cache-row" :class="{ 'rt-cache-warning': warning }"
      title="复用段数指从开头连续复用的文本识别结果，由本地统计。上游是否命中以返回的 Token 用量为准。">
      <span>本地脱敏</span><span>{{ masking }}</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { controlBase } from '../api.js'
import { maskingSummary, upstreamCache } from '../request-timing.js'

const props = defineProps({ current: { type: Object, required: true } })
const codex = controlBase !== '/control/claude'
const cache = computed(() => upstreamCache(props.current))
const pending = computed(() => props.current.state === 'running')
const unavailable = computed(() => ['upstream', 'estimated'].includes(props.current.usage_source))
const actualInput = computed(() => {
  const { input_tokens: total, usage_source: source } = props.current
  return source === 'upstream' && Number.isSafeInteger(total) && total > 0 ? total.toLocaleString('zh-CN') : ''
})
const info = computed(() => props.current.request_parts?.masking)
const masking = computed(() => maskingSummary(info.value))
const warning = computed(() => info.value?.memory_warning || ['warning', 'failed'].includes(info.value?.state))
</script>

<style scoped>
.rt-cache {
  display: grid;
  gap: 6px;
  margin-top: 12px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--sub, var(--muted));
  font-variant-numeric: tabular-nums;
}
.rt-cache-row { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 10px; }
.rt-cache-row > span:first-child { min-width: 6em; white-space: nowrap; }
.rt-cache-row > span:last-child { flex: 1 1 12em; overflow-wrap: anywhere; }
.rt-cache-row b { font-size: 14px; font-weight: 600; color: var(--text); }
.rt-cache-warning { color: var(--warn, var(--amber)); }
</style>
