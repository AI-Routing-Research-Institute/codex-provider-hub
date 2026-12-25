import { cacheRate, upstreamCacheStats } from './request-timing.js'
import { formatTokenCount } from './token-format.js'

export function requestCache(item) {
  const cache = upstreamCacheStats(item)
  if (!cache) return null
  const ratio = cache.read / cache.total
  const tone = ratio >= 0.9 ? 'high' : ratio >= 0.7 ? 'good' : ratio >= 0.3 ? 'normal' : 'low'
  return { rate: cache.rate, tone }
}

export function cacheSummary(summary) {
  if (!summary || !Number.isSafeInteger(summary.request_count) || summary.request_count <= 0) return null
  const { request_count: count, input_tokens: input, cached_tokens: cached } = summary
  const rate = cacheRate(cached, input)
  if (!rate) return null
  return {
    rate,
    amount: '已缓存 ' + formatTokenCount(cached) + ' Token',
    title: '当前筛选中 ' + count.toLocaleString('zh-CN') + ' 条有缓存统计的请求 · 缓存读取 ' +
      cached.toLocaleString('zh-CN') + ' ÷ 输入 ' + input.toLocaleString('zh-CN'),
  }
}

let closeTip

// Build only the visible tooltip, using counters already present in the list.
export function showTokenUsage(anchor, item) {
  const cache = upstreamCacheStats(item)
  if (!cache || anchor.hasAttribute('aria-describedby')) return
  closeTip?.()
  const tip = document.createElement('div')
  tip.id = 'request-token-tip'
  tip.setAttribute('role', 'tooltip')
  const heading = document.createElement('strong')
  heading.textContent = 'Token 用量'
  tip.append(heading)
  const number = value => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString('zh-CN') : '—'
  for (const [label, value] of [
    ['总用量', number(item.total_tokens)], ['输入', number(cache.total)], ['输出', number(item.output_tokens)],
    ['缓存读取', number(cache.read)], ['未命中输入', number(cache.total - cache.read)], ['缓存命中率', cache.rate],
  ]) {
    const row = document.createElement('div')
    const count = document.createElement('b')
    count.textContent = value
    row.append(label, count)
    tip.append(row)
  }
  const meter = document.createElement('progress')
  meter.setAttribute('aria-hidden', 'true')
  meter.max = cache.total
  meter.value = cache.read
  tip.append(meter)
  document.body.append(tip)
  anchor.setAttribute('aria-describedby', tip.id)

  const rect = anchor.getBoundingClientRect()
  const { width, height } = tip.getBoundingClientRect()
  const left = rect.left + (rect.width - width) / 2
  const below = rect.bottom + 8
  const top = below + height <= window.innerHeight - 8 ? below : rect.top - height - 8
  tip.style.left = Math.max(8, Math.min(left, window.innerWidth - width - 8)) + 'px'
  tip.style.top = Math.max(8, top) + 'px'

  const events = new AbortController()
  const { signal } = events
  const close = () => {
    events.abort()
    observer.disconnect()
    anchor.removeAttribute('aria-describedby')
    tip.remove()
    closeTip = null
  }
  closeTip = close
  // A scroll event from focusing the cell can arrive after its tooltip opens.
  // A live row can also refresh without moving the hovered historical row.
  const closeIfMoved = () => {
    const current = anchor.getBoundingClientRect()
    if (!anchor.isConnected || current.top !== rect.top || current.left !== rect.left) close()
  }
  const observer = new MutationObserver(closeIfMoved)
  observer.observe(anchor.closest('#request-list, .request-list'), { childList: true })
  anchor.addEventListener('mouseleave', close, { signal })
  anchor.addEventListener('blur', close, { signal })
  window.addEventListener('click', close, { signal, capture: true })
  window.addEventListener('scroll', closeIfMoved, { signal, capture: true })
  window.addEventListener('resize', close, { signal })
  window.addEventListener('keydown', event => { if (event.key === 'Escape') close() }, { signal })
}
