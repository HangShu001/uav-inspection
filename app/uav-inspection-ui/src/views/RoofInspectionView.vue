<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { FilePlus2, Maximize, Minimize, ScanLine, Upload } from 'lucide-vue-next'
import DetectionVideoFrame from '../components/common/DetectionVideoFrame.vue'
import FlightTrace from '../components/common/FlightTrace.vue'
import InfrastructureWorkspace from '../components/common/InfrastructureWorkspace.vue'
import RoofDetectionOverlay from '../components/roof/RoofDetectionOverlay.vue'
import RoofKindBar from '../components/roof/RoofKindBar.vue'
import { roofKindColor, roofKindLabel, type RoofBox } from '../utils/roofKinds'
import { findTelemetry, parseSrt, type TelemetryFrame } from '../utils/srtParser'
import { webPath } from '../utils/webroot'

type Review = 'pending' | 'confirmed' | 'rejected'
interface Task {
  id: string; name: string; status: string; progress: number; defect_count: number
  video_url: string; srt_url: string; report_url: string; created_at: string; error: string
}
type BoundingBox = [number, number, number, number]
type DetectionBox = RoofBox
interface Defect {
  id: string; class_name: string; confidence?: number; video_time_ms?: number
  review_status?: Review; screenshot_path?: string; bbox?: BoundingBox
}
interface DetectionFrame { video_time_ms: number; boxes: DetectionBox[] }
interface DetectionPlayback { sample_interval_ms: number; frames: DetectionFrame[] }
interface LegacyPoint { video_time_ms: number; latitude?: number; longitude?: number; relative_altitude?: number; rel_alt?: number; altitude?: number }

const api = '/api/v1/roof'
const statuses: Record<string, string> = { uploaded: '待检测', running: '检测中', completed: '已检测', failed: '检测中断' }
const reviewLabels: Record<Review, string> = { pending: '待复核', confirmed: '已确认', rejected: '误报' }
const tasks = ref<Task[]>([])
const task = ref<Task | null>(null)
const defects = ref<Defect[]>([])
const playback = ref<DetectionPlayback | null>(null)
const frames = ref<TelemetryFrame[]>([])
const legacy = ref<LegacyPoint[]>([])
const reviewFilter = ref<Review | 'all'>('all')
const activeDefectId = ref('')
const brokenImages = ref<string[]>([])
const model = ref({ ready: false, name: '', message: '请添加屋顶巡检模型。' })
const assetDialog = ref<HTMLDialogElement>()
const taskDialog = ref<HTMLDialogElement>()
const video = ref<HTMLVideoElement>()
const videoStage = ref<HTMLElement>()
const fullscreenAvailable = document.fullscreenEnabled
const videoFullscreen = ref(false)
const videoTime = ref(0)
const videoDuration = ref(0)
const playing = ref(false)
const scanBusy = ref(false)
const autoDetect = ref(true)
const preview = ref<{ time: number; boxes: DetectionBox[] } | null>(null)
const loadingTasks = ref(true)
let previewRevision = 0
let scanTimer: number | undefined
let scanAbort: AbortController | undefined
const box = ref({ left: 0, top: 0, width: 0, height: 0 })
const confidence = ref(0.3)
const name = ref('')
const videoFile = ref<File>()
const srtFile = ref<File>()
const modelFile = ref<File>()
const busy = ref('')
const errorMessage = ref('')
const dialogError = ref('')
const note = ref('')
let selection = 0
let poll: ReturnType<typeof setTimeout> | undefined
let resizeObserver: ResizeObserver | undefined

const visibleDefects = computed(() => reviewFilter.value === 'all' ? defects.value : defects.value.filter(item => (item.review_status || 'pending') === reviewFilter.value))
const counts = computed(() => ({
  pending: defects.value.filter(item => !item.review_status || item.review_status === 'pending').length,
  confirmed: defects.value.filter(item => item.review_status === 'confirmed').length,
  rejected: defects.value.filter(item => item.review_status === 'rejected').length,
}))
const flightFrames = computed((): TelemetryFrame[] => {
  if (frames.value.length) return frames.value
  const points = legacy.value.filter(point => Number.isFinite(point.video_time_ms))
    .sort((a, b) => a.video_time_ms - b.video_time_ms)
  return points.map((point, index) => {
    const time = point.video_time_ms / 1000
    const altitude = point.relative_altitude ?? point.rel_alt
    return {
      frameCnt: index, time, endTime: Math.min(time + 2, (points[index + 1]?.video_time_ms ?? (time + 2) * 1000) / 1000),
      datetime: '', latitude: point.latitude ?? 0, longitude: point.longitude ?? 0,
      relAlt: altitude ?? 0, absAlt: point.altitude ?? 0,
      gpsAvailable: Number.isFinite(point.latitude) && Number.isFinite(point.longitude),
      altitudeAvailable: Number.isFinite(altitude),
      gbYaw: 0, gbPitch: 0, gbRoll: 0, iso: 0, shutter: '', fnum: 0, focalLen: 0,
    }
  })
})
const telemetry = computed(() => {
  const point = findTelemetry(flightFrames.value, videoTime.value)
  return point && videoTime.value >= point.time && videoTime.value <= point.endTime ? point : null
})
const hasFlightData = computed(() => flightFrames.value.some(point => point.gpsAvailable || point.altitudeAvailable))
const liveEnabled = computed(() => !!task.value?.video_url && videoDuration.value > 0 && model.value.ready
  && task.value?.status !== 'running' && busy.value !== 'analysis')
