<script setup lang="ts">
// 缺陷类别分布条：色点 + 类别名 + 进度条 + 计数，样式对齐玫瑰花产量页的「品种分布」。
// 数据由调用方按各自口径算好传进来（工作台按巡检记录，检测工具按日志/任务累计）。
import { computed } from 'vue'
import { WALL_KINDS, normalizeKindCounts } from '../../utils/wallKinds'

const props = withDefaults(defineProps<{
  counts: Record<string, number | undefined>
  title?: string
  hint?: string
}>(), { title: '缺陷类别分布', hint: '' })

const normalized = computed(() => normalizeKindCounts(props.counts))
const total = computed(() => Object.values(normalized.value).reduce((sum, value) => sum + value, 0))
const max = computed(() => Math.max(1, ...Object.values(normalized.value)))

const rows = computed(() => WALL_KINDS.map(kind => {
  const value = normalized.value[kind.name]
  return {
    key: kind.name,
    label: kind.label,
    color: kind.color,
    value,
    percent: total.value > 0 ? Math.round(value / total.value * 100) : 0,
    // 有值就至少留 6% 宽度，避免 1 条记录时进度条细到看不见
    width: value > 0 ? Math.max(6, Math.round(value / max.value * 100)) : 0,
  }
}))
</script>

<template>
  <section class="wall-kind-bar" :aria-label="title">
    <header class="wall-kind-bar__head">
      <h3 class="wall-kind-bar__title">{{ title }}</h3>
      <span v-if="hint" class="wall-kind-bar__hint">{{ hint }}</span>
      <slot name="tools" />
      <span class="wall-kind-bar__total">共 {{ total }} 处</span>
    </header>
    <ul class="wall-kind-bar__rows">
      <li v-for="row in rows" :key="row.key" class="wall-kind-bar__row">
        <span class="wall-kind-bar__dot" :style="{ background: row.color }" aria-hidden="true" />
        <span class="wall-kind-bar__label">{{ row.label }}</span>
        <span class="wall-kind-bar__track" role="presentation">
          <span class="wall-kind-bar__fill" :style="{ width: row.width + '%', background: row.color }" />
        </span>
        <span class="wall-kind-bar__value" :title="row.percent + '%'">{{ row.value }}</span>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.wall-kind-bar {
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
  padding: 14px 16px 12px;
}
.wall-kind-bar__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}
.wall-kind-bar__title {
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
  margin: 0;
}
.wall-kind-bar__hint {
  font-size: 11px;
  color: #94a3b8;
}
.wall-kind-bar__total {
  margin-left: auto;
  font-size: 12px;
  color: #64748b;
  font-variant-numeric: tabular-nums;
}
.wall-kind-bar__rows {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}
.wall-kind-bar__row {
  display: grid;
  grid-template-columns: 8px 60px minmax(0, 1fr) 44px;
  align-items: center;
  gap: 10px;
}
.wall-kind-bar__dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
}
.wall-kind-bar__label {
  font-size: 13px;
  color: #475569;
  white-space: nowrap;
}
.wall-kind-bar__track {
  position: relative;
  display: block;
  height: 8px;
  border-radius: 999px;
  background: #f1f5f9;
  overflow: hidden;
}
.wall-kind-bar__fill {
  position: absolute;
  inset: 0 auto 0 0;
  border-radius: 999px;
  transition: width .28s ease;
}
.wall-kind-bar__value {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
</style>
