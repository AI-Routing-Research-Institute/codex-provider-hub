<template>
  <button ref="button" type="button" class="action" :class="period ? 'dayselect' : 'picker'" :aria-label="label + '，' + caption"
    :data-pick="period ? 'period' : 'option'" aria-haspopup="listbox" aria-expanded="false" :title="caption" @click="toggle">
    <StudioIcon v-if="period" name="calendar" /><span>{{ caption }}</span><StudioIcon name="down" />
  </button>
</template>

<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { closeChoices, showChoices } from '../classic-picker.js'
import StudioIcon from './StudioIcon.vue'

const props = defineProps({
  modelValue: { type: String, required: true },
  options: { type: Array, required: true },
  label: { type: String, required: true },
  period: Boolean,
  custom: Boolean,
  range: Object,
})
const emit = defineEmits(['update:modelValue', 'change', 'apply'])
const button = ref(null)
const caption = computed(() => {
  if (props.modelValue === 'custom' && props.range) {
    return window.compactTimeRange({ start: props.range.startAt, end: props.range.endAt })
  }
  return props.options.find(item => item.value === props.modelValue)?.label || props.label
})
function toggle() {
  const options = props.custom ? [...props.options, { value: 'custom', label: '自定义时间' }] : props.options
  showChoices(button.value, { ...props, options, value: props.modelValue }, value => {
    if (props.custom && value === 'custom') {
      window.dispatchEvent(new CustomEvent('local-proxy:trend-range', {
        detail: { anchor: button.value, range: props.range, apply: range => emit('apply', range) },
      }))
      return
    }
    emit('update:modelValue', value)
    emit('change', value)
  })
}
onBeforeUnmount(() => {
  if (button.value?.getAttribute('aria-expanded') === 'true') closeChoices()
})
</script>
