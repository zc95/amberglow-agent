<script setup lang="ts">
import { computed } from 'vue'
import ForecastCard from './ForecastCard.vue'
import ForecastFilters from './ForecastFilters.vue'
import ForecastFooter from './ForecastFooter.vue'
import ForecastStatus from './ForecastStatus.vue'
import { useForecastPage } from '../../composables/useForecastPage'
import ForecastDashboard from './ForecastDashboard.vue'

// 页面只组合已选场次的组件，加载、跨日刷新和卸载清理由组合式函数统一处理。
const sky = useForecastPage()
const event = computed(() => sky.selected)
// 快照按每日早晚两场排列。隐藏已结束的场次后仍使用原始下标。
const dayIndex = computed(() => Math.floor(sky.active / 2))
</script>

<template>
  <main class="wrap">
    <ForecastStatus />
    <ForecastFilters />
    <template v-if="event && sky.data">
      <ForecastCard
        :bands="sky.data.snapshot.vividness_bands"
        :event="event"
        :source="sky.source"
        :day-index="dayIndex"
        :status="sky.data.status"
        :stale-sources="sky.data.snapshot.stale_sources"
      />
      <ForecastDashboard :event="event" :data="sky.data" :source="sky.source" :active="sky.active" />
    </template>
  </main>
  <ForecastFooter :visible="!!sky.data || !!sky.error" :notice="sky.notice" />
</template>
