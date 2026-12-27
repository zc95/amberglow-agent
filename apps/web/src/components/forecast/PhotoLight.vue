<script setup lang="ts">
import { computed } from 'vue'
import { Sun, MoonStar, Sunrise, Sunset } from 'lucide-vue-next'
import type { Forecast } from '../../api'
import { time } from '../../utils/time'

const props = defineProps<{ event: Forecast }>()
const light = computed(() => props.event.light)
const morning = computed(() => props.event.period === 'morning')
const windows = computed(() => {
  const rows = [
    { name: '蓝调时刻', key: 'blue', icon: MoonStar, span: light.value.blue },
    { name: '金色时刻', key: 'golden', icon: Sun, span: light.value.golden },
  ]
  // 清晨先蓝调后金色，傍晚顺序相反。时间轴始终从左到右表示时间递增。
  return morning.value ? rows : rows.reverse()
})
// 以实际时长分段，圆点标出日出或日落在整个光线窗口的位置。
const timeline = computed(() => {
  const [first, last] = windows.value
  const start = Date.parse(first.span[0])
  const duration = Date.parse(last.span[1]) - start
  // 以两个光线时段的总时长为分母，分界线和太阳标记都按真实时间比例定位。
  const ratio = (t: string) => (Date.parse(t) - start) / duration
  const split = ratio(first.span[1])
  const solar = ratio(props.event.solar)
  if (!(duration > 0 && split > 0 && split < 1 && solar >= 0 && solar <= 1)) return null
  // 每五分钟一格，刻度间距随总时长变化。
  return {
    '--split': split * 100 + '%',
    '--solar': solar * 100 + '%',
    '--tick': (300000 / duration) * 100 + '%',
  }
})
/**
 * 给跨日时刻添加日期提示。
 * @param t 带日期的北京时间字符串
 */
function clock(t: string) {
  // 时段可能跨过北京时间零点，补上日期提示以免误读为同一天。
  const day = t.slice(0, 10)
  return (day === props.event.day ? '' : day < props.event.day ? '前日 ' : '次日 ') + time(t)
}
/**
 * 拼接光线时段的起止时刻。
 * @param span 按先后排列的两个时间字符串
 */
function range(span: [string, string]) {
  return span.map(clock).join('–')
}
</script>

<template>
  <div class="light-times">
    <div class="light-track" :class="{ morning }" :style="timeline ?? {}">
      <time class="solar-label" :datetime="event.solar">
        <component :is="morning ? Sunrise : Sunset" :size="16" aria-hidden="true" />
        {{ morning ? '日出' : '日落' }} {{ time(event.solar) }}
      </time>
      <div v-if="timeline" class="ruler" aria-hidden="true"></div>
    </div>
    <div v-for="row in windows" :key="row.key" :class="row.key">
      <span><component :is="row.icon" :size="15" aria-hidden="true" />{{ row.name }}</span>
      <b>{{ range(row.span) }}</b>
    </div>
  </div>
</template>
<style scoped>
.light-times {
  display: grid;
  grid-template-columns: auto auto;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
}
.light-track {
  position: relative;
  grid-column: 1/-1;
  padding-top: 26px;
}
.solar-label {
  position: absolute;
  top: 0;
  left: clamp(44px, var(--solar, 50%), 100% - 44px);
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 5px;
  font-weight: 600;
  font-size: 13px;
  color: #ae491f;
  white-space: nowrap;
}
.ruler {
  position: relative;
  height: 8px;
  margin-bottom: 8px;
  border-radius: var(--radius-track);
  background: linear-gradient(to right, #f3be5d, #ef8151 var(--split), #9398d1 var(--split), #5267a8);
}
.morning .ruler {
  background: linear-gradient(to right, #5267a8, #9398d1 var(--split), #ef8151 var(--split), #f3be5d);
}
.ruler::before {
  content: '';
  position: absolute;
  top: 100%;
  width: 100%;
  height: 6px;
  background: linear-gradient(to right, #d2ced1 1px, transparent 1px) left / var(--tick) 100%;
}
.ruler::after {
  content: '';
  position: absolute;
  left: var(--solar);
  top: 50%;
  transform: translate(-50%, -50%);
  width: 11px;
  height: 11px;
  border: 2px solid white;
  border-radius: 50%;
  background: #ee6d36;
  box-shadow: 0 1px 5px #83391152;
}
.light-times > div:not(.light-track),
.light-times span {
  display: flex;
  align-items: center;
  gap: 5px;
}
.blue {
  color: #485f9e;
}
.golden {
  color: #a45316;
}
.light-times b {
  font-size: 14px;
  font-weight: 550;
  color: var(--ink);
  margin-left: 3px;
}
@media (max-width: 1020px) {
  /* 小屏只保留两段光线时间，日出日落在上方的拍摄信息中显示。 */
  .light-track {
    display: none;
  }
  .light-times {
    grid-template-columns: 1fr 1fr;
    min-width: 0;
  }
}
@media (max-width: 610px) {
  .light-times {
    font-size: 12px;
    gap: 6px;
  }
  .light-times > div:not(.light-track) {
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
  }
  .light-times b {
    margin-left: 0;
  }
}
@media (max-width: 355px) {
  .light-times b {
    font-size: 13px;
  }
}
</style>
