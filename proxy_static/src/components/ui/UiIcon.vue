<script setup>
defineProps({
  name: { type: String, required: true },
  size: { type: [String, Number], default: 16 },
  strokeWidth: { type: [String, Number], default: 1.7 }
})

const paths = {
  copy: ['M9 9h11v12H9z', 'M15 9V3H3v12h6'],
  check: ['m5 12 4 4L19 6'],
  eye: ['M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z', 'M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'],
  eyeOff: ['m3 3 18 18', 'M10.6 5.1A10 10 0 0 1 12 5c6 0 10 7 10 7a21 21 0 0 1-3.1 3.9M6.1 6.1A23 23 0 0 0 2 12s4 7 10 7a12 12 0 0 0 5.9-1.9'],
  refresh: ['M20 11a8 8 0 0 0-14.9-3M4 5v3h3', 'M4 13a8 8 0 0 0 14.9 3M20 19v-3h-3'],
  close: ['M6 6l12 12M18 6 6 18'],
}
</script>

<template>
  <svg class="ui-icon" :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" :stroke-width="strokeWidth" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path v-for="(path, index) in (paths[name] || [])" :key="index" :d="path" />
  </svg>
</template>
