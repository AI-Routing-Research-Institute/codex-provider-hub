import { formatTokenCount } from './token-format.js'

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

export function cacheRate(read, total) {
  if (!Number.isSafeInteger(read) || !Number.isSafeInteger(total) || read < 0 || total <= 0 || read > total) return null
  const percent = read / total * 100
  return percent > 0 && percent < 0.01 ? '<0.01%' : percent > 99.99 && read < total ? '>99.99%' : Number(percent.toFixed(2)) + '%'
}

// Local masking reuse measures text segments. Only the upstream can report
// a token hit. Earlier Codex records did not distinguish missing from zero.
export function upstreamCacheStats(current) {
  if (current?.usage_source !== 'upstream' || current.state === 'running') return null
  const cache = current.request_parts?.prompt_cache
  const reported = current.cache_reported ?? (current.cached_tokens > 0)
  if (!cache && reported !== true) return null
  const read = cache ? cache.read_tokens : current.cached_tokens
  const total = cache ? cache.input_tokens : current.input_tokens
  const rate = cacheRate(read, total)
  return rate ? { read, total, rate } : null
}

export function upstreamCache(current) {
  const stats = upstreamCacheStats(current)
  if (!stats) return null
  const { read, total, rate } = stats
  return {
    rate,
    read: read.toLocaleString('zh-CN'),
    total: total.toLocaleString('zh-CN'),
    uncached: (total - read).toLocaleString('zh-CN'),
  }
}

export function sessionTokenStats(info) {
  if (info === undefined) return null
  const { actual, logged } = info || {}
  if (![actual, logged].every(n => Number.isSafeInteger(n) && n >= 0)) {
    return { label: '暂无本地用量记录', tone: 'ash' }
  }
  const difference = logged - actual
  const sign = difference > 0 ? '+' : ''
  return {
    label: difference === 0 ? '一致' : difference > 0 ? '日志偏高' : '日志偏低',
    tone: difference === 0 ? 'green' : 'gold',
    hint: difference > 0 ? '按轮次触发自动压缩可能使日志累计偏高。' : '',
    actual: formatTokenCount(actual),
    logged: formatTokenCount(logged),
    difference: sign + formatTokenCount(difference),
    exact: {
      actual: actual.toLocaleString('zh-CN'),
      logged: logged.toLocaleString('zh-CN'),
      difference: sign + difference.toLocaleString('zh-CN'),
    },
  }
}

export function sessionRepairStatus(status, stats) {
  if (!stats || status === undefined) return null
  if (status === 'pending') {
    return { label: '等待修正', tone: 'gold', hint: '代理会在 7 天内尝试核对用量，使用中的会话会稍后重试。' }
  }
  if (status === 'failed') {
    return { label: '修正失败', tone: 'pink', hint: '未能完成日志读写或校验。' }
  }
  if (status === 'succeeded' && (!stats.difference || stats.difference === '0')) {
    return { label: '修正成功', tone: 'green', hint: '已修正两处会话累计。Codex 下次记录用量时会更新索引。' }
  }
  if (status === 'skipped' || (stats.difference && stats.difference !== '0')) {
    return { label: '已跳过', tone: 'ash', hint: '无法安全核对当前差额，已保留原日志。' }
  }
  if (stats.difference === '0') return { label: '无需修正', tone: 'ash' }
  return null
}

export function maskingSummary(info) {
  if (!info) return ''
  if (info.state === 'failed') return '脱敏异常，已发送原文'
  if (info.state === 'warning') return '未执行脱敏，已发送原文'
  const parts = [info.hits ? '替换 ' + info.hits + ' 处' : '未命中敏感内容']
  if (info.delta_bytes) parts.push('正文 ' + (info.delta_bytes > 0 ? '+' : '−') + formatBytes(Math.abs(info.delta_bytes)))
  if (info.stable && info.texts) parts.push('前缀复用 ' + info.leading + '/' + info.texts + ' 段')
  else if (!info.stable) parts.push('单次请求隔离')
  if (info.memory_warning) parts.push('本地记忆受限')
  return parts.join(' · ')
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

// This threshold is visual only. The proxy owns timeouts and retry decisions.
const STREAM_IDLE_HINT_MS = 45_000

function streamProgress(item, now) {
  if (item.state !== 'running' || !['preflighting_sse', 'receiving'].includes(item.phase)) return null
  const kind = item.stream_activity
  if (!['pending', 'reasoning', 'output', 'tool'].includes(kind)) return null
  const bytes = item.attempt_response_bytes
  if (!Number.isSafeInteger(bytes) || bytes <= 0) return null
  const stage = ({ reasoning: '模型推理中', output: '正文输出中', tool: '生成工具调用' })[kind]
  const last = item.last_activity_at
  const valid = Number.isFinite(last) && last >= (item.attempt_started_at ?? item.started_at)
  const gap = valid ? now - last : 0
  const idle = gap >= STREAM_IDLE_HINT_MS ? Math.floor(gap / 1000) + ' 秒无新数据' : ''
  const size = formatBytes(bytes)
  const received = '已收 ' + size
  const detail = ['本次已接收 ' + size, valid && '最近收包 ' + clock(last), idle]
    .filter(Boolean).join(' · ')
  return { kind, stage, received, idle, detail }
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
  const progress = streamProgress(item, now)
  const phase = progress?.stage || ({
    connecting: '等待响应', waiting_first_chunk: '等待首包',
    preflighting_sse: '检查首包', receiving: '接收中', retrying: '重试等待',
  })[item.phase] || '处理中'
  const countdown = retrySeconds ? retrySeconds + 's 后重试' : '准备重试'
  const label = waiting ? '累计 ' + total : retries ? current : total
  const hint = waiting ? '已失败 ' + retries + ' 次'
    : running ? '第 ' + (retries + 1) + ' 次尝试'
    : retries ? '重试 ' + retries + ' 次' : ''
  const previous = item.error_kind ? '上次 ' + errorName(item.error_kind) : ''
  const attempt = waiting ? hint : '第 ' + (retries + 1) + ' 次'
  const stage = waiting ? countdown : phase
  return {
    phase, countdown, label, total, current, hint, waiting, progress,
    status: waiting ? '重试中' : '运行中',
    stage, attempt, previous,
    stageTitle: running ? [attempt, stage, progress?.detail, previous, item.error_summary].filter(Boolean).join(' · ') : '',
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