const canPreview = computed(() => liveEnabled.value)
function validBbox(bounds: unknown): bounds is BoundingBox {
  return Array.isArray(bounds) && bounds.length === 4
    && bounds.every(value => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1)
    && bounds[2] > bounds[0] && bounds[3] > bounds[1]
}
function hasBox(item: Defect): item is Defect & DetectionBox {
  return validBbox(item.bbox)
}

function boxesAtTime({ frames, sample_interval_ms }: DetectionPlayback, timeMs: number): DetectionBox[] {
  let low = 0
  let high = frames.length
  while (low < high) {
    const middle = Math.floor((low + high) / 2)
    if (frames[middle].video_time_ms <= timeMs) low = middle + 1
    else high = middle
  }
  const frame = frames[low - 1]
  return frame && timeMs - frame.video_time_ms <= Math.ceil(sample_interval_ms) ? frame.boxes : []
}

// 记录口径：整段检测写库的逐帧框，暂停或未开实时检测时用来回看。
const playbackBoxes = computed((): DetectionBox[] => {
  const timeMs = Math.round(videoTime.value * 1000)
  if (playback.value) {
    const recorded = boxesAtTime(playback.value, timeMs)
    if (recorded.length || !activeDefectId.value) return recorded
    // A reviewed defect may refer to evidence from an earlier analysis.
    const selected = defects.value.find(item => item.id === activeDefectId.value)
    if (selected && hasBox(selected) && typeof selected.video_time_ms === 'number'
      && Math.abs(selected.video_time_ms - timeMs) <= 150) return [selected]
    return []
  }

  // Older tasks saved only the frames attached to defect evidence.
  return defects.value.filter(hasBox).filter(item =>
    typeof item.video_time_ms === 'number' && Math.abs(item.video_time_ms - timeMs) <= 500
  )
})

// 实时预览优先（1 秒内有效），过期后退回整段检测的逐帧记录。
const overlayBoxes = computed((): DetectionBox[] => {
  if (preview.value && Math.abs(videoTime.value - preview.value.time) <= 1) return preview.value.boxes
  return playbackBoxes.value
})

// 播放中的实时累加：同一处缺陷在连续帧里会被反复检出，必须靠跨帧 ID 去重，
// 否则每 100 ms 累加一次，几秒钟就能把 3 处刷成几十处。
// 稳定 ID 由这里的跟踪器分配（后端 detect-frame 是无状态逐帧推理，不产 ID）：
//  - 新目标 -> 新 ID（T1、T2…）并计数 +1；后续帧匹配到同一 ID -> 复用，不计数；
//  - 匹配用归一化坐标（0~1），镜头移动/画面缩放仍能对上同一处；
//  - TTL 按视频时间，不按抽帧数，也不按墙钟：暂停/后台节流都不会误清。
// 短片（如 30 秒）里一处缺陷离开画面又回来，仍算同一处；长片用固定窗口避免远处误并。
const LIVE_TRACK_TTL_SHORT = 30
const LIVE_TRACK_TTL_LONG = 12
const liveTtlSec = computed(() => (videoDuration.value > 0 && videoDuration.value <= 60)
  ? LIVE_TRACK_TTL_SHORT : LIVE_TRACK_TTL_LONG)
type LiveTrack = {
  id: string; name: string; nx: number; ny: number; nw: number; nh: number
  bbox: BoundingBox; firstVideoSec: number; lastVideoSec: number
}
const liveCounts = ref<Record<string, number>>({})
const liveTracks = ref<LiveTrack[]>([])
let nextTrackId = 1

function resetLiveCounts() {
  liveTracks.value = []
  nextTrackId = 1
  liveCounts.value = {}
}

// 九宫格分区：与外墙巡检同口径，用于说明「第几块」。
const ZONE_ROWS = ['上部', '中部', '下部']
const ZONE_COLS = ['左侧', '中央', '右侧']
function zoneOf(track: LiveTrack): string {
  return ZONE_ROWS[Math.min(2, Math.floor(track.ny * 3))] + ZONE_COLS[Math.min(2, Math.floor(track.nx * 3))]
}
// 最近检出的 3 个实时目标，按首次检出的视频时间倒序。
const recentLiveTargets = computed(() => [...liveTracks.value]
  .sort((a, b) => b.firstVideoSec - a.firstVideoSec)
  .slice(0, 3)
  .map(track => ({ ...track, zone: zoneOf(track) })))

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

