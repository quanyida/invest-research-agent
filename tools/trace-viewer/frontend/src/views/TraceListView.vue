<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, readError } from '../api'
import { dateLabel, elapsed, labelFor, outcome } from '../trace'
import type { Trace, TraceQuery, TraceStats } from '../types'

const router = useRouter()
const ids = [
  {key:'run_id', label:'Run ID'}, {key:'conversation_id', label:'Conversation ID'},
  {key:'message_id', label:'Message ID'}, {key:'trace_id', label:'Trace ID'}, {key:'service_name', label:'服务名称'},
] as const
const questionLabels = ['财报','年报','季报','利润','营收','资产','估值','行情','指数','股票','分析','公告','业务','行业','现金流','新闻','复盘']
const filters = reactive({question_label:'',run_id:'',conversation_id:'',message_id:'',trace_id:'',service_name:'',status:''})
const range = ref<[Date,Date] | null>(null)
const table = ref<Trace[]>([])
const statistics = ref<TraceStats | null>(null)
const busy = ref(false)
const error = ref('')
const statisticsError = ref(false)
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const auto = ref(false)
const interval = ref(15)
let pending: AbortController | null = null
let timer: ReturnType<typeof setInterval> | undefined
let applied: Omit<TraceQuery, 'page' | 'page_size'> = {}

async function refresh() {
  pending?.abort()
  const current = new AbortController()
  pending = current
  const query: TraceQuery = {...applied, page: page.value, page_size: pageSize.value }
  busy.value = true
  error.value = ''
  statisticsError.value = false
  const results = await Promise.allSettled([api.traces(query, current.signal), api.stats(current.signal)])
  if (pending !== current) return
  const [list, stats] = results
  if (list.status === 'fulfilled') {
    table.value = list.value.items
    total.value = list.value.total
  } else {
    error.value = readError(list.reason)
    table.value = []
    total.value = 0
  }
  if (stats.status === 'fulfilled') statistics.value = stats.value
  else statisticsError.value = true
  busy.value = false
}
function apply() {
  const query: typeof applied = {}
  for (const {key} of ids) {
    const value = filters[key].trim()
    if (value) query[key] = value
  }
  if (filters.question_label) query.question_label = filters.question_label
  if (filters.status) query.status = filters.status
  if (range.value) {
    query.start_time = range.value[0].toISOString()
    query.end_time = range.value[1].toISOString()
  }
  applied = query
  page.value = 1
  void refresh()
}
function clear() {
  Object.keys(filters).forEach(key => filters[key as keyof typeof filters] = '')
  range.value = null
  apply()
}
function open(trace: Trace) { void router.push({name:'trace-detail',params:{id:trace.trace_id}}) }
const metrics = computed(() => {
  const s = statistics.value
  return [
    {name:'累计 Trace', value:s?.total}, {name:'成功', value:s?.success},
    {name:'失败', value:s?.failed, warning:true}, {name:'平均耗时',value:elapsed(s?.average_duration_ms)},
    {name:'P95 耗时',value:elapsed(s?.p95_duration_ms)}, {name:'最近 24 小时',value:s?.recent_count},
  ]
})
function setTimer() {
  clearInterval(timer)
  if (auto.value) timer = setInterval(() => {
    if (!busy.value && document.visibilityState === 'visible') void refresh()
  }, interval.value * 1000)
}
watch([auto,interval], setTimer)
onMounted(refresh)
onUnmounted(() => { clearInterval(timer); const previous = pending; pending = null; previous?.abort() })
</script>

