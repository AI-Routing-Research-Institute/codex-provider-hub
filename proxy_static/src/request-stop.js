import { reactive } from 'vue'
import { controlFetch } from './api.js'

const pending = reactive(new Set())

export function isStopping(item) {
  return item.state === 'running' && (item.stopping || pending.has(item.timeline_key))
}

export async function stopRequest(item) {
  const key = item.timeline_key
  if (!key || item.state !== 'running' || isStopping(item)) return
  pending.add(key)
  try {
    await controlFetch('/api/requests/' + encodeURIComponent(key) + '/stop', { method: 'POST' })
    // Bridge the interval before the next list or detail poll picks up the backend state.
    window.setTimeout(() => pending.delete(key), 1500)
  } catch (error) {
    pending.delete(key)
    throw error
  }
}
