<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { getPointCloudScene, type PointCloudScene } from '../api1/vegetation'
import PointCloudDetectionViewer from '../components/PointCloudDetectionViewer.vue'
import {
  ArrowLeft,
  Bot,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Droplets,
  Flower2,
  Gauge,
  Leaf,
  MapPinned,
  Maximize,
  Route,
  ShieldAlert,
  Sprout,
  Sun,
  ThermometerSun,
  TriangleAlert,
  Wind,
} from 'lucide-vue-next'

interface RoseTask {
  id: string
  title: string
  owner: string
  time: string
  status: 'ready' | 'running' | 'pending'
}

interface RosePlot {
  id: string
  name: string
  variety: string
  phase: string
  status: 'healthy' | 'watch' | 'urgent'
  area: number
  plantCount: number
  bloomRate: number
  health: number
  moisture: number
  pestRisk: number
  predictedYield: number
  temperature: number
  wind: number
  lastFlight: string
  taskKey: string
  color: string
  note: string
  trend: number[]
  tasks: RoseTask[]
}

const router = useRouter()
const selectedPlotId = ref('A1')

const plots: RosePlot[] = [
  {
    id: 'A1',
    name: '玫瑰园1号地',
    taskKey: 'task_04_meiguiyuan_1',
    variety: '卡罗拉',
    phase: '盛花期',
    status: 'healthy',
    area: 12.8,
    plantCount: 3680,
    bloomRate: 82,
    health: 96,
    moisture: 63,
    pestRisk: 8,
    predictedYield: 1460,
    temperature: 24.6,
    wind: 2.1,
    lastFlight: '09:30',
    color: '#e11d48',
    note: '冠层密度稳定，花苞转开比例高，适合安排采收复核。',
    trend: [62, 66, 68, 71, 75, 79, 82],
    tasks: [
      { id: 'T-1021', title: '采摘窗口复核', owner: 'AI 调度', time: '10:20', status: 'ready' },
      { id: 'T-1014', title: '低空正射更新', owner: '无人机 02', time: '09:30', status: 'running' },
    ],
  },
  {
    id: 'A2',
    name: '玫瑰园2号地',
    taskKey: 'task_03_meiguiyuan_2',
    variety: '粉佳人',
    phase: '初花期',
    status: 'watch',
    area: 9.6,
    plantCount: 2810,
    bloomRate: 54,
    health: 88,
    moisture: 47,
    pestRisk: 22,
    predictedYield: 980,
    temperature: 25.2,
    wind: 2.4,
    lastFlight: '09:46',
    color: '#db2777',
    note: '土壤水分略低，东侧两列长势偏慢，建议追加一次滴灌。',
    trend: [38, 41, 43, 46, 50, 52, 54],
    tasks: [
      { id: 'T-1030', title: '滴灌策略确认', owner: '园艺组', time: '11:00', status: 'pending' },
      { id: 'T-1029', title: '花期样方拍照', owner: '无人机 01', time: '10:45', status: 'ready' },
    ],
  },
  {
    id: 'B1',
    name: '玫瑰园3号地',
    taskKey: 'task_05_meiguiyuan_3',
    variety: '自由精神',
    phase: '营养生长期',
    status: 'healthy',
    area: 14.2,
    plantCount: 4120,
    bloomRate: 31,
    health: 92,
    moisture: 68,
    pestRisk: 12,
    predictedYield: 1210,
    temperature: 23.9,
    wind: 1.8,
    lastFlight: '08:58',
    color: '#059669',
    note: '新梢生长一致，冠幅扩张良好，短期以养护观察为主。',
    trend: [22, 23, 25, 27, 29, 30, 31],
    tasks: [
      { id: 'T-1018', title: '长势指数归档', owner: '数字档案', time: '09:05', status: 'ready' },
      { id: 'T-1017', title: '叶面颜色复测', owner: 'AI 调度', time: '明日', status: 'pending' },
    ],
  },
]

const selectedPlot = computed(() => plots.find((plot) => plot.id === selectedPlotId.value) ?? plots[0])

