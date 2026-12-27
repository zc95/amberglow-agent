<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted } from 'vue'
import type { Forecast, Model } from '../../api'
import { fog } from '../../utils/forecast/shootingAdvice'
import { time } from '../../utils/time'

const props = defineProps<{ event: Forecast; source: Model }>()
// 风速取所选模式，同一场次的近地天气和空气质量共用各自来源。
const wind = computed(() => props.event.models[props.source].wind)
const validTime = computed(() => time(props.event.valid_at))
const strip = ref<HTMLElement>()
const more = ref(false)
function updateEdge() {
  const el = strip.value
  // 只在右侧还有未显示的指标时保留渐变，给小数像素取整留出余量。
  if (el) more.value = el.scrollWidth - el.clientWidth - el.scrollLeft > 1
}
let observer: ResizeObserver
onMounted(() => {
  observer = new ResizeObserver(updateEdge)
  const el = strip.value!
  observer.observe(el)
  for (const cell of el.children) observer.observe(cell)
})
onUnmounted(() => observer.disconnect())
</script>

<template>
  <section
    ref="strip"
    class="surface"
    :class="{ more }"
    aria-label="近地天气预报"
    tabindex="0"
    @scroll.passive="updateEdge"
  >
    <div>
      <span>风速</span>
      <b>{{ wind?.toFixed(1) ?? '—' }}<em v-if="wind != null"> m/s</em></b>
      <small>{{ validTime }}</small>
    </div>
    <div>
      <span>降水概率</span>
      <b>
        {{
          event.surface?.precipitation_probability == null
            ? '—'
            : event.surface.precipitation_probability + '%'
        }}
        <em v-if="event.surface?.precipitation_type">{{ event.surface.precipitation_type }}</em>
      </b>
      <small>{{ time(event.solar).slice(0, 2) }}:00–{{ time(event.precipitation_end) }}</small>
    </div>
    <div>
      <span>雾</span>
      <b :class="{ accent: event.surface?.fog }">{{ fog(event) }}</b>
      <small>{{ validTime }}</small>
    </div>
    <div>
      <span>PM2.5</span>
      <b
        >{{ event.surface?.pm2_5?.toFixed(1) ?? '—'
        }}<em v-if="event.surface?.pm2_5 != null"> μg/m³</em></b
      >
      <small>{{ validTime }}</small>
    </div>
  </section>
</template>

<style scoped>
.surface {
  display: flex;
  min-width: 0;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  scrollbar-width: thin;
  white-space: nowrap;
  padding-top: 16px;
  border-top: 1px solid var(--card-rule);
  color: var(--card-label);
  font-size: 12px;
  text-align: center;
  line-height: 1.4;
  letter-spacing: normal;
}
.surface.more {
  mask-image: linear-gradient(to right, black calc(100% - 36px), transparent);
}
.surface div {
  flex: 1 0 auto;
  min-width: 76px;
  padding-inline: 10px;
  display: grid;
  align-content: center;
  gap: 3px;
}
.surface div + div {
  border-left: 1px solid var(--card-rule);
}
.surface b {
  color: var(--ink);
  font-size: 15px;
  font-weight: 600;
}
.surface em {
  color: var(--card-label);
  font-size: 11px;
  white-space: nowrap;
  font-style: normal;
  font-weight: 500;
}
.surface b.accent {
  color: #a14225;
}
.surface small {
  color: #70656a;
  font-size: 11px;
  white-space: nowrap;
}
@media (min-width: 1021px) {
  .surface div {
    gap: 4px;
    padding-inline: 6px;
  }
  .surface b {
    font-size: 17px;
  }
  .surface span {
    font-size: 13px;
  }
}
@media (max-width: 610px) {
  .surface div {
    min-width: 56px;
    padding-inline: 5px;
  }
  .surface b {
    font-size: 14px;
  }
}
@media (max-width: 360px) {
  .surface div {
    padding-inline: 3px;
  }
  .surface b {
    font-size: 13px;
  }
  .surface em,
  .surface small {
    font-size: 10px;
  }
}
</style>
