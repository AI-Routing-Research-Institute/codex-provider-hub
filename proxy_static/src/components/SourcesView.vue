<template>
  <section id="client-sources-panel" class="client-sources-page" aria-labelledby="sources-title">
    <header class="cs-heading"><div><h2 id="sources-title">调用来源</h2><p>为不同应用配置 Key，在请求记录中快速区分来源。</p></div><span class="cs-shared">Codex / Claude 共用</span></header>
    <div class="cs-access-note"><span class="cs-note-dot"></span><span>局域网调用需要启用的 Key，本机可直接调用。</span><span class="cs-note-secondary">会话识别保持原样</span></div>
    <div class="cs-layout">
      <section class="cs-card cs-registry" aria-label="来源列表">
        <div class="cs-card-heading"><div><h3>应用来源 <span class="cs-count">{{ items.length }}</span></h3><p>每个应用一个 Key，所有聊天均可复用。</p></div><button type="button" class="cs-text-button" :disabled="loading || busy" @click="load">刷新</button></div>
        <div v-if="loadError" class="cs-empty cs-error" role="alert"><strong>暂时无法读取来源</strong><p>{{ loadError }}</p><button type="button" class="secondary-button" @click="load">重新读取</button></div>
        <div v-else-if="loading && !items.length" class="cs-empty" role="status">正在读取来源…</div>
        <div v-else-if="!items.length" class="cs-empty"><span class="cs-empty-icon" aria-hidden="true">＋</span><strong>添加第一个调用来源</strong><p>填写右侧的应用名称并生成 Key，<br>再将 Key 填入客户端的 API Key 设置。</p></div>
        <div v-else class="cs-source-list">
          <div v-for="item in items" :key="item.id" class="cs-source-row" :class="{ 'is-editing': editing === item.id, 'is-disabled': !item.enabled }">
            <span class="cs-app-mark" aria-hidden="true">{{ item.name.slice(0, 1) }}</span>
            <div class="cs-source-copy"><strong>{{ item.name }}</strong><span><span class="cs-state" :class="{ 'is-enabled': item.enabled }">{{ item.enabled ? '已启用' : '已停用' }}</span><code title="Key 指纹，用于区分不同 Key">{{ item.fingerprint }}</code></span></div>
            <div class="cs-row-actions"><button type="button" class="cs-text-button" :disabled="busy" @click="edit(item)">编辑</button><button type="button" class="cs-text-button" :disabled="busy" @click="toggle(item)">{{ item.enabled ? '停用' : '启用' }}</button><button type="button" class="cs-text-button cs-delete" :disabled="busy" @click="remove(item)">删除</button></div>
          </div>
        </div>
        <div class="cs-list-footer">Key 仅用于识别应用及局域网访问，供应商认证保持不变。</div>
      </section>
      <form class="cs-card cs-editor" @submit.prevent="save">
        <div class="cs-card-heading"><div><h3>{{ editing ? '编辑来源' : '新增来源' }}</h3><p>{{ editing ? '修改名称或替换这个应用的 Key。' : '给应用一个清晰易认的名称。' }}</p></div><button v-if="editing" type="button" class="cs-text-button" :disabled="busy" @click="reset">取消</button></div>
        <div class="cs-form-body">
          <label class="cs-field"><span>应用名称</span><input v-model="form.name" maxlength="80" required placeholder="例如 Cherry Studio、手机助手" :disabled="busy" /></label>
          <div class="cs-field"><div class="cs-field-heading"><label for="source-key">来源 Key</label><button type="button" class="cs-text-button" :disabled="busy" @click="generate">生成 Key</button></div><div class="cs-key-input"><input id="source-key" v-model="form.key" :type="reveal ? 'text' : 'password'" autocomplete="new-password" :required="!editing" minlength="16" maxlength="512" :placeholder="editing ? '留空保留原 Key' : '粘贴已有 Key，或点击生成'" :disabled="busy" /><button type="button" :disabled="busy" @click="reveal = !reveal">{{ reveal ? '隐藏' : '显示' }}</button></div><small>{{ editing ? '替换后，旧 Key 将立即失效。' : '支持自行填写，至少 16 个非空白英文字符或数字。' }}</small></div>
          <div v-if="form.key" class="cs-key-note"><span>保存前请复制，Key 只在此处显示。</span><button type="button" class="cs-text-button" @click="copyKey">复制 Key</button></div>
          <label class="cs-enabled"><span><strong>启用来源</strong><small>允许此 Key 的局域网调用</small></span><input v-model="form.enabled" type="checkbox" :disabled="busy" /></label>
          <p v-if="message" role="status" class="cs-message">{{ message }}</p>
        </div>
        <div class="cs-form-footer"><button type="submit" class="primary-button" :disabled="busy">{{ busy ? '保存中…' : editing ? '保存修改' : '添加来源' }}</button></div>
      </form>
    </div>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
const items = ref([])
const loading = ref(true)
const loadError = ref('')
const busy = ref(false)
const message = ref('')
const editing = ref('')
const reveal = ref(false)
const form = ref({ name: '', key: '', enabled: true })
function reset() { editing.value = ''; reveal.value = false; form.value = { name: '', key: '', enabled: true } }
function edit(item) { editing.value = item.id; reveal.value = false; form.value = { name: item.name, key: '', enabled: item.enabled } }
function generate() { const bytes = crypto.getRandomValues(new Uint8Array(24)); form.value.key = 'lp_' + Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join(''); reveal.value = true }
async function copyKey() { try { await navigator.clipboard.writeText(form.value.key); message.value = 'Key 已复制，请保存在客户端。' } catch { reveal.value = true; message.value = '请选中 Key 手动复制。' } }
async function load() { loading.value = true; loadError.value = ''; try { items.value = (await controlFetch('/api/client-sources')).items } catch (error) { loadError.value = `读取失败：${error.message}` } finally { loading.value = false } }
async function mutate(path, method, payload) {
  busy.value = true; message.value = ''
  try { await controlFetch(path, jsonOptions(method, payload)); return true }
  catch (error) { message.value = `保存失败：${error.message}`; return false }
  finally { busy.value = false }
}
async function save() {
  const id = editing.value
  if (await mutate('/api/client-sources' + (id ? `/${id}` : ''), id ? 'PUT' : 'POST', { ...form.value })) {
    reset(); await load(); message.value = '调用来源已保存，即时生效。'
  }
}
async function toggle(item) { if (await mutate(`/api/client-sources/${item.id}`, 'PUT', { name: item.name, enabled: !item.enabled })) { if (editing.value === item.id) reset(); await load() } }
async function remove(item) { if (!window.confirm(`删除“${item.name}”？该 Key 的局域网调用将立即失效。`)) return; if (await mutate(`/api/client-sources/${item.id}`, 'DELETE')) { if (editing.value === item.id) reset(); await load() } }
onMounted(load)
</script>

