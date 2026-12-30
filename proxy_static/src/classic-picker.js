// The classic HTML forms and Vue panels share one listbox. Keep it outside
// scrolling grids, but inside the active modal's top layer.
let open = null
const menu = document.createElement('div')
menu.className = 'studio-choices'
menu.id = 'studio-choices'
menu.role = 'listbox'
menu.hidden = true

export function closeChoices(restoreFocus = false) {
  if (!open) return
  const { anchor } = open
  open = null
  anchor.setAttribute('aria-expanded', 'false')
  anchor.removeAttribute('aria-controls')
  menu.hidden = true
  menu.replaceChildren()
  menu.remove()
  if (restoreFocus && anchor.isConnected) anchor.focus({ preventScroll: true })
}

function placeMenu() {
  if (!open) return
  const { anchor, period } = open
  const rect = anchor.getBoundingClientRect()
  const w = document.documentElement.clientWidth
  const h = window.innerHeight
  if (!rect.width || rect.bottom <= 0 || rect.top >= h) return closeChoices()
  const pad = 10, gap = 8
  const below = h - rect.bottom - gap - pad
  const above = rect.top - gap - pad
  menu.style.minWidth = Math.min(w - 2 * pad, Math.max(rect.width, period ? 192 : 168)) + 'px'
  menu.style.maxHeight = '390px'
  const flip = below < menu.offsetHeight && above > below
  menu.style.maxHeight = Math.min(390, Math.max(flip ? above : below, 92), h - pad * 2) + 'px'
  const x = rect.right - menu.offsetWidth
  const y = flip ? rect.top - gap - menu.offsetHeight : rect.bottom + gap
  menu.style.left = Math.max(pad, Math.min(x < pad ? rect.left : x, w - menu.offsetWidth - pad)) + 'px'
  menu.style.top = Math.max(pad, Math.min(y, h - menu.offsetHeight - pad)) + 'px'
}

function focusRow(index) {
  const rows = menu.querySelectorAll('button:not(:disabled)')
  const row = rows[(index + rows.length) % rows.length]
  if (!row) return
  row.focus({ preventScroll: true })
  if (row.offsetTop < menu.scrollTop + 4) menu.scrollTop = row.offsetTop - 6
  if (row.offsetTop + row.offsetHeight > menu.scrollTop + menu.clientHeight - 4) {
    menu.scrollTop = row.offsetTop + row.offsetHeight - menu.clientHeight + 6
  }
}

export function showChoices(anchor, { label, value, options, period }, choose) {
  const same = open?.anchor === anchor
  closeChoices()
  if (same || anchor.disabled || !options.length) return
  open = { anchor, period }
  anchor.setAttribute('aria-expanded', 'true')
  anchor.setAttribute('aria-controls', menu.id)
  menu.setAttribute('aria-label', label)
  for (const option of options) {
    const row = document.createElement('button')
    row.type = 'button'
    row.role = 'option'
    row.tabIndex = -1
    row.disabled = !!option.disabled
    const selected = option.value === value
    const custom = period && option.value === 'custom'
    row.setAttribute('aria-selected', String(selected))
    if (custom) {
      row.className = 'custom-choice'
      row.innerHTML = window.providerIcon('calendar')
    }
    const caption = document.createElement('span')
    caption.textContent = option.label
    if (anchor.id === 'more-pages') caption.dataset.viewChoice = option.value
    row.title = option.label
    row.append(caption)
    if (selected || custom) row.insertAdjacentHTML('beforeend', window.providerIcon(selected ? 'check' : 'right'))
    row.addEventListener('click', event => {
      event.stopPropagation()
      closeChoices(true)
      choose(option.value)
    })
    menu.append(row)
  }
  ;(anchor.closest('dialog[open]') || document.body).append(menu)
  menu.hidden = false
  placeMenu()
  const rows = [...menu.querySelectorAll('button:not(:disabled)')]
  focusRow(Math.max(0, rows.findIndex(row => row.getAttribute('aria-selected') === 'true')))
}

