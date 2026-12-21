<template>
  <div id="providers-view" class="workspace view-panel provider-workspace">
    <section class="provider-pane" aria-labelledby="providers-title">
      <div class="provider-page-head">
        <div class="provider-page-copy">
          <h2 id="providers-title">供应商</h2>
          <p class="provider-count">{{ loading ? '正在读取供应商...' : `共 ${visibleProviders.length} 个供应商 · 当前使用 ${currentProvider?.name || '—'} · ${backupProviderCount} 个备用` }}</p>
        </div>
        <div class="provider-toolbar">
          <div class="provider-toolbar-filters">
            <div class="time-window-control usage-window-wrap">
              <TimeRangeSelect v-model="usageWindow" aria-label="Token 统计时间范围" title="Token 统计时间范围" icon="clock" :options="usageWindowOptions" :initial-range="customRange" @change="loadStatus" @apply="applyCustomRange" />
            </div>
            <label class="search"><span class="visually-hidden">搜索供应商</span><UiIcon class="search-icon" name="search" /><input v-model="query" type="search" placeholder="搜索名称或地址" autocomplete="off" /></label>
          </div>
          <button class="provider-failover-toggle" type="button" role="switch" :aria-checked="String(failoverEnabled)" :disabled="failoverSaving" @click="toggleFailover">
            <span class="provider-failover-copy"><strong>备用节点切换</strong><small>{{ failoverSaving ? '正在保存...' : failoverEnabled ? '失败后自动切换' : '自动切换已关闭' }}</small></span>
            <span class="provider-failover-track" aria-hidden="true"><span /></span>
          </button>
          <button v-if="providers.length" class="secondary-button" type="button" :aria-pressed="manageMode" @click="toggleManagement">{{ manageMode ? '完成' : '管理' }}</button>
          <button class="icon-button" type="button" title="刷新供应商和用量" aria-label="刷新供应商和用量" @click="loadStatus"><UiIcon name="refresh" /></button>
        </div>
      </div>

      <div v-if="manageMode" class="provider-management-bar">
        <div class="provider-management-heading"><strong>供应商管理</strong><span>拖动卡片调整顺序；备用节点按此顺序尝试</span></div>
        <div v-if="catalogEnabled" class="provider-catalog-controls">
          <button class="secondary-button provider-add-button" type="button" @click="openCreate"><UiIcon name="plus" />新增</button>
          <div class="provider-import-actions">
            <label class="provider-import-mode"><span>导入方式</span><UiSelect v-model="importMode" aria-label="CCS 导入方式" :options="importModeOptions" /></label>
            <button class="secondary-button" type="button" @click="importProviders">导入 CCS</button>
          </div>
        </div>
      </div>

      <div class="usage-summary" aria-live="polite">
        <div class="usage-metric total"><span>Token 总量 · {{ usageWindowLabel }}</span><strong>{{ formatTokenCount(usage.total_tokens) }}</strong></div>
        <div class="usage-metric"><span>输入</span><strong>{{ formatTokenCount(usage.input_tokens) }}</strong></div>
        <div class="usage-metric"><span>输出</span><strong>{{ formatTokenCount(usage.output_tokens) }}</strong></div>
        <div class="usage-metric"><span>缓存</span><strong>{{ formatTokenCount(usage.cached_tokens) }}</strong></div>
        <div class="usage-estimate-wrap"><span v-if="usage.estimated_requests" id="usage-estimated-note">含估算请求</span><button class="usage-share-button" type="button" title="生成今日 Token 分享卡片" aria-label="生成今日 Token 分享卡片" @click="shareCardOpen = true"><UiIcon name="share" />分享卡片</button></div>
      </div>

      <div class="provider-grid-heading"><strong>{{ manageMode ? '供应商管理' : '供应商目录' }}</strong><span>{{ manageMode ? '操作菜单可编辑、隐藏或设置备用节点' : '点击卡片或名称切换当前供应商' }}</span></div>
      <div class="provider-cards" :class="{ managing: manageMode }" aria-live="polite">
        <article v-for="provider in filteredProviders" :key="provider.provider_id" class="provider-card" :class="{ current: provider.current, managing: manageMode, 'hidden-provider': provider.hidden, dragging: draggedId === provider.provider_id }" :draggable="manageMode && !query" @dragstart="startDrag(provider)" @dragend="draggedId = ''" @dragover.prevent @drop.prevent="dropProvider(provider)" @click="!manageMode && !provider.current && selectProvider(provider)">
          <span v-if="manageMode" class="provider-card-drag" aria-hidden="true"><UiIcon name="grip" /></span>
          <div class="provider-card-top">
            <div class="provider-card-copy">
              <div class="provider-card-name-line">
                <button class="provider-select" type="button" :disabled="provider.current || manageMode || switchingId === provider.provider_id" @click.stop="selectProvider(provider)"><strong>{{ provider.name }}</strong></button>
                <span v-if="provider.backup_enabled" class="backup-badge">备用节点</span>
              </div>
              <code class="provider-card-endpoint">{{ provider.endpoint || '未提供地址' }}</code>
            </div>
            <div class="provider-card-top-actions">
              <span class="provider-card-state" :class="{ current: provider.current, concealed: provider.hidden, missing: !provider.has_credentials }"><i class="dot" />{{ provider.current ? '当前使用' : provider.hidden ? '已隐藏' : provider.has_credentials ? '已配置' : '缺少认证' }}</span>
              <button v-if="manageMode" class="provider-more-button" type="button" aria-haspopup="menu" aria-controls="provider-actions-menu" :aria-expanded="actionMenuProvider?.provider_id === provider.provider_id" :aria-label="`打开 ${provider.name} 操作菜单`" @click.stop="toggleProviderActions(provider, $event.currentTarget)">⋯</button>
            </div>
          </div>

          <div class="provider-card-stats">
            <button class="provider-card-stat provider-token-cell" type="button" :disabled="!providerUsage(provider.provider_id).request_count" @click.stop="openUsageHistory(provider, $event.currentTarget)">
              <span>Token</span><strong :class="providerUsage(provider.provider_id).total_tokens ? 'provider-token-value' : 'provider-token-zero'">{{ formatTokenCount(providerUsage(provider.provider_id).total_tokens) }}</strong>
            </button>
            <div class="provider-card-stat provider-request-cell">
              <span>请求</span><strong>{{ providerUsage(provider.provider_id).request_count || 0 }} 次</strong>
              <button v-if="provider.active_requests" class="active-badge" type="button" :disabled="manageMode" :title="sessionNames(provider)" @click.stop="$emit('navigate-requests', provider.provider_id)">{{ provider.active_requests }} 活动</button>
            </div>
            <div class="provider-card-stat"><span>最近调用</span><strong>{{ formatProviderRecent(provider.provider_id) }}</strong></div>
          </div>

          <div v-if="showLaunchCommand || showStatusUpload || provider.draining_requests" class="provider-card-footer">
            <div class="provider-meta">
              <button v-if="showLaunchCommand" class="copy-command" type="button" title="复制临时启动命令" @click.stop="copyLaunchCommand(provider)">临时启动</button>
              <button v-if="showStatusUpload && provider.status_upload_supported" class="copy-command status-upload-button" type="button" @click.stop="openStatusUpload(provider)">上传检测</button>
            </div>
            <span v-if="provider.draining_requests" class="provider-draining-count">{{ provider.draining_requests }} 个旧请求</span>
          </div>
        </article>
        <div v-if="!filteredProviders.length" class="provider-empty">{{ loading ? '正在读取供应商...' : '没有匹配的供应商' }}</div>
      </div>
    </section>

    <aside class="routing-panel" aria-labelledby="routing-title">
      <div class="routing-heading"><h2 id="routing-title">当前路由</h2><span class="live-pill"><span class="dot" />即时生效</span></div>
      <div class="route-provider"><small>新请求将转发到</small><strong>{{ currentProvider?.name || '正在读取' }}</strong><code>{{ currentProvider?.endpoint || '—' }}</code></div>
      <div class="metric-list">
        <div class="metric"><span>活动请求</span><strong>{{ status.active_requests || 0 }}</strong></div>
        <div class="metric"><span>上次请求</span><strong>{{ lastRequestLabel }}</strong></div>
        <div class="metric"><span>认证信息</span><strong>{{ currentProvider?.has_credentials ? '已安全读取' : '缺失' }}</strong></div>
        <div class="metric"><span>请求协议</span><strong>{{ wireApiLabel }}</strong></div>
        <div class="metric"><span>自动恢复</span><strong>{{ status.retry?.enabled === false ? '已关闭' : '已启用' }}</strong></div>
      </div>
      <div class="recovery" :class="{ active: status.retry?.active?.length, blocked: status.retry?.circuit_open?.length }">
        <div class="recovery-heading"><strong>{{ recoveryTitle }}</strong><button v-if="hasRecoveryDetails" ref="recoveryDetailsButton" class="recovery-details-button" type="button" aria-label="查看最近 24 小时恢复记录" :aria-expanded="recoveryPopoverOpen" @click.stop="toggleRecoveryDetails">i</button></div>
        <span class="recovery-copy">{{ recoveryDescription }}</span>
      </div>
      <div v-if="status.active_requests" class="routing-notice"><strong>有 {{ status.active_requests }} 个请求仍在处理中</strong><span>切换路由不会中断已经开始的流式响应。</span></div>
      <div v-if="drainingRequests" class="draining"><strong>{{ drainingRequests }} 个旧请求正在收尾</strong><span>旧连接结束后会自动清理。</span></div>
    </aside>

    <Teleport to="body">
      <div v-if="actionMenuProvider" id="provider-actions-menu" ref="providerActionsPopover" class="provider-actions-popover" :style="providerActionsStyle" role="menu" aria-label="供应商操作" @click.stop>
        <div class="provider-actions-heading"><strong>{{ actionMenuProvider.name }} · 操作</strong><button class="provider-actions-close" type="button" aria-label="关闭菜单" @click="closeProviderActions(true)">×</button></div>
        <button class="provider-action-option" type="button" role="menuitem" :disabled="actionMenuProvider.current" @click="runProviderAction('switch')">{{ actionMenuProvider.current ? '当前正在使用' : '切换到此供应商' }}</button>
        <button class="provider-action-option" type="button" role="menuitem" :disabled="!actionMenuProvider.backup_enabled && (!actionMenuProvider.has_credentials || actionMenuProvider.compatible === false)" @click="runProviderAction('backup')">{{ actionMenuProvider.backup_enabled ? '移出备用节点' : '设为备用节点' }}</button>
        <button v-if="catalogEnabled" class="provider-action-option" type="button" role="menuitem" @click="runProviderAction('edit')">编辑供应商</button>
        <button v-if="catalogEnabled" class="provider-action-option" type="button" role="menuitem" @click="runProviderAction('mapping')">模型映射{{ actionMenuProvider.model_mapping_count ? `（${actionMenuProvider.model_mapping_count}）` : '' }}</button>
        <button class="provider-action-option" type="button" role="menuitem" :disabled="actionMenuProvider.current" @click="runProviderAction('hide')">{{ actionMenuProvider.hidden ? '恢复显示' : '隐藏供应商' }}</button>
        <button v-if="catalogEnabled" class="provider-action-option danger" type="button" role="menuitem" :disabled="actionMenuProvider.current" :title="actionMenuProvider.current ? '请先切换到其他供应商' : '永久删除本地供应商'" @click="runProviderAction('delete')">{{ actionMenuProvider.current ? '删除供应商（请先切换）' : '删除供应商' }}</button>
      </div>
    </Teleport>
    <dialog class="provider-editor" :open="editorOpen" aria-labelledby="provider-editor-title">
      <form method="dialog" @submit.prevent="saveProvider">
        <div class="provider-editor-heading"><div><strong id="provider-editor-title">{{ editingId ? '编辑供应商' : '供应商' }}</strong><span>{{ editingId ? '修改本地供应商' : '新增本地供应商' }}</span></div><button class="usage-history-close" type="button" aria-label="关闭供应商编辑" @click="closeEditor"><UiIcon name="close" /></button></div>
        <label class="provider-editor-field"><span>名称</span><input v-model.trim="form.name" type="text" maxlength="240" required autocomplete="off" /></label>
        <label class="provider-editor-field"><span>Base URL</span><input v-model.trim="form.base_url" type="url" required spellcheck="false" autocomplete="off" placeholder="https://api.example.com/v1" /></label>
        <div v-if="editingId" class="provider-key-manager">
          <div class="provider-key-heading"><span>API Key</span><small>{{ editingId ? `${keyEntries.length} 条，默认隐藏` : '新增时填写首条 Key' }}</small></div>
          <div v-if="editingId && keyEntries.length" class="provider-key-list">
            <div v-for="key in keyEntries" :key="key.id" class="provider-key-row">
              <span class="provider-key-mask"><strong v-if="key.label">{{ key.label }}</strong><code>{{ revealedKeyId === key.id ? revealedKeyValue : key.masked }}</code></span>
              <span v-if="key.primary" class="provider-key-primary">优先</span>
              <span class="provider-key-actions">
                <button v-if="revealedKeyId !== key.id" class="text-button" type="button" @click="revealKey(key)">查看</button>
                <button v-else class="text-button" type="button" @click="revealedKeyId = ''; revealedKeyValue = ''">隐藏</button>
                <button v-if="!key.primary" class="text-button" type="button" @click="setPrimaryKey(key)">设为优先</button>
                <button class="provider-key-order" type="button" :disabled="keyEntries[0]?.id === key.id || keySaving" title="上移" @click="moveKey(key, -1)">↑</button>
                <button class="provider-key-order" type="button" :disabled="keyEntries[keyEntries.length - 1]?.id === key.id || keySaving" title="下移" @click="moveKey(key, 1)">↓</button>
                <button class="icon-button provider-key-remove" type="button" title="移除 API Key" aria-label="移除 API Key" @click="removeKey(key)"><UiIcon name="close" /></button>
              </span>
            </div>
          </div>
          <div class="provider-key-entry">
            <label class="provider-editor-field provider-key-input"><span>添加 API Key</span><textarea v-model="newKeys" rows="2" spellcheck="false" placeholder="粘贴一条或多条 Key，每行一条" /></label>
            <button v-if="editingId" class="secondary-button provider-key-add" type="button" :disabled="keySaving || !newKeys.trim()" @click="addKeys">{{ keySaving ? '保存中...' : '添加 Key' }}</button>
          </div>
          <label class="provider-editor-check provider-clear-key"><input v-model="form.clear_api_key" type="checkbox" /><span><strong>清空已保存的 API Key</strong><small>保存后会删除当前供应商的全部 Key</small></span></label>
        </div>
        <label v-else class="provider-editor-field provider-editor-field-wide"><span>API Key</span><input v-model="form.api_key" type="password" autocomplete="new-password" placeholder="新增时填写 API Key" /></label>
        <details class="provider-editor-advanced"><summary>高级设置</summary>
          <label class="provider-editor-field"><span>Wire API</span><UiSelect v-model="form.wire_api" aria-label="Wire API" :options="wireApiOptions" /></label>
          <label class="provider-editor-field"><span>请求传输方式</span><UiSelect v-model="form.transport" aria-label="请求传输方式" :options="transportOptions" /></label>
          <label class="provider-editor-field"><span>启动默认模型 <small>转发时不覆盖客户端模型</small></span><input v-model.trim="form.model" type="text" maxlength="240" spellcheck="false" autocomplete="off" placeholder="例如 deepseek-v4-pro" /></label>
          <label class="provider-editor-field"><span>HTTP Headers <small>JSON 对象</small></span><textarea v-model="form.headers" rows="3" spellcheck="false" /></label>
          <label class="provider-editor-field"><span>Query Params <small>JSON 对象</small></span><textarea v-model="form.query_params" rows="3" spellcheck="false" /></label>
        </details>
        <p v-if="formError" class="provider-editor-error" role="alert">{{ formError }}</p>
        <div class="provider-editor-actions"><span /><div class="provider-editor-primary-actions"><button class="secondary-button" type="button" @click="closeEditor">取消</button><button class="primary-button" type="submit" :disabled="saving">{{ saving ? '保存中...' : '保存' }}</button></div></div>
      </form>
    </dialog>

    <dialog class="provider-editor model-mapping-editor" :open="Boolean(modelMappingProvider)" aria-labelledby="model-mapping-title">
      <form method="dialog" @submit.prevent="saveModelMappings">
        <div class="provider-editor-heading"><div><strong id="model-mapping-title">模型映射</strong><span>{{ modelMappingProvider?.name || '' }}</span></div><button class="usage-history-close" type="button" aria-label="关闭模型映射" @click="closeModelMappings"><UiIcon name="close" /></button></div>
        <div class="model-mapping-column-head" aria-hidden="true"><span>本地模型</span><span /><span>远端模型</span><span /></div>
        <div v-if="modelMappings.length" class="model-mapping-list">
          <div v-for="(mapping, index) in modelMappings" :key="mapping.key" class="model-mapping-row">
            <input v-model.trim="mapping.local_model" type="text" maxlength="240" aria-label="本地模型" placeholder="gpt-5.6" autocomplete="off" spellcheck="false" />
            <UiIcon class="model-mapping-arrow" name="arrowRight" />
            <input v-model.trim="mapping.upstream_model" type="text" maxlength="240" aria-label="远端模型" placeholder="gpt-5.6-sol" autocomplete="off" spellcheck="false" />
            <button class="icon-button model-mapping-remove" type="button" title="删除映射" aria-label="删除映射" @click="modelMappings.splice(index, 1)"><UiIcon name="close" /></button>
          </div>
        </div>
        <div v-else class="model-mapping-empty">暂无模型映射</div>
        <button class="secondary-button model-mapping-add" type="button" @click="addModelMapping"><UiIcon name="plus" />添加映射</button>
        <p v-if="modelMappingError" class="provider-editor-error" role="alert">{{ modelMappingError }}</p>
        <div class="provider-editor-actions"><span /><div class="provider-editor-primary-actions"><button class="secondary-button" type="button" @click="closeModelMappings">取消</button><button class="primary-button" type="submit" :disabled="modelMappingSaving || !modelMappingLoaded">{{ modelMappingSaving ? '保存中...' : '保存' }}</button></div></div>
      </form>
    </dialog>

    <div v-if="statusUploadProvider" class="status-upload-modal" role="dialog" aria-modal="true" aria-labelledby="status-upload-title" @click.self="statusUploadProvider = null">
      <div class="status-upload-dialog">
        <div class="status-upload-heading"><div><strong id="status-upload-title">上传到服务器检测</strong><span>{{ statusUploadProvider.name }}</span></div><button class="usage-history-close" type="button" aria-label="关闭上传窗口" @click="statusUploadProvider = null"><UiIcon name="close" /></button></div>
        <p class="status-upload-help">选择要检测的模型。API Key 或 Auth Token 只会通过受限 SSH 命令发送到服务器，不会显示在页面。</p>
        <div class="status-upload-models"><div v-for="(_, index) in uploadModels" :key="index" class="status-upload-model-row"><input v-model="uploadModels[index]" class="status-upload-model-input" placeholder="模型名称" /><button class="icon-button status-upload-remove" type="button" aria-label="移除模型" @click="uploadModels.splice(index, 1)"><UiIcon name="close" /></button></div></div>
        <button class="secondary-button" type="button" @click="uploadModels.push('')">添加模型</button>
        <button v-if="uploadInitialized && !showUploadSsh" class="text-button" type="button" @click="showUploadSsh = true">更换服务器</button>
        <div v-if="showUploadSsh" class="status-upload-ssh"><strong>首次连接服务器</strong><label>服务器地址<input v-model.trim="uploadSsh.host" type="text" autocomplete="off" /></label><div class="status-upload-inline"><label>SSH 端口<input v-model.number="uploadSsh.port" type="number" min="1" max="65535" /></label><label>用户名<input v-model.trim="uploadSsh.username" type="text" autocomplete="username" /></label></div><label>服务器密码<input v-model="uploadSsh.password" type="password" autocomplete="current-password" /></label></div>
        <p v-if="uploadError" class="status-upload-error" role="alert">{{ uploadError }}</p>
        <div class="status-upload-actions"><button class="secondary-button" type="button" @click="statusUploadProvider = null">取消</button><button class="primary-button" type="button" :disabled="uploadSaving" @click="uploadStatus">{{ uploadSaving ? '上传中...' : '上传' }}</button></div>
      </div>
    </div>

    <div v-if="selectedUsage" ref="usageHistoryPopover" class="usage-history-popover show" :style="usagePopoverStyle" role="dialog" aria-label="请求记录"><div class="usage-history-heading"><div><strong>{{ selectedUsage.name }} 请求记录</strong><span>{{ usageWindowLabel }} · {{ usageHistoryTotalCount }} 条</span></div><button class="usage-history-close" type="button" aria-label="关闭用量记录" @click="closeUsageHistory"><UiIcon name="close" /></button></div><div class="usage-history-summary"><span>Token {{ formatTokenCount(usageHistoryTotals?.total_tokens ?? providerUsage(selectedUsage.provider_id).total_tokens) }}</span><span>成功 {{ formatTokenCount(usageHistoryTotals?.successful_tokens) }}</span><span>失败 {{ formatTokenCount(usageHistoryTotals?.failed_tokens) }}</span></div><ol class="usage-history-list"><li v-if="usageHistoryLoading" class="usage-history-empty">正在读取请求记录…</li><li v-else-if="usageHistoryError" class="usage-history-empty">{{ usageHistoryError }}</li><li v-else-if="!usageHistoryItems.length" class="usage-history-empty">当前时间范围内没有请求记录</li><li v-for="item in usageHistoryItems" v-else :key="item.id || item.recorded_at" class="usage-history-item" :class="{ failed: item.succeeded !== true }"><div class="usage-history-item-top"><time class="usage-history-time">{{ formatHistoryTime(item.recorded_at) }}</time><strong class="usage-history-model" :title="item.model || 'unknown'">{{ item.model || 'unknown' }}</strong><strong class="usage-history-total">{{ formatTokenCount(item.total_tokens) }}</strong></div><div class="usage-history-detail"><span>输入 {{ formatTokenCount(item.input_tokens) }}</span><span>输出 {{ formatTokenCount(item.output_tokens) }}</span><span v-if="item.cached_tokens">缓存 {{ formatTokenCount(item.cached_tokens) }}</span><span v-if="item.reasoning_tokens">推理 {{ formatTokenCount(item.reasoning_tokens) }}</span><span>{{ item.succeeded === true ? '成功' : '失败' }}</span></div></li></ol><button v-if="usageHistoryNextCursor" class="usage-history-more" type="button" :disabled="usageHistoryLoading" @click="loadUsageHistory">{{ usageHistoryLoading ? '加载中…' : '加载更早记录' }}</button></div>
    <div v-if="recoveryPopoverOpen" ref="recoveryPopover" class="recovery-popover show" :style="recoveryPopoverStyle" role="dialog" aria-label="恢复记录"><div class="recovery-popover-heading"><strong>恢复记录</strong><span>近 24 小时 · {{ recoveryTotalCount }} 个请求</span><button class="usage-history-close" type="button" aria-label="关闭恢复记录" @click="closeRecoveryDetails"><UiIcon name="close" /></button></div><ol><li v-if="recoveryLoading" class="recovery-empty">正在加载恢复记录…</li><li v-else-if="recoveryError" class="recovery-empty">{{ recoveryError }}</li><li v-else-if="!recoveryItems.length" class="recovery-empty">近 24 小时没有恢复记录</li><li v-for="item in recoveryItems" v-else :key="recoveryItemKey(item)"><span class="recovery-error-meta">{{ recoveryMeta(item) }}</span><span class="recovery-error-summary">{{ item.summary || '上游临时错误' }}</span></li></ol><button v-if="recoveryNextCursor" class="usage-history-more" type="button" :disabled="recoveryLoading" @click="loadRecoveryHistory({ loadMore: true })">{{ recoveryLoading ? '加载中…' : '加载更早记录' }}</button></div>

    <ShareCardDialog v-if="shareCardOpen" @close="shareCardOpen = false" />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { controlFetch, jsonOptions } from '../api.js'
