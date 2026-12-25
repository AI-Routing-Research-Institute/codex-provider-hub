import { formatTokenCount } from './token-format.js'

export const chartOptions = [
  { value: 'trend', label: '趋势' }, { value: 'cumulative', label: '累计' },
  { value: 'calendar', label: '日历' }, { value: 'punch', label: '时段节律' },
  { value: 'waffle', label: '构成' }, { value: 'barcode', label: '发丝线' },
]
export const periodOptions = [
  { value: 'today', label: '今日' }, { value: '24h', label: '近 24 小时' },
  { value: '7d', label: '近 7 天' }, { value: '30d', label: '近 30 天' }, { value: 'all', label: '全部' },
]
export const metricOptions = [
  { value: 'tokens', label: 'Token' }, { value: 'requests', label: '请求数' }, { value: 'success', label: '成功率' },
]
const colors = ['#a6b6ff', '#69d3b6', '#71bcff', '#f4b975', '#bf9aff', '#f091ad', '#68c8e4', '#a2aabe']

export function formatMetric(key, number) {
  if (key === 'success') return number == null ? '—' : number.toFixed(1) + '%'
  if (key === 'requests') return Math.round(number).toLocaleString('zh-CN')
  return formatTokenCount(number)
}

export function successRate(total) {
  return total.request_count > 0 ? 100 * total.successful_requests / total.request_count : null
}

export function buildPoints(buckets, granularity, metric, cumulative) {
  const totals = { total_tokens: 0, request_count: 0, successful_requests: 0, input_tokens: 0, output_tokens: 0 }
  const twoDigits = value => String(value).padStart(2, '0')
  return buckets.map(bucket => {
    const date = new Date(bucket.start_at)
    const day = twoDigits(date.getMonth() + 1) + '/' + twoDigits(date.getDate())
    const label = granularity === 'hour' ? twoDigits(date.getHours()) + ':00' : day
    if (cumulative) {
      for (const key of Object.keys(totals)) totals[key] += Number(bucket[key] || 0)
    }
    const row = cumulative ? totals : bucket
    const point = {
      label, time: granularity === 'hour' ? day + ' ' + label : day,
      tokens: row.total_tokens, requests: row.request_count, success: successRate(row),
      input: row.input_tokens, output: row.output_tokens, succeeded: row.successful_requests,
    }
    return { ...point, value: point[metric] }
  })
}

export function rankUsage(status, selectedId, total) {
  const names = new Map(status.providers.map((item, i) => [item.provider_id, { name: item.name, color: colors[i % colors.length] }]))
  const rows = selectedId ? [[selectedId, total]] : Object.entries(status.usage?.by_provider || {})
  const sum = rows.reduce((n, [, data]) => n + data.total_tokens, 0)
  return rows.filter(([, data]) => data.total_tokens > 0)
    .map(([id, data]) => ({
      id, name: names.get(id)?.name || '历史供应商 · ' + id.slice(-6),
      color: names.get(id)?.color || '#99a2b7', amount: data.total_tokens,
      percent: sum ? 100 * data.total_tokens / sum : 0,
    })).sort((a, b) => b.amount - a.amount)
}

// Round cumulative boundaries, so tiny suppliers never add extra cells or hide the last one.
export function composition(rows) {
  let end = 0, count = 0
  return rows.flatMap(row => {
    end += row.percent
    const next = Math.round(end)
    const cells = Array(next - count).fill(row)
    count = next
    return cells
  })
}
