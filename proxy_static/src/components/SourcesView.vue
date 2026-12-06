<template>
  <section id="client-sources-panel" class="client-sources-page" aria-labelledby="sources-title">
    <div class="cs-content">
      <header class="cs-heading"><div><span class="cs-eyebrow">应用接入</span><h2 id="sources-title">调用来源 <span class="cs-count">{{ items.length }}</span></h2><p>独立 Key，清晰识别每个应用的请求。</p></div><span class="cs-shared"><UiIcon name="monitor" :size="14" /> Codex / Claude 共用</span></header>
      <div class="cs-access-note"><UiIcon name="info" :size="15" /><span>局域网调用需要启用的 Key，本机可直接调用。</span><span class="cs-note-secondary">会话识别保持原样</span></div>
      <section class="cs-card cs-registry" aria-label="来源列表">
        <div class="cs-card-heading"><div><h3>已配置的应用</h3><p>累计统计 · Codex / Claude 合并 · 每 15 秒更新</p></div><div class="cs-list-actions"><button type="button" class="primary-button cs-add-button" :disabled="busy" @click="openAdd"><UiIcon name="plus" :size="14" />新增来源</button><button type="button" class="cs-icon-button" title="刷新来源" aria-label="刷新来源" :disabled="loading || busy" @click="load"><UiIcon name="refresh" /></button></div></div>
        <div v-if="loadError" class="cs-empty cs-error" role="alert"><strong>暂时无法读取来源统计</strong><p>{{ loadError }}</p><button type="button" class="secondary-button" @click="load">重新读取</button></div>
        <div v-else-if="loading && !items.length" class="cs-empty" role="status">正在读取来源…</div>
        <div v-else-if="!items.length" class="cs-empty"><span class="cs-empty-icon" aria-hidden="true"><UiIcon name="plus" :size="22" /></span><strong>连接你的第一个应用</strong><p>点击新增来源，生成并保存 Key，<br>然后复制到客户端的 API Key 设置。</p><button type="button" class="secondary-button" @click="openAdd">新增来源</button></div>
        <div v-else class="cs-table-shell">
          <table class="cs-source-table">
            <thead><tr><th scope="col">应用来源</th><th scope="col" class="cs-number">累计 Token</th><th scope="col" class="cs-number">调用次数</th><th scope="col">最后调用</th><th scope="col" class="cs-actions-heading">操作</th></tr></thead>
            <tbody><tr v-for="item in items" :key="item.id" class="cs-source-row">
              <td><div class="cs-app-cell"><span class="cs-app-mark" aria-hidden="true">{{ Array.from(item.name)[0] }}</span><div class="cs-source-copy"><strong>{{ item.name }}</strong><span><span class="cs-state" :class="{ 'is-enabled': item.enabled }">{{ item.enabled ? '已启用' : '已停用' }}</span><code title="Key 指纹">{{ item.fingerprint }}</code><span v-if="!item.key_available" class="cs-legacy">需补存 Key</span></span></div></div></td>
              <td class="cs-number"><span class="cs-mobile-label">累计 Token</span><strong :title="formatExact(item.usage?.total_tokens)">{{ usageAvailable ? formatTokens(item.usage?.total_tokens) : '—' }}</strong><small v-if="usageAvailable">输入 {{ formatTokens(item.usage?.input_tokens) }} / 输出 {{ formatTokens(item.usage?.output_tokens) }}</small></td>
              <td class="cs-number"><span class="cs-mobile-label">调用次数</span><strong>{{ usageAvailable ? formatExact(item.usage?.request_count) : '—' }}</strong><small>次请求</small></td>
              <td class="cs-last-call"><span class="cs-mobile-label">最后调用</span><span :title="formatLast(item.usage?.last_requested_at)">{{ usageAvailable ? formatLast(item.usage?.last_requested_at) : '统计不可用' }}</span></td>
              <td><div class="cs-row-actions"><button type="button" class="cs-copy-button" :disabled="busy || !!copying || !item.key_available" :title="item.key_available ? '复制已保存的 Key' : '旧记录仅有摘要，编辑并填回原 Key 后可复制'" @click="copySaved(item)"><UiIcon name="copy" :size="14" />{{ copying === item.id ? '读取中' : '复制 Key' }}</button><button type="button" class="cs-text-button" :disabled="busy" @click="edit(item)">编辑</button><button type="button" class="cs-text-button" :disabled="busy" @click="toggle(item)">{{ item.enabled ? '停用' : '启用' }}</button><button type="button" class="cs-icon-button cs-delete" :aria-label="`删除 ${item.name}`" title="删除来源" :disabled="busy" @click="remove(item)"><UiIcon name="trash" :size="15" /></button></div></td>
            </tr></tbody>
          </table>
        </div>
        <div class="cs-list-footer"><span class="cs-status-dot"></span><span>调用含失败与进行中的请求，Token 在结束后计入。累计从已有保留记录起，之后持续保存。</span></div>
      </section>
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
  try { const payload = await controlFetch('/api/client-sources'); if (sequence === loadSequence) { items.value = payload.items; usageAvailable.value = payload.usage_available === true; loadError.value = '' } }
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
    feedback(id ? '来源已更新' : '来源已添加，可随时复制 Key')
    await load()
  }
}
async function toggle(item) { const saved = await mutate(`/api/client-sources/${item.id}`, 'PUT', { name: item.name, enabled: !item.enabled }); if (saved) { items.value = items.value.map(row => row.id === saved.id ? { ...row, ...saved } : row); if (editing.value === saved.id) form.value.enabled = saved.enabled } }
async function remove(item) { if (!window.confirm(`删除“${item.name}”？该 Key 的局域网调用将立即失效。`)) return; if (await mutate(`/api/client-sources/${item.id}`, 'DELETE')) { if (editing.value === item.id) reset(); items.value = items.value.filter(row => row.id !== item.id) } }
onMounted(() => { load(); refreshTimer = window.setInterval(() => { if (document.visibilityState === 'visible' && !busy.value && !loading.value) load() }, 15000) })
onBeforeUnmount(() => { loadSequence++; copySequence++; window.clearTimeout(feedbackTimer); window.clearInterval(refreshTimer); clearManual(); form.value.key = '' })
</script>