function accumulateLive(boxes: DetectionBox[], at: number) {
  // 视频时间为准：暂停时 currentTime 不动，track 不会因墙钟流逝被误删。
  const ttl = liveTtlSec.value
  liveTracks.value = liveTracks.value.filter(track => at - track.lastVideoSec <= ttl)
  const used = new Set<number>()
  const detections = boxes.filter(det => validBbox(det.bbox))
  for (const det of [...detections].sort((a, b) => (b.confidence ?? 0) - (a.confidence ?? 0))) {
    const [x1, y1, x2, y2] = det.bbox
    const nx = (x1 + x2) / 2
    const ny = (y1 + y2) / 2
    const nw = x2 - x1
    const nh = y2 - y1
    let bestIndex = -1
    let bestScore = -Infinity
    liveTracks.value.forEach((track, index) => {
      if (track.name !== det.class_name || used.has(index)) return
      const iou = boxIou(det.bbox, track.bbox)
      // 归一化中心距：与分辨率、缩放无关；sizeRef 用归一化框尺寸。
      const dist = Math.hypot(nx - track.nx, ny - track.ny)
      const sizeRef = Math.max(0.03, nw, nh, track.nw, track.nh)
      if (iou < 0.10 && dist > sizeRef * 0.9) return
      const score = iou * 3 - dist / sizeRef - (at - track.lastVideoSec) * 0.01
      if (score > bestScore) { bestScore = score; bestIndex = index }
    })
    if (bestIndex >= 0) {
      used.add(bestIndex)
      const track = liveTracks.value[bestIndex]
      track.nx = nx; track.ny = ny; track.nw = nw; track.nh = nh
      track.bbox = det.bbox; track.lastVideoSec = at
      det.trackId = track.id                       // 回灌给画框，同 ID 显示同一编号
    } else {
      const id = 'T' + nextTrackId++
      liveTracks.value.push({ id, name: det.class_name, nx, ny, nw, nh, bbox: det.bbox, firstVideoSec: at, lastVideoSec: at })
      det.trackId = id
      liveCounts.value = { ...liveCounts.value, [det.class_name]: (liveCounts.value[det.class_name] || 0) + 1 }
    }
  }
}

