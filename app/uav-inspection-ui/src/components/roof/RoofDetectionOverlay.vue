<script setup lang="ts">
// 检测框叠加层：内部维护一份带插值的轨迹，避免每帧结果直接替换造成的闪烁与跳动。
// 父组件只需要把最新一帧结果丢进来，匹配、插值、过期都在这里处理。
// 坐标口径：屋顶后端 detect-frame 返回的 bbox 是归一化 0~1，这里内部也用归一化坐标，
// 渲染时再乘容器像素尺寸，所以窗口缩放/全屏时框自动跟着走，不需要重新计算。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { roofKindColor, type RoofBox } from '../../utils/roofKinds'

const props = defineProps<{ boxes: RoofBox[]; width: number; height: number }>()

const EXPIRE_MS = 1500      // 超过这个时间没再被检出，框淡出移除（CPU 推理较慢时留足余量）
const FADE_MS = 300         // 淡出时长
const LERP = 0.32           // 每帧向目标位置靠拢的比例

type Track = {
  id: number
  name: string
  conf: number
  trackId: string
  x: number; y: number; w: number; h: number      // 当前显示位置（归一化）
  tx: number; ty: number; tw: number; th: number  // 目标位置（最近一次检测，归一化）
  seenAt: number
}

let nextId = 1
const tracks = ref<Track[]>([])
const now = ref(0)
let raf = 0

function boxOf(bbox: number[]) {
  const [x1, y1, x2, y2] = bbox
  return { x: x1, y: y1, w: Math.max(1e-4, x2 - x1), h: Math.max(1e-4, y2 - y1) }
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

function validBox(bbox: unknown): bbox is [number, number, number, number] {
  return Array.isArray(bbox) && bbox.length === 4
    && bbox.every(value => typeof value === 'number' && Number.isFinite(value))
    && bbox[2] > bbox[0] && bbox[3] > bbox[1]
}

function ingest(list: RoofBox[]) {
  const dets = (list ?? []).filter(det => validBox(det.bbox))
  if (!dets.length) return
  const stamp = performance.now()
  if (!now.value) now.value = stamp
  const used = new Set<number>()

  for (const det of [...dets].sort((a, b) => (b.confidence ?? 0) - (a.confidence ?? 0))) {
    const target = boxOf(det.bbox)
    const cx = target.x + target.w / 2
    const cy = target.y + target.h / 2
    let best: Track | undefined
    let bestScore = -Infinity
    for (const track of tracks.value) {
      if (used.has(track.id) || track.name !== det.class_name) continue
      const tcx = track.x + track.w / 2
      const tcy = track.y + track.h / 2
      const dist = Math.hypot(cx - tcx, cy - tcy)
      const sizeRef = Math.max(0.03, target.w, target.h, track.w, track.h)
      const overlap = iou(target, track)
      // 同一目标判据：框有重叠，或中心足够近（镜头移动时框会整体平移）
      if (overlap < 0.10 && dist > sizeRef * 0.9) continue
      const score = overlap * 3 - dist / sizeRef
      if (score > bestScore) { bestScore = score; best = track }
    }
    if (best) {
      used.add(best.id)
      best.conf = det.confidence ?? best.conf
      best.trackId = det.trackId || best.trackId
      best.tx = target.x; best.ty = target.y; best.tw = target.w; best.th = target.h
      best.seenAt = stamp
    } else {
      tracks.value.push({
        id: nextId++, name: det.class_name, conf: det.confidence ?? 0,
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
    if (Math.abs(dx) > 0.0004 || Math.abs(dy) > 0.0004 || Math.abs(dw) > 0.0004 || Math.abs(dh) > 0.0004) {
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

watch(() => props.boxes, list => { ingest(list); ensureLoop() })
onMounted(() => { ingest(props.boxes); ensureLoop() })
onBeforeUnmount(() => { if (raf) cancelAnimationFrame(raf); raf = 0 })

const fontSize = computed(() => Math.max(12, Math.round(props.width * 0.025)))

// 渲染用：位置取插值后的值，透明度按存活时间淡出
const boxes = computed(() => {
  const width = Math.max(1, props.width)
  const height = Math.max(1, props.height)
  const size = fontSize.value
  return tracks.value.flatMap(track => {
    if (!Number.isFinite(track.x) || track.w <= 0 || track.h <= 0) return []
    const age = (now.value || performance.now()) - track.seenAt
    const opacity = age <= EXPIRE_MS - FADE_MS ? 1 : Math.max(0, 1 - (age - (EXPIRE_MS - FADE_MS)) / FADE_MS)
    if (opacity <= 0) return []
    const x = track.x * width
    const y = track.y * height
    const w = track.w * width
    const h = track.h * height
    const text = `${track.trackId} ${track.name}${track.conf > 0 ? ' ' + Math.round(track.conf * 100) + '%' : ''}`
    const labelHeight = size * 1.45
    const labelWidth = Math.min(width, (text.length + 0.65) * size)
    return [{
      id: track.id,
      left: x, top: y, width: w, height: h,
      text, labelWidth, labelHeight, opacity,
      color: roofKindColor(track.name),
      lx: Math.max(0, Math.min(x, width - labelWidth)),
      ly: Math.max(0, Math.min(y >= labelHeight ? y - labelHeight : y, height - labelHeight)),
    }]
  })
})
</script>

<template>
  <svg v-if="boxes.length && width && height" class="roof-detection-overlay"
    :viewBox="'0 0 ' + Math.max(1, width) + ' ' + Math.max(1, height)" preserveAspectRatio="none"
    role="img" aria-label="画面中的屋面缺陷检测框和类别">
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
.roof-detection-overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
</style>
