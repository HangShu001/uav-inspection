<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowLeft, Building2, CircleCheck, ClipboardCheck, FileDown, Film, ListChecks, MapPin, MessageCircle, Plus, SearchCheck, SlidersHorizontal, Trash2, Wrench, X } from 'lucide-vue-next'
import { useRoute } from 'vue-router'
import WallWorkspaceHeader from '../components/wall/WallWorkspaceHeader.vue'
import '../components/wall/wallWorkspace.css'
import WallDetectionOverlay from '../components/wall/WallDetectionOverlay.vue'
import WallKindBar from '../components/wall/WallKindBar.vue'
import WallLocationMap from '../components/wall/WallLocationMap.vue'
import WallWorkOrder from '../components/wall/WallWorkOrder.vue'
import { findTelemetry, parseSrt, type TelemetryFrame } from '../utils/srtParser'
import { normalizeKindCounts, wallKindColor, wallKindLabel } from '../utils/wallKinds'
import { webPath } from '../utils/webroot'
import { uploadInspection, wallError, wallWorkflow, type CountKey, type Finding, type FindingState, type FrameDetectionResult,
  type ModelOption, type OrderAction, type Task, type TaskDetail } from '../api1/wallWorkflow'

const route = useRoute()
const tasks = ref<Task[]>([])
const taskId = ref('')
const current = ref<TaskDetail | null>(null)
const video = ref<HTMLVideoElement | null>(null)
const videoTime = ref(0)
const frames = ref<TelemetryFrame[]>([])
const telemetryError = ref(false)
const videoError = ref(false)
const notice = ref('')
const error = ref('')
const busy = ref(false)
const loading = ref(true)
const showUpload = ref(route.query.upload === '1')
const name = ref('')
const building = ref('')
const facade = ref('')
const source = ref<File>()
const initialSubtitle = ref<File>()
const progress = ref<number | null>(null)
const uploadAbort = ref<AbortController | null>(null)
let pollTimer: number | undefined
let stopped = false
let detailRequest = 0
let subtitleRequest = 0
const subtitleOffset = ref(0)
const models = ref<ModelOption[]>([])
const model = ref('')
const canUploadModel = ref(false)
const modelUploadHint = ref('')
const selectedModel = computed(() => models.value.find(item => item.id === model.value))
const preview = ref<FrameDetectionResult | null>(null)
const previewError = ref('')
const previewBusy = ref(false)
let previewEpoch = 0
let previewAbort: AbortController | undefined
let previewTimer: number | undefined
let lastPreviewAt = 0