const liveTotal = computed(() => Object.values(liveCounts.value).reduce((sum, value) => sum + value, 0))
// 记录口径按整段检测写库的缺陷记录统计，排除已标为误报的记录，与下方缺陷列表口径一致。
const recordCounts = computed(() => {
  const counts: Record<string, number> = {}
  for (const defect of defects.value) {
    if (defect.review_status === 'rejected') continue
    counts[defect.class_name] = (counts[defect.class_name] || 0) + 1
  }
  return counts
})
const recordTotal = computed(() => Object.values(recordCounts.value).reduce((sum, value) => sum + value, 0))
// 两种口径并列展示，由用户显式切换，避免「这个数到底是实时还是记录」的误读。
// 默认看记录（打开任务就有意义），一旦开始播放并检出了新目标，自动切到实时。
const barMode = ref<'live' | 'record'>('record')
watch(liveTotal, (total, previous) => {
  if (total > 0 && previous === 0) barMode.value = 'live'
})
const barCounts = computed(() => barMode.value === 'live' ? liveCounts.value : recordCounts.value)
const barHint = computed(() => {
  if (task.value?.status === 'running') return '整段检测进行中'
  return barMode.value === 'live' ? '本次播放累计' : '整段检测结果'
})

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(webPath(api + path), { credentials: 'same-origin', ...options })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : '操作未完成，请稍后重试。')
  }
  return response.json()
}
function errorText(error: unknown) {
  return error instanceof Error ? error.message : '连接失败，请稍后重试。'
}
function formatVideoTime(milliseconds = 0) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000))
  return [Math.floor(seconds / 60), seconds % 60].map(value => String(value).padStart(2, '0')).join(':')
}
function displayNumber(value: number | undefined, places: number, units = '') {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(places) + units : '—'
}
function fileValue(event: Event) {
  return (event.target as HTMLInputElement).files?.[0]
}
function evidenceUrl(item: Defect) {
  const path = item.screenshot_path
  if (!path || brokenImages.value.includes(item.id)) return ''
  return webPath(path.startsWith('/') || /^https?:\/\//i.test(path) ? path : api + '/reports/' + task.value?.id + '/' + path)
}

async function loadTasks() {
  tasks.value = (await request<{ tasks: Task[] }>('/tasks')).tasks
}
async function refreshTask(id: string, token: number) {
  if (token !== selection) return
  if (poll) clearTimeout(poll)
  try {
    const path = '/tasks/' + encodeURIComponent(id)
    const details = await request<Task>(path)
    if (token !== selection) return
    const results = await request<{ defects: Defect[]; playback?: DetectionPlayback | null }>(path + '/defects')
    if (token !== selection) return
    const wasRunning = task.value?.status === 'running'
    task.value = details
    defects.value = results.defects
    playback.value = results.playback ?? null
    const index = tasks.value.findIndex(item => item.id === id)
    if (index >= 0) tasks.value[index] = details
    if (details.status === 'running') poll = setTimeout(() => void refreshTask(id, token), 1100)
    if (wasRunning && details.status === 'completed') note.value = '检测完成，点击右侧缺陷可回看。'
  } catch (error) {
    if (token !== selection) return
    errorMessage.value = errorText(error)
    if (task.value?.status === 'running') poll = setTimeout(() => void refreshTask(id, token), 3000)
  }
}
async function chooseTask(id: string) {
  const token = ++selection
  video.value?.pause()
  task.value = tasks.value.find(item => item.id === id) || null
  playing.value = false
  videoTime.value = 0
  videoDuration.value = 0
  clearPreview()
  resetLiveCounts()
  barMode.value = 'record'
  frames.value = []
  legacy.value = []
  defects.value = []
  playback.value = null
  box.value = { left: 0, top: 0, width: 0, height: 0 }
  brokenImages.value = []
  activeDefectId.value = ''
  note.value = ''
  errorMessage.value = ''
  reviewFilter.value = 'all'
  const taskData = refreshTask(id, token)
  try {
    const url = task.value?.srt_url
    if (url) {
      const response = await fetch(webPath(url))
      if (!response.ok) throw new Error('无法读取定位字幕。')
      const parsed = parseSrt(await response.text())
      if (token === selection) {
        frames.value = parsed
        if (!parsed.some(point => point.gpsAvailable || point.altitudeAvailable)) note.value = '字幕中没有可用的无人机定位或高度。'
      }
    } else {
      const data = await request<{ telemetry: LegacyPoint[] }>('/tasks/' + encodeURIComponent(id) + '/telemetry')
      if (token === selection) legacy.value = data.telemetry
    }
  } catch (error) {
    if (token === selection) errorMessage.value = errorText(error)
  }
  await taskData
}
function updateVideoBox() {
  const element = video.value
  if (!element?.videoWidth) return
  const width = element.clientWidth
  const height = element.clientHeight
  const scale = Math.min(width / element.videoWidth, height / element.videoHeight)
  const fittedWidth = element.videoWidth * scale
  const fittedHeight = element.videoHeight * scale
  box.value = { left: (width - fittedWidth) / 2, top: (height - fittedHeight) / 2, width: fittedWidth, height: fittedHeight }
}
async function toggleVideoFullscreen() {
  const stage = videoStage.value
  if (!stage) return
  try {
    if (videoFullscreen.value) await document.exitFullscreen()
    else await stage.requestFullscreen()
  } catch {
    errorMessage.value = '无法切换全屏，请检查浏览器设置。'
  }
}
function updateFullscreen() {
  videoFullscreen.value = document.fullscreenElement === videoStage.value
}

function syncTime() {
  videoTime.value = video.value?.currentTime || 0
}
function loadVideoMetadata() {
  const duration = video.value?.duration
  videoDuration.value = duration && Number.isFinite(duration) ? duration : 0
  updateVideoBox()
}
async function togglePlay() {
  const element = video.value
  if (!element) return
  if (!element.paused) { element.pause(); return }
  try { await element.play() }
  catch { if (element === video.value) errorMessage.value = '无法播放录像，请重试。' }
}
function seek(seconds: number) {
  if (!video.value || !videoDuration.value) return
  clearPreview()
  video.value.currentTime = Math.min(videoDuration.value, Math.max(0, seconds))
  syncTime()
}
function replay() {
  activeDefectId.value = ''
  seek(0)
  if (video.value?.paused) void togglePlay()
}
function seekFromControl(seconds: number) {
  activeDefectId.value = ''
  seek(seconds)
}
function jump(item: Defect) {
  const time = item.video_time_ms
  if (!video.value || typeof time !== 'number' || !Number.isFinite(time)) return
  video.value.pause()
  activeDefectId.value = item.id
  seek(time / 1000)
}
function clearPreview() {
  ++previewRevision
  scanAbort?.abort()
  scanAbort = undefined
  preview.value = null
}
function updateTime() {
  syncTime()
}
function onSeeked() {
  syncTime()
  // 拖回开头视为重播：实时累计清零，否则同一段视频看两遍数字会翻倍
  if (videoTime.value < 1) resetLiveCounts()
  if (playing.value) void scanFrame()
}
// 实时抽帧检测：对齐外墙巡检——播放中每 100 ms 触发一次（上一帧没回来就跳过），
// 跨帧去重累计在 accumulateLive 里完成。
// 整段检测进行中后端会拒绝预览推理（409），此时暂停抽帧，改由整段检测的逐帧结果画框。
async function scanFrame(manual = false) {
  const element = video.value
  if (scanBusy.value || !element || !element.videoWidth || element.readyState < 2 || element.seeking) return
  if (!liveEnabled.value) return
  if (!manual && (!autoDetect.value || element.paused)) return
  const revision = previewRevision
  const time = element.currentTime
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), 2500)
  scanAbort = controller
  scanBusy.value = true
  try {
    const scale = Math.min(1, 640 / Math.max(element.videoWidth, element.videoHeight))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(element.videoWidth * scale))
    canvas.height = Math.max(1, Math.round(element.videoHeight * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('无法读取当前画面。')
    context.drawImage(element, 0, 0, canvas.width, canvas.height)
    const image = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', .8))
    if (!image) throw new Error('无法读取当前画面。')
    if (revision !== previewRevision) return
    const body = new FormData()
    body.set('image', image, 'frame.jpg')
    body.set('confidence', String(confidence.value))
    const data = await request<{ boxes: DetectionBox[] }>('/detect-frame', { method: 'POST', body, signal: controller.signal })
    if (revision === previewRevision && element === video.value && Math.abs(element.currentTime - time) <= 1) {
      preview.value = { time, boxes: data.boxes }
      accumulateLive(preview.value.boxes, time)
      if (manual) {
        errorMessage.value = ''
        note.value = data.boxes.length ? '已识别当前画面。' : '当前画面未发现缺陷。'
      }
    }
  } catch (error) {
    if (revision !== previewRevision) return
    if (manual) {
      preview.value = null
      errorMessage.value = error instanceof DOMException && error.name === 'AbortError'
        ? '识别超时，请稍后重试。' : errorText(error)
    }
  } finally {
    window.clearTimeout(timer)
    if (scanAbort === controller) scanAbort = undefined
    scanBusy.value = false
  }
}
watch([confidence, () => task.value?.id, () => model.value.name], () => {
  clearPreview()
  resetLiveCounts()
  barMode.value = 'record'
})
function failVideo() {
  playing.value = false
  videoDuration.value = 0
  clearPreview()
  errorMessage.value = '无法播放此录像，请重新上传视频。'
}
function openDialog(dialog: HTMLDialogElement | undefined) {
  dialogError.value = ''
  dialog?.showModal()
}
function resetTaskForm() {
  taskDialog.value?.querySelector('form')?.reset()
  videoFile.value = undefined
  srtFile.value = undefined
  name.value = ''
}
function resetModelForm() {
  assetDialog.value?.querySelector('form')?.reset()
  modelFile.value = undefined
}
async function uploadTask() {
  if (!videoFile.value || busy.value) return
  busy.value = 'task'
  dialogError.value = ''
  try {
    const data = new FormData()
    data.set('task_name', name.value)
    data.set('video', videoFile.value)
    if (srtFile.value) data.set('srt', srtFile.value)
    const { task_id } = await request<{ task_id: string }>('/tasks/upload', { method: 'POST', body: data })
    taskDialog.value?.close()
    name.value = ''
    videoFile.value = undefined
    srtFile.value = undefined
    await loadTasks()
    await chooseTask(task_id)
  } catch (error) {
    if (taskDialog.value?.open) dialogError.value = errorText(error)
    else errorMessage.value = errorText(error)
  } finally { busy.value = '' }
}
async function uploadModel() {
  if (!modelFile.value || busy.value) return
  busy.value = 'model'
  dialogError.value = ''
  try {
    const body = new FormData()
    body.set('file', modelFile.value)
    model.value = await request<typeof model.value>('/model', { method: 'POST', body })
    assetDialog.value?.close()
    modelFile.value = undefined
    note.value = model.value.message
  } catch (error) { dialogError.value = errorText(error) }
  finally { busy.value = '' }
}
async function startAnalysis() {
  if (!task.value || busy.value) return
  const { id, defect_count } = task.value
  if (defect_count && !window.confirm('重新检测会更新未复核的自动识别结果。继续吗？')) return
  const token = selection
  busy.value = 'analysis'
  clearPreview()
  resetLiveCounts()
  barMode.value = 'record'
  errorMessage.value = ''
  note.value = ''
  try {
    await request('/tasks/' + encodeURIComponent(id) + '/analysis', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confidence: confidence.value }),
    })
    if (token === selection) await refreshTask(id, token)
  } catch (error) { if (token === selection) errorMessage.value = errorText(error) }
  finally { busy.value = '' }
}
async function review(item: Defect, value: Review) {
  if (!task.value || busy.value) return
  const token = selection
  busy.value = 'review'
  errorMessage.value = ''
  try {
    await request('/tasks/' + encodeURIComponent(task.value.id) + '/defects/' + encodeURIComponent(item.id) + '/review', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ review_status: value }),
    })
    if (token === selection) item.review_status = value
  } catch (error) { if (token === selection) errorMessage.value = errorText(error) }
  finally { busy.value = '' }
}
onMounted(async () => {
  await nextTick()
  resizeObserver = new ResizeObserver(updateVideoBox)
  if (videoStage.value) resizeObserver.observe(videoStage.value)
  document.addEventListener('fullscreenchange', updateFullscreen)
  scanTimer = window.setInterval(() => { void scanFrame() }, 100)
  const results = await Promise.allSettled([loadTasks(), request<typeof model.value>('/model')])
  loadingTasks.value = false
  if (results[1].status === 'fulfilled') model.value = results[1].value
  else errorMessage.value = errorText(results[1].reason)
  if (results[0].status === 'rejected') errorMessage.value = errorText(results[0].reason)
  else if (tasks.value[0]) await chooseTask(tasks.value[0].id)
})
onUnmounted(() => {
  ++selection
  if (scanTimer) clearInterval(scanTimer)
  clearPreview()
  if (poll) clearTimeout(poll)
  resizeObserver?.disconnect()
  document.removeEventListener('fullscreenchange', updateFullscreen)
})
</script>

