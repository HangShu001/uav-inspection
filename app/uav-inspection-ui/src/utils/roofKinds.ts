// 屋顶缺陷类别的统一配色与中文名，供检测框叠加层、类别分布条共用。
// 屋顶模型类别随权重变化（当前权重为 脱皮/异物/杂草，旧口径为 杂草堆积/屋面脱皮/积水区域），
// 所以这里不写死枚举：已知类别用固定色，未知类别按名称哈希落到备用色板，保证同一类别处处同色。

export interface RoofBox {
  class_name: string
  confidence?: number
  bbox: [number, number, number, number]
  trackId?: string
}

export const ROOF_KINDS: ReadonlyArray<{ name: string; label: string; color: string }> = [
  { name: '脱皮', label: '脱皮', color: '#f59e0b' },
  { name: '屋面脱皮', label: '屋面脱皮', color: '#f59e0b' },
  { name: '异物', label: '异物', color: '#8b5cf6' },
  { name: '杂草', label: '杂草', color: '#10b981' },
  { name: '杂草堆积', label: '杂草堆积', color: '#10b981' },
  { name: '积水区域', label: '积水区域', color: '#0ea5e9' },
]

const FALLBACK_COLORS = ['#ef4444', '#14b8a6', '#f59e0b', '#8b5cf6', '#0ea5e9', '#10b981', '#ec4899', '#64748b']
const BY_NAME = new Map(ROOF_KINDS.map(item => [item.name, item]))

/** 未知类别按名称哈希取色，避免同一次巡检里不同类别撞色或每次刷新变色。 */
export function roofKindColor(name?: string): string {
  if (!name) return '#f59e0b'
  const known = BY_NAME.get(name)
  if (known) return known.color
  let hash = 0
  for (let index = 0; index < name.length; index += 1) hash = (hash * 31 + name.charCodeAt(index)) >>> 0
  return FALLBACK_COLORS[hash % FALLBACK_COLORS.length]
}

export function roofKindLabel(name?: string): string {
  return (name && BY_NAME.get(name)?.label) || name || '屋面缺陷'
}