<template>
  <div class="page-heading">
    <div><p class="eyebrow">OBSERVABILITY / TRACES</p><h1>执行链路</h1><p class="lead">按 Run、会话或时间查找投研请求，查看模型调用、工具和异常。</p></div>
    <div class="refresh-controls">
      <el-switch v-model="auto" aria-label="自动刷新" /><span>自动刷新</span>
      <el-select v-if="auto" v-model="interval" aria-label="自动刷新间隔" class="interval-select">
        <el-option :value="5" label="5 秒" /><el-option :value="15" label="15 秒" /><el-option :value="30" label="30 秒" />
      </el-select>
      <el-button :loading="busy" @click="refresh">刷新</el-button>
    </div>
  </div>
  <section class="metric-grid" aria-label="Trace 统计">
    <div v-for="metric in metrics" :key="metric.name" class="metric">
      <p>{{ metric.name }}</p><strong :class="{ warning: metric.warning && metric.value }">{{ metric.value ?? '—' }}</strong>
    </div>
  </section>
  <p v-if="statisticsError && !error" class="section-note">暂未读取到统计信息。</p>
  <section class="panel list-panel">
    <form class="trace-filters" @submit.prevent="apply">
      <div class="filter"><label>问题标签</label>
        <el-select v-model="filters.question_label" clearable placeholder="全部标签" aria-label="问题标签">
          <el-option v-for="label in questionLabels" :key="label" :value="label" :label="label" />
        </el-select>
      </div>
      <div v-for="{key,label} in ids" :key="key" class="filter">
        <label :for="key">{{ label }}</label>
        <el-input :id="key" v-model="filters[key]" clearable :placeholder="label" maxlength="200" />
      </div>
      <div class="filter"><label>执行状态</label>
        <el-select v-model="filters.status" clearable placeholder="全部状态" aria-label="执行状态">
          <el-option value="ok" label="成功" /><el-option value="error" label="失败" /><el-option value="unset" label="未报告" />
        </el-select>
      </div>
      <div class="filter filter-range"><label>时间范围 · 本地时间</label>
        <el-date-picker v-model="range" type="datetimerange" range-separator="至" start-placeholder="开始" end-placeholder="结束" :unlink-panels="true"/>
      </div>
      <div class="filter-actions"><el-button type="primary" native-type="submit">筛选</el-button><el-button @click="clear">清空</el-button></div>
    </form>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
    <div class="table-wrap">
      <el-table v-loading="busy" :data="table" row-key="trace_id" @row-click="open" :empty-text="error ? '暂不可用' : '没有符合条件的 Trace'" table-layout="fixed">
        <el-table-column label="问题标签" min-width="230">
          <template #default="{row}"><router-link :to="{name:'trace-detail',params:{id:row.trace_id}}" @click.stop class="trace-title">{{ labelFor(row) }}</router-link>
            <div class="trace-service">{{ row.service_name || '—' }}</div></template>
        </el-table-column>
        <el-table-column label="Run ID" min-width="140" show-overflow-tooltip>
          <template #default="{row}"><code :title="row.run_id">{{ row.run_id || '—' }}</code></template>
        </el-table-column>
        <el-table-column label="Trace ID" min-width="135" show-overflow-tooltip>
          <template #default="{row}"><code :title="row.trace_id">{{ row.trace_id }}</code></template>
        </el-table-column>
        <el-table-column label="Conversation ID" min-width="140" show-overflow-tooltip>
          <template #default="{row}"><code :title="row.conversation_id">{{ row.conversation_id || '—' }}</code></template>
        </el-table-column>
        <el-table-column label="开始时间" min-width="150"><template #default="{row}">{{ dateLabel(row.start_time) }}</template></el-table-column>
        <el-table-column label="耗时" width="99"><template #default="{row}">{{ elapsed(row.duration_ms) }}</template></el-table-column>
        <el-table-column prop="span_count" label="Spans" width="76" />
        <el-table-column label="状态" width="88"><template #default="{row}"><el-tag size="small" effect="light" :type="outcome(row.status).tone">{{ outcome(row.status).label }}</el-tag></template></el-table-column>
      </el-table>
    </div>
    <div class="list-footer"><el-pagination v-model:current-page="page" v-model:page-size="pageSize" :total="total" :page-sizes="[20, 50, 100]" layout="total, sizes, prev, pager, next" @change="refresh" /></div>
  </section>
</template>