<template>
  <InfrastructureWorkspace kind="roof" title="屋顶巡检" :task="task?.name" :status="task ? (statuses[task.status] || '待检测') : '待上传'">
    <template #actions>
      <RouterLink class="infra-button" :to="{ path: '/assets', query: { category: 'roof-model' } }">模型与素材</RouterLink>
      <button class="infra-button" @click="openDialog(assetDialog)"><Upload :size="16" /> 上传模型</button>
      <button class="infra-button infra-button--primary" @click="openDialog(taskDialog)"><FilePlus2 :size="16" /> 上传巡检任务</button>
    </template>

    <div ref="videoStage" class="infra-video roof-video-stage">
      <DetectionVideoFrame label="巡检录像"
        :status="task?.status === 'running' ? '整段检测中' : playing ? (scanBusy ? '实时检测中' : '播放中') : '已暂停'"
        :playing="playing" :disabled="!videoDuration" :current-time="videoTime" :duration="videoDuration" :empty="!task?.video_url"
        :empty-text="loadingTasks ? '正在加载任务…' : '上传巡检录像，或从右上角打开历史任务。'"
        @toggle="togglePlay" @replay="replay" @seek="seekFromControl">
        <video v-if="task?.video_url" :key="task.id" ref="video" :src="webPath(task.video_url)"
          muted playsinline preload="auto" aria-label="屋顶巡检录像" @loadedmetadata="loadVideoMetadata" @resize="updateVideoBox"
          @play="playing = true; activeDefectId = ''; updateTime(); void scanFrame()" @pause="playing = false" @ended="playing = false"
          @timeupdate="updateTime" @seeking="clearPreview(); syncTime()" @seeked="onSeeked" @error="failVideo" />
      </DetectionVideoFrame>
      <button v-if="task?.video_url && fullscreenAvailable" type="button" class="roof-fullscreen"
        :aria-label="videoFullscreen ? '退出全屏' : '全屏播放'" :title="videoFullscreen ? '退出全屏' : '全屏播放'"
        @click="toggleVideoFullscreen">
        <component :is="videoFullscreen ? Minimize : Maximize" :size="18" />
      </button>
      <div v-if="box.width" class="roof-video-overlay" aria-hidden="true"
        :style="{ left: box.left + 'px', top: box.top + 'px', width: box.width + 'px', height: box.height + 'px' }">
        <RoofDetectionOverlay :boxes="overlayBoxes" :width="box.width" :height="box.height" />
      </div>
    </div>
    <section class="infra-panel roof-tools" aria-label="视频检测">
      <div><strong>{{ model.ready ? '模型已就绪' : model.message }}</strong><small v-if="model.ready">{{ model.name }}</small></div>
      <label class="roof-threshold">识别阈值 {{ Math.round(confidence * 100) }}%
        <input v-model.number="confidence" type="range" min="0.05" max="0.95" step="0.05"
          :disabled="task?.status === 'running'" aria-label="识别阈值" />
      </label>
      <button class="infra-button" :disabled="!canPreview" @click="scanFrame(true)">识别当前画面</button>
      <label><input v-model="autoDetect" type="checkbox" @change="clearPreview" /> 播放时实时检测</label>
      <button class="infra-button infra-button--primary" :disabled="!task?.video_url || !model.ready || !!busy || task.status === 'running'" @click="startAnalysis"><ScanLine :size="16" />{{ task?.status === 'completed' ? '重新检测整段' : '整段检测' }}</button>
      <p v-if="preview" class="roof-feedback infra-muted">
        本帧疑似 {{ preview.boxes.length }} 处<template v-if="preview.boxes.length">（<span v-for="item in preview.boxes" :key="item.trackId || item.class_name" :style="{ color: roofKindColor(item.class_name) }">{{ item.trackId ? item.trackId + ' ' : '' }}{{ roofKindLabel(item.class_name) }}{{ item.confidence !== undefined ? ' ' + Math.round(item.confidence * 100) + '%' : '' }}</span>）</template>
      </p>
      <p v-if="task?.status === 'running'" class="roof-feedback" role="status"><progress :value="task.progress" max="100" /> 检测进度 {{ task.progress }}%</p>
      <p v-if="errorMessage || task?.error" class="roof-feedback infra-warning" role="alert">{{ errorMessage || task?.error }}</p>
      <p v-else-if="note" class="roof-feedback infra-message" role="status">{{ note }}</p>
    </section>

    <template #results>
      <div class="roof-results">
        <section aria-labelledby="roof-flight-title">
          <h2 id="roof-flight-title">飞行数据</h2>
          <p v-if="!hasFlightData" class="infra-empty">{{ task ? '这个任务没有可用的飞行定位或高度数据。' : '打开带飞行字幕的任务后可查看。' }}</p>
          <template v-else>
            <section class="infra-telemetry" aria-label="拍摄位置">
              <span>纬度<strong>{{ displayNumber(telemetry?.gpsAvailable ? telemetry.latitude : undefined, 6) }}</strong></span>
              <span>经度<strong>{{ displayNumber(telemetry?.gpsAvailable ? telemetry.longitude : undefined, 6) }}</strong></span>
              <span>相对起飞点高度<strong>{{ displayNumber(telemetry?.altitudeAvailable ? telemetry.relAlt : undefined, 1, ' m') }}</strong></span>
            </section>
            <FlightTrace :frames="flightFrames" :current="telemetry" :time="videoTime" @seek="video?.pause(); seekFromControl($event)" />
          </template>
        </section>
        <section class="roof-records" aria-labelledby="roof-records-title">
          <h2 id="roof-records-title">屋面缺陷</h2>
          <RoofKindBar :counts="barCounts" title="缺陷类别分布" :hint="barHint">
            <template #tools>
              <div class="roof-kind-toggle" role="group" aria-label="统计口径">
                <button type="button" :class="{ active: barMode === 'live' }" :disabled="liveTotal === 0"
                  :title="liveTotal === 0 ? '播放视频后开始累计' : '本次播放累计'"
                  @click="barMode = 'live'">实时 {{ liveTotal }}</button>
                <button type="button" :class="{ active: barMode === 'record' }" title="整段检测结果"
                  @click="barMode = 'record'">记录 {{ recordTotal }}</button>
              </div>
              <button v-if="barMode === 'live' && liveTotal > 0" type="button" class="roof-kind-reset"
                title="清零后重新累计" @click="resetLiveCounts">重置</button>
            </template>
          </RoofKindBar>
          <p v-if="barMode === 'live' && recentLiveTargets.length" class="roof-live-targets infra-muted">
            本次播放最近检出
            <span v-for="item in recentLiveTargets" :key="item.id">
              <i :style="{ background: roofKindColor(item.name) }" aria-hidden="true" />{{ item.id }} {{ roofKindLabel(item.name) }} · {{ formatVideoTime(item.firstVideoSec * 1000) }} · {{ item.zone }}
            </span>
          </p>
          <div class="infra-metrics">
            <div><strong>{{ counts.pending }}</strong>待复核</div>
            <div><strong>{{ counts.confirmed }}</strong>已确认</div>
            <div><strong>{{ counts.rejected }}</strong>误报</div>
          </div>
          <label class="roof-filter">按状态筛选
            <select v-model="reviewFilter" class="infra-input"><option value="all">全部缺陷</option><option v-for="(label, key) in reviewLabels" :key="key" :value="key">{{ label }}</option></select>
          </label>
          <div v-if="visibleDefects.length" class="infra-list" aria-label="缺陷记录">
            <article v-for="item in visibleDefects" :key="item.id" class="infra-row roof-defect">
              <img v-if="evidenceUrl(item)" :src="evidenceUrl(item)" alt="缺陷所在画面" loading="lazy" @error="brokenImages.push(item.id)" />
              <div>
                <h3>{{ item.class_name }}</h3>
                <p class="infra-muted">{{ reviewLabels[item.review_status || 'pending'] }}<span v-if="typeof item.confidence === 'number'"> · 识别把握 {{ Math.round(item.confidence * 100) }}%</span></p>
                <div class="roof-defect-actions">
                  <button class="infra-button" :disabled="!task?.video_url || typeof item.video_time_ms !== 'number'" @click="jump(item)">回看 {{ formatVideoTime(item.video_time_ms) }}</button>
                  <button v-if="item.review_status !== 'confirmed'" class="infra-button" :disabled="!!busy || task?.status === 'running'" @click="review(item, 'confirmed')">确认</button>
                  <button v-if="item.review_status !== 'rejected'" class="infra-button" :disabled="!!busy || task?.status === 'running'" @click="review(item, 'rejected')">标为误报</button>
                </div>
              </div>
            </article>
          </div>
          <p v-else class="infra-empty">{{ task?.status === 'running' ? '正在读取画面，发现疑似缺陷后将在这里显示。' : task?.status === 'completed' ? '当前筛选下没有缺陷记录。' : '选择任务并开始检测后，疑似缺陷会显示在这里。' }}</p>
        </section>
      </div>
    </template>

    <template #history="{ close }">
      <div v-if="tasks.length" class="infra-list">
        <article v-for="item in tasks" :key="item.id" class="infra-row">
          <div><h3>{{ item.name }}</h3><p class="infra-muted">{{ statuses[item.status] || '待检测' }} · {{ item.defect_count }} 条记录<span v-if="item.created_at"> · {{ item.created_at }}</span></p></div>
          <div class="infra-actions roof-defect-actions">
            <a v-if="item.report_url" class="infra-button" :href="webPath(item.report_url)" target="_blank" rel="noopener">查看原报告</a>
            <button class="infra-button" :disabled="task?.id === item.id" @click="close(); chooseTask(item.id)">{{ task?.id === item.id ? '当前任务' : '打开任务' }}</button>
          </div>
        </article>
      </div>
      <p v-else class="infra-empty">还没有屋顶巡检任务。</p>
    </template>

    <template #dialogs>
      <dialog ref="taskDialog" class="infra-dialog" @close="resetTaskForm" @cancel="busy && $event.preventDefault()">
        <h2>上传屋顶巡检任务</h2>
        <form class="infra-form" @submit.prevent="uploadTask">
          <label>任务名称 <input v-model.trim="name" class="infra-input" placeholder="例如：3 号楼屋顶复查" maxlength="100" /></label>
          <label>巡检视频 <input class="infra-input" type="file" accept=".mp4,.mov,.avi,.mkv,.webm" required @change="videoFile = fileValue($event)" /></label>
          <label>飞行字幕 SRT（可选） <input class="infra-input" type="file" accept=".srt" @change="srtFile = fileValue($event)" /></label>
          <p class="infra-muted">请选用这段录像对应的 SRT，播放时会同步显示坐标和高度。</p>
          <p v-if="dialogError" class="infra-warning" role="alert">{{ dialogError }}</p>
          <footer><button type="button" class="infra-button" :disabled="!!busy" @click="taskDialog?.close()">取消</button><button type="submit" class="infra-button infra-button--primary" :disabled="!videoFile || !!busy">{{ busy === 'task' ? '正在上传' : '上传任务' }}</button></footer>
        </form>
      </dialog>
      <dialog ref="assetDialog" class="infra-dialog" @close="resetModelForm" @cancel="busy && $event.preventDefault()">
        <h2>上传屋顶巡检模型</h2>
        <form class="infra-form" @submit.prevent="uploadModel">
          <p class="infra-muted">请选择训练好的屋顶 YOLO 模型，支持 PT 和 ONNX。</p>
          <details class="infra-muted"><summary>ONNX 导出要求</summary>使用 YOLO 目标检测模型，图像大小 640，导出时关闭内置 NMS 和端到端输出。类别名称随模型读取。</details>
          <label>模型文件 <input class="infra-input" type="file" accept=".onnx,.pt" required @change="modelFile = fileValue($event)" /></label>
          <p v-if="dialogError" class="infra-warning" role="alert">{{ dialogError }}</p>
          <footer><button type="button" class="infra-button" :disabled="!!busy" @click="assetDialog?.close()">取消</button><button type="submit" class="infra-button infra-button--primary" :disabled="!modelFile || !!busy">{{ busy === 'model' ? '正在校验' : '上传模型' }}</button></footer>
        </form>
      </dialog>
    </template>
  </InfrastructureWorkspace>
