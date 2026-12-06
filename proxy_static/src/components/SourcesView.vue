<template>
  <section id="client-sources-panel" class="client-sources-page" aria-labelledby="sources-title">
    <div class="cs-content">
      <header class="cs-heading">
        <div><span class="cs-eyebrow">连接与访问</span><h2 id="sources-title">调用来源 <span class="cs-count">{{ items.length }}</span></h2><p>每个应用独立接入，使用情况一目了然。</p></div>
        <div class="cs-head-actions"><span class="cs-shared"><UiIcon name="monitor" :size="14" />Codex / Claude 共用</span><button type="button" class="primary-button cs-add-button" :disabled="busy" @click="openAdd"><UiIcon name="plus" :size="14" />新增来源</button></div>
      </header>
      <section class="cs-summary" aria-label="来源用量概览" :aria-busy="loading">
        <div><strong :title="usageAvailable && !loadError ? formatExact(summary.totalTokens) : ''">{{ usageAvailable && !loadError ? formatTokens(summary.totalTokens) : '—' }}</strong><span>累计 Token</span></div>
        <div><strong>{{ usageAvailable && !loadError ? formatExact(summary.requestCount) : '—' }}</strong><span>累计调用</span></div>
        <div><strong>{{ loadError ? '—' : summary.enabledCount }}</strong><span>启用的来源</span></div>
      </section>
      <section class="cs-registry" aria-label="来源列表">
        <div class="cs-toolbar">
          <div class="cs-filters" role="group" aria-label="来源状态筛选"><button v-for="option in filters" :key="option.id" type="button" :aria-pressed="filter === option.id" :class="{ active: filter === option.id }" @click="filter = option.id">{{ option.label }}<span>{{ option.id === 'all' ? items.length : option.id === 'enabled' ? summary.enabledCount : items.length - summary.enabledCount }}</span></button></div>
          <div class="cs-toolbar-actions"><label class="cs-search"><UiIcon name="search" :size="14" /><input v-model="search" type="search" placeholder="搜索应用名称…" aria-label="搜索应用名称" /></label><button type="button" class="cs-icon-button" title="刷新来源" aria-label="刷新来源" :disabled="loading || busy" @click="load"><UiIcon name="refresh" :size="15" /></button></div>
        </div>
        <div v-if="loadError" class="cs-empty cs-error" role="alert"><UiIcon name="info" :size="25" /><strong>暂时无法读取来源统计</strong><p>{{ loadError }}</p><button type="button" class="secondary-button" @click="load">重新读取</button></div>
        <div v-else-if="loading && !items.length" class="cs-empty" role="status">正在读取来源…</div>
        <div v-else-if="!items.length" class="cs-empty"><span class="cs-empty-icon" aria-hidden="true"><UiIcon name="plus" :size="22" /></span><strong>连接你的第一个应用</strong><p>新增来源并保存 Key，<br>即可在这里查看应用的使用情况。</p><button type="button" class="secondary-button" @click="openAdd">新增来源</button></div>
        <div v-else-if="!visibleItems.length" class="cs-empty"><UiIcon name="search" :size="25" /><strong>没有匹配的来源</strong><p>试试其他名称，或查看全部来源。</p><button type="button" class="secondary-button" @click="clearFilters">清空筛选</button></div>
        <div v-else class="cs-app-grid">
          <article v-for="item in visibleItems" :key="item.id" class="cs-app-card" :class="{ 'is-disabled': !item.enabled }" :data-tone="sourceTone(item.id)" :aria-label="`${item.name} 来源`">
            <header class="cs-app-heading"><div class="cs-app-identity"><span class="cs-app-mark" aria-hidden="true">{{ Array.from(item.name)[0] }}</span><div><h3 :title="item.name">{{ item.name }}</h3><span class="cs-app-caption">{{ item.key_available ? '已保存 Key' : '需补存 Key' }}</span></div></div><button type="button" class="cs-icon-button cs-edit-arrow" :aria-label="`编辑 ${item.name}`" title="编辑来源" :disabled="busy" @click="edit(item)"><UiIcon name="arrowRight" :size="15" /></button></header>
            <div class="cs-key-meta"><code title="Key 指纹"><UiIcon name="key" :size="13" />{{ item.fingerprint }}</code><span class="cs-state" :class="{ 'is-enabled': item.enabled }"><i></i>{{ item.enabled ? '已启用' : '已停用' }}</span></div>
            <div class="cs-token-label"><span>累计 Token</span><span>全部时间</span></div>
            <div class="cs-token-total" :title="usageAvailable ? `${formatExact(item.usage?.total_tokens)} Token` : '统计不可用'"><strong>{{ usageAvailable ? formatTokens(item.usage?.total_tokens) : '—' }}</strong><span>tokens</span></div>
            <div class="cs-token-detail"><span><i class="cs-input-dot"></i>输入 {{ usageAvailable ? formatTokens(item.usage?.input_tokens) : '—' }}</span><span><i class="cs-output-dot"></i>输出 {{ usageAvailable ? formatTokens(item.usage?.output_tokens) : '—' }}</span></div>
            <div class="cs-trend" :title="trendDescription(item)">
              <svg v-if="trendAvailable(item)" viewBox="0 0 264 46" preserveAspectRatio="none" role="img" :aria-label="trendDescription(item)"><path class="cs-trend-area" :d="`${sparkline(item)} L264 46 L0 46 Z`" /><path class="cs-trend-line" :class="{ 'is-flat': !trendTotal(item) }" :d="sparkline(item)" /></svg>
              <div v-else class="cs-trend-unavailable">近 24 小时趋势暂不可用</div>
            </div>
            <div class="cs-trend-caption"><span>近 24 小时</span><span>{{ trendAvailable(item) ? trendTotal(item) ? formatTokens(trendTotal(item)) + ' Token' : '暂无 Token 记录' : '—' }}</span></div>
            <dl class="cs-card-metrics"><div><dt>调用次数</dt><dd>{{ usageAvailable ? formatExact(item.usage?.request_count) : '—' }}<span>次</span></dd></div><div><dt>最后调用</dt><dd class="cs-last-call" :title="formatLast(item.usage?.last_requested_at)">{{ usageAvailable ? formatLastShort(item.usage?.last_requested_at) : '统计不可用' }}</dd></div></dl>
            <div class="cs-card-actions"><button type="button" class="cs-copy-button" :disabled="busy || !!copying || !item.key_available" :title="item.key_available ? '复制已保存的 Key' : '旧记录仅有摘要，编辑并填回原 Key 后可复制'" @click="copySaved(item)"><UiIcon name="copy" :size="14" />{{ copying === item.id ? '读取中' : '复制 Key' }}</button><button type="button" class="cs-text-button" :disabled="busy" @click="edit(item)">编辑</button><button type="button" class="cs-text-button" :disabled="busy" @click="toggle(item)">{{ item.enabled ? '停用' : '启用' }}</button><button type="button" class="cs-icon-button cs-delete" :aria-label="`删除 ${item.name}`" title="删除来源" :disabled="busy" @click="remove(item)"><UiIcon name="trash" :size="14" /></button></div>
          </article>
        </div>
        <div class="cs-list-meta"><span>{{ visibleItems.length }} 个来源<span v-if="visibleItems.length !== items.length"> / 共 {{ items.length }} 个</span></span><span><UiIcon name="refresh" :size="11" />每 15 秒更新 · Codex / Claude 合并统计</span></div>
      </section>
      <div class="cs-access-note"><UiIcon name="info" :size="14" /><p>局域网访问需要启用的来源 Key，本机可直接调用。调用含失败与进行中的请求，Token 在结束后计入。<span class="cs-note-secondary">累计从已有保留记录起持续保存，趋势展示近 24 小时保留记录。</span></p></div>
      <dialog ref="editorDialog" class="cs-editor-dialog" aria-labelledby="source-editor-title" @cancel="onEditorCancel" @close="onEditorClosed">
        <form class="cs-card cs-editor" @submit.prevent="save">
          <div class="cs-card-heading"><div><h3 id="source-editor-title">{{ editing ? '编辑来源' : '新增来源' }}</h3><p>{{ editing ? '更新应用名称、Key 或启用状态。' : '为常用应用分配一个专属 Key。' }}</p></div><button type="button" class="cs-icon-button" aria-label="关闭来源表单" :disabled="busy" @click="closeEditor"><UiIcon name="close" /></button></div>
          <div class="cs-form-body">
            <label class="cs-field"><span>应用名称</span><input v-model="form.name" maxlength="80" required autofocus placeholder="例如 OpenClaw、Cherry Studio" :disabled="busy" /></label>
            <div class="cs-field"><div class="cs-field-heading"><label for="source-key">来源 Key</label><button type="button" class="cs-text-button" :disabled="busy" @click="generate"><UiIcon name="refresh" :size="12" />{{ form.key ? '重新生成' : '生成 Key' }}</button></div><div class="cs-key-input"><input id="source-key" v-model="form.key" :type="reveal ? 'text' : 'password'" autocomplete="new-password" :required="!editing" minlength="16" maxlength="512" :placeholder="editing ? '留空保留原 Key' : '粘贴 Key，或点击上方生成'" :disabled="busy" /><button type="button" :disabled="busy" :aria-label="reveal ? '隐藏 Key' : '显示 Key'" @click="reveal = !reveal"><UiIcon :name="reveal ? 'eyeOff' : 'eye'" :size="16" /></button></div><div class="cs-key-tools"><small>{{ editing ? (currentItem?.key_available ? '替换 Key 后，旧 Key 将失效。' : '旧记录需填回原 Key 补存，或生成新 Key。') : '保存后仍可复制，无需提前备份。' }}</small><button type="button" class="cs-text-button" :disabled="busy || !!copying || (!form.key && !currentItem?.key_available)" @click="copyEditorKey"><UiIcon name="copy" :size="13" />复制 Key</button></div></div>
            <label class="cs-enabled"><span><strong>启用来源</strong><small>允许此 Key 的局域网调用</small></span><input v-model="form.enabled" type="checkbox" :disabled="busy" /></label>
          </div>
          <div class="cs-form-footer"><p role="status" aria-live="polite" class="cs-message" :class="{ 'is-error': messageError }">{{ message || copyFeedback || (editing ? '留空 Key 可保留原凭据' : '保存后可随时再次复制 Key') }}</p><button type="submit" class="primary-button" :disabled="busy">{{ busy ? '保存中…' : editing ? '保存修改' : '添加来源' }}</button></div>
        </form>
      </dialog>

      <div v-if="copyFeedback" class="cs-copy-feedback" role="status"><UiIcon name="check" :size="14" />{{ copyFeedback }}</div>
    </div>
    <dialog ref="manualDialog" class="cs-manual-dialog" aria-labelledby="manual-key-title" @close="clearManual" @cancel="clearManual">
      <form method="dialog"><h3 id="manual-key-title">手动复制 Key</h3><p>当前浏览器无法访问剪贴板。选中下方内容，按 Ctrl+C 或 ⌘C 复制。</p><textarea readonly :value="manualKey" aria-label="待复制的 Key" @focus="$event.target.select()"></textarea><button class="primary-button" type="submit">完成</button></form>
    </dialog>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