function onKey(event) {
  if (!open) {
    const trigger = event.target.closest?.('[aria-haspopup="listbox"]')
    if (trigger && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
      event.preventDefault()
      trigger.click()
    }
    return
  }
  if (event.key === 'Tab') return closeChoices(true)
  if (!['Escape', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  event.stopPropagation()
  if (event.key === 'Escape') return closeChoices(true)
  const index = [...menu.querySelectorAll('button:not(:disabled)')].indexOf(document.activeElement)
  focusRow(({ ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: -1 })[event.key])
}

function enhanceSelect(select) {
  const period = select.dataset.picker === 'period'
  const label = select.getAttribute('aria-label')
  const trigger = document.createElement('button')
  trigger.type = 'button'
  trigger.className = period ? 'action dayselect' : 'action picker'
  trigger.dataset.pick = select.dataset.picker
  trigger.id = select.id + '-trigger'
  trigger.setAttribute('aria-haspopup', 'listbox')
  trigger.setAttribute('aria-expanded', 'false')
  const description = select.getAttribute('aria-describedby')
  if (description) trigger.setAttribute('aria-describedby', description)
  trigger.innerHTML = (period ? window.providerIcon('calendar') : '') + '<span></span>' + window.providerIcon('down')
  function sync() {
    const caption = select.dataset.rangeLabel || select.selectedOptions[0]?.textContent?.replace(/…$/, '') || label
    trigger.querySelector('span').textContent = caption
    trigger.title = select.title || caption
    trigger.setAttribute('aria-label', label + '，' + caption)
    trigger.disabled = select.disabled
    trigger.setAttribute('aria-invalid', String(!select.validity.valid))
    if (open?.anchor === trigger && trigger.disabled) closeChoices()
  }
  select.after(trigger)
  select.hidden = true
  sync()
  trigger.addEventListener('click', () => {
    const options = Array.from(select.options, opt => ({
      label: opt.textContent.replace(/…$/, ''), value: opt.value, disabled: opt.disabled,
    }))
    showChoices(trigger, { label, period, value: select.value, options }, value => {
      if (select.disabled || !Array.from(select.options).some(opt => opt.value === value && !opt.disabled)) return
      select.value = value
      select.dispatchEvent(new Event('change', { bubbles: true }))
      sync()
    })
  })
  select.addEventListener('change', sync)
  select.addEventListener('studio:sync', sync)
  select.addEventListener('invalid', event => {
    event.preventDefault()
    sync()
    trigger.focus({ preventScroll: true })
  })
  select.closest('dialog')?.addEventListener('close', () => {
    if (open?.anchor === trigger) closeChoices()
  })
  new MutationObserver(sync).observe(select, { attributes: true, childList: true, subtree: true, characterData: true })
  document.querySelectorAll('label[for="' + select.id + '"]').forEach(el => { el.htmlFor = trigger.id })
}

export function initClassicPickers() {
  document.querySelectorAll('select[data-picker]').forEach(enhanceSelect)
  document.addEventListener('keydown', onKey, true)
  document.addEventListener('pointerdown', event => {
    if (open && !open.anchor.contains(event.target) && !menu.contains(event.target)) closeChoices()
  }, true)
  window.addEventListener('resize', placeMenu)
  window.addEventListener('scroll', event => { if (open && event.target !== menu) placeMenu() }, true)
  window.addEventListener('local-proxy:classic-view-change', () => closeChoices())
  const more = document.querySelector('#more-pages')
  more.addEventListener('click', () => {
    const tabs = [...document.querySelectorAll('.view-tab:not([hidden])')].filter(tab => !tab.offsetWidth)
    const options = tabs.map(tab => ({ value: tab.dataset.view, label: tab.firstChild.textContent.trim() }))
    const value = tabs.find(tab => tab.classList.contains('active'))?.dataset.view
    showChoices(more, { label: '更多页面', options, value }, id => tabs.find(tab => tab.dataset.view === id)?.click())
  })
}
