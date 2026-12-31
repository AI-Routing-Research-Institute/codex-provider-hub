<template>
  <section id="client-sources-panel" class="client-sources-page studio-sources" aria-labelledby="sources-title">
    <div class="cs-content">
      <div class="studio-page">
        <div class="title">
          <div class="page-heading">
            <h1 id="sources-title">调用来源</h1>
            <button class="iconbtn" type="button" title="刷新来源" aria-label="刷新来源" :disabled="busy || loading" @click="load"><StudioIcon name="rotate" /></button>
            <span class="page-description" title="局域网访问需要启用的来源 Key，本机可直接调用。调用次数含失败和进行中的请求，Token 在结束后计入。">按调用来源汇总 · 含已停用来源</span>
          </div>
          <div class="tools">
            <span class="shared">Codex / Claude 共用</span>
            <button class="action primary" type="button" :disabled="busy" @click="openAdd"><StudioIcon name="plus" />新增</button>
          </div>
        </div>
        <div class="panel stats overview four" aria-label="来源用量概览" :aria-busy="loading">
          <div><span>累计 Token</span><b :title="summaryAvailable ? formatExact(summary.totalTokens) : ''">{{ summaryAvailable ? formatTokenCount(summary.totalTokens) : '—' }}</b></div>
          <div><span>累计调用</span><b>{{ summaryAvailable ? formatExact(summary.requestCount) : '—' }}</b></div>
          <div><span>已启用</span><b class="green">{{ loadError ? '—' : summary.enabledCount }}</b></div>
          <div><span>已停用</span><b>{{ loadError ? '—' : items.length - summary.enabledCount }}</b></div>
        </div>
        <div class="pair src-filter">
          <div class="tabs" role="group" aria-label="来源状态筛选">
            <button v-for="option in filters" :key="option.id" type="button" class="tab" :class="{active:filter === option.id}"
              :aria-pressed="filter === option.id" @click="filter = option.id">
              {{ option.label }}<b>{{ option.id === 'all' ? items.length : option.id === 'enabled' ? summary.enabledCount : items.length - summary.enabledCount }}</b>
            </button>
          </div>
          <label class="directory-search">
            <StudioIcon name="search" /><input v-model="search" type="search" placeholder="搜索来源名称" aria-label="搜索来源名称" />
            <button v-if="search" type="button" class="iconbtn" aria-label="清空搜索" @click="search = ''"><StudioIcon name="close" /></button>
          </label>
        </div>
        <div v-if="messageError && !editing && !editorDialog?.open" role="alert" class="tip warn">{{ message }}</div>
        <div v-if="loadError" class="empty" role="alert">{{ loadError }}<button class="link" @click="load">重新读取</button></div>
        <div v-else-if="loading && !items.length" class="empty" role="status">正在读取来源…</div>
        <div v-else-if="!items.length" class="empty">还没有调用来源<button class="link" @click="openAdd">新增来源</button></div>
        <div v-else-if="!visibleItems.length" class="empty">没有匹配的调用来源<button class="link" @click="clearFilters">清空筛选</button></div>
        <div v-else class="src-grid">
          <article v-for="item in visibleItems" :key="item.id" class="panel src" :aria-label="item.name + ' 来源'">
            <div class="identity">
              <span class="medal" :class="marks.get(item.id).tone"><StudioIcon :name="marks.get(item.id).icon" /></span>
              <div class="twice"><strong class="ell" :title="item.name">{{ item.name }}</strong><small :title="'Key 指纹 ' + item.fingerprint">指纹 · {{ item.fingerprint }}</small></div>
              <span class="tagstate" :class="item.enabled ? 'green' : 'ash'">{{ item.enabled ? '已启用' : '已停用' }}</span>
            </div>
            <div class="src-nums">
              <div :title="usageAvailable ? tokenDetail(item.usage) : '统计不可用'"><small>累计 Token</small><b>{{ usageAvailable ? formatTokenCount(item.usage?.total_tokens) : '—' }}</b></div>
              <div><small>调用次数</small><b>{{ usageAvailable ? formatExact(item.usage?.request_count) : '—' }}</b></div>
              <div :title="usageAvailable ? formatLast(item.usage?.last_requested_at) : '统计不可用'"><small>最后调用</small><b>{{ usageAvailable ? relativeTime(item.usage?.last_requested_at) : '—' }}</b></div>
            </div>
            <div class="pair src-ops">
              <button type="button" class="link" :disabled="busy || !!copying || !item.key_available"
                :title="item.key_available ? '复制已保存的 Key' : '旧记录仅有摘要，编辑并填回原 Key 后可复制'" @click="copySaved(item)">
                <StudioIcon name="copy" />{{ copying === item.id ? '读取中' : '复制 Key' }}
              </button>
              <div class="flex">
                <button type="button" class="editbtn" :disabled="busy" @click="edit(item)"><StudioIcon name="edit" />编辑</button>
                <button type="button" class="editbtn" :class="{ green: !item.enabled }" :disabled="busy" @click="toggle(item)">{{ item.enabled ? '停用' : '启用' }}</button>
              </div>
            </div>
          </article>
        </div>
      </div>
      <dialog ref="editorDialog" class="cs-editor-dialog" aria-labelledby="source-editor-title" @cancel="onEditorCancel" @close="onEditorClosed">
        <form class="cs-card cs-editor" @submit.prevent="save">
          <div class="cs-card-heading"><div><h3 id="source-editor-title">{{ editing ? '编辑来源' : '新增来源' }}</h3><p>{{ editing ? '更新应用名称、Key 或启用状态。' : '为常用应用分配一个专属 Key。' }}</p></div><button type="button" class="cs-icon-button" aria-label="关闭来源表单" :disabled="busy" @click="closeEditor"><UiIcon name="close" /></button></div>
          <div class="cs-form-body">
            <label class="cs-field"><span>应用名称</span><input v-model="form.name" maxlength="80" required autofocus placeholder="例如 OpenClaw、Cherry Studio" :disabled="busy" /></label>
            <div class="cs-field"><div class="cs-field-heading"><label for="source-key">来源 Key</label><button type="button" class="cs-text-button" :disabled="busy" @click="generate"><UiIcon name="refresh" :size="12" />{{ form.key ? '重新生成' : '生成 Key' }}</button></div><div class="cs-key-input"><input id="source-key" v-model="form.key" :type="reveal ? 'text' : 'password'" autocomplete="new-password" :required="!editing" minlength="16" maxlength="512" :placeholder="editing ? '留空保留原 Key' : '粘贴 Key，或点击上方生成'" :disabled="busy" /><button type="button" :disabled="busy" :aria-label="reveal ? '隐藏 Key' : '显示 Key'" @click="reveal = !reveal"><UiIcon :name="reveal ? 'eyeOff' : 'eye'" :size="16" /></button></div><div class="cs-key-tools"><small>{{ editing ? (currentItem?.key_available ? '替换 Key 后，旧 Key 将失效。' : '旧记录需填回原 Key 补存，或生成新 Key。') : '保存后仍可复制，无需提前备份。' }}</small><button type="button" class="cs-text-button" :disabled="busy || !!copying || (!form.key && !currentItem?.key_available)" @click="copyEditorKey"><UiIcon name="copy" :size="13" />复制 Key</button></div></div>
            <label class="cs-enabled"><span><strong>启用来源</strong><small>允许此 Key 的局域网调用</small></span><input v-model="form.enabled" type="checkbox" :disabled="busy" /></label>
          </div>
          <div class="cs-form-footer">
            <button v-if="currentItem" type="button" class="cs-text-button cs-delete" :disabled="busy" @click="remove(currentItem)">删除来源</button>
            <p role="status" aria-live="polite" class="cs-message" :class="{ 'is-error': messageError }">{{ message || copyFeedback }}</p>
            <button type="button" class="cs-text-button" :disabled="busy" @click="closeEditor">取消</button>
            <button type="submit" class="primary-button" :disabled="busy">{{ busy ? '保存中…' : editing ? '保存修改' : '添加来源' }}</button></div>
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
import { formatTokenCount } from '../token-format.js'
import UiIcon from './ui/UiIcon.vue'
import StudioIcon from './StudioIcon.vue'

