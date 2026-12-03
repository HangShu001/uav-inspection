<script setup lang="ts">
// 检测框叠加层：内部维护一份带插值的轨迹，避免每帧结果直接替换造成的闪烁与跳动。
// 父组件只需要把最新一帧结果丢进来，匹配、插值、过期都在这里处理。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { FrameDetectionResult } from '../../api1/wallWorkflow'
import { wallKindColor } from '../../utils/wallKinds'

const props = defineProps<{ frame: FrameDetectionResult | null }>()

const EXPIRE_MS = 900      // 超过这个时间没再被检出，框淡出移除
const FADE_MS = 260        // 淡出时长
const LERP = 0.32          // 每帧向目标位置靠拢的比例

type Track = {
  id: number
  name: string
  label: string
  conf: number
  trackId: string
  x: number; y: number; w: number; h: number      // 当前显示位置
  tx: number; ty: number; tw: number; th: number  // 目标位置（最近一次检测）
  seenAt: number
}

let nextId = 1
const tracks = ref<Track[]>([])
const now = ref(0)
const boxSize = ref({ width: 640, height: 360 })
let raf = 0

function boxOf(bbox: number[]) {
  const [x1, y1, x2, y2] = bbox
  return { x: x1, y: y1, w: Math.max(1, x2 - x1), h: Math.max(1, y2 - y1) }
}

function iou(a: { x: number; y: number; w: number; h: number }, b: { x: number; y: number; w: number; h: number }) {
  const ax2 = a.x + a.w, ay2 = a.y + a.h, bx2 = b.x + b.w, by2 = b.y + b.h
  const iw = Math.max(0, Math.min(ax2, bx2) - Math.max(a.x, b.x))
  const ih = Math.max(0, Math.min(ay2, by2) - Math.max(a.y, b.y))
  const inter = iw * ih
  if (!inter) return 0
  const union = a.w * a.h + b.w * b.h - inter
  return union > 0 ? inter / union : 0
}

function ingest(frame: FrameDetectionResult | null) {
  if (!frame) return
  boxSize.value = { width: frame.width || 640, height: frame.height || 360 }
  const dets = (frame.detections ?? []).filter(det =>
    det.bbox.length === 4 && det.bbox.every(Number.isFinite))
  if (!dets.length) return
  const stamp = performance.now()
  if (!now.value) now.value = stamp
  const used = new Set<number>()

  for (const det of [...dets].sort((a, b) => (b.conf ?? 0) - (a.conf ?? 0))) {
    const target = boxOf(det.bbox)
    const cx = target.x + target.w / 2
    const cy = target.y + target.h / 2
    let best: Track | undefined
    let bestScore = -Infinity
    for (const track of tracks.value) {
      if (used.has(track.id) || track.name !== det.name) continue
      const tcx = track.x + track.w / 2
      const tcy = track.y + track.h / 2
      const dist = Math.hypot(cx - tcx, cy - tcy)
      const sizeRef = Math.max(18, target.w, target.h, track.w, track.h)
      const overlap = iou(target, track)
      // 同一目标判据：框有重叠，或中心足够近（镜头移动时框会整体平移）
      if (overlap < 0.15 && dist > sizeRef * 0.6) continue
      const score = overlap * 3 - dist / sizeRef
      if (score > bestScore) { bestScore = score; best = track }
    }
    if (best) {
      used.add(best.id)
      best.label = det.label
      best.trackId = det.trackId || best.trackId
      best.conf = det.conf ?? best.conf
      best.tx = target.x; best.ty = target.y; best.tw = target.w; best.th = target.h
      best.seenAt = stamp
    } else {
      tracks.value.push({
        id: nextId++, name: det.name, label: det.label, conf: det.conf ?? 0,
        trackId: det.trackId || 'T?',
        x: target.x, y: target.y, w: target.w, h: target.h,
        tx: target.x, ty: target.y, tw: target.w, th: target.h,
        seenAt: stamp,
      })
    }
  }
}

function step() {
  const stamp = performance.now()
  now.value = stamp
  let active = false
  for (const track of tracks.value) {
    const dx = track.tx - track.x
    const dy = track.ty - track.y
    const dw = track.tw - track.w
    const dh = track.th - track.h
    if (Math.abs(dx) > 0.4 || Math.abs(dy) > 0.4 || Math.abs(dw) > 0.4 || Math.abs(dh) > 0.4) {
      track.x += dx * LERP
      track.y += dy * LERP
      track.w += dw * LERP
      track.h += dh * LERP
      active = true
    }
  }
  const alive = tracks.value.filter(track => stamp - track.seenAt < EXPIRE_MS)
  if (alive.length !== tracks.value.length) tracks.value = alive
  // 还有在移动的、或正在淡出的，就继续跑下一帧
  if (alive.some(track => stamp - track.seenAt > EXPIRE_MS - FADE_MS)) active = true
  raf = active || alive.length ? requestAnimationFrame(step) : 0
}

function ensureLoop() {
  if (!raf) raf = requestAnimationFrame(step)
}

watch(() => props.frame, frame => { ingest(frame); ensureLoop() })
onMounted(() => { if (props.frame) ingest(props.frame); ensureLoop() })
onBeforeUnmount(() => { if (raf) cancelAnimationFrame(raf); raf = 0 })

const fontSize = computed(() => Math.max(12, Math.round(boxSize.value.width * 0.025)))

// 渲染用：位置取插值后的值，透明度按存活时间淡出
const boxes = computed(() => {
  const size = fontSize.value
  return tracks.value.flatMap(track => {
    if (!Number.isFinite(track.x) || track.w <= 0 || track.h <= 0) return []
    const age = (now.value || performance.now()) - track.seenAt
    const opacity = age <= EXPIRE_MS - FADE_MS ? 1 : Math.max(0, 1 - (age - (EXPIRE_MS - FADE_MS)) / FADE_MS)
    if (opacity <= 0) return []
    const text = `${track.trackId} ${track.label}${track.conf > 0 ? ' ' + Math.round(track.conf * 100) + '%' : ''}`
    const labelHeight = size * 1.45
    const labelWidth = Math.min(boxSize.value.width, (text.length + 0.65) * size)
    return [{
      id: track.id,
      left: track.x, top: track.y, width: track.w, height: track.h,
      text, labelWidth, labelHeight, opacity,
      color: wallKindColor(track.name),
      lx: Math.max(0, Math.min(track.x, boxSize.value.width - labelWidth)),
      ly: Math.max(0, Math.min(track.y >= labelHeight ? track.y - labelHeight : track.y,
        boxSize.value.height - labelHeight)),
    }]
  })
})
</script>

<template>
  <svg v-if="boxes.length" class="wall-detection-overlay"
    :viewBox="'0 0 ' + boxSize.width + ' ' + boxSize.height" preserveAspectRatio="xMidYMid meet"
    role="img" aria-label="画面中的缺陷检测框和类别">
    <g v-for="box in boxes" :key="box.id" :opacity="box.opacity">
      <rect :x="box.left" :y="box.top" :width="box.width" :height="box.height"
        fill="none" :stroke="box.color" stroke-width="2" vector-effect="non-scaling-stroke" />
      <rect :x="box.lx" :y="box.ly" :width="box.labelWidth" :height="box.labelHeight"
        :rx="fontSize * .16" :fill="box.color" />
      <text :x="box.lx + fontSize * .32" :y="box.ly + box.labelHeight / 2" dominant-baseline="central"
        :font-size="fontSize" font-weight="700" fill="#ffffff">{{ box.text }}</text>
    </g>
  </svg>
</template>

<style scoped>
.wall-detection-overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
</style>