function clearPreview() {
  previewEpoch++
  previewAbort?.abort()
  preview.value = null
}
function onSeeked() {
  videoTime.value = video.value?.currentTime || 0
  // 拖回开头视为重播：实时累计清零，否则同一段视频看两遍数字会翻倍
  if (videoTime.value < 1) {
    resetLiveCounts()
    barMode.value = 'record'
  }
  // 本轮分析在跑/暂停时，拖动视频即从该时间点继续推理。
  void seekAnalysis(videoTime.value)
}
async function detectPlayback() {
  const player = video.value
  if (!manager.value || !player || player.paused || player.seeking ||
      player.readyState < 2 || previewBusy.value || !model.value ||
      selectedModel.value?.ready === false) return
  // 分析期间也要有框：实时抽帧降到 1.5 秒一次，避免和后端推理抢满 CPU；
  // 框的来源是本帧预览，统计数字仍统一用后端分析结果，不会两套数打架。
  if (runActive.value && Date.now() - lastPreviewAt < 1500) return
  lastPreviewAt = Date.now()
  const epoch = previewEpoch
  const id = taskId.value
  const controller = new AbortController()
  previewAbort = controller
  previewBusy.value = true
  try {
    const canvas = document.createElement('canvas')
    const scale = Math.min(1, 640 / Math.max(player.videoWidth, player.videoHeight))
    canvas.width = Math.max(1, Math.round(player.videoWidth * scale))
    canvas.height = Math.max(1, Math.round(player.videoHeight * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('无法读取视频画面')
    context.drawImage(player, 0, 0, canvas.width, canvas.height)
    const image = canvas.toDataURL('image/jpeg', 0.75).split(',')[1] || ''
    const result = await wallWorkflow.detectFrame(id, model.value, image, sensitivity.value, controller.signal)
    if (!stopped && epoch === previewEpoch) {
      preview.value = result
      previewError.value = ''
      accumulateLive(result)
    }
  } catch (failure) {
    if (controller.signal.aborted || stopped || epoch !== previewEpoch) return
    // Another preview client can temporarily own the CPU worker; retry on the next tick.
    if ((failure as { response?: { status: number } }).response?.status !== 429) {
      previewError.value = wallError(failure)
    }
  } finally {
    previewBusy.value = false
  }
}
// 实时抽帧检测为默认行为：由 @play 事件与 previewTimer 持续驱动，无需开关。
const sensitivity = ref(0.75)
watch([model, taskId, sensitivity], () => { clearPreview(); previewError.value = ''; resetLiveCounts(); barMode.value = 'record' })
const iou = ref(0.45)
const mode = ref<'sample' | 'all'>('sample')
const tab = ref<'findings' | 'orders'>('findings')
const filter = ref<CountKey | 'all' | 'dismissed'>('all')
const selected = ref<string[]>([])
const findingId = ref('')
const orderId = ref('')
const floor = ref('')
const note = ref('')
const kind = ref('TileSpalling')
const assistantOpen = ref(false)
const prompt = ref('')
const assistantReply = ref('我可以帮你找待复核记录、跳到指定时间，或说明怎样上传字幕。')
const draftPreview = ref(false)
const clearConfirm = ref(false)
const findingView = ref<'list' | 'detail'>('list')

const labels: Record<FindingState, string> = { pending: '待复核', confirmed: '已确认', dismissed: '已排除', merged: '已合并' }
const orderLabels = { draft: '草稿', assigned: '待接单', in_progress: '维修中', review: '待验收', completed: '已完成', cancelled: '已取消' }
const cards = [
  { key: 'pending', label: '疑似待复核', icon: SearchCheck },
  { key: 'confirmed', label: '已确认缺陷', icon: ClipboardCheck },
  { key: 'assigned', label: '已派单', icon: Wrench },
  { key: 'completed', label: '已修复', icon: CircleCheck },
] as const
const runStates = { queued: '等待分析', running: '正在分析', paused: '已暂停', completed: '分析完成', failed: '分析未完成', cancelled: '分析已停止' }
const run = computed(() => current.value?.runs[0])
const analyzing = computed(() => run.value?.state === 'running' || run.value?.state === 'queued')
// paused 是本轮分析挂起，不是历史结果：进度条要保留，不能像取消那样清零。
const paused = computed(() => run.value?.state === 'paused')
const runActive = computed(() => analyzing.value || paused.value)
const currentFinding = computed(() => current.value?.findings.find(item => item.id === findingId.value))
const order = computed(() => current.value?.orders.find(item => item.id === orderId.value))
const manager = computed(() => current.value?.can_manage ?? false)
// 分析在跑时只算本轮产生的记录：上一轮要等本轮完整跑完才会被 supersede，
// 否则分析过程中新旧混在一起，数字会先叠加再回落，看着就像又在重复计数。
const scopedFindings = computed(() => {
  const list = current.value?.findings ?? []
  const active = run.value && runActive.value ? run.value.id : ''
  return active ? list.filter(item => item.run_id === active) : list
})
// 类别分布按巡检记录统计，排除已排除/已合并的记录，口径与下方日志列表一致。
const kindCounts = computed(() => {
  const counts: Record<string, number> = {}
  for (const finding of scopedFindings.value) {
    if (finding.state === 'dismissed' || finding.state === 'merged') continue
    counts[finding.kind] = (counts[finding.kind] || 0) + 1
  }
  return normalizeKindCounts(counts)
})

// 卡片里最多显示 3 条实时目标，固定高度不滚动；点整张卡片仍走弹窗看全量明细。
const RECENT_PREVIEW_LIMIT = 3

// 播放中的实时累加：同一处缺陷在连续帧里会被反复检出，必须靠跨帧 ID 去重，
// 否则每 250 ms 累加一次，10 秒就能把 3 处刷成 120 处。
// 稳定 ID 由这里的跟踪器分配（后端 detect_preview 是无状态逐帧推理，不产 ID）：
//  - 新目标 -> 新 ID（T1、T2…）并计数 +1；后续帧匹配到同一 ID -> 复用，不计数；
//  - 匹配用归一化坐标（0~1），镜头移动/画面缩放仍能对上同一处；
//  - TTL 按视频时间，不按抽帧数，也不按墙钟：暂停/后台节流都不会误清。
// 短片（如 30 秒）里一处缺陷离开画面又回来，仍算同一处；长片用固定窗口避免远处误并。
const LIVE_TRACK_TTL_SHORT = 30
const LIVE_TRACK_TTL_LONG = 12
const liveTtlSec = computed(() => (current.value?.task.duration ?? 0) <= 60
  ? LIVE_TRACK_TTL_SHORT : LIVE_TRACK_TTL_LONG)
type LiveTrack = {
  id: string; name: string; nx: number; ny: number; nw: number; nh: number;
  bbox: number[]; firstVideoSec: number; lastVideoSec: number
}
const liveCounts = ref<Record<string, number>>({ Crack: 0, Seepage: 0, TileSpalling: 0, Hollowing: 0 })
// 必须是 ref：卡片要实时显示当前检出的目标，切任务时也要能整体重置并驱动视图刷新。
const liveTracks = ref<LiveTrack[]>([])
let nextTrackId = 1

function resetLiveCounts() {
  liveTracks.value = []
  nextTrackId = 1
  liveCounts.value = { Crack: 0, Seepage: 0, TileSpalling: 0, Hollowing: 0 }
}

// 九宫格分区：与后端 finding_zone 同口径，用于卡片里说明「第几块」。
const ZONE_ROWS = ['上部', '中部', '下部']
const ZONE_COLS = ['左侧', '中央', '右侧']
function zoneOf(track: LiveTrack): string {
  return ZONE_ROWS[Math.min(2, Math.floor(track.ny * 3))] + ZONE_COLS[Math.min(2, Math.floor(track.nx * 3))]
}
// 卡片只显示本次播放最近检出的 3 个目标，按首次检出的视频时间倒序。
const recentLiveTargets = computed(() => [...liveTracks.value]
  .sort((a, b) => b.firstVideoSec - a.firstVideoSec)
  .slice(0, RECENT_PREVIEW_LIMIT)
  .map(track => ({ ...track, zone: zoneOf(track) })))

function boxMetrics(bbox: number[], width: number, height: number) {
  const [x1, y1, x2, y2] = bbox
  const w = Math.max(1, x2 - x1)
  const h = Math.max(1, y2 - y1)
  return { nx: (x1 + w / 2) / Math.max(1, width), ny: (y1 + h / 2) / Math.max(1, height),
    nw: w / Math.max(1, width), nh: h / Math.max(1, height) }
}

function boxIou(a: number[], b: number[]) {
  const [ax1, ay1, ax2, ay2] = a
  const [bx1, by1, bx2, by2] = b
  const iw = Math.max(0, Math.min(ax2, bx2) - Math.max(ax1, bx1))
  const ih = Math.max(0, Math.min(ay2, by2) - Math.max(ay1, by1))
  const inter = iw * ih
  if (!inter) return 0
  const union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
  return union > 0 ? inter / union : 0
}

function accumulateLive(frame: FrameDetectionResult) {
  // 视频时间为准：暂停时 currentTime 不动，track 不会因墙钟流逝被误删。
  const at = video.value?.currentTime ?? 0
  const ttl = liveTtlSec.value
  liveTracks.value = liveTracks.value.filter(track => at - track.lastVideoSec <= ttl)
  const used = new Set<number>()
  const width = frame.width || 640
  const height = frame.height || 360
  const detections = (frame.detections ?? []).filter(det =>
    det.bbox.length === 4 && det.bbox.every(Number.isFinite))
  for (const det of [...detections].sort((a, b) => (b.conf ?? 0) - (a.conf ?? 0))) {
    const m = boxMetrics(det.bbox, width, height)
    let bestIndex = -1
    let bestScore = -Infinity
    liveTracks.value.forEach((track, index) => {
      if (track.name !== det.name || used.has(index)) return
      const iou = boxIou(det.bbox, track.bbox)
      // 归一化中心距：与分辨率、缩放无关；sizeRef 用归一化框尺寸。
      const dist = Math.hypot(m.nx - track.nx, m.ny - track.ny)
      const sizeRef = Math.max(0.03, m.nw, m.nh, track.nw, track.nh)
      if (iou < 0.10 && dist > sizeRef * 0.9) return
      const score = iou * 3 - dist / sizeRef - (at - track.lastVideoSec) * 0.01
      if (score > bestScore) { bestScore = score; bestIndex = index }
    })
    if (bestIndex >= 0) {
      used.add(bestIndex)
      const track = liveTracks.value[bestIndex]
      track.nx = m.nx; track.ny = m.ny; track.nw = m.nw; track.nh = m.nh
      track.bbox = det.bbox; track.lastVideoSec = at
      det.trackId = track.id                       // 回灌给画框，同 ID 显示同一编号
    } else {
      const id = 'T' + nextTrackId++
      liveTracks.value.push({ id, name: det.name, ...m, bbox: det.bbox, firstVideoSec: at, lastVideoSec: at })
      det.trackId = id
      liveCounts.value[det.name] = (liveCounts.value[det.name] || 0) + 1
    }
  }
}

const liveTotal = computed(() => Object.values(liveCounts.value).reduce((sum, value) => sum + value, 0))
const recordTotal = computed(() => Object.values(kindCounts.value).reduce((sum, value) => sum + value, 0))

// 两种口径并列展示，由用户显式切换，避免「这个数到底是实时还是记录」的误读。
// 默认看记录（打开任务就有意义），一旦开始播放并检出了新目标，自动切到实时。
const barMode = ref<'live' | 'record'>('record')
watch(liveTotal, (total, previous) => {
  if (total > 0 && previous === 0) barMode.value = 'live'
})
const barCounts = computed(() => barMode.value === 'live' ? liveCounts.value : kindCounts.value)
const barHint = computed(() => {
  if (analyzing.value) return '分析进行中'
  if (paused.value) return '分析已暂停'
  return barMode.value === 'live' ? '本次播放累计' : '离线分析结果'
})

// 分析在跑时统计切回「记录」口径，避免出现两套数字并排。
watch(analyzing, running => {
  if (running) {
    barMode.value = 'record'
    clearPreview()
  }
})
const telemetry = computed(() => {
  const at = videoTime.value - (current.value?.task.offset || 0)
  const frame = findTelemetry(frames.value, at)
  return frame && at >= frame.time && at <= frame.endTime + 0.5 ? frame : null
})
const currentPoint = computed(() => telemetry.value && validCoordinate(telemetry.value)
  ? { latitude: telemetry.value.latitude, longitude: telemetry.value.longitude } : null)
const routePoints = computed(() => {
  const step = Math.max(1, Math.ceil(frames.value.length / 350))
  const interval = (frames.value.at(-1)?.time || 0) / 350
  const gap = Math.max(3, interval * 2.5)
  return frames.value.filter((frame, index) => index % step === 0 && validCoordinate(frame)).map(frame => ({
    id: String(frame.time), latitude: frame.latitude, longitude: frame.longitude, time: frame.time,
    label: '飞行轨迹', maxGap: gap, color: '#0f766e',
  }))
})
const visibleFindings = computed(() => {
  const detail = current.value
  if (!detail) return []
  if (filter.value === 'assigned' || filter.value === 'completed') {
    const ids = new Set(detail.orders.filter(order => filter.value === 'completed'
      ? order.state === 'completed' : ['assigned', 'in_progress', 'review'].includes(order.state)).flatMap(order => order.finding_ids))
    return scopedFindings.value.filter(finding => ids.has(finding.id))
  }
  return scopedFindings.value.filter(finding => filter.value === 'all' ? finding.state !== 'merged' : finding.state === filter.value)
})
// 逐帧分析一个任务能产出上千条记录，全量渲染会卡；按页切，一页 50 条。
const PAGE_SIZE = 50
const findingPage = ref(0)
const pagedFindings = computed(() =>
  visibleFindings.value.slice(findingPage.value * PAGE_SIZE, (findingPage.value + 1) * PAGE_SIZE))
const findingPageCount = computed(() => Math.max(1, Math.ceil(visibleFindings.value.length / PAGE_SIZE)))
watch([filter, taskId], () => { findingPage.value = 0 })
watch(findingPageCount, count => { if (findingPage.value > count - 1) findingPage.value = count - 1 })
const mayDraft = computed(() => selected.value.length > 0 &&
  selected.value.every(id => current.value?.findings.find(finding => finding.id === id)?.state === 'confirmed'))
// 进度条按用户要求直接映射视频播放位置：视频到 3:42/6:41，分析条就走 3:42。
// 后端 coverage 仍是实际已推理时长（会受 CPU 速度影响），不再拿它画条；
// 否则暂停在 3:42 时条子还停在 0:00，看着就像进度丢了。
const videoDuration = computed(() => current.value?.task.duration
  || (Number.isFinite(video.value?.duration) ? video.value!.duration : 0))
const covered = computed(() => runActive.value && videoDuration.value > 0
  ? Math.min(100, Math.round(videoTime.value / videoDuration.value * 100)) : null)

// 分析期间的第二个框源：直接取本轮 findings 里时间上覆盖当前帧的记录。
// 这样即使实时抽帧被节流，画面里也一直有框，且框就是后端真正写库的那些缺陷。
const ANALYSIS_BOX_TTL = 2.5
const overlayTick = ref(0)
let overlayTimer: number | undefined
const analysisOverlayFrame = computed<FrameDetectionResult | null>(() => {
  void overlayTick.value // 暂停时 videoTime 不动，靠这个心跳让 overlay 不淡出
  if (!runActive.value) return null
  const at = videoTime.value
  const items = scopedFindings.value.filter(finding =>
    ['pending', 'confirmed'].includes(finding.state) &&
    finding.bbox?.length === 4 && finding.bbox.every(Number.isFinite) &&
    finding.first_time - 0.3 <= at && at <= finding.last_time + ANALYSIS_BOX_TTL)
  if (!items.length) return null
  return {
    boxes: items.map(finding => finding.bbox),
    detections: items.map(finding => ({
      bbox: finding.bbox, name: finding.kind, label: wallKindLabel(finding.kind),
      cn: wallKindLabel(finding.kind), conf: finding.score,
      trackId: 'F' + finding.id.slice(0, 4),
    })),
    width: video.value?.videoWidth || 640,
    height: video.value?.videoHeight || 360,
    inference_ms: 0,
  }
})
// 预览帧有框就用预览；空帧或过期时退回分析 findings，保证检测期间始终有框。
const overlayFrame = computed(() => {
  const frame = preview.value
  if (frame && ((frame.detections?.length ?? 0) > 0 || frame.boxes.length > 0)) return frame
  return analysisOverlayFrame.value
})

function validCoordinate(frame: TelemetryFrame) {
  return frame.gpsAvailable === true && Number.isFinite(frame.latitude) && Number.isFinite(frame.longitude) &&
    Math.abs(frame.latitude) <= 90 && Math.abs(frame.longitude) <= 180
}
function time(seconds: number) {
  return Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0')
}
function localTime(seconds: number) {
  return seconds.toFixed(1) + ' 秒'
}
function file(event: Event) {
  return (event.target as HTMLInputElement).files?.[0]
}
async function refreshTasks(preferred?: string) {
  tasks.value = await wallWorkflow.tasks()
  const requested = tasks.value.find(task => task.id === route.query.task)
  if (!stopped) taskId.value = preferred || taskId.value || requested?.id || tasks.value[0]?.id || ''
}
async function refresh(id = taskId.value) {
  if (!id) return
  const requestId = ++detailRequest
  const data = await wallWorkflow.detail(id)
  if (!stopped && id === taskId.value && requestId === detailRequest) {
    current.value = data
    return data
  }
}
async function refreshModels() {
  const data = await wallWorkflow.models()
  models.value = data.models
  canUploadModel.value = data.can_upload
  modelUploadHint.value = data.upload_hint || ''
  if (!models.value.some(item => item.id === model.value)) model.value = models.value.find(item => item.ready !== false)?.id || models.value[0]?.id || ''
}
// 起一轮分析。seconds>0 时让分析解码位置对齐视频当前位置（点播放器播放的场景）。
let starting = false
async function launchAnalysis(seconds: number) {
  const created = await wallWorkflow.run(taskId.value, model.value, sensitivity.value, mode.value, iou.value)
  if (seconds > 0 && created?.id) await wallWorkflow.seekRun(taskId.value, created.id, seconds)
  await refresh()
}

// 点「开始检测」的语义是「我要看检测过程」：视频与分析同时起跑，并且同节奏。
// 关键在顺序 —— play() 必须赶在第一个 await 之前调用，否则浏览器判定已脱离用户手势，
// 自动播放会被拒（这正是之前「点了开始检测，视频却不动」的原因）。
async function startDetection() {
  const player = video.value
  resetLiveCounts()
  barMode.value = 'record'
  starting = true
  try {
    if (player) {
      if (Number.isFinite(player.duration)) player.currentTime = 0
      // play() 抢在第一个 await 之前：await 之后浏览器判定脱离用户手势，自动播放会被拒
      player.play().catch(() => { /* 自动播放被拦截时保持暂停，用户手动点播放即可 */ })
    }
    await launchAnalysis(0)
  } finally {
    starting = false
  }
}

// 用户直接点播放器播放时，按钮状态也要跟着进分析态；不等价于「开始检测」的归零，
// 而是从当前视频位置起跑，避免一点播放就跳回 0:00。
async function startDetectionFromVideo() {
  if (starting || !model.value || selectedModel.value?.ready === false) return
  starting = true
  try {
    resetLiveCounts()
    barMode.value = 'record'
    await launchAnalysis(videoTime.value)
    notice.value = '视频播放中，检测同步开始。'
  } catch {
    /* 起轮失败按普通播放继续，错误由接口层提示 */
  } finally {
    starting = false
  }
}

// 刷新或切换任务后视频回到起点，和「开始检测」按钮的归零保持一致
function resetVideoPosition() {
  videoTime.value = 0
  if (video.value) video.value.currentTime = 0
}

// 视频暂停 = 检测挂起。注意不是取消：取消会把进度和本轮记录一起作废，
// 恢复播放时只能从头再跑，用户看到的就是「暂停一下进度清零」。
// 播放到结尾（ended）不算用户暂停，那轮分析应当正常收尾。
let pausing = false
let resuming = false
async function pauseDetection() {
  if (video.value?.ended) return
  if (!analyzing.value || !run.value || pausing) return
  pausing = true
  try {
    await wallWorkflow.pause(taskId.value, run.value.id)
    await refresh()
    notice.value = '视频已暂停，检测同步暂停；进度已保留。'
  } catch {
    /* 分析已结束，忽略 */
  } finally {
    pausing = false
  }
}
async function resumeDetection() {
  if (!paused.value || !run.value || resuming) return
  resuming = true
  try {
    await wallWorkflow.resume(taskId.value, run.value.id)
    await refresh()
    notice.value = '视频继续播放，检测从暂停处恢复。'
  } catch {
    /* 分析已结束或被取消，忽略 */
  } finally {
    resuming = false
  }
}
// play 事件统一入口：暂停态先恢复；没有本轮分析就直接起一轮，保证按钮状态跟着变。
function onPlay() {
  if (paused.value) void resumeDetection()
  else if (!runActive.value) void startDetectionFromVideo()
  void detectPlayback()
}
async function resumeFromPause() {
  // 和 startDetection 同理：play() 必须赶在第一个 await 之前，保住用户手势。
  video.value?.play().catch(() => { /* 自动播放被拦截时由用户手动点播放 */ })
  await resumeDetection()
}
// 拖动视频后本轮分析从同一时间点继续；暂停状态下也立即改好解码位置，等恢复播放接着跑。
async function seekAnalysis(seconds: number) {
  if (!runActive.value || !run.value) return
  try {
    await wallWorkflow.seekRun(taskId.value, run.value.id, seconds)
    await refresh()
  } catch {
    /* 分析已结束或被取消，忽略 */
  }
}
async function act(operation: () => Promise<void>, success?: string) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await operation()
    if (success) notice.value = success
  } catch (failure) {
    error.value = wallError(failure)
  } finally {
    busy.value = false
  }
}
// 页面刷新后两个状态都归零：未完成的检测轮次作废，按钮回到「开始检测」，视频不自动播。
// 只管首次加载，之后在同一个会话里切任务不该把别处正在跑的分析也取消掉。
let bootstrapped = false
watch(taskId, async id => {
  current.value = null
  frames.value = []
  videoTime.value = 0
  videoError.value = false
  selected.value = []
  findingId.value = ''
  orderId.value = ''
  filter.value = 'all'
  tab.value = 'findings'
  findingView.value = 'list'
  draftPreview.value = false
  if (id) {
    try {
      const data = await refresh(id)
      if (!bootstrapped) {
        bootstrapped = true
        const active = data?.runs?.find(item => ['running', 'queued', 'paused'].includes(item.state))
        if (active) {
          try {
            await wallWorkflow.cancel(id, active.id)
            await refresh(id)
          } catch { /* 该轮已结束，按现状显示 */ }
        }
      }
      const requestedOrder = data?.orders.find(item => item.id === route.query.order)
      if (id === taskId.value && id === route.query.task && requestedOrder) {
        orderId.value = requestedOrder.id
        tab.value = 'orders'
      }
    } catch (failure) {
      if (id === taskId.value) error.value = wallError(failure)
    }
  }
})
watch(() => current.value?.task.offset, value => { subtitleOffset.value = value || 0 })
async function loadSubtitle(url: string | null | undefined) {
  const requestId = ++subtitleRequest
  telemetryError.value = false
  frames.value = []
  if (!url) return
  try {
    const response = await fetch(url, { cache: 'no-store' })
    if (!response.ok) throw new Error()
    const parsed = parseSrt(await response.text())
    if (!stopped && requestId === subtitleRequest) frames.value = parsed
  } catch {
    if (!stopped && requestId === subtitleRequest) telemetryError.value = true
  }
}
watch(() => current.value?.task.subtitle_url, loadSubtitle)
function handleKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  // 按栈序关闭：先关最上层的确认框，再关详情弹窗/弹层。
  if (clearConfirm.value) clearConfirm.value = false
  else if (draftPreview.value) draftPreview.value = false
  else if (recordModal.value) {
    if (findingView.value === 'detail') findingView.value = 'list'
    else if (orderId.value) orderId.value = ''
    else recordModal.value = false
  }
  else if (showUpload.value) showUpload.value = false
  else if (assistantOpen.value) assistantOpen.value = false
}
onMounted(async () => {
  document.body.classList.add('wall-workspace-active')
  window.addEventListener('keydown', handleKeydown)
  try {
    await Promise.all([refreshTasks(), refreshModels()])
  } catch (failure) {
    error.value = wallError(failure)
  } finally {
    loading.value = false
  }
  if (stopped) return
  pollTimer = window.setInterval(() => {
    if (taskId.value && !busy.value) void refresh().catch(() => {})
  }, 3000)
  previewTimer = window.setInterval(() => { void detectPlayback() }, 250)
  overlayTimer = window.setInterval(() => { overlayTick.value++ }, 500)
})
onUnmounted(() => {
  stopped = true
  document.body.classList.remove('wall-workspace-active')
  window.removeEventListener('keydown', handleKeydown)
  clearInterval(pollTimer)
  clearInterval(previewTimer)
  clearInterval(overlayTimer)
  clearPreview()
  uploadAbort.value?.abort()
})
function submitUpload() {
  const video = source.value
  if (!video || !name.value || !building.value || !facade.value) return
  void act(async () => {
    const controller = new AbortController()
    uploadAbort.value = controller
    progress.value = 0
    try {
      const id = await uploadInspection(video, name.value, building.value, facade.value,
        value => { progress.value = value }, controller.signal)
      const subtitle = initialSubtitle.value
      showUpload.value = false
      await refreshTasks(id)
      if (subtitle) {
        try { await wallWorkflow.subtitle(id, subtitle) }
        catch { error.value = '视频已保存。字幕上传失败，请从任务中重新添加。' }
      }
      await refresh(id)
      source.value = undefined
      initialSubtitle.value = undefined
      notice.value = '视频已添加，可以开始检测。'
    } catch (failure) {
      if (!controller.signal.aborted) throw failure
      notice.value = '已暂停上传。点击继续上传可接着传。'
    } finally {
      uploadAbort.value = null
    }
  })
}
function uploadModel(event: Event) {
  const value = file(event)
  if (!value) return
  void act(async () => {
    const saved = await wallWorkflow.uploadModel(value)
    await refreshModels()
    model.value = saved.id
  }, '检测模型已添加。')
  ;(event.target as HTMLInputElement).value = ''
}
function saveOffset(value: number) {
  void act(async () => {
    await wallWorkflow.offset(taskId.value, value)
    await refresh()
  }, '字幕时间已调整。')
}
// scroll=false 时只改播放位置，不把页面滚到视频——弹窗里点记录不该带动背后的页面
function seek(seconds: number, scroll = true) {
  if (!video.value) return
  video.value.currentTime = seconds
  videoTime.value = seconds
  if (scroll) video.value.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
}
function openFinding(finding: Finding) {
  findingId.value = finding.id
  floor.value = finding.floor
  note.value = finding.note
  kind.value = finding.kind || 'TileSpalling'
  findingView.value = 'detail'
  seek(finding.evidence_time, !recordModal.value)
}
function review(finding: Finding, state: FindingState) {
  void act(async () => {
    await wallWorkflow.review(taskId.value, finding, state, floor.value, note.value, kind.value)
    await refresh()
  }, '复核结果已保存。')
}
function mergeFindings() {
  const target = currentFinding.value
  if (!target || !window.confirm('把所选记录合并到当前打开的记录？')) return
  void act(async () => {
    await wallWorkflow.merge(taskId.value, target.id, selected.value)
    selected.value = []
    await refresh()
  }, '已合并所选记录。')
}
function clearAllFindings() {
  clearConfirm.value = false
  void act(async () => {
    await wallWorkflow.clearFindings(taskId.value)
    selected.value = []
    findingId.value = ''
    findingView.value = 'list'
    draftPreview.value = false
    await refresh()
  }, '已清空全部巡检记录。')
}
function draft() {
  void act(async () => {
    const created = await wallWorkflow.draft(taskId.value, selected.value)
    draftPreview.value = false
    orderId.value = created.id
    tab.value = 'orders'
    selected.value = []
    await refresh()
  }, '工单草稿已生成。')
}
function orderAction(action: OrderAction, data: Record<string, unknown>) {
  if (!order.value) return
  const id = order.value.id
  void act(async () => {
    await wallWorkflow.order(taskId.value, id, action, data)
    await refresh()
  }, '工单已更新。')
}
function orderPhoto(kind: 'before' | 'after', file: File) {
  if (!order.value) return
  const id = order.value.id
  void act(async () => {
    await wallWorkflow.photo(taskId.value, id, kind, file)
    await refresh()
  }, '照片已保存。')
}
const recordModal = ref(false)
const recordLoading = ref(false)
// 记录列表移进弹窗：点顶部卡片或右侧入口都走这里，不再滚动整页去找面板。
// 切任务后 current 会先被置空再异步拉取；若此时点卡片，必须等详情到位，
// 否则弹窗 v-if="current" 不成立，只剩一层空遮罩。
async function openRecords(value: typeof filter.value = 'all') {
  filter.value = value
  tab.value = 'findings'
  findingView.value = 'list'
  findingPage.value = 0
  recordModal.value = true
  if (!current.value || current.value.task.id !== taskId.value) {
    recordLoading.value = true
    try {
      if (taskId.value) await refresh(taskId.value)
    } finally {
      recordLoading.value = false
    }
  }
}
function changeFilter(value: typeof filter.value, reveal = false) {
  if (reveal) {
    openRecords(value)
    return
  }
  filter.value = value
  tab.value = 'findings'
  findingView.value = 'list'
}
async function ask(text = prompt.value, useProvider = true): Promise<void> {
  if (!text.trim()) return
  prompt.value = ''
  if (/字幕|SRT/i.test(text) && /上传|添加|怎么|如何/.test(text)) {
    assistantReply.value = '新建任务时在“上传视频”表单里选择对应的 SRT 文件即可。'
  } else if (/待复核|疑似/.test(text) && current.value) {
    const direction = text.match(/([北南东西])(?:立面|面)/)?.[1]
    if (direction && !current.value.task.facade.includes(direction)) {
      assistantReply.value = '当前任务是' + current.value.task.facade + '。请先在上方选择对应立面的任务。'
      return
    }
    changeFilter('pending')
    assistantReply.value = '已打开当前任务的待复核记录。'
  } else if (/工单|派单/.test(text)) {
    if (mayDraft.value) {
      tab.value = 'findings'
      draftPreview.value = true
      assistantReply.value = '已打开工单预览，请核对所选缺陷。'
    } else assistantReply.value = '先确认缺陷，再在记录列表勾选需要维修的记录，点击“生成工单”。'
  } else if (/跳|播放|定位/.test(text)) {
    const match = text.match(/(\d{1,3})[:：]([0-5]\d)|(\d+(?:\.\d+)?)\s*秒/)
    const seconds = match ? (match[3] ? Number(match[3]) : Number(match[1]) * 60 + Number(match[2])) : NaN
    if (video.value && Number.isFinite(seconds) && seconds >= 0 && seconds <= video.value.duration) {
      seek(seconds)
      assistantReply.value = '已跳到 ' + time(seconds) + '。'
    } else assistantReply.value = '请先打开任务，再输入视频中的时间，例如“跳到 02:15”。'
  } else {
    const id = taskId.value
    if (useProvider) {
      const result = await wallWorkflow.interpret(text, id || null).catch(() => null)
      if (id !== taskId.value || stopped) return
      if (result?.action === 'subtitle') return ask('怎么上传字幕', false)
      if (result?.action === 'pending' && current.value) return ask('查看待复核记录', false)
      if (result?.action === 'draft') return ask('生成工单', false)
      if (result?.action === 'seek' && result.seconds !== undefined) return ask('跳到 ' + result.seconds + ' 秒', false)
    }
    assistantReply.value = '你可以问我怎样上传字幕、查看待复核记录、跳转视频时间，或怎样生成工单。'
  }
}
</script>

