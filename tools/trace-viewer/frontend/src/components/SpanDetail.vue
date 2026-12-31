<script setup lang="ts">
import { computed } from 'vue'
import { category, elapsed, outcome, tokenInfo } from '../trace'
import type { Span } from '../types'

const props = defineProps<{span:Span | null}>()
const attrs = computed(() => props.span?.attributes || {})
const kind = computed(() => props.span ? category(props.span) : '')
const token = computed(() => props.span ? tokenInfo(props.span) : null)
const show = (value:unknown) => value === undefined || value === null || value === '' ? '—' : String(value)
function summary(key:string) {
  const value = attrs.value[key]
  if (!value) return 'unavailable'
  if (typeof value === 'string') {
    try { return JSON.stringify(JSON.parse(value),null,2) } catch { return value }
  }
  return JSON.stringify(value,null,2)
}
const asJson = (value:unknown) => JSON.stringify(value,null,2)
</script>
<template>
  <section class="panel span-detail">
    <header class="section-head"><div><h2>Span 详情</h2><p>{{ span ? span.span_name : '选择时间瀑布中的一项' }}</p></div>
      <el-tag v-if="span" :type="outcome(span.status).tone">{{ outcome(span.status).label }}</el-tag>
    </header>
    <div v-if="span" class="detail-content">
      <dl class="definition-grid">
        <dt>Span Name</dt><dd>{{ span.span_name }}</dd>
        <dt>Span ID</dt><dd><code>{{ span.span_id }}</code></dd>
        <dt>Parent Span ID</dt><dd><code>{{ span.parent_span_id || '—' }}</code></dd>
        <dt>Span Kind / 类型</dt><dd>{{ show(span.span_kind) }} / {{ kind }}</dd>
        <dt>Start Time</dt><dd><time :datetime="span.start_time">{{ span.start_time }}</time></dd>
        <dt>End Time</dt><dd><time :datetime="span.end_time">{{ span.end_time }}</time></dd>
        <dt>Duration</dt><dd>{{ elapsed(span.duration_ms) }}</dd>
        <dt>Status</dt><dd>{{ outcome(span.status).label }} <code>{{ span.status }}</code></dd>
      </dl>
      <div v-if="kind === 'LLM' && token" class="inspector-group">
        <h3>模型与 Token</h3>
        <dl class="definition-grid">
          <dt>模型名称</dt><dd>{{ show(attrs['gen_ai.request.model']) }}</dd>
          <dt>输入 Token</dt><dd>{{ token.input }}</dd>
          <dt>输出 Token</dt><dd>{{ token.output }}</dd>
          <dt>Token Usage</dt><dd><code>{{ token.status }}</code></dd>
        </dl>
      </div>
      <div v-if="['tool_selector', 'jev_selector'].includes(String(attrs['gen_ai.operation.name']))" class="inspector-group">
        <h3>初始化 Tool Selector</h3>
        <dl class="definition-grid">
          <dt>调用协议</dt><dd>{{ show(attrs['invest.selector.protocol']) }}</dd>
          <dt>目录接口数</dt><dd>{{ show(attrs['invest.selector.input_tool_count']) }}</dd>
          <dt>已评分 / 评分题数</dt><dd>{{ show(attrs['invest.selector.scored_tool_count']) }} / {{ show(attrs['invest.selector.question_count']) }}</dd>
          <dt>请求批次</dt><dd>{{ show(attrs['invest.selector.batch_count']) }}</dd>
          <dt>排序耗时</dt><dd>{{ show(attrs['invest.selector.duration_ms']) }} ms</dd>
          <dt>选中接口</dt><dd>{{ show(attrs['invest.selector.selected_tool_count']) }}</dd>
          <template v-if="attrs['gen_ai.operation.name'] === 'tool_selector'">
          <dt>实际注册</dt><dd>{{ show(attrs['invest.selector.registered_tool_count']) }}</dd>
          </template>
          <dt>总 Token</dt><dd>{{ attrs['gen_ai.usage.total_tokens'] ?? 'unavailable' }}</dd>
          <dt>成功 / 降级</dt><dd>{{ show(attrs['invest.selector.selection_success']) }} / {{ show(attrs['invest.selector.fallback_used']) }}</dd>
          <dt>降级原因</dt><dd>{{ show(attrs['invest.selector.fallback_reason']) }}</dd>
        </dl>
        <details><summary>目录评分、选中和排除原因</summary><pre>{{ summary('invest.selector.detail') }}</pre></details>
      </div>
      <div v-if="attrs['invest.discovery.phase']" class="inspector-group">
        <h3>Tool Discovery</h3>
        <dl class="definition-grid">
          <dt>Phase</dt><dd>{{ show(attrs['invest.discovery.phase']) }}</dd>
          <template v-for="key in ['candidate_count', 'question_chars', 'selected_count', 'contract_failed', 'registered_count', 'duplicate_count', 'lookup_count', 'generated_count', 'requirement_count', 'processed_requirement_count', 'pending_requirement_count']" :key="key">
            <template v-if="attrs['invest.discovery.' + key] !== undefined">
              <dt>{{ key }}</dt><dd>{{ show(attrs['invest.discovery.' + key]) }}</dd>
            </template>
          </template>
        </dl>
        <details v-if="attrs['invest.discovery.search_terms']"><summary>各次搜索词（仅安全领域标签 / 接口名）</summary>
          <pre>{{ summary('invest.discovery.search_terms') }}</pre>
        </details>
        <details v-if="attrs['invest.discovery.registered']"><summary>实际新增独立接口</summary>
          <pre>{{ summary('invest.discovery.registered') }}</pre>
        </details>
        <details v-if="attrs['invest.discovery.candidates']"><summary>AKShare candidates / rank / official match score</summary>
          <pre>{{ summary('invest.discovery.candidates') }}</pre>
        </details>
      </div>
      <div v-if="attrs['invest.skill.stage'] || attrs['invest.skill.names']" class="inspector-group">
        <h3>金融 Skill</h3>
        <dl class="definition-grid">
          <dt>阶段</dt><dd>{{ ({metadata:'元数据注入',body_read:'Skill 激活 / 正文读取',reference_read:'参考资料读取'} as Record<string,string>)[String(attrs['invest.skill.stage'])] || '发现时已激活' }}</dd>
          <dt>Skill 名称</dt><dd>{{ show(attrs['invest.skill.name']) }}</dd>
          <dt>Reference</dt><dd>{{ show(attrs['invest.skill.reference']) }}</dd>
          <dt>结果</dt><dd>{{ show(attrs['invest.skill.status']) }}</dd>
          <dt>元数据数量</dt><dd>{{ show(attrs['invest.skill.metadata_count']) }}</dd>
        </dl>
        <details v-if="attrs['invest.skill.names']"><summary>实际元数据或已激活 Skill 名称</summary><pre>{{ summary('invest.skill.names') }}</pre></details>
      </div>
      <div v-if="!attrs['invest.discovery.phase'] && !['skill_metadata'].includes(String(attrs['gen_ai.operation.name'])) && (kind === 'MCP' || kind === 'Local')" class="inspector-group">
        <h3>工具调用 · {{ kind }}</h3>
        <dl class="definition-grid">
          <dt>完整名称</dt><dd><code>{{ attrs['gen_ai.tool.name'] || span.span_name }}</code></dd>
          <dt>执行状态</dt><dd>{{ attrs['invest.tool.state'] || outcome(span.status).label }}</dd>
          <dt>执行耗时</dt><dd>{{ elapsed(span.duration_ms) }}</dd>
        </dl>
        <h4>脱敏参数摘要</h4><pre>{{ summary('invest.tool_args_summary') }}</pre>
        <h4>脱敏结果摘要</h4><pre>{{ summary('invest.tool_result_summary') }}</pre>
      </div>
      <details class="inspector-group"><summary>Attributes · {{ Object.keys(attrs).length }}</summary><pre>{{ asJson(attrs) }}</pre></details>
      <details class="inspector-group"><summary>Events · {{ span.events.length }}</summary><pre>{{ asJson(span.events) }}</pre></details>
    </div>
  </section>
</template>
