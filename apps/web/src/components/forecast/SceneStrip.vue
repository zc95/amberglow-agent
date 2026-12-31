<script setup lang="ts">
import { Sunrise, Sunset } from 'lucide-vue-next'
import type { Forecast, VividnessBand } from '../../api'
import { formatVividness } from '../../utils/formatVividness'
import { label, shortDay } from '../../utils/time'
import BaseSlidingGroup from '../base/BaseSlidingGroup.vue'
const props = defineProps<{
  today: string
  bands: VividnessBand[]
  events: Forecast[]
  available: number[]
  active: number
}>()
defineEmits<{ select: [index: number] }>()
// 零点刷新失败时，原快照的第二天已经是今天。
function sceneName(event: Forecast) {
  return (event.day === props.today ? '今' : '明') + (event.period === 'morning' ? '早' : '晚')
}
</script>
<template>
  <BaseSlidingGroup class="slots" aria-label="拍摄场次">
    <button
      v-for="i in available"
      :key="events[i].day + events[i].period"
      :aria-label="sceneName(events[i])"
      :aria-pressed="active === i"
      :title="
        shortDay(events[i].day) + label(events[i]) + ' · ' + (events[i].vividness_short ?? '资料不足')
      "
      :aria-description="
        '火烧云指数 ' +
        formatVividness(events[i].vividness_index, bands) +
        ' ' +
        (events[i].vividness_short ?? '资料不足')
      "
      @click="$emit('select', i)"
    >
      <component :is="events[i].period === 'morning' ? Sunrise : Sunset" :size="18" />
      <span>{{ sceneName(events[i]) }}</span>
      <small v-if="events[i].vividness_index != null"
        >{{ formatVividness(events[i].vividness_index, bands)
        }}<i>{{ events[i].vividness_short ?? '资料不足' }}</i></small
      >
      <small v-else>暂无</small>
    </button>
  </BaseSlidingGroup>
</template>
<style scoped>
/* 以场次区的总宽度决定排版。过期场次移除时，只改变按钮数量。 */
.slots {
  --indicator-duration: 300ms;
  --indicator-color: var(--accent-tint);
  --indicator-shadow: inset 0 0 0 1px #c8523229;
  container-type: inline-size;
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 132px);
  justify-content: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  max-width: 620px;
}
button {
  display: grid;
  grid-template-columns: auto auto;
  place-content: center;
  place-items: center;
  gap: 1px 4px;
  min-width: 0;
  min-height: 48px;
  padding: 4px 0;
  border-radius: var(--radius-control);
  color: #51525c;
  font-weight: 550;
  line-height: 1.35;
}
svg {
  width: 16px;
  height: 16px;
  color: #886258;
}
small {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  color: var(--muted);
  font-weight: 450;
  font-size: 12px;
}
small i {
  font-style: normal;
}
small i::before {
  content: '·';
  margin: 0 3px;
}
@media (hover: hover) and (pointer: fine) {
  button:hover:not([aria-pressed='true']) {
    background: #efedea;
  }
}
button[aria-pressed='true'] {
  color: var(--accent-ink);
}
button[aria-pressed='true'] :is(svg, small, i) {
  color: inherit;
}
@media (max-width: 980px) {
  button {
    font-size: 14px;
  }
}
@media (max-width: 780px) {
  .slots {
    grid-column: 2;
    grid-row: 1;
    max-width: none;
    gap: 4px;
  }
}
/* 窄屏始终按场次、指数、等级纵向对齐，给四字等级留足宽度。 */
@container (max-width: 370px) {
  button {
    grid-template-columns: 1fr;
    min-height: 56px;
    padding: 3px 0;
    font-size: 13px;
    line-height: 16px;
  }
  svg {
    display: none;
  }
  small {
    flex-direction: column;
    /* 缺测时保留等级行的位置，让四个场次的标题仍然对齐。 */
    min-height: 33px;
    color: #383943;
    font-size: 14px;
    font-weight: 600;
    line-height: 18px;
  }
  small i {
    font-size: 11px;
    line-height: 15px;
    font-weight: 400;
    color: #656571;
  }
  small i::before {
    content: none;
  }
}
</style>