import TimeRangeSelect from './TimeRangeSelect.vue'
import ShareCardDialog from './ShareCardDialog.vue'
import UiSelect from './ui/UiSelect.vue'
import UiIcon from './ui/UiIcon.vue'
import { formatTokenCount } from '../token-format.js'

const status = ref({ providers: [], usage: { total: {}, by_provider: {} }, retry: {} })
const uiConfig = ref({ features: {} })
const props = defineProps({ active: { type: Boolean, default: true }, showLaunchCommand: { type: Boolean, default: true }, showStatusUpload: { type: Boolean, default: true } })
const emit = defineEmits(['navigate-requests', 'notify'])
const loading = ref(true)
const query = ref('')
const usageWindow = ref(localStorage.getItem('local-proxy-usage-window') || 'today')
const usageWindowOptions = [
  { value: 'today', label: '今日' },
  { value: '24h', label: '近 24 小时' },
  { value: '7d', label: '近 7 天' },
  { value: '30d', label: '近 30 天' },
  { value: 'all', label: '全部' }
]
const importModeOptions = [{ value: 'skip', label: '仅新增' }, { value: 'overwrite', label: '覆盖已有' }]
const wireApiOptions = [{ value: 'responses', label: 'responses' }]
const transportOptions = [{ value: 'httpx', label: '标准模式（httpx）' }, { value: 'curl_cffi', label: '兼容模式（curl_cffi）' }]
const manageMode = ref(false)
const importMode = ref('skip')
const failoverSaving = ref(false)
const switchingId = ref('')
const draggedId = ref('')
const actionMenuProviderId = ref('')
const providerActionsPopover = ref(null)
const providerActionsButton = ref(null)
const providerActionsStyle = ref({})
const editorOpen = ref(false)
const editingId = ref('')
const saving = ref(false)
const formError = ref('')
const keyEntries = ref([])
const newKeys = ref('')
const keySaving = ref(false)
const revealedKeyId = ref('')
const revealedKeyValue = ref('')
const modelMappingProvider = ref(null)
const modelMappings = ref([])
const modelMappingSaving = ref(false)
const modelMappingLoaded = ref(false)
const modelMappingError = ref('')
let modelMappingKey = 0
const statusUploadProvider = ref(null)
const uploadModels = ref(['gpt-5'])
const uploadInitialized = ref(false)
const showUploadSsh = ref(false)
const uploadSaving = ref(false)
const uploadError = ref('')
const uploadSsh = ref({ host: '118.195.178.173', port: 22, username: 'ubuntu', password: '' })
const selectedUsage = ref(null)
const usageHistoryPopover = ref(null)
const usageHistoryItems = ref([])
const usageHistoryTotals = ref(null)
const usageHistoryNextCursor = ref('')
const usageHistoryTotalCount = ref(0)
const usageHistoryLoading = ref(false)
const usageHistoryError = ref('')
const usageHistoryAnchor = ref(null)
const usagePopoverStyle = ref({})
const recoveryPopoverOpen = ref(false)
const recoveryPopover = ref(null)
const recoveryDetailsButton = ref(null)
const recoveryPopoverStyle = ref({})
const recoveryItems = ref([])
const recoveryNextCursor = ref('')
const recoveryTotalCount = ref(0)
const recoveryLoading = ref(false)
const recoveryError = ref('')
const customRange = ref(null)
let timer

