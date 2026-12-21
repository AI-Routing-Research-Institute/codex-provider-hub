<template>
  <section id="settings-view" class="settings-view view-panel" aria-labelledby="settings-title">
    <div class="settings-heading">
      <div><h2 id="settings-title">重试设置</h2><p>设置只影响保存后的新请求</p></div>
      <span class="live-pill" :class="{ pending: !policy.enabled }"><span class="dot" />{{ policy.enabled ? '自动恢复已启用' : '自动恢复已关闭' }}</span>
    </div>
    <form class="settings-form" @submit.prevent="savePolicy">
      <label class="setting-row setting-toggle"><span><strong>自动重试</strong><small>重试上游临时错误；开启备用切换后，所有上游 HTTP 错误均可尝试其他节点</small></span><input v-model="policy.enabled" type="checkbox" /></label>
      <label class="setting-row setting-toggle"><span><strong>失败后切换备用节点</strong><small>按供应商列表中的备用标记和顺序切换；需同时开启自动重试</small></span><input v-model="policy.failover_enabled" type="checkbox" /></label>
      <label class="setting-row"><span><strong>单节点最大尝试次数</strong><small>包含首次请求，达到后尝试下一个备用节点</small></span><UiSelect v-model="policy.failover_attempts_per_provider" :disabled="!policy.enabled || !policy.failover_enabled" aria-label="单节点最大尝试次数" :options="providerAttemptOptions" /></label>
      <label class="setting-row"><span><strong>最大尝试次数</strong><small>所有节点合计，包含首次请求；达到上限即停止，可能不会遍历全部备用节点</small></span><UiSelect v-model="policy.max_attempts" aria-label="最大尝试次数" :options="attemptOptions" /></label>
      <label class="setting-row"><span><strong>首次等待</strong><small>失败后等待多久再次尝试</small></span><UiSelect v-model="policy.delay_seconds" aria-label="首次等待" :options="delayOptions" /></label>
      <label class="setting-row"><span><strong>等待策略</strong><small>固定间隔或逐次增加</small></span><UiSelect v-model="policy.strategy" aria-label="等待策略" :options="strategyOptions" /></label>
      <label class="setting-row"><span><strong>最大等待</strong><small>单次等待不会超过此值</small></span><UiSelect v-model="policy.max_delay_seconds" aria-label="最大等待" :options="maxDelayOptions" /></label>
      <label class="setting-row"><span><strong>节点失败阈值</strong><small>连续失败多少次后暂时跳过该节点</small></span><UiSelect v-model="policy.circuit_failure_threshold" aria-label="节点失败阈值" :options="failureThresholdOptions" /></label>
      <label class="setting-row"><span><strong>基础冷却时间</strong><small>达到失败阈值后按所选时间冷却；连续再次触发会逐步延长，最长 30 分钟</small></span><UiSelect v-model="policy.circuit_cooldown_seconds" aria-label="基础冷却时间" :options="cooldownOptions" /></label>
      <div v-if="message" class="setting-notice">{{ message }}</div>
      <div class="settings-actions"><span>{{ summary }}</span><button class="primary-button" type="submit" :disabled="saving">{{ saving ? '保存中...' : '保存设置' }}</button></div>
    </form>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
import UiSelect from './ui/UiSelect.vue'

const policy = ref({ enabled: true, failover_enabled: false, failover_attempts_per_provider: 2, max_attempts: 4, delay_seconds: 1, strategy: 'exponential', max_delay_seconds: 30, circuit_failure_threshold: 3, circuit_cooldown_seconds: 300 })
const withUnit = (values, unit) => values.map(value => ({ value, label: `${value} ${unit}` }))
const providerAttemptOptions = withUnit([1, 2, 3, 4, 5, 10], '次')
const attemptOptions = [...withUnit([1, 2, 3, 4, 5, 10], '次'), { value: -1, label: '无限重试' }]
const delayOptions = withUnit([0.5, 1, 2, 3, 5, 10], '秒')
const strategyOptions = [{ value: 'exponential', label: '递增等待' }, { value: 'fixed', label: '固定等待' }]
const maxDelayOptions = withUnit([5, 10, 30, 60, 120], '秒')
const failureThresholdOptions = withUnit([1, 2, 3, 5, 10], '次')
const cooldownOptions = [{ value: 300, label: '5 分钟' }, { value: 900, label: '15 分钟' }, { value: 1800, label: '30 分钟' }]
const saving = ref(false)
const message = ref('')
const summary = computed(() => policy.value.enabled ? `${policy.value.max_attempts === -1 ? '无限重试' : `最多尝试 ${policy.value.max_attempts} 次`}，${policy.value.failover_enabled ? `每个节点最多尝试 ${policy.value.failover_attempts_per_provider} 次后切换` : '备用节点切换关闭'}，首次等待 ${policy.value.delay_seconds} 秒` : '上游错误将直接返回客户端')

async function loadPolicy() {
  try { const status = await controlFetch('/api/status'); const retry = status.retry || {}; policy.value = { ...policy.value, enabled: retry.enabled !== false, failover_enabled: retry.failover_enabled === true, failover_attempts_per_provider: retry.failover_attempts_per_provider ?? 2, max_attempts: retry.max_attempts ?? 4, delay_seconds: retry.delay_seconds ?? 1, strategy: retry.strategy || 'exponential', max_delay_seconds: retry.max_delay_seconds ?? 30, circuit_failure_threshold: retry.circuit_failure_threshold ?? 3, circuit_cooldown_seconds: retry.circuit_cooldown_seconds ?? 300 } } catch (error) { message.value = `读取失败：${error.message}` }
}
async function savePolicy() {
  if (policy.value.max_delay_seconds < policy.value.delay_seconds) { message.value = '最大等待不能小于首次等待。'; return }
  saving.value = true; message.value = ''
  try { await controlFetch('/api/retry-policy', jsonOptions('POST', policy.value)); message.value = '重试设置已保存，新请求将使用更新后的策略。' } catch (error) { message.value = `保存失败：${error.message}` } finally { saving.value = false }
}
onMounted(loadPolicy)
</script>