const gardenTotals = computed(() => {
  const area = plots.reduce((sum, plot) => sum + plot.area, 0)
  const yieldTotal = plots.reduce((sum, plot) => sum + plot.predictedYield, 0)
  const health = Math.round(plots.reduce((sum, plot) => sum + plot.health, 0) / plots.length)
  const riskCount = plots.filter((plot) => plot.status !== 'healthy').length
  return { area, yieldTotal, health, riskCount }
})

const selectedTrend = computed(() => {
  const max = Math.max(...selectedPlot.value.trend)
  return selectedPlot.value.trend.map((value) => ({
    value,
    height: Math.max(18, Math.round((value / max) * 100)),
  }))
})

const statusText = {
  healthy: '稳定',
  watch: '关注',
  urgent: '优先',
} as const

const statusClass = {
  healthy: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  watch: 'border-amber-200 bg-amber-50 text-amber-700',
  urgent: 'border-rose-200 bg-rose-50 text-rose-700',
} as const

const taskStatusClass = {
  ready: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  running: 'border-sky-200 bg-sky-50 text-sky-700',
  pending: 'border-slate-200 bg-slate-50 text-slate-600',
} as const

const taskStatusText = {
  ready: '已就绪',
  running: '执行中',
  pending: '待排程',
} as const

const viewer = ref<InstanceType<typeof PointCloudDetectionViewer> | null>(null)
const stage = ref<HTMLElement | null>(null)
const fullscreenError = ref('')
const scene = ref<PointCloudScene | null>(null)

function stepPlot(direction: number) {
  const index = plots.findIndex((plot) => plot.id === selectedPlotId.value)
  selectedPlotId.value = plots[(index + direction + plots.length) % plots.length]!.id
}

async function toggleFullscreen() {
  fullscreenError.value = ''
  try {
    if (document.fullscreenElement === stage.value) await document.exitFullscreen()
    else await stage.value?.requestFullscreen()
  } catch {
    fullscreenError.value = '当前浏览器无法进入全屏'
  }
}
const sceneError = ref('')
const retryCount = ref(0)

watch([() => selectedPlot.value.taskKey, retryCount], async ([key], _, onCleanup) => {
  let cancelled = false
  onCleanup(() => { cancelled = true })
  scene.value = null
  sceneError.value = ''
  try {
    const response = await getPointCloudScene(key)
    if (!cancelled) scene.value = response.data
  } catch {
    if (!cancelled) sceneError.value = '这块地的点云暂时无法加载'
  }
}, { immediate: true })

const metricBars = computed(() => [
  { label: '开花率', value: selectedPlot.value.bloomRate, color: 'bg-rose-500' },
  { label: '健康度', value: selectedPlot.value.health, color: 'bg-emerald-500' },
  { label: '土壤水分', value: selectedPlot.value.moisture, color: 'bg-sky-500' },
  { label: '病害风险', value: selectedPlot.value.pestRisk, color: 'bg-amber-500' },
])

const allTasks = computed(() => plots.flatMap((plot) => plot.tasks.map((task) => ({ ...task, plot: plot.name }))))
</script>