const shareCardOpen = ref(false)
const emptyForm = () => ({ name: '', base_url: '', api_key: '', clear_api_key: false, transport: 'httpx', wire_api: 'responses', model: '', headers: '{}', query_params: '{}' })
const form = ref(emptyForm())
const providers = computed(() => status.value.providers || [])
const actionMenuProvider = computed(() => actionMenuProviderId.value
  ? providers.value.find(item => item.provider_id === actionMenuProviderId.value) || null
  : null)
const catalogEnabled = computed(() => uiConfig.value.features?.provider_catalog === true)
const showLaunchCommand = computed(() => uiConfig.value.features?.provider_launch_command !== false && props.showLaunchCommand)
const showStatusUpload = computed(() => uiConfig.value.features?.status_upload !== false && props.showStatusUpload)
const visibleProviders = computed(() => providers.value.filter(provider => manageMode.value || !provider.hidden))
const hiddenCount = computed(() => providers.value.filter(provider => provider.hidden).length)
const backupProviderCount = computed(() => providers.value.filter(provider => provider.backup_enabled).length)
const filteredProviders = computed(() => { const term = query.value.trim().toLocaleLowerCase(); return visibleProviders.value.filter(provider => !term || [provider.name, provider.endpoint].some(value => String(value || '').toLocaleLowerCase().includes(term))) })
const currentProvider = computed(() => providers.value.find(provider => provider.current || provider.provider_id === status.value.current_provider_id))
const usage = computed(() => status.value.usage?.total || {})
const failoverEnabled = computed(() => status.value.retry?.failover_enabled === true)
const drainingRequests = computed(() => providers.value.reduce((sum, provider) => sum + Number(provider.draining_requests || 0), 0))
const lastRequestLabel = computed(() => status.value.last_status_code ? `HTTP ${status.value.last_status_code}` : '尚无请求')
const recoveryTitle = computed(() => status.value.retry?.circuit_open?.length ? '自动恢复已暂停' : (status.value.retry?.active?.length ? '正在自动恢复' : '自动恢复已就绪'))
const recoveryDescription = computed(() => status.value.retry?.active?.length
  ? `${status.value.retry.active.length} 个请求正在重试。`
  : status.value.retry?.circuit_open?.length
    ? `${status.value.retry.circuit_open.length} 个供应商暂时熔断。`
    : '当前没有活动的自动重试任务。')
