<script setup lang="ts">
import { ref } from 'vue'
import BaseModalTransition from '../base/BaseModalTransition.vue'
import MetricGuideDialog from './MetricGuideDialog.vue'
import type { Forecast, Model, Summary, VividnessBand } from '../../api'
import { label, shortDay, time } from '../../utils/time'
import { glowBand } from '../../utils/formatVividness'
import ForecastMetrics from './ForecastMetrics.vue'
import ShootingWindow from './ShootingWindow.vue'

defineProps<{
  bands: VividnessBand[]
  event: Forecast
  source: Model
  dayIndex: number
  status: Summary['status']
  surfaceAt?: string | null
  staleSources?: Summary['snapshot']['stale_sources']
}>()
// 弹窗开关只影响本卡片，放在组件内部，避免写进跨页面共享的预报状态。
const showGuide = ref(false)
const sourceNames = { cloud: '云量和风速', surface: '近地天气', air: '空气质量' }
</script>

<template>
  <p class="warning" v-if="status === 'unavailable'">
    云量暂不可用，无法估算火烧云指数。<template v-if="surfaceAt && staleSources?.includes('surface')"
      >近地天气有沿用读数，最早取自 {{ time(surfaceAt) }}。</template
    >
    <template v-else-if="surfaceAt">近地天气获取于 {{ time(surfaceAt) }}。</template
    ><template v-else>请稍后刷新。</template>
  </p>
  <p class="warning" v-else-if="status === 'stale' && !staleSources?.length">
    暂时无法更新，以下为上一次成功获取的预报。
  </p>

  <p class="warning" v-else-if="staleSources?.length">
    {{
      staleSources.map((k) => sourceNames[k]).join('、')
    }}更新失败，沿用旧值。可在「数据更新时间」查看获取时间。
  </p>
  <section
    class="hero"
    :class="[event.period, { subdued: glowBand(event.vividness_index, bands) <= 0 }]"
  >
    <div class="outlook">
      <div class="outlook-copy">
        <time :datetime="event.day">
          <span>{{ shortDay(event.day) }}</span>
          <span>{{
            ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][new Date(event.day).getUTCDay()]
          }}</span>
        </time>
        <h1>
          {{ ['今日', '明日'][dayIndex] }}{{ label(event) }}
          <span class="badge">{{ event.shooting.label }}</span>
        </h1>
        <p class="reason">{{ event.shooting.summary }}</p>
      </div>

      <ForecastMetrics :event="event" :bands="bands" @explain="showGuide = true" />
    </div>
    <ShootingWindow :event="event" :source="source" />
  </section>
  <BaseModalTransition>
    <MetricGuideDialog :bands="bands" v-if="showGuide" :event="event" @close="showGuide = false" />
  </BaseModalTransition>
</template>
