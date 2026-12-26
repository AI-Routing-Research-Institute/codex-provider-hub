import { createApp, h, onBeforeUnmount, onMounted, ref, Teleport } from 'vue'
import SourcesView from './components/SourcesView.vue'
import MaskingView from './components/MaskingView.vue'
import StudioUsage from './components/StudioUsage.vue'
import ShareCardDialog from './components/ShareCardDialog.vue'
import './classic-features.css'
import './classic-studio.css'
import { initClassicPickers } from './classic-picker.js'
import RequestTimeline from './components/RequestTimeline.vue'
import { clock, timing, errorName, modelRoute } from './request-timing.js'
import { requestCache, cacheSummary, showTokenUsage } from './request-cache.js'
import { isStopping, stopRequest } from './request-stop.js'
import { confirmRequestStop } from './request-stop-confirm.js'

window.requestTiming = { clock, timing, errorName, modelRoute, isStopping, stopRequest, confirmRequestStop, requestCache, cacheSummary, showTokenUsage }

if (document.readyState === 'loading' || !window.providerIcon) {
  document.addEventListener('DOMContentLoaded', initClassicPickers, { once: true })
} else {
  initClassicPickers()
}

export function classicUsageState(root = document) {
  const tab = root.querySelector('[data-view="usage"]')
  const panel = root.querySelector('#classic-usage-view')
  return { enabled: Boolean(tab && !tab.hidden), active: Boolean(tab && !tab.hidden && panel && !panel.hidden) }
}

export function mountClassicFeatures(root = document, events = window) {
  const host = root.querySelector('#classic-features-host')
  const shareButton = root.querySelector('#usage-share-button')
  if (!host || !shareButton) return null
  const app = createApp({
    setup() {
      const active = ref(false)
      const sourcesActive = ref(false)
      const maskingActive = ref(false)
      const shareOpen = ref(false)
      const selectedRequest = ref(null)
      function showRequest(event) { selectedRequest.value = event.detail }
      let returnFocus = null
      function closeShare() {
        shareOpen.value = false
        if (returnFocus?.isConnected && !returnFocus.hidden) returnFocus.focus()
      }
      function syncView() {
        const state = classicUsageState(root)
        active.value = state.active
        const sourcesPanel = root.querySelector('#sources-view')
        sourcesActive.value = Boolean(sourcesPanel && !sourcesPanel.hidden)
        const maskingPanel = root.querySelector('#classic-masking-view')
        maskingActive.value = Boolean(maskingPanel && !maskingPanel.hidden)
        if (!state.enabled || !root.querySelector('#providers-view') || root.querySelector('#providers-view').hidden) closeShare()
      }
      function openShare() {
        if (!classicUsageState(root).enabled || shareButton.hidden) return
        returnFocus = shareButton
        shareOpen.value = true
      }
      onMounted(() => {
        syncView()
        events.addEventListener('local-proxy:request-details', showRequest)
        events.addEventListener('local-proxy:classic-view-change', syncView)
        shareButton.addEventListener('click', openShare)
        shareButton.disabled = false
        host.dataset.ready = 'true'
        root.querySelector('.classic-feature-loading')?.remove()
      })
      onBeforeUnmount(() => {
        events.removeEventListener('local-proxy:classic-view-change', syncView)
        events.removeEventListener('local-proxy:request-details', showRequest)
        shareButton.removeEventListener('click', openShare)
        shareButton.disabled = true
      })
      return () => [
        active.value ? h(Teleport, { to: '#classic-usage-view' }, [h(StudioUsage)]) : null,
        shareOpen.value ? h(ShareCardDialog, { onClose: closeShare }) : null,
        sourcesActive.value ? h(Teleport, { to: '#sources-view' }, [h(SourcesView, { classic: true })]) : null,
        maskingActive.value ? h(Teleport, { to: '#classic-masking-view' }, [h(MaskingView, { classic: true })]) : null,
        selectedRequest.value ? h(RequestTimeline, {
          item: selectedRequest.value, classic: true,
          onStopped: () => events.dispatchEvent(new CustomEvent('local-proxy:request-stopped')),
          onClose: () => { selectedRequest.value = null }
        }) : null
      ]
    }
  })
  app.mount(host)
  return app
}

mountClassicFeatures()