<template>
  <div class="mobile-page rose-page bg-slate-100 text-slate-900">
    <header class="border-b border-slate-200 bg-white">
      <div class="flex min-h-16 flex-col gap-2 px-3 py-2 md:flex-row md:items-center md:justify-between">
        <div class="flex min-w-0 items-center gap-3">
          <button
            class="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700"
            title="返回首页"
            @click="router.push('/')"
          >
            <ArrowLeft :size="18" />
          </button>
          <div class="min-w-0">
            <h1 class="text-xl font-bold text-slate-950">数字玫瑰园</h1>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-x-5 gap-y-2 text-sm sm:grid-cols-4">
          <div class="border-l border-slate-200 pl-3">
            <div class="text-xs text-slate-500">总面积</div>
            <div class="font-semibold">{{ gardenTotals.area.toFixed(1) }} 亩</div>
          </div>
          <div class="border-l border-slate-200 pl-3">
            <div class="text-xs text-slate-500">预测产量</div>
            <div class="font-semibold">{{ gardenTotals.yieldTotal }} kg</div>
          </div>
          <div class="border-l border-slate-200 pl-3">
            <div class="text-xs text-slate-500">健康均值</div>
            <div class="font-semibold">{{ gardenTotals.health }}%</div>
          </div>
          <div class="border-l border-slate-200 pl-3">
            <div class="text-xs text-slate-500">待关注</div>
            <div class="font-semibold">{{ gardenTotals.riskCount }} 块</div>
          </div>
        </div>
      </div>
    </header>

    <main class="rose-layout">
      <aside class="rose-side flex flex-col gap-2">
        <div class="rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-3 flex items-center justify-between">
            <div class="flex items-center gap-2 font-semibold">
              <MapPinned :size="18" class="text-rose-600" />
              地块列表
            </div>
            <span class="text-xs text-slate-500">{{ plots.length }} 个地块</span>
          </div>
          <div class="grid gap-2">
            <button
              v-for="plot in plots"
              :key="plot.id"
              :data-testid="`plot-list-${plot.id}`"
              class="rounded-lg border p-2.5 text-left transition hover:border-rose-200 hover:bg-rose-50"
              :class="selectedPlot.id === plot.id ? 'border-rose-300 bg-rose-50 shadow-sm' : 'border-slate-200 bg-white'"
              type="button"
              :aria-pressed="selectedPlot.id === plot.id"
              @click="selectedPlotId = plot.id"
            >
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <div class="flex items-center gap-2">
                    <span class="h-2.5 w-2.5 rounded-full" :style="{ backgroundColor: plot.color }"></span>
                    <span class="truncate font-semibold text-slate-900">{{ plot.name }}</span>
                  </div>
                  <div class="mt-1 text-xs text-slate-500">{{ plot.variety }} · {{ plot.phase }}</div>
                </div>
                <span class="shrink-0 rounded-lg border px-2 py-0.5 text-xs font-semibold" :class="statusClass[plot.status]">{{ statusText[plot.status] }}</span>
              </div>
            </button>
          </div>
        </div>

        <div class="rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-3 flex items-center gap-2 font-semibold">
            <Bot :size="18" class="text-sky-600" />
            AI 建议
          </div>
          <div class="rounded-lg border border-sky-100 bg-sky-50 p-3 text-sm leading-6 text-slate-700">
            {{ selectedPlot.note }}
          </div>
          <div class="mt-3 grid grid-cols-2 gap-2 text-xs">
            <div class="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
              <div class="text-slate-500">最近航拍</div>
              <div class="mt-1 font-semibold text-slate-900">{{ selectedPlot.lastFlight }}</div>
            </div>
            <div class="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
              <div class="text-slate-500">档案编号</div>
              <div class="mt-1 font-semibold text-slate-900">RG-{{ selectedPlot.id }}</div>
            </div>
          </div>
        </div>
        <div class="rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-3 flex items-center justify-between">
            <div class="flex items-center gap-2 font-semibold">
              <ClipboardList :size="18" class="text-slate-700" />
              近期任务
            </div>
            <span class="text-xs text-slate-500">{{ allTasks.length }} 条记录</span>
          </div>
          <div class="grid gap-1.5">
            <div v-for="task in allTasks" :key="task.id" class="rounded-lg border border-slate-200 bg-slate-50 p-2">
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <div class="truncate font-semibold text-slate-900">{{ task.title }}</div>
                  <div class="mt-1 text-xs text-slate-500">{{ task.plot }} · {{ task.owner }} · {{ task.time }}</div>
                </div>
                <span class="shrink-0 rounded-lg border px-2 py-0.5 text-xs font-semibold" :class="taskStatusClass[task.status]">{{ taskStatusText[task.status] }}</span>
              </div>
            </div>
          </div>
        </div>
      </aside>

      <section class="rose-center flex min-w-0 flex-col gap-2">
        <div ref="stage" class="rose-stage flex min-h-0 flex-1 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white"
          tabindex="0" aria-label="地块点云，使用左右方向键切换地块"
          @keydown.left.prevent="stepPlot(-1)" @keydown.right.prevent="stepPlot(1)">
          <div class="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
            <div>
              <h2 class="flex items-center gap-2 font-semibold">
                <Route :size="18" class="text-emerald-600" />
                地块三维点云
              </h2>
              <p class="mt-1 text-sm text-slate-500">{{ selectedPlot.name }} · 来源于绿化面积测量</p>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <button type="button" class="rose-tool" aria-label="上一块地" title="上一块地" @click="stepPlot(-1)"><ChevronLeft :size="17" /></button>
              <button type="button" class="rose-tool" aria-label="下一块地" title="下一块地" @click="stepPlot(1)"><ChevronRight :size="17" /></button>
              <button type="button" class="rose-tool" :disabled="!scene || Boolean(sceneError)" @click="viewer?.resetView()">重置视角</button>
              <button v-if="stage?.requestFullscreen" type="button" class="rose-tool" @click="toggleFullscreen"><Maximize :size="15" /> 全屏</button>
            </div>
          </div>
          <div class="rose-model relative flex-1 overflow-hidden bg-[#07121d]">
            <PointCloudDetectionViewer
              v-if="scene && !sceneError"
              :key="scene.task_key"
              ref="viewer"
              :scene-data="scene"
              :detections="[]"
              :show-detections="false"
              :selected-tree-id="null"
              view-mode="boxes"
              compact
              :point-size="0.28"
              @error="sceneError = $event"
            />
            <div v-else class="flex h-full flex-col items-center justify-center gap-3 px-4 text-center text-sm text-slate-200" role="status">
              <span>{{ sceneError || '正在加载地块点云…' }}</span>
              <button v-if="sceneError" type="button" class="rounded-lg border border-white/30 px-3 py-2" @click="retryCount += 1">重新加载</button>
            </div>
          </div>
          <p class="px-3 py-2 text-xs text-slate-500" aria-live="polite">{{ fullscreenError || '拖动旋转 · 滚动或双指缩放 · ← → 切换地块' }}</p>
        </div>

        <div class="grid shrink-0 grid-cols-2 gap-2 sm:grid-cols-4">
          <div v-for="bar in metricBars" :key="bar.label" class="rounded-lg border border-slate-200 bg-white p-3">
            <div class="flex items-center justify-between text-sm">
              <span class="text-slate-500">{{ bar.label }}</span>
              <span class="font-bold">{{ bar.value }}%</span>
            </div>
            <div class="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100">
              <div class="h-full rounded-full transition-all" :class="bar.color" :style="{ width: `${bar.value}%` }"></div>
            </div>
          </div>
        </div>

      </section>

      <aside class="rose-side flex flex-col gap-2">
        <div class="rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-3 flex items-center justify-between">
            <div class="flex items-center gap-2 font-semibold">
              <Flower2 :size="18" class="text-rose-600" />
              地块档案
            </div>
            <span class="rounded-lg border px-2 py-0.5 text-xs font-semibold" :class="statusClass[selectedPlot.status]">{{ statusText[selectedPlot.status] }}</span>
          </div>
          <div class="grid gap-3">
            <div class="rounded-lg border border-slate-200 bg-slate-50 p-3">
              <div class="text-xs text-slate-500">地块名称</div>
              <div class="mt-1 text-lg font-bold">{{ selectedPlot.name }}</div>
              <div class="mt-1 text-sm text-slate-600">{{ selectedPlot.variety }} · {{ selectedPlot.phase }}</div>
            </div>
            <div class="grid grid-cols-2 gap-2 text-sm">
              <div class="rounded-lg border border-slate-200 p-3">
                <div class="flex items-center gap-1 text-slate-500"><Sprout :size="15" /> 株数</div>
                <div class="mt-1 font-bold">{{ selectedPlot.plantCount }}</div>
              </div>
              <div class="rounded-lg border border-slate-200 p-3">
                <div class="flex items-center gap-1 text-slate-500"><Gauge :size="15" /> 面积</div>
                <div class="mt-1 font-bold">{{ selectedPlot.area }} 亩</div>
              </div>
              <div class="rounded-lg border border-slate-200 p-3">
                <div class="flex items-center gap-1 text-slate-500"><ThermometerSun :size="15" /> 温度</div>
                <div class="mt-1 font-bold">{{ selectedPlot.temperature }} ℃</div>
              </div>
              <div class="rounded-lg border border-slate-200 p-3">
                <div class="flex items-center gap-1 text-slate-500"><Wind :size="15" /> 风速</div>
                <div class="mt-1 font-bold">{{ selectedPlot.wind }} m/s</div>
              </div>
            </div>
          </div>
        </div>

        <div class="rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-3 flex items-center gap-2 font-semibold">
            <Leaf :size="18" class="text-emerald-600" />
            生长曲线
          </div>
          <div class="flex h-24 items-end gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div v-for="(point, index) in selectedTrend" :key="index" class="flex h-full flex-1 flex-col items-center justify-end gap-1">
              <div class="w-full rounded-t bg-rose-500 transition-all" :style="{ height: `${point.height}%` }"></div>
              <span class="text-[11px] text-slate-500">{{ point.value }}</span>
            </div>
          </div>
        </div>

        <div class="rounded-lg border border-slate-200 bg-white p-3">
          <div class="mb-3 flex items-center gap-2 font-semibold">
            <ShieldAlert :size="18" class="text-amber-600" />
            风险与环境
          </div>
          <div class="grid gap-2">
            <div class="flex items-center justify-between rounded-lg border border-slate-200 p-3">
              <div class="flex items-center gap-2 text-sm text-slate-600"><Droplets :size="16" class="text-sky-600" /> 土壤水分</div>
              <div class="font-bold">{{ selectedPlot.moisture }}%</div>
            </div>
            <div class="flex items-center justify-between rounded-lg border border-slate-200 p-3">
              <div class="flex items-center gap-2 text-sm text-slate-600"><TriangleAlert :size="16" class="text-amber-600" /> 病害风险</div>
              <div class="font-bold">{{ selectedPlot.pestRisk }}%</div>
            </div>
            <div class="flex items-center justify-between rounded-lg border border-slate-200 p-3">
              <div class="flex items-center gap-2 text-sm text-slate-600"><Sun :size="16" class="text-orange-500" /> 预计产量</div>
              <div class="font-bold">{{ selectedPlot.predictedYield }} kg</div>
            </div>
          </div>
        </div>

        <button
          class="flex items-center justify-between rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-left font-semibold text-rose-700 transition hover:bg-rose-100"
          @click="router.push('/rose-yield')"
        >
          <span class="flex items-center gap-2"><CalendarDays :size="18" /> 产量预测</span>
          <ChevronRight :size="18" />
        </button>
      </aside>
    </main>
  </div>
</template>

<style scoped>
.rose-page { min-height: 100dvh; }
.rose-layout { display: grid; gap: 8px; padding: 8px; }
.rose-center { order: -1; }
.rose-model { min-height: clamp(300px, 55dvh, 540px); }
.rose-tool {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 34px;
  padding: 0 8px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  color: #334155;
  font-size: 0.8125rem;
}
.rose-tool:hover:not(:disabled) { background: #f1f5f9; }
.rose-tool:disabled { opacity: 0.4; }
.rose-stage:fullscreen { width: 100%; height: 100%; border: 0; border-radius: 0; }
@media (min-width: 1100px) {
  .rose-page { height: 100dvh; display: flex; flex-direction: column; }
  .rose-layout {
    flex: 1;
    min-height: 0;
    grid-template-columns: clamp(220px, 17vw, 290px) minmax(0, 1fr) clamp(240px, 19vw, 320px);
    grid-template-rows: minmax(0, 1fr);
  }
  .rose-center { order: 0; min-height: 0; }
  .rose-side { min-height: 0; overflow-y: auto; scrollbar-width: thin; }
  .rose-side > * { flex-shrink: 0; }
  .rose-model { min-height: 0; }
}
</style>