</template>

<style scoped>
.roof-tools { display: flex; align-items: center; gap: 8px 14px; flex-wrap: wrap; }
.roof-tools > div { margin-right: auto; display: grid; gap: 2px; }
.roof-tools small { color: var(--muted); }
.roof-tools label, .roof-filter { display: flex; align-items: center; gap: 7px; white-space: nowrap; }
.roof-tools select { width: auto; }
.roof-feedback { flex-basis: 100%; }
.roof-feedback span { display: inline-block; margin-inline-start: 10px; }
.roof-results, .roof-records { display: grid; align-content: start; gap: 10px; }
.roof-records { border-top: 1px solid var(--border); padding-top: 12px; }
.roof-records h2 { margin: 0; }
.roof-video-stage :deep(.inspection-video-frame) { width: 100%; height: 100%; min-height: 0; border: 0; border-radius: 0; }
.roof-results :deep(.flight-map) { flex: none; height: 168px; }
.roof-video-stage :deep(.inspection-video-frame__status) { margin-right: 44px; }
.roof-feedback progress { vertical-align: middle; width: min(230px, 50%); accent-color: var(--accent); }
.roof-defect { align-items: start; justify-content: start; }
.roof-defect img { flex-shrink: 0; width: 66px; height: 53px; object-fit: cover; border-radius: 4px; }
.roof-defect > div { min-width: 0; }
.roof-defect-actions { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 3px; }
.roof-defect-actions .infra-button { min-height: 30px; padding: 3px 6px; font-size: 13px; }
.infra-workspace .roof-video-stage:fullscreen { width: 100%; height: 100%; border-radius: 0; }
.roof-fullscreen {
  position: absolute;
  z-index: 6;
  top: 10px;
  right: 10px;
  width: 36px;
  height: 36px;
  display: grid;
  place-items: center;
  border-radius: 6px;
  background: #182321e6;
  color: #fff;
  cursor: pointer;
}
.roof-video-overlay { position: absolute; z-index: 1; pointer-events: none; }
.roof-threshold { flex-direction: column; align-items: flex-start; gap: 2px; }
.roof-threshold input[type='range'] { width: 150px; accent-color: var(--accent); }
.roof-kind-toggle { display: inline-flex; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; }
.roof-kind-toggle button { border: 0; background: #fff; color: var(--muted); font: inherit; font-size: 12px; padding: 3px 8px; cursor: pointer; }
.roof-kind-toggle button + button { border-left: 1px solid var(--border); }
.roof-kind-toggle button.active { background: var(--accent-bg); color: var(--accent); font-weight: 700; }
.roof-kind-toggle button:disabled { opacity: .5; cursor: default; }
.roof-kind-reset { border: 1px solid var(--border); border-radius: 6px; background: #fff; color: var(--muted); font: inherit; font-size: 12px; padding: 3px 8px; cursor: pointer; }
.roof-kind-reset:hover { border-color: var(--accent); color: var(--accent); }
.roof-live-targets { margin: 0; font-size: 12px; display: flex; flex-wrap: wrap; gap: 4px 10px; }
.roof-live-targets span { display: inline-flex; align-items: center; gap: 4px; }
.roof-live-targets i { width: 7px; height: 7px; border-radius: 999px; display: inline-block; }
</style>