<template>
  <div class="wall-shell wall-workspace-shell">
    <WallWorkspaceHeader active="workbench" />
    <main class="wall-main wall-workspace-main">
      <div class="wall-hero workspace-hero">
        <div><h1>巡检工作台</h1></div>
        <div class="flex flex-wrap gap-2">
          <button class="wall-button wall-button--hero" :aria-expanded="assistantOpen" @click="assistantOpen = !assistantOpen"><MessageCircle :size="17" /> 巡检助手</button>
          <button class="wall-button wall-button--mint" :aria-expanded="showUpload" @click="showUpload = !showUpload"><Plus :size="18" /> 上传视频</button>
        </div>
      </div>

      <div class="workspace-alerts">
        <p v-if="error" class="rounded-md border border-red-200 bg-red-50 text-red-800" role="alert">{{ error }}</p>
        <section v-if="!models.length || selectedModel?.ready === false" class="wall-panel panel compact-alert">
          <h2 class="font-semibold">检测模型待准备</h2>
          <p>{{ selectedModel?.reason || '请添加外墙模型，再上传视频进行检测。ONNX 支持 CPU 推理；PT 需要服务器安装推理依赖。' }}</p>
          <label v-if="canUploadModel" class="block">添加模型（640×640 单类别 YOLO ONNX）<input type="file" accept=".onnx" class="field" :disabled="busy" @change="uploadModel" /></label>
          <p v-else>{{ modelUploadHint }}</p>
          <div class="alert-actions">
            <RouterLink to="/assets?category=wall-model" class="font-semibold underline">打开素材与权重上传中心</RouterLink>
            <button class="button" :disabled="busy" @click="act(refreshModels)">重新检查模型</button>
          </div>
        </section>
        <p v-if="notice" class="rounded-md bg-teal-50 text-teal-900" role="status">{{ notice }}</p>
      </div>

      <div class="workspace-summary">
        <section class="wall-panel task-bar">
          <span class="task-icon"><Building2 :size="19" /></span>
          <label for="wall-task" class="task-label">当前任务</label>
          <select id="wall-task" v-model="taskId" class="field task-picker" :disabled="busy || !tasks.length">
              <option value="" disabled>{{ loading ? '正在加载' : '请选择任务' }}</option>
              <option v-for="item in tasks" :key="item.id" :value="item.id">{{ item.name }} · {{ item.building }} {{ item.facade }}</option>
          </select>
          <div v-if="current" class="task-meta">
            <span class="wall-status" :data-tone="run?.state === 'completed' ? 'green' : analyzing ? 'blue' : run?.state === 'failed' ? 'red' : undefined">
              <span class="status-dot"></span>{{ run ? runStates[run.state] : '待检测' }}
            </span>
          </div>
          <p v-if="!tasks.length && !loading" class="text-sm text-slate-600">还没有巡检任务。上传一段外墙视频即可开始。</p>
        </section>

        <section v-if="current?.counts" aria-label="当前任务统计" class="work-metrics">
          <button v-for="card in cards" :key="card.key" class="wall-panel work-metric" :data-kind="card.key"
            :aria-pressed="tab === 'findings' && filter === card.key" @click="changeFilter(card.key, true)">
            <span class="metric-icon"><component :is="card.icon" :size="20" /></span>
            <span><span class="metric-label">{{ card.label }}</span>
              <strong>{{ current.counts[card.key] }} <small>处</small></strong>
            </span>
          </button>
        </section>
      </div>

      <template v-if="current">
        <div class="workspace-grid">
          <section class="wall-panel panel footage-panel workspace-footage">
            <div class="footage-head">
              <h2 class="wall-panel-title"><Film :size="18" /> 巡检录像</h2>
              <span class="flex items-center gap-1 text-sm text-slate-600"><MapPin :size="15" /> {{ current.task.building }} · {{ current.task.facade }}</span>
            </div>
            <div class="video-frame relative">
              <video :key="current.task.id" ref="video" :src="current.task.video_url" controls playsinline preload="metadata"
                class="workspace-video"
                @loadedmetadata="resetVideoPosition" @timeupdate="videoTime = video?.currentTime || 0" @seeking="clearPreview" @seeked="onSeeked" @pause="clearPreview(); pauseDetection()" @play="onPlay" @error="videoError = true; clearPreview()" />
              <WallDetectionOverlay :frame="overlayFrame" />
            </div>
            <div class="footage-controls">
              <div v-if="manager" class="control-row">
                <span v-if="preview">本帧 {{ preview.boxes.length }} 处疑似 · 推理 {{ preview.inference_ms }} ms</span>
                <span v-else>{{ analyzing ? '分析进行中，暂停视频会同步暂停检测' : (paused ? '分析已暂停，拖动或播放视频会从该处继续' : (previewBusy ? '正在分析画面…' : '播放视频后逐帧检测')) }}</span>
              </div>
              <p v-if="previewError" class="text-red-800" role="alert">{{ previewError }}</p>
              <p v-if="videoError" class="text-red-800">浏览器无法播放这个文件。请尝试使用 MP4 格式的视频。</p>
              <div v-if="manager" class="control-stack">
                <div v-if="run" class="text-slate-700">
                  <p v-if="analyzing">视频 {{ time(videoTime) }} / {{ time(videoDuration) }} · {{ run.frame_count }} 帧</p>
                  <p v-else-if="paused">分析已暂停 · 视频 {{ time(videoTime) }} / {{ time(videoDuration) }} · {{ run.frame_count }} 帧</p>
                  <p v-else>上次分析至 {{ time(run.coverage) }} · {{ run.frame_count }} 帧</p>
                  <progress v-if="covered !== null" :value="covered" max="100" aria-label="分析进度（视频时间）" class="mt-1 w-full" />
                  <p v-if="run.error" class="mt-1 text-red-800">{{ run.error }}</p>
                </div>
                <div v-if="analyzing && run">
                  <button class="button" :disabled="busy" @click="act(async () => { await wallWorkflow.cancel(taskId, run!.id); await refresh() }, '已停止分析。')">停止分析</button>
                </div>
                <div v-else-if="paused && run">
                  <button class="button" :disabled="busy" @click="act(resumeFromPause, '视频继续播放，检测已恢复。')">继续检测</button>
                </div>
                <details v-else class="detection-settings">
                  <summary class="cursor-pointer font-semibold"><SlidersHorizontal :size="15" class="mr-1 inline-block align-[-2px]" />检测设置</summary>
                  <div class="mt-2 grid gap-2 sm:grid-cols-2">
                    <label>检测模型<select v-model="model" class="field"><option value="" disabled>请选择模型</option><option v-for="option in models" :key="option.id" :value="option.id">{{ option.name }}{{ option.detail ? ' · ' + option.detail : '' }}</option></select></label>
                    <label>检测范围<select v-model="mode" class="field"><option value="sample">快速分析</option><option value="all">逐帧分析</option></select></label>
                    <label>检测灵敏度 {{ Math.round(sensitivity * 100) }}%
                      <input v-model.number="sensitivity" type="range" min="0.05" max="0.95" step="0.01" class="mt-1 block w-full accent-teal-700" />
                    </label>
                    <label>重叠框合并阈值<input v-model.number="iou" type="number" step="0.05" min="0.05" max="0.95" class="field" /></label>
                    <label v-if="canUploadModel" class="sm:col-span-2">添加模型（640×640 单类别 YOLO ONNX）<input type="file" accept=".onnx" class="field" :disabled="busy" @change="uploadModel" /></label>
                  </div>
                  <form v-if="current.task.subtitle_url" class="offset-form" @submit.prevent="saveOffset(subtitleOffset)">
                    <label>字幕延后秒数<input v-model.number="subtitleOffset" type="number" step="0.1" class="field" /></label>
                    <button class="button" :disabled="busy">保存</button>
                    <button type="button" class="button" :disabled="busy" @click="saveOffset(0)">恢复</button>
                  </form>
                </details>
                <button v-if="!runActive" class="primary" :disabled="busy || !model || selectedModel?.ready === false"
                  @click="act(startDetection, '分析已开始，视频已开始播放。')">开始检测</button>
                <p v-if="!model" class="text-slate-600">开始检测前，请在检测设置中添加模型。</p>
              </div>
            </div>
          </section>

          <section class="wall-panel panel workspace-rail">
            <div class="rail-flight">
              <h2 class="rail-title"><MapPin :size="17" /> 拍摄位置</h2>
              <div class="map-frame">
                <WallLocationMap v-if="routePoints.length || currentPoint" :points="routePoints" :current="currentPoint" compact fill />
                <p v-else class="map-empty">{{ telemetryError ? '飞行字幕读取失败' : current.task.subtitle_url ? '字幕没有可用经纬度' : '暂无定位字幕' }}</p>
              </div>
              <dl class="telemetry-grid">
                <div><dt>经度</dt><dd>{{ currentPoint?.longitude.toFixed(6) ?? '—' }}</dd></div>
                <div><dt>纬度</dt><dd>{{ currentPoint?.latitude.toFixed(6) ?? '—' }}</dd></div>
                <div><dt>相对起飞高度</dt><dd>{{ telemetry?.altitudeAvailable && Number.isFinite(telemetry.relAlt) ? telemetry.relAlt.toFixed(1) + ' 米' : '—' }}</dd></div>
              </dl>
            </div>

            <WallKindBar :counts="barCounts" title="缺陷类别分布" :hint="barHint" class="kind-bar-slot">
              <template #tools>
                <div class="kind-toggle" role="group" aria-label="统计口径">
                  <button type="button" :class="{ active: barMode === 'live' }" :disabled="liveTotal === 0"
                    :title="liveTotal === 0 ? '播放视频后开始累计' : '本次播放累计'"
                    @click="barMode = 'live'">实时 {{ liveTotal }}</button>
                  <button type="button" :class="{ active: barMode === 'record' }" title="离线分析结果"
                    @click="barMode = 'record'">记录 {{ recordTotal }}</button>
                </div>
                <button v-if="barMode === 'live' && liveTotal > 0" type="button" class="kind-reset"
                  title="清零后重新累计" @click="resetLiveCounts">重置</button>
              </template>
            </WallKindBar>
            <button type="button" class="records-entry records-entry--preview" @click="openRecords('all')">
              <span class="records-entry__head">
                <ListChecks :size="16" />
                <span class="records-entry__text">巡检记录 · 维修工单</span>
                <span class="records-entry__count">{{ scopedFindings.length }} 条</span>
                <span class="records-entry__arrow">查看明细 ›</span>
              </span>
              <span v-if="recentLiveTargets.length" class="records-entry__recent">
                <span v-for="item in recentLiveTargets" :key="item.id" class="records-entry__row">
                  <span class="records-entry__dot" :style="{ background: wallKindColor(item.name) }" aria-hidden="true" />
                  <span class="records-entry__kind">{{ item.id }}</span>
                  <span class="records-entry__time">{{ time(item.firstVideoSec) }}</span>
                  <span class="records-entry__state">{{ item.zone }}</span>
                </span>
              </span>
              <span v-else class="records-entry__empty">{{ analyzing ? '分析进行中，完成后在弹窗查看明细' : (paused ? '分析已暂停，进度与本轮记录已保留' : '播放视频后显示实时检出目标，点此查看巡检明细') }}</span>
            </button>
          </section>
        </div>
      </template>
    </main>

    <div v-if="showUpload" class="modal-layer" @click.self="showUpload = false">
      <section class="modal-card" role="dialog" aria-modal="true" aria-label="上传巡检视频">
        <div class="modal-head"><h2>上传巡检视频</h2><button type="button" class="icon-button" aria-label="关闭" @click="showUpload = false"><X :size="18" /></button></div>
        <form class="upload-form" @submit.prevent="submitUpload">
          <label>任务名称<input v-model.trim="name" class="field" maxlength="120" required :disabled="busy" /></label>
          <div class="grid gap-3 sm:grid-cols-2">
            <label>楼栋<input v-model.trim="building" class="field" maxlength="100" placeholder="例如 2 号楼" required :disabled="busy" /></label>
            <label>立面<input v-model.trim="facade" class="field" maxlength="60" placeholder="例如 北立面" required :disabled="busy" /></label>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <label>视频<input type="file" accept=".mp4,.mov,.avi,.mkv,.webm" class="field" :disabled="busy" @change="source = file($event); progress = null" /></label>
            <label>对应 SRT（可稍后添加）<input type="file" accept=".srt" class="field" :disabled="busy" @change="initialSubtitle = file($event)" /></label>
          </div>
          <div class="actions">
            <button type="submit" class="primary" :disabled="busy || !source">{{ progress !== null && !busy ? '继续上传' : '开始上传' }}</button>
            <button v-if="uploadAbort" type="button" class="button" @click="uploadAbort?.abort()">暂停</button>
            <button type="button" class="button" @click="showUpload = false">取消</button>
          </div>
          <p v-if="progress !== null" role="status">视频上传 {{ progress }}%{{ progress === 100 && busy ? '，正在检查视频' : '' }}</p>
        </form>
      </section>
    </div>

    <div v-if="assistantOpen" class="modal-layer" @click.self="assistantOpen = false">
      <section class="modal-card modal-card--assistant" role="dialog" aria-modal="true" aria-label="巡检助手">
        <div class="modal-head"><h2>巡检助手</h2><button type="button" class="icon-button" aria-label="关闭" @click="assistantOpen = false"><X :size="18" /></button></div>
        <p class="assistant-reply" role="status">{{ assistantReply }}</p>
        <div class="mt-3 flex flex-wrap gap-2">
          <button v-for="question in ['怎么上传字幕', '查看待复核记录', '生成工单']" :key="question" class="button" @click="ask(question)">{{ question }}</button>
        </div>
        <form class="assistant-form" @submit.prevent="ask()">
          <label class="flex-1 text-sm">输入问题或操作<input v-model="prompt" class="field" maxlength="250" placeholder="例如 跳到 02:15" /></label>
          <button class="primary">发送</button>
        </form>
      </section>
    </div>

    <div v-if="clearConfirm" class="modal-layer" @click.self="clearConfirm = false">
      <section class="modal-card modal-card--confirm" role="alertdialog" aria-modal="true" aria-label="确认清空巡检记录">
        <div class="modal-head"><h2>清空全部巡检记录</h2><button type="button" class="icon-button" aria-label="关闭" @click="clearConfirm = false"><X :size="18" /></button></div>
        <p>将删除本任务全部 {{ current?.findings.length ?? 0 }} 条巡检记录及对应截图，并解除与维修工单的关联；工单本身保留。此操作不可恢复。</p>
        <div class="modal-actions">
          <button type="button" class="button button--danger" :disabled="busy" @click="clearAllFindings">确认清空</button>
          <button type="button" class="button" :disabled="busy" @click="clearConfirm = false">取消</button>
        </div>
      </section>
    </div>

    <div v-if="recordModal" class="modal-layer" @click.self="recordModal = false">
      <section v-if="recordLoading || !current" class="modal-card modal-card--confirm" role="status" aria-label="正在读取巡检记录">
        <p>{{ recordLoading ? '正在读取巡检记录…' : '任务详情尚未加载，请稍后重试。' }}</p>
        <div class="modal-actions"><button type="button" class="button" @click="recordModal = false">关闭</button></div>
      </section>
      <section v-else class="modal-card record-modal" role="dialog" aria-modal="true" aria-label="巡检记录与维修工单">
        <header class="record-modal__head">
          <div class="review-nav">
            <button :aria-pressed="tab === 'findings'" @click="tab = 'findings'; findingView = 'list'"><ListChecks :size="17" /> 巡检记录</button>
            <button :aria-pressed="tab === 'orders'" @click="tab = 'orders'; orderId = ''"><Wrench :size="17" /> 维修工单</button>
          </div>
          <div v-if="manager" class="review-actions">
            <a class="button" :href="webPath('/api/v1/wall/workflow/tasks/' + taskId + '/export')"><FileDown :size="16" /> 导出明细</a>
            <a class="button" :href="webPath('/api/v1/wall/workflow/tasks/' + taskId + '/report')"><FileDown :size="16" /> 导出报告</a>
          </div>
          <button type="button" class="record-modal__close" aria-label="关闭" @click="recordModal = false"><X :size="18" /></button>
        </header>
              <div class="review-body record-modal__body">
                <template v-if="tab === 'findings'">
                  <div class="review-tools">
                    <label>筛选<select v-model="filter" class="field">
                      <option value="all">全部记录</option><option v-for="card in cards" :key="card.key" :value="card.key">{{ card.label }}</option><option value="dismissed">已排除</option>
                    </select></label>
                    <button v-if="manager" class="primary" :disabled="busy || !mayDraft" @click="draftPreview = true">生成工单</button>
                    <button v-if="manager && currentFinding && selected.some(id => id !== currentFinding?.id)" class="button" :disabled="busy" @click="mergeFindings">合并到当前记录</button>
                    <button v-if="manager && visibleFindings.length" class="button button--danger" :disabled="busy" @click="clearConfirm = true"><Trash2 :size="14" /> 一键清除</button>
                  </div>
                  <div v-if="draftPreview" class="draft-preview">
                    <p>{{ current.task.building }} {{ current.task.facade }} · 已选 {{ selected.length }} 处确认缺陷</p>
                    <div class="mt-2 flex gap-2"><button class="primary" :disabled="busy || !mayDraft" @click="draft">确认生成草稿</button><button class="button" @click="draftPreview = false">返回</button></div>
                  </div>
                  <div class="finding-layout" :data-view="findingView">
                    <ul v-show="findingView === 'list'" class="record-list divide-y divide-slate-200" aria-label="巡检记录列表">
                      <li v-for="finding in pagedFindings" :key="finding.id" class="record-row flex items-center gap-2">
                        <input v-if="manager && ['pending','confirmed'].includes(finding.state)" v-model="selected" type="checkbox" :value="finding.id"
                          :aria-label="'选择 ' + time(finding.evidence_time) + ' 的记录'" class="size-4 shrink-0 accent-teal-700" />
                        <button class="flex min-w-0 flex-1 items-center gap-2 rounded-md p-1 text-left hover:bg-slate-50" @click="openFinding(finding)">
                          <img v-if="finding.image_url" :src="finding.image_url" alt="" loading="lazy" class="h-8 w-12 shrink-0 rounded bg-slate-100 object-cover" />
                          <span class="min-w-0 flex-1"><span class="block truncate text-sm font-medium">{{ wallKindLabel(finding.kind) }} · {{ time(finding.evidence_time) }} · {{ finding.floor || '楼层待核实' }}</span><span class="block truncate text-xs text-slate-600">{{ labels[finding.state] }}<template v-if="finding.zone"> · {{ finding.zone }}</template></span></span>
                        </button>
                      </li>
                      <li v-if="!visibleFindings.length" class="py-4 text-xs text-slate-600">{{ !run && !scopedFindings.length ? '还未检测。' : run?.state === 'completed' && !scopedFindings.length ? '本次已检测画面未发现疑似缺陷。' : '暂无符合条件的记录。' }}</li>
                    </ul>
                    <div v-if="visibleFindings.length > PAGE_SIZE" class="pager">
                      <span class="pager-info">共 {{ visibleFindings.length }} 条 · 第 {{ findingPage + 1 }} / {{ findingPageCount }} 页</span>
                      <button type="button" class="button" :disabled="findingPage === 0" @click="findingPage--">上一页</button>
                      <button type="button" class="button" :disabled="findingPage >= findingPageCount - 1" @click="findingPage++">下一页</button>
                    </div>
                    <div v-if="currentFinding && findingView === 'detail'" class="finding-detail">
                      <div class="detail-head"><button type="button" class="button" @click="findingView = 'list'"><ArrowLeft :size="14" /> 返回列表</button></div>
                      <img v-if="currentFinding.image_url" :src="currentFinding.image_url" alt="缺陷检测截图" class="w-full rounded-md bg-slate-100 object-contain" />
                      <p class="mt-1 text-xs text-slate-600">{{ wallKindLabel(currentFinding.kind) }} · 视频 {{ localTime(currentFinding.evidence_time) }} · {{ labels[currentFinding.state] }}<template v-if="currentFinding.zone"> · {{ currentFinding.zone }}</template></p>
                      <template v-if="manager">
                        <label class="mt-2 block text-xs">缺陷类型<select v-model="kind" class="field"><option value="Crack">裂缝</option><option value="Seepage">渗水</option><option value="TileSpalling">面砖脱落</option></select></label>
                        <label class="mt-2 block text-xs">楼层<input v-model.trim="floor" class="field" maxlength="60" placeholder="例如 3 层窗下" /></label>
                        <label class="mt-2 block text-xs">位置或复核说明<textarea v-model.trim="note" class="field" maxlength="1500" rows="2" /></label>
                        <div class="mt-2 flex flex-wrap gap-1.5">
                          <button class="primary" :disabled="busy" @click="review(currentFinding, 'confirmed')">{{ currentFinding.state === 'confirmed' ? '保存复核' : '确认缺陷' }}</button>
                          <button class="button" :disabled="busy" @click="review(currentFinding, 'dismissed')">排除</button>
                          <button v-if="currentFinding.state === 'dismissed'" class="button" :disabled="busy" @click="review(currentFinding, 'pending')">恢复待复核</button>
                        </div>
                      </template>
                    </div>
                  </div>
                </template>
                <template v-else>
                  <div v-if="order" class="order-scroll">
                    <button type="button" class="button mb-2" @click="orderId = ''"><ArrowLeft :size="14" /> 返回工单列表</button>
                    <WallWorkOrder :order="order" :findings="current.findings" :manager="manager" :busy="busy"
                      @update="orderAction" @photo="orderPhoto" @seek="seek" />
                  </div>
                  <ul v-else class="record-list order-list divide-y divide-slate-200" aria-label="维修工单列表">
                    <li v-for="item in current.orders" :key="item.id" class="record-row">
                      <button class="order-row" type="button" @click="orderId = item.id">
                        <span class="min-w-0"><strong class="block truncate text-sm">工单 {{ item.id.slice(0, 8) }} · {{ item.finding_ids.length }} 处</strong>
                          <span v-if="item.assignee" class="block truncate text-xs text-slate-600">{{ item.assignee }}<template v-if="item.due_on"> · {{ item.due_on }} 截止</template></span>
                        </span>
                        <span class="wall-status" :data-tone="item.state === 'completed' ? 'green' : item.state === 'draft' ? undefined : 'blue'">{{ orderLabels[item.state] }}</span>
                      </button>
                    </li>
                    <li v-if="!current.orders.length" class="py-4 text-sm text-slate-600">暂无维修工单。</li>
                  </ul>
                </template>
              </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.wall-workspace-shell {
  position: relative; display: flex; flex-direction: column;
  height: 100vh; height: 100dvh; min-height: 0; overflow: hidden;
}
.wall-workspace-main {
  display: flex; flex-direction: column; flex: 1; min-width: 0; min-height: 0;
  max-width: none; gap: .5rem; padding-block: .55rem;
  padding-inline: clamp(.65rem, 1.45vw, 1.35rem); overflow-y: auto;
}
.workspace-hero { flex: 0 0 auto; align-items: center; gap: .5rem; padding: .4rem .75rem; border-radius: 10px; }
.workspace-hero h1 { font-size: 1.12rem; }
.workspace-hero .wall-button { min-height: 34px; padding-block: .24rem; }
.workspace-alerts { flex: 0 0 auto; display: flex; flex-direction: column; gap: .3rem; max-height: 100px; overflow-y: auto; }
.workspace-alerts:empty { display: none; }
.workspace-alerts p { margin: 0; padding: .35rem .65rem; border-radius: 8px; font-size: .8125rem; }
.compact-alert { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem .65rem; padding: .45rem .7rem; font-size: .8125rem; }
.compact-alert h2 { margin: 0; font-size: .88rem; white-space: nowrap; }
.compact-alert > p, .compact-alert > label { flex: 1 1 320px; margin: 0; }
.compact-alert > label input { min-height: 32px; }
.alert-actions { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; margin-left: auto; }
.workspace-summary { flex: 0 0 auto; display: flex; flex-wrap: wrap; gap: .5rem; }
.workspace-grid {
  flex: 1 0 540px; min-width: 0; min-height: 0; display: grid;
  grid-template-rows: minmax(0, 1fr);
  grid-template-columns: minmax(0, 1fr) clamp(370px, 34vw, 540px);
  gap: .65rem;
}
.workspace-footage, .workspace-rail { min-width: 0; min-height: 0; padding: .6rem .75rem; display: flex; flex-direction: column; overflow: hidden; }
.kind-bar-slot { flex: 0 0 auto; margin-bottom: .5rem; }
.kind-toggle { display: inline-flex; border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; }
.kind-toggle button { padding: 2px 9px; font-size: 11px; line-height: 16px; color: #64748b; background: #fff; border: 0; cursor: pointer; }
.kind-toggle button.active { background: #0f766e; color: #fff; }
.kind-toggle button:disabled { color: #cbd5e1; cursor: not-allowed; background: #fff; }
.kind-reset { font-size: 11px; color: #0f766e; background: none; border: 0; padding: 0 2px; cursor: pointer; text-decoration: underline; }
.pager { display: flex; align-items: center; gap: .4rem; padding: .5rem .1rem .1rem; }
.pager-info { font-size: 11px; color: #64748b; margin-right: auto; }
.footage-head { flex: 0 0 auto; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .35rem; margin-bottom: .45rem; }
.video-frame { flex: 1; min-width: 0; min-height: 250px; overflow: hidden; border-radius: 8px; background: #0b1624; }
.workspace-video { position: absolute; inset: 0; display: block; width: 100%; height: 100%; object-fit: contain; }
.footage-controls { flex: 0 1 auto; min-height: 0; max-height: 37%; overflow-y: auto; padding-top: .4rem; font-size: .8125rem; }
.control-row { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; min-height: 22px; color: var(--wall-muted); }
.control-stack { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.control-stack p { margin: 0; }
.control-stack > div:first-child:has(progress) { flex: 1 1 225px; }
.detection-settings { padding: .38rem .55rem; border: 1px solid var(--wall-line); border-radius: 7px; }
.detection-settings[open] { flex: 1 0 100%; }
.rail-flight { flex: 0 0 auto; min-width: 0; padding-bottom: .45rem; }
.rail-title, .wall-panel-title { display: flex; align-items: center; gap: .4rem; font-size: .95rem; font-weight: 700; }
.map-frame { height: clamp(100px, 15vh, 150px); margin-top: .35rem; overflow: hidden; border: 1px solid var(--wall-line); border-radius: 8px; }
.map-empty { display: grid; height: 100%; place-items: center; background: #eef4f7; color: var(--wall-muted); font-size: .8125rem; }
.telemetry-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .25rem .45rem; margin-top: .4rem; font-size: .8125rem; }
.telemetry-grid dt { color: var(--wall-muted); font-size: .75rem; }
.telemetry-grid dd { margin: 0; font-variant-numeric: tabular-nums; }
.offset-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: .35rem; margin-top: .55rem; }
.review-panel { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; border-top: 1px solid var(--wall-line); overflow: hidden; }
.review-head { flex: 0 0 auto; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .35rem; padding-top: .3rem; }
.review-actions { display: flex; flex-wrap: wrap; gap: .3rem; }
.review-body { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.review-tools { flex: 0 0 auto; display: flex; flex-wrap: wrap; align-items: center; gap: .35rem; padding-top: .35rem; font-size: .8125rem; }
.review-tools label { display: flex; align-items: center; gap: .3rem; flex-shrink: 0; }
.review-tools .field { width: auto; max-width: 9rem; margin-top: 0; }
.review-actions .button, .review-tools .button, .review-tools .primary, .review-tools .field { min-height: 31px; padding: .2rem .45rem; }
.draft-preview { flex: 0 0 auto; margin-top: .4rem; padding: .5rem .65rem; border: 1px solid #99d6c7; border-radius: 8px; background: #f0faf6; font-size: .8125rem; }
.finding-layout { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; margin-top: .4rem; overflow: hidden; }
.record-list, .finding-detail, .order-scroll { min-height: 0; overflow-y: auto; border: 1px solid var(--wall-line); border-radius: 8px; }
.record-list { flex: 1; padding: 0 .48rem; }
.record-row { min-height: 44px; }
.order-list, .order-scroll { margin-top: .4rem; }
.order-row { width: 100%; min-height: 43px; display: flex; align-items: center; justify-content: space-between; gap: .6rem; padding: .2rem .35rem; text-align: left; }
.order-row:hover { background: #f4f8fb; }
.order-row .wall-status { flex-shrink: 0; }
.finding-detail, .order-scroll { flex: 1; padding: .5rem; }
.detail-head { display: flex; align-items: center; margin-bottom: .45rem; }
.finding-detail img { max-height: 200px; }
.modal-layer { position: fixed; inset: 0; z-index: 2000; display: flex; align-items: center; justify-content: center; padding: 1.5rem; background: #0b1f2e78; }
.records-entry { flex: 0 0 auto; display: flex; align-items: center; gap: .4rem; margin-top: .5rem; padding: .5rem .6rem; border: 1px solid var(--wall-line); border-radius: 8px; background: #fff; font-size: .8125rem; color: var(--wall-ink); cursor: pointer; }
.records-entry:hover { border-color: #94a3b8; background: #f8fafc; }
.records-entry__count { margin-left: auto; font-weight: 700; }
.records-entry__arrow { color: #0f766e; font-size: .75rem; }
.records-entry--preview { display: block; text-align: left; padding: .55rem .65rem .5rem; }
.records-entry__head { display: flex; align-items: center; gap: .4rem; }
.records-entry__recent { display: grid; gap: .18rem; margin-top: .42rem; padding-top: .38rem; border-top: 1px dashed var(--wall-line); max-height: 3.9rem; overflow: hidden; }
.records-entry__row { display: flex; align-items: center; gap: .35rem; min-width: 0; font-size: .75rem; line-height: 1.2; color: #475569; }
.records-entry__dot { flex: 0 0 auto; width: 7px; height: 7px; border-radius: 999px; }
.records-entry__kind { flex: 0 0 auto; font-weight: 600; color: #0f172a; }
.records-entry__time { flex: 1; min-width: 0; font-variant-numeric: tabular-nums; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.records-entry__state { flex: 0 0 auto; color: #64748b; font-size: .7rem; }
.records-entry__state[data-state='confirmed'] { color: #0f766e; }
.records-entry__state[data-state='dismissed'] { color: #94a3b8; }
.records-entry__empty { display: block; margin-top: .3rem; font-size: .75rem; color: #94a3b8; }
.record-modal { width: min(940px, 100%); height: min(80vh, 80dvh); display: flex; flex-direction: column; overflow: hidden; }
.record-modal__head { flex: 0 0 auto; display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; padding-bottom: .55rem; border-bottom: 1px solid var(--wall-line); }
.record-modal__head .review-actions { margin-left: auto; display: flex; gap: .35rem; }
.record-modal__close { border: 0; background: none; padding: 2px; color: #64748b; cursor: pointer; }
.record-modal__close:hover { color: #0f172a; }
.record-modal__body { flex: 1; min-height: 0; overflow: hidden; padding-top: .55rem; }
.modal-card { width: min(760px, 100%); max-height: 80vh; max-height: 80dvh; overflow-y: auto; border-radius: 14px; background: #fff; padding: 1.25rem; box-shadow: 0 18px 48px #0b1f2e40; }
.modal-card--assistant { width: min(560px, 100%); }
.modal-card--confirm { width: min(440px, 100%); }
.modal-card--confirm p { color: var(--wall-muted); font-size: .875rem; line-height: 1.6; }
.modal-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .5rem; margin-top: 1.25rem; }
.button--danger { color: #b42318; border-color: #e5a29b; background: #fff; }
.button--danger:hover:not(:disabled) { background: #fef3f2; border-color: #b42318; }
.modal-head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin-bottom: 1rem; }
.modal-head h2 { font-size: 1.05rem; font-weight: 700; }
.icon-button { display: inline-flex; align-items: center; justify-content: center; width: 34px; height: 34px; border: 1px solid #ccd7e2; border-radius: 8px; background: #fff; }
.upload-form { display: grid; gap: .75rem; font-size: .875rem; }
.upload-form .actions { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
.assistant-reply { min-height: 68px; padding: .75rem; border-radius: 8px; background: #f1f6fa; font-size: .875rem; }
.assistant-form { display: flex; align-items: flex-end; gap: .5rem; margin-top: .75rem; }
.panel { padding: clamp(.9rem, 2vw, 1.2rem); }
.field { display: block; width: 100%; margin-top: .25rem; min-height: 38px; padding: .35rem .6rem; border: 1px solid #c9d5e1; border-radius: 7px; background: white; }
.button,.primary { display: inline-flex; min-height: 38px; align-items: center; justify-content: center; gap: .35rem; border: 1px solid #ccd7e2; border-radius: 7px; padding: .35rem .7rem; font-size: .8125rem; font-weight: 600; }
.button:hover { background: #f1f6fa; border-color: #7f9aab; }
.primary { color: white; background: var(--wall-accent); border-color: var(--wall-accent); }
.primary:hover:not(:disabled) { background: var(--wall-accent-dark); }
.task-bar { flex: 1 1 400px; min-width: 0; display: flex; flex-wrap: wrap; align-items: center; gap: .45rem; padding: .35rem .55rem; }
.task-icon { display: grid; place-items: center; flex-shrink: 0; width: 31px; height: 31px; border-radius: 6px; background: #e8f1f7; color: #315a77; }
.task-label { font-size: .8125rem; font-weight: 700; white-space: nowrap; }
.field.task-picker { flex: 1; min-width: 0; margin: 0; min-height: 32px; padding-block: .2rem; font-size: .875rem; }
.task-meta { flex-shrink: 0; }
.status-dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.work-metrics { flex: 1 1 508px; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .45rem; }
.work-metric { --metric: #315a77; --metric-bg: #e8f2fc; display: flex; align-items: center; min-width: 0; gap: .45rem; padding: .35rem .5rem; border-left: 3px solid var(--metric); text-align: left; }
.work-metric[data-kind="pending"] { --metric: #8c510c; --metric-bg: #fff2d9; }
.work-metric[data-kind="assigned"] { --metric: #57538d; --metric-bg: #efecfb; }
.work-metric[data-kind="completed"] { --metric: #126749; --metric-bg: #e3f5eb; }
.work-metric:hover, .work-metric[aria-pressed="true"] { background: var(--metric-bg); }
.metric-icon { display: grid; place-items: center; width: 30px; height: 30px; flex-shrink: 0; border-radius: 8px; background: var(--metric-bg); color: var(--metric); }
.work-metric > span:last-child { display: grid; gap: .12rem; }
.metric-label { color: var(--wall-muted); font-size: .75rem; line-height: 1.15; }
.work-metric strong { display: block; color: var(--wall-ink); font-size: 1.13rem; line-height: 1.1; font-variant-numeric: tabular-nums; }
.work-metric small { font-size: .7rem; font-weight: 500; }
progress { appearance: none; height: 6px; overflow: hidden; border: 0; border-radius: 999px; background: #e5edf4; }
progress::-webkit-progress-bar { background: #e5edf4; }
progress::-webkit-progress-value { background: var(--wall-accent); }
progress::-moz-progress-bar { background: var(--wall-accent); }
.review-nav { display: flex; flex-wrap: wrap; gap: .5rem; }
.review-nav button { display: flex; align-items: center; gap: .3rem; min-height: 34px; padding-inline: .35rem; color: var(--wall-muted); border-bottom: 2px solid transparent; font-size: .8125rem; font-weight: 600; }
.review-nav button[aria-pressed="true"] { color: var(--wall-accent-dark); border-color: var(--wall-accent); }
@media (min-width: 1021px) {
  .wall-workspace-shell :deep(.wall-header-inner) { min-height: 52px; }
}
@media (max-width: 1020px) {
  .workspace-grid { flex: 0 0 auto; grid-template-columns: minmax(0, 1fr); grid-template-rows: auto auto; }
  .video-frame { flex: 0 0 auto; min-height: 0; aspect-ratio: 16 / 9; max-height: 62vh; }
  .workspace-rail { min-height: 535px; max-height: 680px; }
  .footage-controls { max-height: none; }
}
@media (max-width: 680px) {
  .wall-workspace-main { padding-inline: .55rem; }
  .workspace-hero { padding: .35rem .55rem; }
  .workspace-hero h1 { font-size: 1rem; }
  .workspace-hero .wall-button { padding-inline: .4rem; font-size: .75rem; }
  .task-icon { display: none; }
  .work-metric { padding: .32rem .34rem; }
  .metric-icon { display: none; }
  .workspace-footage, .workspace-rail { padding: .5rem; }
  .footage-head > span:last-child { font-size: .75rem; }
  .modal-layer { padding: .5rem; }
  .modal-card { padding: 1rem; }
}
</style>
