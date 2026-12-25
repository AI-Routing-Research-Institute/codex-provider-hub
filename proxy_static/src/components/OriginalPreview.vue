<template>
  <div class="mr-original">
    <span>{{ group.label }}</span>
    <mark>{{ value ?? '********' }}</mark>
    <small v-if="group.count > 1">× {{ group.count }}</small>
    <button v-if="available" class="mr-link mp-text-button" type="button" :title="action" :aria-label="action + '（' + group.label + '）'" :aria-pressed="value !== null" :disabled="busy" @click="toggle">
      <UiIcon :name="value === null ? 'eye' : 'eyeOff'" :size="15" /><span v-if="classic">{{ action }}</span>
    </button>
    <small v-else>{{ unavailableReason }}</small>
    <small v-if="error" role="status">{{ error }}</small>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { controlFetch } from '../api.js'
import UiIcon from './ui/UiIcon.vue'

const props = defineProps({ group: Object, record: Object, classic: Boolean })
const value = ref(null)
const busy = ref(false)
const error = ref('')
const expired = ref(false)
const available = computed(() => props.record.originals_available && !expired.value)
const unavailableReason = computed(() => {
  if (expired.value) return '原值已过期'
  if (props.record.preview_until) return '原值缓存已清除'
  return '记录时未建立缓存'
})
const action = computed(() => value.value === null ? '查看原值' : '隐藏原值')
let sequence = 0
let timer
function conceal() {
  sequence++
  value.value = null
  busy.value = false
  error.value = ''
}
watch([() => props.record.id, () => props.record.preview_until, () => props.record.originals_available], () => {
  conceal()
  clearTimeout(timer)
  const remaining = props.record.preview_until * 1000 - Date.now()
  expired.value = remaining <= 0
  if (remaining > 0) timer = setTimeout(() => { expired.value = true; conceal() }, remaining)
}, { immediate: true })
async function toggle() {
  if (value.value !== null) return conceal()
  if (!available.value || busy.value) return
  const current = ++sequence
  busy.value = true
  error.value = ''
  try {
    const result = await controlFetch('/api/masking/original/' + encodeURIComponent(props.record.id) + '/' + encodeURIComponent(props.group.token), { method: 'POST' })
    if (current === sequence) value.value = result.value
  } catch (reason) {
    if (current === sequence) error.value = reason.message
  } finally {
    if (current === sequence) busy.value = false
  }
}
function handleVisibility() {
  if (document.hidden) conceal()
}
onMounted(() => document.addEventListener('visibilitychange', handleVisibility))
onBeforeUnmount(() => {
  conceal()
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', handleVisibility)
})
</script>
