<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown, Sun, MoonStar } from 'lucide-vue-next'
import SurfaceForecast from './SurfaceForecast.vue'
import type { Forecast, Model } from '../../api'
import { time } from '../../utils/time'

const props = defineProps<{ event: Forecast; source: Model }>()
const expanded = ref(false)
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
  return { '--split': split * 100 + '%', '--solar': solar * 100 + '%' }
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
  <div class="photo-light" :class="{ expanded }">
    <div class="light-times">
      <div v-if="timeline" aria-hidden="true" class="light-track" :class="{ morning }" :style="timeline">
        <time class="solar-label" :datetime="event.solar"
          >{{ morning ? '日出' : '日落' }} {{ time(event.solar) }}</time
        >
      </div>
      <span v-for="row in windows" :key="row.key" :class="row.key">
        <component :is="row.icon" :size="15" />{{ row.name }}
        <b>{{ range(row.span) }}</b>
      </span>
      <button
        type="button"
        class="weather-toggle"
        :aria-expanded="expanded"
        aria-controls="surface-forecast"
        @click="expanded = !expanded"
      >
        天气<ChevronDown :size="15" aria-hidden="true" />
      </button>
    </div>
    <SurfaceForecast id="surface-forecast" :event="event" :source="source" />
  </div>
</template>

<style scoped>
.photo-light {
  grid-column: 1/-1;
  margin-top: 14px;
  border-top: 1px solid #694e4324;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.light-times {
  position: relative;
  display: flex;
  align-items: center;
  gap: 36px;
  padding: 13px 0 2px;
}
.light-track {
  display: none;
}
.weather-toggle::after {
  content: '';
  position: absolute;
  inset: 0;
}

.light-times span {
  display: flex;
  gap: 6px;
  align-items: center;
  font-weight: 500;
}
.blue {
  color: #405a96;
}
.golden {
  color: #984807;
}
b {
  color: #392f36;
  font-weight: 600;
}
.light-times b {
  margin-left: 4px;
  font-size: 15px;
}
.light-times .weather-toggle {
  display: flex;
  align-items: center;
  gap: 3px;
  margin-left: auto;
  color: #654b40;
  font-size: 12px;
  background: #ffffff70;
  padding: 7px 9px;
  border-radius: 16px;
}
.weather-toggle svg {
  transition: transform 0.2s;
}
.expanded .weather-toggle svg {
  transform: rotate(180deg);
}
@media (width < 1021px) {
  .photo-light:not(.expanded) .surface {
    display: none;
  }
}
@media (min-width: 1021px) {
  .photo-light {
    display: contents;
  }

  .light-times {
    display: grid;
    grid-template-columns: auto auto;
    justify-content: space-between;
    padding: 0;
    gap: 10px 4px;
  }
  .light-times b {
    font-size: clamp(13px, 1.15vw, 15px);
    margin: 0;
  }
  .light-track {
    display: block;
    grid-column: 1/-1;
    position: relative;
    margin-top: 22px;
    height: 6px;
    border-radius: 8px;
    background: linear-gradient(
      to right,
      #efb453,
      #ef8552 calc(var(--split) - 1px),
      transparent calc(var(--split) - 1px),
      transparent calc(var(--split) + 1px),
      #8992ce calc(var(--split) + 1px),
      #5669a6
    );
  }
  .light-track.morning {
    background: linear-gradient(
      to right,
      #5669a6,
      #8992ce calc(var(--split) - 1px),
      transparent calc(var(--split) - 1px),
      transparent calc(var(--split) + 1px),
      #ef8552 calc(var(--split) + 1px),
      #efb453
    );
  }
  .solar-label {
    position: absolute;
    left: var(--solar);
    bottom: calc(100% + 7px);
    transform: translateX(-50%);
    white-space: nowrap;
    font-size: 12px;
    font-weight: 600;
    line-height: 1.25;
    color: #9c411e;
  }
  .light-track::after {
    content: '';
    position: absolute;
    left: var(--solar);
    top: 50%;
    transform: translate(-50%, -50%);
    width: 10px;
    height: 10px;
    border: 2px solid white;
    background: #de612f;
    border-radius: 50%;
    box-shadow: 0 1px 4px #963a2140;
  }
  .light-times .weather-toggle {
    display: none;
  }
  .surface {
    width: 100%;
    background: none;
    border-top: 1px solid #694e4324;
    border-radius: 0;
    padding: 12px 0 0;
    margin: 0;
  }
}
@media (max-width: 610px) {
  .light-times {
    display: grid;
    grid-template-columns: 1fr 1fr auto;
    gap: 5px;
    padding-top: 10px;
  }
  .light-times span {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 3px 5px;
    font-size: 12px;
  }
  .light-times b {
    grid-column: 1/-1;
    margin: 0;
    font-size: 15px;
  }
}
@media (max-width: 365px) {
  .light-times b {
    font-size: 13px;
  }
  .light-times .weather-toggle {
    padding: 7px 5px;
  }
}
</style>