const items = ref([])
const loading = ref(true)
const usageAvailable = ref(false)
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
const summaryAvailable = computed(() => usageAvailable.value && !loadError.value)
const sourceStyles = [
  { icon: 'device', tone: 'lav' }, { icon: 'box', tone: 'teal' }, { icon: 'pulse', tone: 'orange' },
  { icon: 'terminal', tone: 'azure' }, { icon: 'phone', tone: 'rose' }, { icon: 'gear', tone: 'slate' },
]
const marks = computed(() => new Map(items.value.map((item, i) => [item.id, sourceStyles[i % sourceStyles.length]])))
function relativeTime(value) {
  if (!value) return '从未调用'
  const minutes = Math.floor((Date.now() - new Date(value).getTime()) / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return minutes + ' 分钟前'
  if (minutes < 1440) return Math.floor(minutes / 60) + ' 小时前'
  return new Date(value).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
}
function tokenDetail(usage) {
  return '累计 ' + formatExact(usage?.total_tokens) + ' · 输入 ' + formatExact(usage?.input_tokens) + ' · 输出 ' + formatExact(usage?.output_tokens)
}
function clearFilters() { search.value = ''; filter.value = 'all' }
let loadSequence = 0
let refreshTimer
let feedbackTimer
let copySequence = 0
function clearManual() { manualKey.value = '' }
function invalidateCopy() { copySequence++; copying.value = ''; copyFeedback.value = ''; window.clearTimeout(feedbackTimer); clearManual(); manualDialog.value?.close() }
function reset() { invalidateCopy(); editing.value = ''; reveal.value = false; form.value = { name: '', key: '', enabled: true }; message.value = ''; messageError.value = false }
async function openEditor() { await nextTick(); if (!editorDialog.value?.open) editorDialog.value?.showModal() }
function openAdd() { reset(); generate(); return openEditor() }
function edit(item) { reset(); editing.value = item.id; form.value = { name: item.name, key: '', enabled: item.enabled }; return openEditor() }
function closeEditor() { if (busy.value) return; editorDialog.value?.close(); reset() }
function onEditorCancel(event) { if (busy.value) event.preventDefault() }
function onEditorClosed() { if (!editorDialog.value?.open) reset() }
function formatExact(value) { return Math.max(0, Number(value) || 0).toLocaleString('zh-CN') }
function formatLast(value) { return value ? new Date(value).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) : '从未调用' }
function generate() { invalidateCopy(); const bytes = crypto.getRandomValues(new Uint8Array(24)); form.value.key = 'sk-' + Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join(''); reveal.value = false; message.value = ''; messageError.value = false }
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
    if (!id) clearFilters()
    feedback(id ? '来源已更新' : '来源已添加，可随时复制 Key')
    await load()
  }
}
async function toggle(item) { const saved = await mutate(`/api/client-sources/${item.id}`, 'PUT', { name: item.name, enabled: !item.enabled }); if (saved) { items.value = items.value.map(row => row.id === saved.id ? { ...row, ...saved } : row); if (editing.value === saved.id) form.value.enabled = saved.enabled } }
async function remove(item) { if (!window.confirm(`删除“${item.name}”？该 Key 的局域网调用将立即失效。`)) return; if (await mutate(`/api/client-sources/${item.id}`, 'DELETE')) { if (editing.value === item.id) closeEditor(); items.value = items.value.filter(row => row.id !== item.id) } }
onMounted(() => { load(); refreshTimer = window.setInterval(() => { if (document.visibilityState === 'visible' && !busy.value && !loading.value) load() }, 15000) })
onBeforeUnmount(() => { loadSequence++; copySequence++; window.clearTimeout(feedbackTimer); window.clearInterval(refreshTimer); clearManual(); form.value.key = '' })
</script>
