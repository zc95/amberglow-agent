<script setup lang="ts">
import { computed, onBeforeUnmount } from 'vue'
import { useComparisonMap } from '../../composables/useComparisonMap'
import { ChevronRight, MapPin, Map as MapIcon } from 'lucide-vue-next'
import { placeLabel } from '../../utils/placeIndex'
import { label, shortDay } from '../../utils/time'
import type { Comparison } from './cards'

const props = defineProps<{ data: Comparison; snapshot: string }>()
const { active, show, clear, matches } = useComparisonMap()
const available = computed(() => matches(props.data, props.snapshot))
const selected = computed(() => active.value?.card === props.data)
onBeforeUnmount(() => {
  if (selected.value) clear()
})
</script>

<template>
  <section class="comparison" aria-label="周边火烧云指数">
    <header>
      <strong><MapPin :size="15" />周边火烧云指数</strong>
      <span>{{ shortDay(data.day) }}{{ label(data) }} · {{ data.forecast_model }}</span>
    </header>
    <small v-if="data.preview" class="note">区域数据未补齐，以下为当时的预览读数。</small>
    <ul>
      <li v-for="row in data.readings" :key="row.key">
        <component
          :is="available ? 'button' : 'div'"
          class="place"
          :aria-pressed="available ? selected && active?.focus === row.key : undefined"
          @click="show(data, snapshot, row.key)"
        >
          <span>
            {{ placeLabel(row.key) }}<small>{{ row.source }}</small>
          </span>
          <div class="track" v-if="row.glow_index !== null">
            <div :style="{ width: row.glow_index + '%' }"></div>
          </div>
          <strong>{{ row.glow_index ?? '—' }}</strong>
          <span v-if="available" class="locate">
            看地图<ChevronRight :size="14" aria-hidden="true" />
          </span>
        </component>
      </li>
    </ul>
    <button v-if="available" class="all" @click="show(data, snapshot)">
      <MapIcon :size="15" /> 在地图上查看全部
    </button>
    <small v-else class="note">与当前预报不同，仅供回看</small>
  </section>
</template>

<style scoped>
.comparison {
  container-type: inline-size;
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
  list-style: none;
}
.place {
  width: 100%;
  text-align: left;
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 1fr) 25% 3ch auto;
  gap: 8px;
  padding: 8px 0;
  border-top: 1px solid var(--border);
  overflow-wrap: anywhere;
}
.locate {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding-left: 6px;
  color: var(--accent-ink);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  text-underline-offset: 3px;
}
.place[aria-pressed='true'] {
  background: var(--accent-tint);
  box-shadow:
    8px 0 var(--accent-tint),
    -8px 0 var(--accent-tint);
}
.place:is(:focus-visible, :active) .locate {
  text-decoration: underline;
}
@media (hover: hover) and (pointer: fine) {
  button.place:hover .locate {
    text-decoration: underline;
  }
}
.all,
.note {
  width: 100%;
  border-top: 1px solid var(--border);
  padding: 10px 0 0;
}
.all {
  display: flex;
  gap: 6px;
  align-items: center;
  justify-content: center;
  color: var(--accent-ink);
  font-size: 13px;
  min-height: 36px;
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
@container (max-width: 255px) {
  button.place {
    grid-template-columns: minmax(0, 1fr) 3ch auto;
  }
  button.place strong {
    grid-column: 2;
  }
  button.place .track {
    grid-column: 1 / -1;
    grid-row: 2;
  }
}
</style>
