<template>
  <svg class="ico" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="path" /></svg>
</template>

<script setup>
import { computed } from 'vue'
const props = defineProps({ name: String })
const path = computed(() => window.classicIconPath(props.name))
</script>
