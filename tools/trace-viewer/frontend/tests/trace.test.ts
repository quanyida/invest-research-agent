import test from 'node:test'
import assert from 'node:assert/strict'
import { category, outcome, spanRows, timeline, timeMs, tokenInfo } from '../src/trace'
import type { Span } from '../src/types'

const iso = (ms:number) => new Date(1_704_067_200_000 + ms).toISOString()
function span(id:string, parent:string | null, from:number, length:number, type='agent'):Span {
  return {trace_id:'trace', span_id:id, parent_span_id:parent, span_name:id, span_kind:'INTERNAL', span_type:type,
    start_time:iso(from), end_time:iso(from+length), duration_ms:length, status:'ok', attributes:{}, events:[], resource:{}, scope:{}}
}

test('T11/12: positions follow true start and duration, including partial overlaps', () => {
  const root = span('r',null,0,200), child=span('c','r',50,100)
  const axis=timeline([root,child],root,800)
  assert.equal(axis.duration,200)
  assert.deepEqual(axis.bar(root),{x:0,width:800})
  assert.deepEqual(axis.bar(child),{x:200,width:400})
  assert.ok(Math.abs(timeMs('2024-01-01T00:00:00.015060Z')-timeMs('2024-01-01T00:00:00.015000Z') - 0.06) < 0.001)
  assert.equal(timeline([root,child],root,1600).bar(child).width,800)
})

test('tree hierarchy, collapse, late/unknown parents and cycles are bounded', () => {
  const rows = [span('late','missing',400,100),span('child','root',50,100),span('root',null,0,200),span('grandchild','child',51,10)]
  assert.deepEqual(spanRows(rows,new Set()).map(r=>[r.span.span_id,r.depth]),[['root',0],['child',1],['grandchild',2],['late',0]])
  assert.deepEqual(spanRows(rows,new Set(['root'])).map(r=>r.span.span_id),['root','late'])
  const cycle=[span('a','b',0,0),span('b','a',1,0)]
  assert.equal(spanRows(cycle,new Set()).length,2)
  assert.equal(spanRows(Array.from({length:10000},(_,i)=>span(String(i),i ? String(i-1):null,i,1)),new Set(['0'])).length,1)
})

test('T13: explicit failures and MCP/Local classification', () => {
  assert.equal(outcome('error').tone,'danger')
  assert.equal(outcome('unset').label,'未报告')
  assert.equal(category({...span('t',null,0,1,'tool'), attributes:{'invest.tool_kind':'mcp'}}),'MCP')
  assert.equal(category(span('t',null,0,1,'tool')),'Local')
})

test('T14: unavailable is never estimated and zero is real token usage', () => {
  assert.deepEqual(tokenInfo(span('llm',null,0,1,'generation')),{input:'unavailable',output:'unavailable',status:'unavailable'})
  assert.deepEqual(tokenInfo({...span('llm',null,0,1,'generation'),
    attributes:{'gen_ai.usage.input_tokens':0,'gen_ai.usage.output_tokens':7}}),{input:0,output:7,status:'available'})
})
