<script setup lang="ts">
// 缺陷类别分布条：色点 + 类别名 + 进度条 + 计数，样式与外墙巡检的 WallKindBar 一致。
// 屋顶类别来自模型（当前为 脱皮/异物/杂草），因此行按实际出现的类别动态生成。
import { computed } from 'vue'
import { roofKindColor, roofKindLabel } from '../../utils/roofKinds'

const props = withDefaults(defineProps<{
  counts: Record<string, number | undefined>
  title?: string
  hint?: string
}>(), { title: '缺陷类别分布', hint: '' })

const rows = computed(() => {
  const entries = Object.entries(props.counts)
    .map(([name, value]) => ({ name, value: Math.max(0, Math.trunc(value || 0)) }))
    .filter(item => item.value > 0)
    .sort((a, b) => b.value - a.value)
  const max = Math.max(1, ...entries.map(item => item.value))
  const total = entries.reduce((sum, item) => sum + item.value, 0)
  return entries.map(item => ({
    key: item.name,
    label: roofKindLabel(item.name),
    color: roofKindColor(item.name),
    value: item.value,
    percent: total > 0 ? Math.round(item.value / total * 100) : 0,
    // 有值就至少留 6% 宽度，避免 1 条记录时进度条细到看不见
    width: Math.max(6, Math.round(item.value / max * 100)),
  }))
})
const total = computed(() => rows.value.reduce((sum, row) => sum + row.value, 0))
</script>

<template>
  <section class="roof-kind-bar" :aria-label="title">
    <header class="roof-kind-bar__head">
      <h3 class="roof-kind-bar__title">{{ title }}</h3>
      <span v-if="hint" class="roof-kind-bar__hint">{{ hint }}</span>
      <slot name="tools" />
      <span class="roof-kind-bar__total">共 {{ total }} 处</span>
    </header>
    <ul v-if="rows.length" class="roof-kind-bar__rows">
      <li v-for="row in rows" :key="row.key" class="roof-kind-bar__row">
        <span class="roof-kind-bar__dot" :style="{ background: row.color }" aria-hidden="true" />
        <span class="roof-kind-bar__label">{{ row.label }}</span>
        <span class="roof-kind-bar__track" role="presentation">
          <span class="roof-kind-bar__fill" :style="{ width: row.width + '%', background: row.color }" />
        </span>
        <span class="roof-kind-bar__value" :title="row.percent + '%'">{{ row.value }}</span>
      </li>
    </ul>
    <p v-else class="roof-kind-bar__empty">播放录像或完成整段检测后，这里按类别汇总缺陷数量。</p>
  </section>
</template>

<style scoped>
.roof-kind-bar {
  border: 1px solid var(--border);
  border-radius: 10px;
  background: #fff;
  padding: 12px 14px 10px;
}
.roof-kind-bar__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}
.roof-kind-bar__title {
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
  margin: 0;
}
.roof-kind-bar__hint {
  font-size: 11px;
  color: var(--muted);
}
.roof-kind-bar__total {
  margin-left: auto;
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.roof-kind-bar__rows {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}
.roof-kind-bar__row {
  display: grid;
  grid-template-columns: 8px 60px minmax(0, 1fr) 44px;
  align-items: center;
  gap: 10px;
}
.roof-kind-bar__dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
}
.roof-kind-bar__label {
  font-size: 13px;
  color: #475569;
  white-space: nowrap;
}
.roof-kind-bar__track {
  position: relative;
  display: block;
  height: 8px;
  border-radius: 999px;
  background: #f1f5f9;
  overflow: hidden;
}
.roof-kind-bar__fill {
  position: absolute;
  inset: 0 auto 0 0;
  border-radius: 999px;
  transition: width .28s ease;
}
.roof-kind-bar__value {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.roof-kind-bar__empty {
  margin: 0;
  font-size: 12px;
  color: var(--muted);
}
</style>