import UiIcon from './ui/UiIcon.vue'
const items = ref([])
const loading = ref(true)
const usageAvailable = ref(false)
const trendWindow = ref(null)
const filter = ref('all')
const search = ref('')
const filters = [{ id: 'all', label: '全部来源' }, { id: 'enabled', label: '已启用' }, { id: 'disabled', label: '已停用' }]
const editorDialog = ref(null)
const loadError = ref('')
const busy = ref(false)
const message = ref('')
const messageError = ref(false)
const editing = ref('')
const reveal = ref(false)
const copying = ref('')
const copyFeedback = ref('')
const manualKey = ref('')
const manualDialog = ref(null)
const form = ref({ name: '', key: '', enabled: true })
const currentItem = computed(() => items.value.find(item => item.id === editing.value))
const visibleItems = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  return items.value.filter(item => (filter.value === 'all' || item.enabled === (filter.value === 'enabled')) && item.name.toLocaleLowerCase().includes(query))
})
const summary = computed(() => items.value.reduce((total, item) => ({
  totalTokens: total.totalTokens + Math.max(0, Number(item.usage?.total_tokens) || 0),
  requestCount: total.requestCount + Math.max(0, Number(item.usage?.request_count) || 0),
  enabledCount: total.enabledCount + Number(item.enabled)
}), { totalTokens: 0, requestCount: 0, enabledCount: 0 }))
function clearFilters() { search.value = ''; filter.value = 'all' }
function sourceTone(id) { return Array.from(id).reduce((sum, char) => sum + char.charCodeAt(0), 0) % 3 }
function trendAvailable(item) { return usageAvailable.value && !!trendWindow.value && Array.isArray(item.usage?.token_trend) && item.usage.token_trend.length === 12 }
function trendTotal(item) { return trendAvailable(item) ? item.usage.token_trend.reduce((sum, value) => sum + Math.max(0, Number(value) || 0), 0) : 0 }
function sparkline(item) {
  if (!trendAvailable(item)) return ''
  const values = item.usage.token_trend.map(value => Math.max(0, Number(value) || 0))
  const max = Math.max(1, ...values)
  return values.map((value, i) => `${i ? 'L' : 'M'}${i * 24} ${(42 - value / max * 36).toFixed(2)}`).join(' ')
}
function trendDescription(item) { return trendAvailable(item) ? `近 24 小时 ${formatExact(trendTotal(item))} Token，每 2 小时汇总；${formatLast(trendWindow.value.start_at)} 至 ${formatLast(trendWindow.value.end_at)}` : '近 24 小时趋势暂不可用' }
function formatLastShort(value) { return value ? new Date(value).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) : '从未调用' }
let loadSequence = 0
let refreshTimer
let feedbackTimer
let copySequence = 0
function clearManual() { manualKey.value = '' }
function invalidateCopy() { copySequence++; copying.value = ''; copyFeedback.value = ''; window.clearTimeout(feedbackTimer); clearManual(); manualDialog.value?.close() }
function reset() { invalidateCopy(); editing.value = ''; reveal.value = false; form.value = { name: '', key: '', enabled: true }; message.value = ''; messageError.value = false }
async function openEditor() { await nextTick(); if (!editorDialog.value?.open) editorDialog.value?.showModal() }
function openAdd() { reset(); return openEditor() }
function edit(item) { reset(); editing.value = item.id; form.value = { name: item.name, key: '', enabled: item.enabled }; return openEditor() }
function closeEditor() { if (busy.value) return; editorDialog.value?.close(); reset() }
function onEditorCancel(event) { if (busy.value) event.preventDefault() }
function onEditorClosed() { reset() }
function formatExact(value) { return Math.max(0, Number(value) || 0).toLocaleString('zh-CN') }
function formatTokens(value) { return new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 2 }).format(Math.max(0, Number(value) || 0)) }
function formatLast(value) { return value ? new Date(value).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) : '从未调用' }
function generate() { invalidateCopy(); const bytes = crypto.getRandomValues(new Uint8Array(24)); form.value.key = 'lp_' + Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join(''); reveal.value = true; message.value = ''; messageError.value = false }
function feedback(text) { copyFeedback.value = text; window.clearTimeout(feedbackTimer); feedbackTimer = window.setTimeout(() => { copyFeedback.value = '' }, 3500) }
async function writeClipboard(key, sequence) {
  if (sequence !== copySequence) return
  try { await navigator.clipboard.writeText(key); if (sequence === copySequence) feedback('Key 已复制') }
  catch {
    if (sequence !== copySequence) return
    manualKey.value = key
    await nextTick()
    manualDialog.value?.showModal()
    manualDialog.value?.querySelector('textarea')?.focus()
  }
}
async function copySaved(item) {
  if (copying.value || !item.key_available) return
  const sequence = ++copySequence
  copying.value = item.id
  try { const { key } = await controlFetch(`/api/client-sources/${item.id}/copy-key`, { method: 'POST' }); await writeClipboard(key, sequence) }
  catch (error) { if (sequence === copySequence) feedback(`复制失败：${error.message}`) }
  finally { if (sequence === copySequence) copying.value = '' }
}
async function copyEditorKey() {
  if (form.value.key) await writeClipboard(form.value.key, ++copySequence)
  else if (currentItem.value) await copySaved(currentItem.value)
}
async function load() {
  if (loading.value && items.value.length) return
  loading.value = true
  const sequence = ++loadSequence
  try { const payload = await controlFetch('/api/client-sources'); if (sequence === loadSequence) { items.value = payload.items; usageAvailable.value = payload.usage_available === true; trendWindow.value = payload.trend_window || null; loadError.value = '' } }
  catch (error) { if (sequence === loadSequence) loadError.value = `读取失败：${error.message}` }
  finally { if (sequence === loadSequence) loading.value = false }
}
async function mutate(path, method, payload) {
  ++loadSequence; loading.value = false
  busy.value = true; message.value = ''; messageError.value = false
  try { return await controlFetch(path, jsonOptions(method, payload)) }
  catch (error) { message.value = `保存失败：${error.message}`; messageError.value = true; return null }
  finally { busy.value = false }
}
async function save() {
  if (busy.value) return
  const id = editing.value
  const saved = await mutate('/api/client-sources' + (id ? `/${id}` : ''), id ? 'PUT' : 'POST', { ...form.value })
  if (saved) {
    const previous = items.value.find(item => item.id === saved.id)
    const updated = { ...previous, ...saved }
    items.value = id ? items.value.map(item => item.id === saved.id ? updated : item) : [...items.value, updated]
    closeEditor()
    if (!id) clearFilters()
    feedback(id ? '来源已更新' : '来源已添加，可随时复制 Key')
    await load()
  }
}
async function toggle(item) { const saved = await mutate(`/api/client-sources/${item.id}`, 'PUT', { name: item.name, enabled: !item.enabled }); if (saved) { items.value = items.value.map(row => row.id === saved.id ? { ...row, ...saved } : row); if (editing.value === saved.id) form.value.enabled = saved.enabled } }
async function remove(item) { if (!window.confirm(`删除“${item.name}”？该 Key 的局域网调用将立即失效。`)) return; if (await mutate(`/api/client-sources/${item.id}`, 'DELETE')) { if (editing.value === item.id) reset(); items.value = items.value.filter(row => row.id !== item.id) } }
onMounted(() => { load(); refreshTimer = window.setInterval(() => { if (document.visibilityState === 'visible' && !busy.value && !loading.value) load() }, 15000) })
onBeforeUnmount(() => { loadSequence++; copySequence++; window.clearTimeout(feedbackTimer); window.clearInterval(refreshTimer); clearManual(); form.value.key = '' })
</script>
