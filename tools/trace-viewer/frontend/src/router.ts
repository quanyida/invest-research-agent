import { createRouter, createWebHistory } from 'vue-router'
import TraceListView from './views/TraceListView.vue'
import TraceDetailView from './views/TraceDetailView.vue'
export const router = createRouter({ history: createWebHistory(), routes: [
  { path: '/', redirect: '/traces' },
  { path: '/traces', name: 'traces', component: TraceListView },
  { path: '/traces/:id', name: 'trace-detail', component: TraceDetailView },
  { path: '/:pathMatch(.*)*', redirect: '/traces' },
] })
