export interface Trace {
  trace_id: string
  root_span_id: string | null
  service_name: string | null
  conversation_id: string | null
  message_id: string | null
  run_id: string | null
  user_id?: string | null
  root_span_name: string | null
  question_summary?: string | null
  question_label?: string | null
  start_time: string
  end_time: string
  duration_ms: number
  status: string
  span_count: number
  created_at: string
}
export interface SpanEvent { name: string; time: string; attributes: Record<string, unknown> }
export interface Span {
  trace_id: string
  span_id: string
  parent_span_id: string | null
  span_name: string
  span_kind: string | null
  span_type: string | null
  start_time: string
  end_time: string
  duration_ms: number
  status: string
  attributes: Record<string, unknown>
  events: SpanEvent[]
  resource: Record<string, unknown>
  scope: Record<string, unknown>
}
export interface TraceQuery {
  page: number
  page_size: number
  question_label?: string
  start_time?: string
  end_time?: string
  run_id?: string
  conversation_id?: string
  message_id?: string
  trace_id?: string
  service_name?: string
  status?: string
}
export interface TraceList { items: Trace[]; total: number; page: number; page_size: number }
export interface TraceDetail { trace: Trace; spans: Span[]; truncated: boolean }
export interface TraceStats {
  total: number
  success: number
  failed: number
  average_duration_ms: number | null
  p95_duration_ms: number | null
  recent_count: number
}
