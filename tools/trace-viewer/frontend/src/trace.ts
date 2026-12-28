import type { Span, Trace } from './types'

const localTime = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium', hour12: false })
export const labelFor = (trace: Trace) => trace.question_summary || trace.question_label ||
  (trace.message_id ? '问题摘要未采集 · ' + trace.message_id.slice(0, 8) : '问题摘要未采集')
export const elapsed = (ms: number | null | undefined) => {
  if (ms == null || !Number.isFinite(ms)) return '—'
  return ms >= 1000 ? (ms / 1000).toFixed(ms >= 10000 ? 1 : 2) + ' 秒' : ms.toFixed(ms >= 10 ? 0 : 1) + ' 毫秒'
}
export function dateLabel(value: string) {
  const parsed = new Date(value)
  return Number.isFinite(parsed.getTime()) ? localTime.format(parsed) : '—'
}
export const outcome = (value: string) => {
  const key = value?.toLowerCase()
  return key === 'ok' || key === 'success' ? { label: '成功', tone: 'success' as const }
    : key === 'error' || key === 'failed' ? { label: '失败', tone: 'danger' as const }
    : { label: '未报告', tone: 'info' as const }
}
export const category = (span: Span) => {
  const attrs = span.attributes || {}
  const type = span.span_type || attrs['invest.span_type'] || attrs['gen_ai.operation.name']
  if (type === 'generation' || type === 'chat' || type === 'llm') return 'LLM'
  if (type === 'tool' || type === 'execute_tool' || type === 'mcp' || type === 'local') {
    const name = attrs['gen_ai.tool.name']
    return type === 'mcp' || attrs['invest.tool_kind'] === 'mcp' || (typeof name === 'string' && name.startsWith('mcp__')) ? 'MCP' : 'Local'
  }
  if (type === 'agent' || type === 'invoke_agent' || type === 'reply') return 'Reply'
  return 'Span'
}
export function tokenInfo(span: Span) {
  const attrs = span.attributes || {}
  function count(field: string) {
    const value = attrs[field]
    return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : 'unavailable'
  }
  const input = count('gen_ai.usage.input_tokens')
  const output = count('gen_ai.usage.output_tokens')
  return {input, output, status: attrs['invest.token_usage'] !== 'unavailable' &&
    typeof input === 'number' && typeof output === 'number' ? 'available' : 'unavailable'}
}
export const timeMs = (value: string): number => {
  const ordinary = Date.parse(value)
  if (!Number.isFinite(ordinary)) return 0
  const decimal = value.match(/\.(\d{4,})(?:Z|[+-]\d\d:\d\d)$/)?.[1]
  return ordinary + (decimal ? Number('0.' + decimal.slice(3)) : 0)
}
export function timeline(spans: Span[], trace: Pick<Trace, 'start_time' | 'end_time' | 'duration_ms'>, width: number) {
  const origin = spans.reduce((earliest, span) => Math.min(earliest, timeMs(span.start_time)), timeMs(trace.start_time))
  const stop = spans.reduce((latest, span) => Math.max(latest, timeMs(span.end_time), timeMs(span.start_time) + span.duration_ms),
    Math.max(timeMs(trace.end_time), timeMs(trace.start_time) + trace.duration_ms))
  const duration = Math.max(stop - origin, 0.001)
  return {
    duration,
    bar: (span: Span) => ({
      x: Math.max(0, timeMs(span.start_time) - origin) / duration * width,
      width: Math.max(0, span.duration_ms) / duration * width,
    }),
  }
}
export function spanRows(spans: Span[], collapsed: ReadonlySet<string>) {
  const ids = new Set(spans.map(span => span.span_id))
  const children = new Map<string, Span[]>()
  const roots: Span[] = []
  const rows: { span: Span; depth: number; hasChildren: boolean }[] = []
  const visited = new Set<string>()
  function append(map: Map<string, Span[]>, key: string, span: Span) {
    if (!map.has(key)) map.set(key, [])
    map.get(key)!.push(span)
  }
  const sorted = [...spans].sort((a,b) => timeMs(a.start_time)-timeMs(b.start_time) || a.span_id.localeCompare(b.span_id))
  for (const span of sorted) {
    const id = span.parent_span_id
    if (id && id !== span.span_id && ids.has(id)) append(children, id, span)
    else roots.push(span)
  }
  function walk(start: Span, hidden = false) {
    const stack = [{span: start, depth: 0, hidden}]
    while (stack.length) {
      const item = stack.pop()!
      const id = item.span.span_id
      if (visited.has(id)) continue
      visited.add(id)
      const kids = children.get(id) || []
      if (!item.hidden) rows.push({span: item.span, depth: item.depth, hasChildren: Boolean(kids.length)})
      const nextHidden = item.hidden || collapsed.has(id)
      for (let i=kids.length-1;i>=0;i--) stack.push({span:kids[i],depth:item.depth+1,hidden:nextHidden})
    }
  }
  for (const span of roots) walk(span)
  // Invalid/cyclic parents cannot make a span disappear or loop forever.
  for (const span of sorted) if (!visited.has(span.span_id)) walk(span)
  return rows
}
