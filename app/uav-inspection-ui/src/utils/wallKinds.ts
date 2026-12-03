// 外墙缺陷类别的统一配色与中文名。
// 视频画框、日志徽章、类别分布条三处共用同一份定义，避免同一类别在不同面板里颜色不一致。
// 配色与后端 wallapp/detector.py 的 CLASS_DEFS 对齐（那里是 BGR，这里是十六进制 RGB）。

export type WallKind = 'Crack' | 'Seepage' | 'TileSpalling' | 'Hollowing'

export const WALL_KINDS: ReadonlyArray<{ name: WallKind; label: string; color: string }> = [
  { name: 'Crack', label: '裂缝', color: '#ef4444' },
  { name: 'Seepage', label: '渗水', color: '#14b8a6' },
  { name: 'TileSpalling', label: '面砖脱落', color: '#f59e0b' },
  { name: 'Hollowing', label: '空鼓', color: '#8b5cf6' },
]

const BY_NAME = new Map(WALL_KINDS.map(item => [item.name, item]))

/** 未知类别（例如单类别 ONNX 模型自报的其它名字）统一落到面砖脱落色。 */
export function wallKindColor(name?: string): string {
  return (name && BY_NAME.get(name as WallKind)?.color) || '#f59e0b'
}

export function wallKindLabel(name?: string, fallback?: string): string {
  return (name && BY_NAME.get(name as WallKind)?.label) || fallback || name || '缺陷'
}

/** 把任意类别的计数对象补齐成四类，供分布条稳定渲染。 */
export function normalizeKindCounts(counts: Record<string, number | undefined>): Record<WallKind, number> {
  const result = { Crack: 0, Seepage: 0, TileSpalling: 0, Hollowing: 0 } as Record<WallKind, number>
  for (const kind of WALL_KINDS) result[kind.name] = Math.max(0, Math.trunc(counts[kind.name] || 0))
  return result
}
