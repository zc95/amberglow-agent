<script setup lang="ts">
import { computed } from 'vue'
import { MapPin } from 'lucide-vue-next'
import { placeLabel } from '../../utils/placeIndex'
import { label, shortDay } from '../../utils/time'
import type { Comparison } from './cards'

const props = defineProps<{ data: Comparison }>()
// 不修改历史记录。并列时维持原顺序，缺测排在有效的零值之后。
const rows = computed(() =>
  [...props.data.readings].sort((a, b) => (b.glow_index ?? -1) - (a.glow_index ?? -1)),
)
</script>

<template>
  <section class="comparison" aria-label="周边火烧云指数">
    <header>
      <strong><MapPin :size="15" />周边火烧云指数</strong>
      <span>{{ shortDay(data.day) }}{{ label(data) }} · {{ data.forecast_model }}</span>
    </header>
    <ul>
      <li v-for="row in rows" :key="row.key">
        <div>
          {{ placeLabel(row.key) }}<small>{{ row.source }}</small>
        </div>
        <div class="track" v-if="row.glow_index !== null">
          <div :style="{ width: row.glow_index + '%' }"></div>
        </div>
        <strong>{{ row.glow_index ?? '—' }}</strong>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.comparison {
  border: 1px solid var(--border);
  border-radius: 12px;
  margin-top: 12px;
  padding: 12px 14px;
  font-size: 14px;
  line-height: 1.45;
}
header,
header strong {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}
header {
  justify-content: space-between;
}
header svg {
  color: var(--accent-ink);
}
header span,
small {
  display: block;
  font-size: 12px;
  color: var(--muted);
}
ul {
  margin: 8px 0 0;
  padding: 0;
}
li {
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 1fr) 36% 3ch;
  gap: 10px;
  padding: 8px 0;
  border-top: 1px solid var(--border);
  overflow-wrap: anywhere;
}
li:last-child {
  padding-bottom: 0;
}
li strong {
  grid-column: 3;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.track,
.track div {
  height: 5px;
  border-radius: 4px;
  background: #f3ede8;
}
.track div {
  background: #c95931;
}
</style>
