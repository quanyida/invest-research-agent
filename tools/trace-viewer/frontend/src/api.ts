import axios from 'axios'
import type { TraceQuery, TraceList, TraceDetail, TraceStats } from './types'

const http = axios.create({ baseURL: '/api', timeout: 8000 })
export const api = {
  traces: (params: TraceQuery, signal?: AbortSignal) => http.get<TraceList>('/traces', { params, signal }).then(r => r.data),
  detail: (id: string, signal?: AbortSignal) => http.get<TraceDetail>('/traces/' + encodeURIComponent(id), { signal }).then(r => r.data),
  stats: (signal?: AbortSignal) => http.get<TraceStats>('/stats', { signal }).then(r => r.data),
  deleteTrace: (id: string) => http.delete('/traces/' + encodeURIComponent(id)),
}
export function readError(error: unknown): string {
  const status = axios.isAxiosError(error) ? error.response?.status : undefined
  if (status === 404) return '这条 Trace 不存在，可能已被删除或过期。'
  if (status === 400 || status === 422) return '筛选条件无效，请检查时间范围与 ID。'
  if (status === 403) return '访问被拒绝，请通过本机入口打开。'
  return '未能读取本地 Trace Service。请确认 127.0.0.1:4318 正在运行，再试一次。'
}