const hasRecoveryDetails = computed(() => Boolean(status.value.retry?.recent_errors?.length || status.value.retry?.history?.total_count))
const wireApiLabel = computed(() => currentProvider.value?.wire_api === 'responses' ? 'Responses · SSE' : currentProvider.value?.wire_api === 'anthropic_messages' ? 'Messages · SSE' : (currentProvider.value?.wire_api || uiConfig.value.protocol_label || '—'))
const usageWindowLabel = computed(() => ({ today: '今日', '24h': '近 24 小时', '7d': '近 7 天', '30d': '近 30 天', all: '全部' })[usageWindow.value])

function providerUsage(id) { return status.value.usage?.by_provider?.[id] || {} }
function formatProviderRecent(id) { const value = providerUsage(id).last_request_at; return value ? formatHistoryTime(value) : '—' }
function formatHistoryTime(value) { const number = Number(value); const date = Number.isFinite(number) && number > 0 ? new Date(number < 10_000_000_000 ? number * 1000 : number) : new Date(value); return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }) }
function positionUsageHistory() {
  const anchor = usageHistoryAnchor.value
  const popover = usageHistoryPopover.value
  if (!anchor || !popover) return
  const margin = 12
  const rect = anchor.getBoundingClientRect()
  const width = Math.min(480, window.innerWidth - margin * 2)
  const height = Math.min(popover.getBoundingClientRect().height, window.innerHeight - margin * 2)
  const left = Math.min(window.innerWidth - width - margin, Math.max(margin, rect.right - width))
  const top = rect.bottom + 8 + height <= window.innerHeight - margin ? rect.bottom + 8 : Math.max(margin, rect.top - height - 8)
  usagePopoverStyle.value = { left: `${Math.round(left)}px`, top: `${Math.round(top)}px` }
}
function usageHistoryParams(cursor = '') {
  const params = new URLSearchParams({ provider_id: selectedUsage.value.provider_id })
  if (usageWindow.value === 'custom' && customRange.value) { params.set('start_at', String(customRange.value.startAt)); params.set('end_at', String(customRange.value.endAt)) } else params.set('usage_window', usageWindow.value)
  if (cursor) params.set('cursor', cursor)
  return params
}
async function loadUsageHistory({ reset = false } = {}) {
  if (!selectedUsage.value || usageHistoryLoading.value) return
  usageHistoryLoading.value = true; usageHistoryError.value = ''
  if (reset) { usageHistoryItems.value = []; usageHistoryNextCursor.value = ''; usageHistoryTotals.value = null; usageHistoryTotalCount.value = 0 }
  try {
    const result = await controlFetch(`/api/usage-history?${usageHistoryParams(reset ? '' : usageHistoryNextCursor.value)}`)
    usageHistoryItems.value = reset ? (result.items || []) : [...usageHistoryItems.value, ...(result.items || [])]
    usageHistoryNextCursor.value = result.next_cursor || ''
    usageHistoryTotalCount.value = Number(result.total_count || 0)
    usageHistoryTotals.value = result.total || null
  } catch (error) { usageHistoryError.value = error.message || '无法读取请求记录' } finally { usageHistoryLoading.value = false; await nextTick(); positionUsageHistory() }
}
async function openUsageHistory(provider, anchor) {
  if (selectedUsage.value?.provider_id === provider.provider_id) { closeUsageHistory(); return }
  selectedUsage.value = provider; usageHistoryAnchor.value = anchor
  await nextTick(); positionUsageHistory(); await loadUsageHistory({ reset: true })
}
function closeUsageHistory() { selectedUsage.value = null; usageHistoryAnchor.value = null; usageHistoryItems.value = []; usageHistoryNextCursor.value = ''; usageHistoryTotals.value = null; usageHistoryError.value = '' }
function recoveryItemKey(item) { return item.event_count != null ? ['grouped', item.request_id, item.request_started_at ?? ''].join('-') : [item.recorded_at, item.request_id, item.provider_id, item.attempt, item.outcome].join('-') }
function recoveryMeta(item) { const provider = providers.value.find(value => value.provider_id === item.provider_id); const kind = ({ rate_limited: '频率限制', model_capacity: '模型容量', connection: '连接失败', stream_start: '流启动失败', stream_idle_timeout: '流空闲超时' })[item.kind] || item.kind || '临时故障'; const outcome = ({ retrying: '重试中', exhausted: '重试结束', client_disconnected: '已取消', passed_through: '已透传' })[item.outcome] || '已记录'; const eventCount = Number(item.event_count); return [outcome, `最后 ${formatHistoryTime(item.recorded_at)}`, item.request_started_at ? `开始 ${formatHistoryTime(item.request_started_at)}` : null, provider?.name || item.provider_id || '未知供应商', `第 ${item.attempt || 1} 次尝试`, Number.isFinite(eventCount) && eventCount > 1 ? `${eventCount} 次错误事件` : null, kind].filter(Boolean).join(' · ') }
function positionRecoveryDetails() { const anchor = recoveryDetailsButton.value; const popover = recoveryPopover.value; if (!anchor || !popover) return; const margin = 12; const gap = 8; const anchorRect = anchor.getBoundingClientRect(); const popoverRect = popover.getBoundingClientRect(); const left = Math.min(window.innerWidth - popoverRect.width - margin, Math.max(margin, anchorRect.right - popoverRect.width)); const below = anchorRect.bottom + gap; const above = anchorRect.top - popoverRect.height - gap; const top = below + popoverRect.height <= window.innerHeight - margin ? below : Math.max(margin, above); recoveryPopoverStyle.value = { left: `${Math.round(left)}px`, top: `${Math.round(top)}px` } }
async function loadRecoveryHistory({ loadMore = false } = {}) { if (recoveryLoading.value || (!loadMore && !hasRecoveryDetails.value)) return; recoveryLoading.value = true; recoveryError.value = ''; try { const params = new URLSearchParams({ limit: '50', view: 'summary' }); if (loadMore && recoveryNextCursor.value) params.set('cursor', recoveryNextCursor.value); const result = await controlFetch(`/api/recovery-history?${params}`); recoveryItems.value = loadMore ? [...recoveryItems.value, ...(result.items || [])] : (result.items || []); recoveryNextCursor.value = result.next_cursor || ''; recoveryTotalCount.value = Number(result.total_count || recoveryItems.value.length) } catch (error) { recoveryError.value = error.message || '无法读取恢复记录' } finally { recoveryLoading.value = false; await nextTick(); positionRecoveryDetails() } }
async function toggleRecoveryDetails() { if (recoveryPopoverOpen.value) { closeRecoveryDetails(); return } recoveryPopoverOpen.value = true; recoveryItems.value = []; recoveryNextCursor.value = ''; recoveryTotalCount.value = 0; await nextTick(); positionRecoveryDetails(); await loadRecoveryHistory() }
function closeRecoveryDetails() { recoveryPopoverOpen.value = false; recoveryItems.value = []; recoveryNextCursor.value = ''; recoveryTotalCount.value = 0; recoveryError.value = '' }
function sessionNames(provider) { return (provider.active_sessions || []).map(item => item.name || item.session_name || item).join('\n') }
async function loadStatus() {
  if (props.active === false || document.hidden) return
  if (loading.value && providers.value.length) return
  loading.value = true
  try {
    localStorage.setItem('local-proxy-usage-window', usageWindow.value)
    if (usageWindow.value === 'custom' && !customRange.value) return
    const queryParams = usageWindow.value === 'custom'
      ? `start_at=${customRange.value.startAt}&end_at=${customRange.value.endAt}`
      : `usage_window=${encodeURIComponent(usageWindow.value)}`
    const [payload, config] = await Promise.all([controlFetch(`/api/status?${queryParams}`), controlFetch('/api/ui-config')])
    status.value = payload
    uiConfig.value = config
  } finally { loading.value = false }
}
async function selectProvider(provider) { if (provider.current || switchingId.value) return; switchingId.value = provider.provider_id; try { status.value = await controlFetch(`/api/providers/${encodeURIComponent(provider.provider_id)}/select?usage_window=${encodeURIComponent(usageWindow.value)}`, { method: 'POST' }) } finally { switchingId.value = '' } }
async function setProviderBackup(provider, enabled) {
  const providerIds = providers.value
    .filter(item => item.provider_id === provider.provider_id ? enabled : item.backup_enabled)
    .map(item => item.provider_id)
  try {
    status.value = await controlFetch(`/api/providers/backups?usage_window=${encodeURIComponent(usageWindow.value)}`, jsonOptions('POST', { provider_ids: providerIds }))
  } catch (error) {
    emit('notify', { title: '备用节点设置失败', detail: error.message || '本地中转没有接受这项设置。', tone: 'error' })
  }
}
async function toggleFailover() {
  if (failoverSaving.value) return
  const current = status.value.retry || {}
  const nextEnabled = !failoverEnabled.value
  const payload = {
    enabled: current.enabled !== false,
    failover_enabled: nextEnabled,
    failover_attempts_per_provider: Number(current.failover_attempts_per_provider ?? 2),
    max_attempts: Number(current.max_attempts ?? 4),
    delay_seconds: Number(current.delay_seconds ?? 1),
    strategy: current.strategy || 'exponential',
    max_delay_seconds: Number(current.max_delay_seconds ?? 30),
    circuit_failure_threshold: Number(current.circuit_failure_threshold ?? 3),
    circuit_cooldown_seconds: Number(current.circuit_cooldown_seconds ?? 300)
  }
  const params = usageWindow.value === 'custom' && customRange.value
    ? `start_at=${customRange.value.startAt}&end_at=${customRange.value.endAt}`
    : `usage_window=${encodeURIComponent(usageWindow.value)}`
  failoverSaving.value = true
  try {
    status.value = await controlFetch(`/api/retry-policy?${params}`, jsonOptions('POST', payload))
    emit('notify', { title: nextEnabled ? '备用节点切换已开启' : '备用节点切换已关闭', detail: '设置已保存，新请求将使用更新后的策略。' })
  } catch (error) {
    emit('notify', { title: '备用节点切换设置失败', detail: error.message || '本地中转没有接受这项设置。', tone: 'error' })
  } finally {
    failoverSaving.value = false
  }
}
function positionProviderActions() {
  const anchor = providerActionsButton.value
  const popover = providerActionsPopover.value
  if (!anchor || !popover) return
  const margin = 8
  const rect = anchor.getBoundingClientRect()
  const menuRect = popover.getBoundingClientRect()
  const left = Math.min(window.innerWidth - menuRect.width - margin, Math.max(margin, rect.right - menuRect.width))
  const below = window.innerHeight - rect.bottom - margin
  const above = rect.top - margin
  const top = below >= menuRect.height || below >= above
    ? rect.bottom + 6
    : rect.top - menuRect.height - 6
  providerActionsStyle.value = {
    left: `${Math.round(left)}px`,
    top: `${Math.round(Math.min(window.innerHeight - menuRect.height - margin, Math.max(margin, top)))}px`
  }
}
async function toggleProviderActions(provider, button) {
  if (actionMenuProviderId.value === provider.provider_id) {
    closeProviderActions()
    return
  }
  actionMenuProviderId.value = provider.provider_id
  providerActionsButton.value = button
  await nextTick()
  positionProviderActions()
}
function closeProviderActions(restoreFocus = false) {
  const button = providerActionsButton.value
  actionMenuProviderId.value = ''
  providerActionsButton.value = null
  providerActionsStyle.value = {}
  if (restoreFocus && button?.isConnected) nextTick(() => button.focus())
}
function handleProviderActionsOutside(event) {
  if (event.target.closest?.('.provider-actions-popover, .provider-more-button')) return
  closeProviderActions()
}
function handleProviderActionsKeydown(event) {
  if (event.key === 'Escape' && actionMenuProvider.value) {
    event.preventDefault()
    closeProviderActions(true)
  }
}
function handleProviderActionsScroll() { closeProviderActions() }
async function runProviderAction(action) {
  const provider = actionMenuProvider.value
  closeProviderActions()
  if (!provider) return
  if (action === 'switch') await selectProvider(provider)
  else if (action === 'backup') await setProviderBackup(provider, !provider.backup_enabled)
  else if (action === 'edit') await openEdit(provider)
  else if (action === 'mapping') await openModelMappings(provider)
  else if (action === 'hide') await setProviderHidden(provider, !provider.hidden)
  else if (action === 'delete') await deleteProvider(provider)
}
function toggleManagement() {
  manageMode.value = !manageMode.value
  if (!manageMode.value) closeProviderActions()
}
async function setProviderHidden(provider, hidden) { status.value = await controlFetch(`/api/providers/${encodeURIComponent(provider.provider_id)}/visibility?usage_window=${encodeURIComponent(usageWindow.value)}`, jsonOptions('POST', { hidden })) }
function startDrag(provider) { if (manageMode.value && !query.value) draggedId.value = provider.provider_id }
async function dropProvider(target) {
  if (!draggedId.value || draggedId.value === target.provider_id) return
  const ordered = providers.value.slice()
  const from = ordered.findIndex(item => item.provider_id === draggedId.value)
  const to = ordered.findIndex(item => item.provider_id === target.provider_id)
  const [moved] = ordered.splice(from, 1)
  ordered.splice(to, 0, moved)
  draggedId.value = ''
  status.value = await controlFetch(`/api/providers/order?usage_window=${encodeURIComponent(usageWindow.value)}`, jsonOptions('POST', { provider_ids: ordered.map(item => item.provider_id) }))
}
async function importProviders() { await controlFetch('/api/providers/import/cc-switch', jsonOptions('POST', { overwrite: importMode.value === 'overwrite' })); await loadStatus() }
function openCreate() { editingId.value = ''; form.value = emptyForm(); keyEntries.value = []; newKeys.value = ''; revealedKeyId.value = ''; revealedKeyValue.value = ''; formError.value = ''; editorOpen.value = true }
async function openEdit(provider) { const detail = await controlFetch(`/api/providers/${encodeURIComponent(provider.provider_id)}`); editingId.value = provider.provider_id; keyEntries.value = detail.api_keys || []; newKeys.value = ''; revealedKeyId.value = ''; revealedKeyValue.value = ''; form.value = { name: detail.name || '', base_url: detail.base_url || '', api_key: '', clear_api_key: false, transport: detail.transport || 'httpx', wire_api: detail.wire_api || 'responses', model: detail.model || '', headers: JSON.stringify(detail.headers || {}, null, 2), query_params: JSON.stringify(detail.query_params || {}, null, 2) }; editorOpen.value = true }
function closeEditor() { if (!saving.value && !keySaving.value) editorOpen.value = false }
function parseObject(value, label) { const parsed = JSON.parse(value || '{}'); if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') throw new Error(`${label} 必须是 JSON 对象`); return parsed }
async function saveProvider() { saving.value = true; formError.value = ''; try { const payload = { name: form.value.name, base_url: form.value.base_url, api_key: form.value.api_key || null, clear_api_key: form.value.clear_api_key, transport: form.value.transport, wire_api: form.value.wire_api, model: form.value.model, headers: parseObject(form.value.headers, 'Headers'), query_params: parseObject(form.value.query_params, 'Query Params') }; await controlFetch(editingId.value ? `/api/providers/${encodeURIComponent(editingId.value)}` : '/api/providers', jsonOptions(editingId.value ? 'PUT' : 'POST', payload)); editorOpen.value = false; await loadStatus() } catch (error) { formError.value = error.message } finally { saving.value = false } }
async function deleteProvider(provider = null) { const target = provider || providers.value.find(item => item.provider_id === editingId.value); if (!target || target.current) return; if (!window.confirm(`确定删除供应商“${target.name}”吗？`)) return; await controlFetch(`/api/providers/${encodeURIComponent(target.provider_id)}`, { method: 'DELETE' }); editorOpen.value = false; await loadStatus() }
async function addKeys() {
  const values = newKeys.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean)
  if (!editingId.value || !values.length || keySaving.value) return
  keySaving.value = true
  try {
    const payload = await controlFetch(`/api/providers/${encodeURIComponent(editingId.value)}/keys`, jsonOptions('POST', { keys: values }))
    keyEntries.value = payload.keys || []
    newKeys.value = ''
    await loadStatus()
  } catch (error) { formError.value = error.message || '添加 API Key 失败' } finally { keySaving.value = false }
}
async function revealKey(key) {
  if (!editingId.value) return
  try {
    const payload = await controlFetch(`/api/providers/${encodeURIComponent(editingId.value)}/keys/${encodeURIComponent(key.id)}/reveal`, { method: 'POST' })
    revealedKeyId.value = key.id
    revealedKeyValue.value = payload.value || ''
  } catch (error) { formError.value = error.message || '无法查看 API Key' }
}
async function removeKey(key) {
  if (!editingId.value || !window.confirm('移除这条 API Key？')) return
  try {
    const payload = await controlFetch(`/api/providers/${encodeURIComponent(editingId.value)}/keys/${encodeURIComponent(key.id)}`, { method: 'DELETE' })
    keyEntries.value = payload.keys || []
    if (revealedKeyId.value === key.id) { revealedKeyId.value = ''; revealedKeyValue.value = '' }
    await loadStatus()
  } catch (error) { formError.value = error.message || '移除 API Key 失败' }
}
async function setPrimaryKey(key) {
  if (!editingId.value) return
  try {
    const payload = await controlFetch(`/api/providers/${encodeURIComponent(editingId.value)}/keys/${encodeURIComponent(key.id)}/primary`, { method: 'POST' })
    keyEntries.value = payload.keys || []
    await loadStatus()
  } catch (error) { formError.value = error.message || '设置优先 Key 失败' }
}
async function moveKey(key, offset) {
  if (!editingId.value || keySaving.value) return
  const current = keyEntries.value.findIndex(item => item.id === key.id)
  const target = current + offset
  if (current < 0 || target < 0 || target >= keyEntries.value.length) return
  const ordered = keyEntries.value.slice()
  const [moved] = ordered.splice(current, 1)
  ordered.splice(target, 0, moved)
  keySaving.value = true
  try {
    const payload = await controlFetch(`/api/providers/${encodeURIComponent(editingId.value)}/keys/order`, jsonOptions('POST', { key_ids: ordered.map(item => item.id) }))
    keyEntries.value = payload.keys || []
    await loadStatus()
  } catch (error) { formError.value = error.message || '调整 Key 顺序失败' } finally { keySaving.value = false }
}
async function copyLaunchCommand(provider) {
  try {
    const payload = await controlFetch(`/api/providers/${encodeURIComponent(provider.provider_id)}/launch-command`, { method: 'POST' })
    await navigator.clipboard.writeText(payload.command || payload.content || String(payload))
    emit('notify', { title: '复制成功', detail: `${provider.name} 的临时启动命令已复制到剪贴板。` })
  } catch (error) {
    emit('notify', { title: '复制失败', detail: error.message, tone: 'error' })
  }
}
function mappingRow(localModel = '', upstreamModel = '') { modelMappingKey += 1; return { key: modelMappingKey, local_model: localModel, upstream_model: upstreamModel } }
function addModelMapping() { modelMappings.value.push(mappingRow()) }
async function openModelMappings(provider) {
  modelMappingError.value = ''
  modelMappingProvider.value = provider
  modelMappings.value = []
  modelMappingLoaded.value = false
  try {
    const payload = await controlFetch(`/api/providers/${encodeURIComponent(provider.provider_id)}/model-mappings`)
    modelMappings.value = (payload.mappings || []).map(item => mappingRow(item.local_model || '', item.upstream_model || ''))
    modelMappingLoaded.value = true
  } catch (error) {
    modelMappingError.value = error.message
  }
}
function closeModelMappings() { if (!modelMappingSaving.value) modelMappingProvider.value = null }
async function saveModelMappings() {
  if (!modelMappingLoaded.value) return
  const rows = modelMappings.value.map(item => ({ local_model: item.local_model.trim(), upstream_model: item.upstream_model.trim() }))
  if (rows.some(item => !item.local_model || !item.upstream_model)) { modelMappingError.value = '本地模型和远端模型都不能为空'; return }
  if (new Set(rows.map(item => item.local_model)).size !== rows.length) { modelMappingError.value = '本地模型不能重复'; return }
  modelMappingSaving.value = true
  modelMappingError.value = ''
  try {
    await controlFetch(`/api/providers/${encodeURIComponent(modelMappingProvider.value.provider_id)}/model-mappings`, jsonOptions('PUT', { mappings: rows }))
    modelMappingProvider.value = null
    await loadStatus()
  } catch (error) { modelMappingError.value = error.message } finally { modelMappingSaving.value = false }
}
async function openStatusUpload(provider) {
  statusUploadProvider.value = provider
  uploadError.value = ''
  uploadSaving.value = false
  try {
    const [settings, preview] = await Promise.all([
      controlFetch('/api/status-upload/settings').catch(() => ({})),
      controlFetch(`/api/providers/${encodeURIComponent(provider.provider_id)}/status-upload/preview`, jsonOptions('POST', { models: [] }))
    ])
    if (preview.supported !== true) throw new Error(preview.detail || preview.reason || '该供应商不支持上传')
    uploadModels.value = preview.suggested_models?.length ? [...preview.suggested_models] : ['gpt-5']
    uploadInitialized.value = settings.initialized === true
    showUploadSsh.value = !uploadInitialized.value
    uploadSsh.value = { host: settings.host || '118.195.178.173', port: Number(settings.port || 22), username: settings.username || 'ubuntu', password: '' }
  } catch (error) { uploadError.value = error.message }
}
async function uploadStatus() {
  const models = uploadModels.value.map(value => value.trim()).filter(Boolean)
  if (!models.length) { uploadError.value = '至少填写一个检测模型'; return }
  uploadSaving.value = true; uploadError.value = ''
  try {
    if (showUploadSsh.value) {
      await controlFetch('/api/status-upload/bootstrap', jsonOptions('POST', { host: uploadSsh.value.host, port: Number(uploadSsh.value.port), username: uploadSsh.value.username, password: uploadSsh.value.password }))
      uploadInitialized.value = true; showUploadSsh.value = false
    }
    await controlFetch(`/api/providers/${encodeURIComponent(statusUploadProvider.value.provider_id)}/status-upload`, jsonOptions('POST', { models }))
    statusUploadProvider.value = null
  } catch (error) { uploadError.value = error.message } finally { uploadSaving.value = false }
}
function applyCustomRange(range) { customRange.value = range; usageWindow.value = 'custom'; loadStatus() }

watch(() => props.active, active => { if (active) void loadStatus(); else { closeProviderActions(); closeUsageHistory(); closeRecoveryDetails() } })
watch(query, () => { if (actionMenuProvider.value) closeProviderActions() })
onMounted(() => {
  document.addEventListener('visibilitychange', loadStatus)
  document.addEventListener('pointerdown', handleProviderActionsOutside)
  document.addEventListener('keydown', handleProviderActionsKeydown)
  loadStatus()
  timer = window.setInterval(() => loadStatus(), 5000)
  window.addEventListener('resize', positionUsageHistory)
  window.addEventListener('resize', positionRecoveryDetails)
  window.addEventListener('resize', positionProviderActions)
  window.addEventListener('scroll', handleProviderActionsScroll, true)
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', loadStatus)
  document.removeEventListener('pointerdown', handleProviderActionsOutside)
  document.removeEventListener('keydown', handleProviderActionsKeydown)
  window.clearInterval(timer)
  window.removeEventListener('resize', positionUsageHistory)
  window.removeEventListener('resize', positionRecoveryDetails)
  window.removeEventListener('resize', positionProviderActions)
  window.removeEventListener('scroll', handleProviderActionsScroll, true)
})
</script>
