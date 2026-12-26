// Both consoles use this one confirmation. The visible request number is only
// a label: it can repeat after a restart, so always match the full timeline key.
let opened = null

export function stopPopoverPlacement(anchor, box, width, height) {
  const margin = 12, gap = 8
  const center = anchor.left + anchor.width / 2
  // Align the confirm button (16px inset + half its width) with the trigger.
  const left = Math.max(margin, Math.min(center + 56 - box.width, width - box.width - margin))
  const below = anchor.top < box.height + gap + margin && height - anchor.bottom > anchor.top
  const y = below ? anchor.bottom + gap : anchor.top - box.height - gap
  const top = Math.max(margin, Math.min(y, height - box.height - margin))
  const pointer = Math.max(18, Math.min(box.width - 18, center - left))
  return { left, top, below, pointer }
}

function createPopover(item) {
  const box = document.createElement('div')
  box.id = 'request-stop-popover'
  box.setAttribute('role', 'dialog')
  box.setAttribute('aria-labelledby', 'stop-heading')
  box.setAttribute('aria-describedby', 'stop-target stop-note')
  box.innerHTML = `
    <div class="stop-head">
      <span class="stop-icon" aria-hidden="true">
        <svg width="21" height="21" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="9.3" stroke="currentColor" stroke-width="1.7"/>
          <rect x="8.4" y="8.4" width="7.2" height="7.2" rx="1.5" fill="currentColor"/>
        </svg>
      </span>
      <div class="stop-info">
        <div id="stop-heading">结束本次请求？</div>
        <div id="stop-target"><span class="stop-name"></span></div>
      </div>
    </div>
    <div id="stop-note">仅结束本次转发，是否重试由客户端决定。</div>
    <div class="stop-actions">
      <button type="button" class="stop-cancel">取消</button>
      <button type="button" class="stop-confirm">确认结束</button>
    </div>`
  const title = item.session_display_name || item.session_name || '未知会话'
  const suffix = item.source_name && ' · ' + item.source_name
  box.querySelector('.stop-name').textContent = suffix && title.endsWith(suffix) ? title.slice(0, -suffix.length) : title
  const number = item.timeline_key.match(/@(\d+)$/)?.[1]
  if (number) box.querySelector('#stop-target').append('· #' + number)
  return box
}

// Resolve with the live button, which may have been replaced by a classic
// list refresh, or null on dismissal. No request is sent while the box is open.
export function confirmRequestStop(button, item) {
  const key = item.timeline_key
  const same = opened?.button === button
  opened?.close()
  const scope = button.closest('dialog, #request-list, .request-list')
  if (same || !scope || !key || item.state !== 'running' || item.stopping ||
      button.disabled || button.dataset.stopKey !== key) return null

  return new Promise(resolve => {
    const box = createPopover(item)
    const dialog = button.closest('dialog')
    const events = new AbortController()
    const { signal } = events
    const [cancel, confirm] = box.querySelectorAll('button')
    const mutations = new MutationObserver(place)
    const sizes = new ResizeObserver(place)
    const prompt = { button, close }
    opened = prompt

    function unlink() {
      prompt.button.removeAttribute('aria-controls')
      prompt.button.setAttribute('aria-expanded', 'false')
      mutations.disconnect()
      sizes.disconnect()
    }
    function link(next) {
      prompt.button = next
      next.setAttribute('aria-expanded', 'true')
      next.setAttribute('aria-controls', box.id)
      mutations.observe(scope, { childList: true })
      mutations.observe(next, { attributes: true, attributeFilter: ['disabled', 'data-stop-key'] })
      sizes.observe(next)
      sizes.observe(scope)
      sizes.observe(box)
    }
    function close(accepted = false, restore = false) {
      if (opened !== prompt) return
      opened = null
      events.abort()
      unlink()
      box.remove()
      if (restore && prompt.button.isConnected) prompt.button.focus({ preventScroll: true })
      resolve(accepted ? prompt.button : null)
    }
    function place() {
      if (opened !== prompt) return false
      if (!scope.isConnected || (dialog && !dialog.open)) return close()
      if (!scope.contains(prompt.button)) {
        const next = Array.from(scope.querySelectorAll('button[data-stop-key]')).find(b => b.dataset.stopKey === key)
        if (!next) return close()
        unlink()
        link(next)
      }
      const anchor = prompt.button
      if (anchor.disabled || anchor.dataset.stopKey !== key) return close()
      const rect = anchor.getBoundingClientRect()
      const width = document.documentElement.clientWidth, height = window.innerHeight
      if (!rect.width || rect.bottom <= 0 || rect.top >= height || rect.right <= 0 || rect.left >= width) return close()
      const pos = stopPopoverPlacement(rect, box.getBoundingClientRect(), width, height)
      box.classList.toggle('below', pos.below)
      box.style.left = pos.left + 'px'
      box.style.top = pos.top + 'px'
      box.style.setProperty('--pointer', pos.pointer + 'px')
      return true
    }

    // Keep the box outside the scrollable table but inside the modal's top layer.
    const host = dialog || document.body
    host.append(box)
    link(button)
    if (!place()) return
    cancel.addEventListener('click', () => close(false, true), { signal })
    confirm.addEventListener('click', () => { if (place()) close(true, true) }, { signal })
    document.addEventListener('click', event => {
      if (box.contains(event.target) || prompt.button.contains(event.target)) return
      close()
      // A click on empty space in a classic row dismisses instead of opening details.
      if (event.target.closest('.req-line') && !event.target.closest('button')) event.stopPropagation()
    }, { capture: true, signal })
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        close(false, true)
      } else if (event.key === 'Tab') {
        event.preventDefault()
        const next = document.activeElement === cancel ? confirm : cancel
        next.focus({ preventScroll: true })
      }
    }, { capture: true, signal })
    window.addEventListener('resize', place, { signal })
    window.addEventListener('scroll', place, { capture: true, signal })
    dialog?.addEventListener('close', () => close(), { signal })
    document.addEventListener('visibilitychange', () => { if (document.hidden) close() }, { signal })
    cancel.focus({ preventScroll: true })
  })
}
