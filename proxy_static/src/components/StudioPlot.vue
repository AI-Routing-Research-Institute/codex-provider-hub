<template>
  <div v-if="chart === 'calendar'" class="daygrid" :style="{ '--days': Math.min(shown.length, 7) }">
    <button v-for="(point, i) in shown" :key="i" class="day" type="button"
      :style="{ '--alpha': .06 + (point.value ?? 0) / max * .4 }" :title="caption(point)"
      @focus="hover = start + i" @mouseenter="hover = start + i" @mouseleave="hover = -1" @blur="hover = -1">
      <small>{{ point.label }}</small><b>{{ formatMetric(metric, point.value) }}</b>
    </button>
    <div v-if="points.length > cells" class="pager">
      <button class="iconbtn" aria-label="上一组数据" :disabled="!page" @click="page--"><StudioIcon name="back" /></button>
      <b>{{ page + 1 }} / {{ Math.ceil(points.length / cells) }}</b>
      <button class="iconbtn" aria-label="下一组数据" :disabled="start + cells >= points.length" @click="page++"><StudioIcon name="arrow" /></button>
    </div>
  </div>
  <div v-else class="plot" @pointerleave="hover = -1">
    <div class="graph" role="group" tabindex="0" :aria-label="chartLabel" @pointermove="inspect" @focus="hover = points.length - 1"
      @keydown.left.prevent="hover = Math.max(0, hover - 1)" @keydown.right.prevent="hover = Math.min(points.length - 1, hover + 1)"
      @keydown.esc="hover = -1" @blur="hover = -1">
      <div v-for="tick in grid" :key="tick.y" class="grid-rule" :style="{top: tick.y + '%'}"><span>{{ tick.label }}</span></div>
      <svg viewBox="0 0 900 230" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id="studio-area" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#869fff" stop-opacity=".39" />
            <stop offset="100%" stop-color="#8299ff" stop-opacity=".015" />
          </linearGradient>
        </defs>
        <path v-if="chart === 'barcode'" :d="bars" stroke="var(--accent)" :stroke-width="Math.min(2.5, 680 / points.length)" />
        <template v-else>
          <path :d="area" fill="url(#studio-area)" />
          <path :d="path" fill="none" stroke="var(--accent)" stroke-width="2.6" vector-effect="non-scaling-stroke" stroke-linejoin="round" />
        </template>
      </svg>
      <template v-if="chart !== 'barcode'">
        <i v-for="point in dots" :key="point.x" class="dot-point" :style="position(point)"></i>
      </template>
      <span v-for="(tick, i) in ticks" :key="tick.index" class="axis-x" :class="{ skip: i % 2 }" :style="{ left: tick.x }">{{ tick.label }}</span>
      <template v-if="coords[hover]">
        <div class="inspect-line" :style="{ left: position(coords[hover]).left }"></div>
        <i v-if="coords[hover].y != null" class="dot-point current" :style="position(coords[hover])"></i>
      </template>
    </div>
  </div>
  <div v-if="points[hover]" class="plot-hover" role="status" :class="{ far: hover > points.length / 2 }">
    <b>{{ points[hover].time }}{{ chart === 'cumulative' ? ' · 累计' : '' }}</b>
    <div v-for="[key, label] in values" :key="key" class="pair">
      <span>{{ label }}</span><b>{{ key === 'success' ? formatMetric(key, points[hover][key]) : points[hover][key]?.toLocaleString('zh-CN') }}</b>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { formatMetric } from '../studio-usage.js'
import StudioIcon from './StudioIcon.vue'

const props = defineProps({ chart: String, metric: String, points: Array })
const values = [['tokens', 'Token'], ['input', '输入'], ['output', '输出'], ['requests', '请求数'], ['succeeded', '成功'], ['success', '成功率']]
const hover = ref(-1)
const page = ref(0)
const cells = 21
const start = computed(() => page.value * cells)
const shown = computed(() => props.points.slice(start.value, start.value + cells))
watch(() => [props.chart, props.metric, props.points[0]?.time, props.points.length], () => {
  hover.value = -1
  page.value = 0
})
const chartLabel = computed(() => (props.chart === 'cumulative' ? '累计' : '') + values.find(([key]) => key === props.metric)[1] + '，用左右方向键查看每个时段')
const caption = point => point.time + ' · ' + formatMetric(props.metric, point.value)
const max = computed(() => {
  if (props.metric === 'success') return 100
  const peak = props.points.reduce((n, point) => Math.max(n, point.value || 0), 1)
  const unit = Math.max(1, 10 ** Math.floor(Math.log10(peak / 4)))
  return Math.ceil(peak / (unit * 4)) * unit * 4
})
const grid = computed(() => Array.from({ length: 5 }, (_, i) => ({
  y: (6 + 218 * i / 4) / 2.3,
  label: formatMetric(props.metric, max.value * (4 - i) / 4).replace('.0%', '%'),
})))
const coords = computed(() => props.points.map((point, i) => ({
  x: props.points.length === 1 ? 450 : 6 + 888 * i / (props.points.length - 1),
  y: point.value == null ? null : 224 - 218 * point.value / max.value,
})))
const position = point => ({ left: point.x / 9 + '%', top: point.y / 2.3 + '%' })
// Periods with no requests have no success rate. Do not draw a drop to zero.
const segments = computed(() => {
  const runs = []
  let run
  for (const point of coords.value) {
    if (point.y == null) { run = null; continue }
    if (!run) { run = []; runs.push(run) }
    run.push(point)
  }
  return runs
})
const dots = computed(() => segments.value.flatMap(run => props.points.length < 16 || run.length === 1 ? run : []))
const line = run => 'M' + run.map(({ x, y }) => x + ' ' + y).join(' L')
const path = computed(() => segments.value.map(line).join(' '))
const area = computed(() => segments.value.map(run => line(run) + ' L' + run.at(-1).x + ' 224 L' + run[0].x + ' 224 Z').join(' '))
const bars = computed(() => segments.value.flatMap(run => run.map(({ x, y }) => 'M' + x + ' 224 V' + y)).join(' '))
const ticks = computed(() => {
  const count = Math.min(7, props.points.length)
  return Array.from({ length: count }, (_, i) => {
    const index = Math.round(i * (props.points.length - 1) / Math.max(1, count - 1))
    return { index, label: props.points[index].label, x: position(coords.value[index]).left }
  })
})
function inspect(event) {
  const rect = event.currentTarget.getBoundingClientRect()
  const offset = ((event.clientX - rect.left) * 900 / rect.width - 6) / 888
  hover.value = Math.round(Math.min(1, Math.max(offset, 0)) * (props.points.length - 1))
}
</script>
