<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import TraceWaterfall from '../components/TraceWaterfall.vue'
import SpanDetail from '../components/SpanDetail.vue'
import { api, readError } from '../api'
import { dateLabel, elapsed, labelFor, outcome } from '../trace'
import type { TraceDetail } from '../types'

const route = useRoute()
const router = useRouter()
const data = ref<TraceDetail | null>(null)
const loading = ref(false)
const deleting = ref(false)
const error = ref('')
const selected = ref<string | null>(null)
const span = computed(() => data.value?.spans.find(s => s.span_id === selected.value) || null)
let request:AbortController | null = null
async function refresh(id = String(route.params.id)) {
  request?.abort()
  const current = new AbortController()
  request = current
  loading.value = true
  error.value = ''
  try {
    const detail = await api.detail(id,current.signal)
    if (request !== current) return
    data.value = detail
    if (!detail.spans.some(s => s.span_id === selected.value)) selected.value = detail.trace.root_span_id || detail.spans[0]?.span_id || null
    if (!detail.spans.some(s => s.span_id === selected.value)) selected.value = detail.spans[0]?.span_id || null
  } catch (cause) {
    if (request === current) error.value = readError(cause)
  } finally {
    if (request === current) loading.value = false
  }
}
async function remove() {
  const id = data.value?.trace.trace_id
  if (!id) return
  try { await ElMessageBox.confirm('此操作只删除本地追踪记录，不会删除投研聊天。是否继续？','删除这条 Trace',{type:'warning',confirmButtonText:'删除',cancelButtonText:'取消'}) }
  catch { return }
  deleting.value = true
  try { await api.deleteTrace(id); await router.push('/traces') }
  catch (cause) { error.value = readError(cause) }
  finally { deleting.value = false }
}
watch(() => route.params.id, id => {data.value = null; selected.value = null; void refresh(String(id))}, {immediate:true})
onBeforeUnmount(() => {const previous=request; request=null; previous?.abort()})
</script>
<template>
  <div class="crumb"><router-link to="/traces">← 返回执行链路</router-link></div>
  <div class="page-heading detail-heading">
    <div><p class="eyebrow">TRACE / DETAIL</p><h1>{{ data ? labelFor(data.trace) : 'Trace 详情' }}</h1>
      <p v-if="data" class="lead">{{ data.trace.service_name || '未知服务' }} · {{ dateLabel(data.trace.start_time) }} · {{ elapsed(data.trace.duration_ms) }}</p></div>
    <div class="refresh-controls"><el-button :loading="loading" @click="refresh()">刷新</el-button><el-button v-if="data" type="danger" plain :loading="deleting" @click="remove">删除 Trace</el-button></div>
  </div>
  <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
  <el-skeleton v-else-if="loading && !data" :rows="7" animated />
  <template v-if="data">
    <section class="panel trace-identifiers">
      <div><label>Trace ID</label><code>{{ data.trace.trace_id }}</code></div>
      <div><label>Run ID</label><code>{{ data.trace.run_id || '—' }}</code></div>
      <div><label>Conversation ID</label><code>{{ data.trace.conversation_id || '—' }}</code></div>
      <div><label>Message ID</label><code>{{ data.trace.message_id || '—' }}</code></div>
      <div><label>执行状态</label><el-tag :type="outcome(data.trace.status).tone" size="small">{{ outcome(data.trace.status).label }}</el-tag></div>
    </section>
    <el-alert v-if="data.truncated" :title="'此链路过大，服务仅返回 ' + data.spans.length + ' / ' + data.trace.span_count + ' 个 Span。'" type="warning" show-icon :closable="false" />
    <div class="detail-grid">
      <trace-waterfall :trace="data.trace" :spans="data.spans" :selected="selected" @select="selected=$event" />
      <span-detail :span="span" />
    </div>
  </template>
</template>
