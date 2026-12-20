<script setup>
defineProps({
  name: { type: String, required: true },
  size: { type: [String, Number], default: 16 },
  strokeWidth: { type: [String, Number], default: 1.7 }
})

const paths = {
  shield: ['M12 3 19 6v5c0 4.5-3 7.8-7 10-4-2.2-7-5.5-7-10V6l7-3Z', 'm9 12 2 2 4-4'],
  warning: ['m12 3 10 18H2L12 3Z', 'M12 9v5m0 3h.01'],
  key: ['M12 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z', 'm11 10 9 9m-3-3 3-3m-6 0 3-3'],
  copy: ['M9 9h11v12H9z', 'M15 9V3H3v12h6'],
  check: ['m5 12 4 4L19 6'],
  trash: ['M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7'],
  eye: ['M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z', 'M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'],
  eyeOff: ['m3 3 18 18', 'M10.6 5.1A10 10 0 0 1 12 5c6 0 10 7 10 7a21 21 0 0 1-3.1 3.9M6.1 6.1A23 23 0 0 0 2 12s4 7 10 7a12 12 0 0 0 5.9-1.9'],
  refresh: ['M20 11a8 8 0 0 0-14.9-3M4 5v3h3', 'M4 13a8 8 0 0 0 14.9 3M20 19v-3h-3'],
  settings: ['M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4Z', 'm19.4 15 .1.1a1.8 1.8 0 0 1-2.5 2.5l-.1-.1a1.8 1.8 0 0 0-3 1.3v.2a1.8 1.8 0 0 1-3.6 0v-.2a1.8 1.8 0 0 0-3-1.3l-.1.1a1.8 1.8 0 0 1-2.5-2.5l.1-.1a1.8 1.8 0 0 0-1.3-3h-.2a1.8 1.8 0 0 1 0-3h.2a1.8 1.8 0 0 0 1.3-3l-.1-.1a1.8 1.8 0 0 1 2.5-2.5l.1.1a1.8 1.8 0 0 0 3-1.3v-.2a1.8 1.8 0 0 1 3.6 0v.2a1.8 1.8 0 0 0 3 1.3l.1-.1a1.8 1.8 0 0 1 2.5 2.5l-.1.1a1.8 1.8 0 0 0 1.3 3h.2a1.8 1.8 0 0 1 0 3h-.2a1.8 1.8 0 0 0-1.3 3Z'],
  calendar: ['M7 3v3M17 3v3M4 9h16', 'M5 5h14a1 1 0 0 1 1 1v13H4V6a1 1 0 0 1 1-1Z'],
  search: ['m21 21-4.3-4.3', 'M10.8 18a7.2 7.2 0 1 0 0-14.4 7.2 7.2 0 0 0 0 14.4Z'],
  close: ['M6 6l12 12M18 6 6 18'],
  plus: ['M12 5v14M5 12h14'],
  upload: ['M12 16V4M7 9l5-5 5 5', 'M5 15v4h14v-4'],
  share: ['M12 3v12', 'm7 10 5 5 5-5', 'M5 17v3h14v-3'],
  grip: ['M8 6h.01M8 12h.01M8 18h.01M16 6h.01M16 12h.01M16 18h.01'],
  info: ['M12 11v5', 'M12 8h.01', 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z'],
  clock: ['M12 7v5l3 2', 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z'],
  sun: ['M12 3v2M12 19v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M3 12h2M19 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4', 'M16.5 12a4.5 4.5 0 1 1-9 0 4.5 4.5 0 0 1 9 0Z'],
  moon: ['M20.5 15.5A8.5 8.5 0 0 1 8.5 3.5 8.5 8.5 0 1 0 20.5 15.5Z'],
  monitor: ['M4 5h16v11H4z', 'M8 20h8M12 16v4'],
  arrowRight: ['M5 12h14', 'm14 7 5 5-5 5'],
  chevronDown: ['m7 10 5 5 5-5']
}
</script>

<template>
  <svg class="ui-icon" :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" :stroke-width="strokeWidth" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path v-for="(path, index) in (paths[name] || [])" :key="index" :d="path" />
  </svg>
</template>
