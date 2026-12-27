<script setup lang="ts">
import { ref } from 'vue'
import { ChevronDown, Clock3, Compass, Sunrise, Sunset } from 'lucide-vue-next'
import type { Forecast, Model } from '../../api'
import { time } from '../../utils/time'
import PhotoLight from './PhotoLight.vue'
import SurfaceForecast from './SurfaceForecast.vue'

defineProps<{ event: Forecast; source: Model }>()
// 小屏按需展开天气，桌面始终可见。
const expanded = ref(false)
</script>

<template>
  <div class="shooting-window photo-light" :class="{ expanded }">
    <div class="facts">
      <!-- 桌面时间轴已标出日出日落，小屏或缺少光线数据时直接显示时刻。 -->
      <div :class="{ 'solar-compact': event.light }">
        <span>
          <component :is="event.period === 'morning' ? Sunrise : Sunset" :size="15" aria-hidden="true" />
          {{ event.period === 'morning' ? '日出' : '日落' }}时间
        </span>
        <strong>{{ time(event.solar) }}</strong>
      </div>
      <div class="window">
        <span><Clock3 :size="15" aria-hidden="true" />参考拍摄时段</span>
        <strong>{{ time(event.start) }}<i>–</i>{{ time(event.end) }}</strong>
      </div>
      <div class="azimuth">
        <span><Compass :size="15" aria-hidden="true" />太阳方位</span>
        <strong
          >{{ event.bearing }}° <em>{{ event.direction }}</em></strong
        >
      </div>
    </div>
    <PhotoLight v-if="event.light" :event="event" />
    <button
      class="weather-toggle"
      type="button"
      :aria-expanded="expanded"
      aria-controls="surface-forecast"
      @click="expanded = !expanded"
    >
      天气<ChevronDown :size="14" aria-hidden="true" />
    </button>
    <SurfaceForecast id="surface-forecast" :event="event" :source="source" />
  </div>
</template>

<style scoped>
.shooting-window {
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 22px;
  padding: 25px var(--card-inset) 20px;
}
.facts {
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}
.facts span {
  gap: 6px;
  font-size: 13px;
  color: var(--card-label);
}
.facts strong {
  display: block;
  font-size: 20px;
  letter-spacing: -0.02em;
  font-weight: 600;
  line-height: 1.2;
  white-space: nowrap;
  margin-top: 5px;
}
.window strong {
  font-size: clamp(26px, 2.35vw, 31px);
}
.window i {
  margin: 0 0.22em;
  font-style: normal;
  font-weight: 400;
  color: #8b8380;
}
.azimuth strong {
  font-size: clamp(21px, 1.85vw, 24px);
}
.azimuth em {
  color: var(--card-label);
  font-size: 14px;
  font-style: normal;
  font-weight: 500;
}
@media (min-width: 1021px) {
  .solar-compact,
  .weather-toggle {
    display: none;
  }
}
@media (max-width: 1020px) {
  .shooting-window {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    padding-block: 20px;
    gap: 16px;
  }
  .facts,
  .surface {
    grid-column: 1 / -1;
  }
  .weather-toggle {
    justify-self: end;
    grid-column: 2;
    display: inline-flex;
    align-items: center;
    gap: 3px;
    font-size: 13px;
    padding: 9px 10px;
    color: #494956;
    background: color-mix(in srgb, var(--card-label) 9%, transparent);
    border-radius: var(--radius-control);
  }
  .weather-toggle svg {
    transition: transform 0.2s;
  }
  .expanded .weather-toggle svg {
    transform: rotate(180deg);
  }
  .shooting-window:not(.expanded) .surface {
    display: none;
  }
}
@media (max-width: 610px) {
  .shooting-window {
    padding-block: 17px;
    gap: 12px 16px;
  }
  .facts {
    gap: 4px;
  }
  .facts span,
  .azimuth em,
  .weather-toggle {
    font-size: 12px;
  }
  .facts strong {
    font-size: 16px;
  }
  .window strong {
    font-size: clamp(16px, 4.6vw, 20px);
  }
  .window i {
    margin: 0 0.1em;
  }
  .weather-toggle {
    padding: 8px;
  }
}
@media (max-width: 355px) {
  .shooting-window {
    column-gap: 10px;
  }
  .facts span {
    gap: 3px;
  }
  .weather-toggle {
    padding-inline: 5px;
  }
  .facts span,
  .azimuth em {
    font-size: 11px;
  }
}
</style>
