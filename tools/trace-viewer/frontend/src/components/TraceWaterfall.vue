<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { category, elapsed, outcome, spanRows, timeline } from '../trace'
import type { Span, Trace } from '../types'

const props = defineProps<{trace:Trace; spans:Span[]; selected:string | null}>()
const emit = defineEmits<{select:[id:string]}>()
const collapsed = ref(new Set<string>())
const zoom = ref(1)
const shown = ref(300)
const viewport = ref<HTMLElement | null>(null)
const baseWidth = ref(760)
let observer: ResizeObserver | undefined
watch(viewport, (element) => {
  observer?.disconnect()
  if (!element) return
  const fit = () => {
    const label = element.querySelector('.span-label')?.getBoundingClientRect().width || 245
    baseWidth.value = Math.max(340, Math.floor(element.clientWidth - label))
  }
  fit()
  observer = new ResizeObserver(fit)
  observer.observe(element)
}, { flush: 'post' })
onBeforeUnmount(() => observer?.disconnect())
watch(() => props.trace.trace_id, () => { collapsed.value = new Set(); zoom.value = 1; shown.value = 300 })
const rows = computed(() => spanRows(props.spans, collapsed.value))
const sliced = computed(() => rows.value.slice(0,shown.value))
const width = computed(() => Math.round(baseWidth.value * zoom.value))
const graph = computed(() => timeline(props.spans, props.trace, width.value - 30))
const ticks = computed(() => Array.from({length:6}, (_, index) => ({
  x: 10 + (width.value - 30) * index/5, label: elapsed(graph.value.duration*index/5),
})))
const colors = {Reply:'#243aa6',LLM:'#0c7a9d',MCP:'#6d42ad',Local:'#12775b',Span:'#74809a'}
function toggle(id:string) {
  const next = new Set(collapsed.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  collapsed.value = next
}
function collapseAll() {
  collapsed.value = new Set(props.spans.flatMap(span => span.parent_span_id ? [span.parent_span_id] : []))
}
</script>
<template>
  <section class="panel waterfall">
    <header class="section-head">
      <div><h2>时间瀑布</h2><p>{{ spans.length }} 个 Span · 总耗时 {{ elapsed(trace.duration_ms) }}</p></div>
      <div class="waterfall-controls">
        <el-button size="small" text @click="collapsed = new Set()">展开全部</el-button>
        <el-button size="small" text @click="collapseAll">收起全部</el-button>
        <el-button-group>
          <el-button size="small" aria-label="缩小时间轴" :disabled="zoom <= 1" @click="zoom = Math.max(1, zoom/1.5)">−</el-button>
          <el-button size="small" aria-label="重置缩放" @click="zoom = 1">{{ Math.round(zoom * 100) }}%</el-button>
          <el-button size="small" aria-label="放大时间轴" :disabled="zoom >= 8" @click="zoom = Math.min(8, zoom*1.5)">+</el-button>
        </el-button-group>
      </div>
    </header>
    <div class="legend" aria-label="Span 类型">
      <span v-for="(color, label) in colors" :key="label"><i :style="{background:color}"></i>{{ label }}</span>
      <span><i class="error-key"></i>失败</span>
    </div>
    <div v-if="rows.length" ref="viewport" class="waterfall-scroll" role="region" tabindex="0" aria-label="时间瀑布，可横向或纵向滚动">
      <div class="waterfall-grid" :style="{'--axis-width':width + 'px'}">
        <div class="waterfall-row waterfall-header">
          <div class="span-label">Span · 父子层级</div>
          <svg :width="width" height="31" aria-hidden="true">
            <text v-for="(tick,i) in ticks" :key="tick.x" :x="tick.x" y="19" :text-anchor="i===0?'start':i===5?'end':'middle'">{{ tick.label }}</text>
          </svg>
        </div>
        <div v-for="{ span, depth, hasChildren } in sliced" :key="span.span_id" class="waterfall-row" :class="{selected: selected===span.span_id}">
          <div class="span-label" :style="{paddingLeft:(9+Math.min(depth,12)*14)+'px'}">
            <button v-if="hasChildren" type="button" class="tree-control" :aria-label="collapsed.has(span.span_id)?'展开子级':'收起子级'" :aria-expanded="!collapsed.has(span.span_id)" @click="toggle(span.span_id)">{{ collapsed.has(span.span_id) ? '▸' : '▾' }}</button>
            <span v-else class="tree-spacer"></span>
            <button type="button" class="span-select" :title="span.span_name" :aria-pressed="selected===span.span_id" @click="emit('select',span.span_id)">
              <i :style="{background:colors[category(span)]}"></i><span>{{ span.span_name }}</span>
              <b v-if="outcome(span.status).tone === 'danger'" aria-label="失败">!</b>
            </button>
          </div>
          <svg :width="width" height="34" class="waterfall-bars" :aria-label="span.span_name + '：' + elapsed(span.duration_ms)">
            <line v-for="tick in ticks" :key="tick.x" :x1="tick.x" :x2="tick.x" y1="0" y2="34" stroke="#e8edf4"/>
            <g role="button" tabindex="0" :aria-label="'选中 ' + span.span_name" class="bar-button" @click="emit('select',span.span_id)" @keydown.enter.prevent="emit('select',span.span_id)" @keydown.space.prevent="emit('select',span.span_id)">
              <rect x="0" y="0" :width="width" height="34" fill="transparent"/>
              <rect :x="10+graph.bar(span).x" y="10" :width="Math.max(graph.bar(span).width,1)" height="14" rx="3"
                :fill="colors[category(span)]" :stroke="outcome(span.status).tone === 'danger' ? '#c33543' : 'none'" stroke-width="2"/>
              <text :x="Math.min(17 + graph.bar(span).x + graph.bar(span).width, width-61)" y="20" :text-anchor="17+graph.bar(span).x+graph.bar(span).width > width-61?'end':'start'"
                :class="17+graph.bar(span).x+graph.bar(span).width > width-61 && graph.bar(span).width > 90?'bar-on-light':''">{{ elapsed(span.duration_ms) }}</text>
            </g>
          </svg>
        </div>
      </div>
    </div>
    <el-empty v-else description="没有可展示的 Span" />
    <div v-if="sliced.length < rows.length" class="list-footer">
      <span class="section-note">已显示 {{ sliced.length }} / {{ rows.length }} 条</span>
      <el-button @click="shown += 300">加载更多 Span</el-button>
    </div>
  </section>
</template>
