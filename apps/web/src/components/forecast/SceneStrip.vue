<script setup lang="ts">
import { Sunrise, Sunset } from 'lucide-vue-next'
import type { Forecast, VividnessBand } from '../../api'
import { formatVividness } from '../../utils/formatVividness'
import { label, shortDay } from '../../utils/time'
defineProps<{ bands: VividnessBand[]; events: Forecast[]; available: number[]; active: number }>()
defineEmits<{ select: [index: number] }>()
// 使用原始场次下标，隐藏今早后也不能把今晚显示为今早。
const names = ['今早', '今晚', '明早', '明晚']
</script>
<template>
  <div class="slots" role="group" aria-label="拍摄场次">
    <button
      v-for="i in available"
      :key="events[i].day + events[i].period"
      :aria-label="names[i]"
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
      <span>{{ names[i] }}</span>
      <small v-if="events[i].vividness_index != null"
        >{{ formatVividness(events[i].vividness_index, bands)
        }}<i>{{ events[i].vividness_short ?? '资料不足' }}</i></small
      >
      <small v-else>暂无</small>
    </button>
  </div>
</template>
<style scoped>
.slots {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 1fr);
  gap: 6px;
  flex: 1;
  min-width: 0;
  max-width: 620px;
}
button {
  border-radius: var(--radius-control);
  align-items: center;
  justify-content: center;
  min-height: 46px;
  color: #51525c;
  font-weight: 550;
  line-height: 1.35;
}
small {
  display: flex;
  align-items: center;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  font-weight: 450;
  font-size: 13px;
  color: #70727c;
}
small i {
  font-style: normal;
}
small i::before {
  content: '·';
  margin: 0 3px;
}
svg {
  color: #a4573e;
}
button[aria-pressed='true'] {
  background: #2d303b;
  color: #fff;
  box-shadow: 0 2px 5px #25263312;
}
button[aria-pressed='true'] small {
  color: #f1d3bf;
}
button[aria-pressed='true'] svg {
  color: #ffb880;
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
    width: 100%;
    gap: 4px;
  }
}
button {
  container-type: inline-size;
  min-width: 0;
  display: grid;
  grid-template-columns: auto auto;
  column-gap: 4px;
  row-gap: 1px;
  padding: 5px 0;
  justify-items: center;
}
small {
  grid-column: 1/-1;
  font-size: 12px;
}
svg {
  width: 16px;
  height: 16px;
}
@container (max-width: 104px) {
  small {
    font-size: 11px;
  }
  small i::before {
    margin: 0 1px;
  }
}
@container (max-width: 83px) {
  button > svg {
    display: none;
  }
  button > span {
    grid-column: 1/-1;
  }
  small {
    flex-direction: column;
    font-size: 11px;
    line-height: 1.2;
  }
  small i::before {
    content: none;
  }
}
@container (max-width: 89px) {
  small i {
    white-space: normal;
    text-wrap: balance;
    max-width: 98cqi;
  }
}
@container (max-width: 49px) {
  small i {
    font-size: 10px;
  }
}
</style>
