export function elapsed(ms) {
  if (ms == null || !Number.isFinite(ms)) return '—'
  const value = Math.max(0, ms)
  if (value < 1000) return Math.round(value) + 'ms'
  if (value < 60000) return (value / 1000).toFixed(value < 10000 ? 1 : 0) + 's'
  return Math.floor(value / 60000) + ':' + String(Math.floor(value / 1000) % 60).padStart(2, '0')
}

export function clock(ms) {
  return ms == null ? '—' : new Date(ms).toLocaleTimeString('zh-CN', { hour12: false })
}

export function formatBytes(value) {
  if (value == null || !Number.isFinite(Number(value))) return '未记录'
  const bytes = Math.max(0, Number(value))
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`
}

export function shareWidth(value, total) {
  const part = Number(value)
  const whole = Number(total)
  if (!Number.isFinite(part) || !Number.isFinite(whole) || part <= 0 || whole <= 0) return '0%'
  return `${Math.min(100, part / whole * 100)}%`
}

export function shareLabel(value, total) {
  const part = Number(value)
  const whole = Number(total)
  if (!Number.isFinite(part) || !Number.isFinite(whole) || part <= 0 || whole <= 0) return '0%'
  const percent = part / whole * 100
  return percent < 0.1 ? '<0.1%' : `${percent.toFixed(percent >= 10 ? 0 : 1)}%`
}

export function errorName(kind) {
  if (/^http_\d+$/.test(kind)) return 'HTTP ' + kind.slice(5)
  return ({
    connection_timeout: '等待响应超时', connection: '连接异常', stream_idle_timeout: '上游长时间无数据',
    stream_interrupted: '响应中断', upstream_error: '上游报错', request_item_id_repair: '请求修复',
    request_aborted: '请求异常中止',
    model_capacity: '模型繁忙', empty_response: '空响应', client_disconnected: '客户端取消',
    manual_stop: '用户主动结束', session_superseded: '同会话接管', process_restarted: '中转重启',
  })[kind] || kind || '请求失败'
}

export function timing(item, now) {
  const running = item.state === 'running'
  const waiting = running && item.phase === 'retrying'
  const retries = Number(item.retry_count || 0)
  const end = running ? now : item.finished_at
  const total = elapsed(running ? end - item.started_at : item.duration_ms)
  const current = item.attempt_started_at != null && end != null
    ? elapsed(end - item.attempt_started_at) : '—'
  const retrySeconds = Math.max(0, Math.ceil((item.retry_at - now) / 1000))
  const phase = ({
    connecting: '等待响应', waiting_first_chunk: '等待首包',
    preflighting_sse: '检查首包', receiving: '接收中', retrying: '重试等待',
  })[item.phase] || '处理中'
  const countdown = retrySeconds ? retrySeconds + 's 后重试' : '准备重试'
  const label = waiting ? '累计 ' + total : retries ? current : total
  const hint = waiting ? '已失败 ' + retries + ' 次'
    : running ? '第 ' + (retries + 1) + ' 次尝试'
    : retries ? '重试 ' + retries + ' 次' : ''
  return {
    phase, countdown, label, total, current, hint, waiting,
    status: waiting ? '重试中' : '运行中',
    stage: waiting ? countdown : phase,
    attempt: waiting ? hint : '第 ' + (retries + 1) + ' 次',
    previous: item.error_kind ? '上次 ' + errorName(item.error_kind) : '',
    secondary: !waiting && retries ? '累计 ' + total : '',
  }
}

// Only adjacent, identical failures from the same provider can be folded together.
export function groupEvents(events) {
  const groups = []
  for (const event of events) {
    const group = groups.at(-1)
    const prior = group?.events.at(-1)
    if (prior && prior.attempt === event.attempt + 1 &&
      ['provider_id', 'kind', 'summary', 'outcome', 'response_status'].every(k => prior[k] === event[k])) {
      group.events.push(event)
    } else {
      groups.push({ first: event, events: [event] })
    }
  }
  return groups
}

export function modelRoute(item) {
  const mapped = item.upstream_model
  const actual = item.upstream_response_model
  const changes = [mapped !== item.model ? mapped : null, actual !== (mapped || item.model) ? actual : null].filter(Boolean)
  return changes.length ? '→ ' + changes.join(' → ') : ''
}
