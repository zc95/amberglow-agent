<script setup lang="ts">
import { ref } from 'vue'
import BaseModalTransition from '../base/BaseModalTransition.vue'
import MetricGuideDialog from './MetricGuideDialog.vue'
import type { Forecast, Model, Summary, VividnessBand } from '../../api'
import { label, shortDay } from '../../utils/time'
import { glowBand } from '../../utils/formatVividness'
import { shootingAdvice } from '../../utils/forecast/shootingAdvice'
import ForecastMetrics from './ForecastMetrics.vue'
import ShootingWindow from './ShootingWindow.vue'

defineProps<{
  bands: VividnessBand[]
  event: Forecast
  source: Model
  dayIndex: number
  status: Summary['status']
}>()
// 弹窗开关只影响本卡片，放在组件内部，避免写进跨页面共享的预报状态。
const showGuide = ref(false)
</script>

<template>
  <p class="warning" v-if="status === 'stale' || status === 'unavailable'">
    {{
      status === 'stale'
        ? '暂时无法更新，以下为上一次成功获取的预报。'
        : '暂时无法获取云量，只显示天文时间。请稍后刷新。'
    }}
  </p>

  <section
    class="hero"
    :class="[event.period, { subdued: glowBand(event.vividness_index, bands) <= 0 }]"
  >
    <!-- 换城市或日期时重建底色层，只有同城同日切换朝晚霞时才过渡。 -->
    <span :key="event.city + event.day" class="morning-tint" aria-hidden="true"></span>
    <div class="outlook">
      <div class="eyebrow">
        <time :datetime="event.day">
          <span>{{ shortDay(event.day) }}</span>
          <span>{{
            ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][new Date(event.day).getUTCDay()]
          }}</span>
        </time>
      </div>
      <h1>
        {{ ['今日', '明日'][dayIndex] }}{{ label(event) }}
        <span class="badge">
          <span class="badge-prefix">拍摄建议 · </span>{{ shootingAdvice(event) }}
        </span>
      </h1>
      <p class="reason">{{ event.shooting?.summary ?? event.reason }}</p>

      <ForecastMetrics :event="event" :bands="bands" @explain="showGuide = true" />
    </div>
    <ShootingWindow :event="event" :source="source" />
  </section>
  <BaseModalTransition>
    <MetricGuideDialog :bands="bands" v-if="showGuide" :event="event" @close="showGuide = false" />
  </BaseModalTransition>
</template>
