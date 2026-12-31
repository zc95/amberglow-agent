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
</script>

<template>
  <main class="wrap">
    <ForecastStatus />
    <ForecastFilters />
    <template v-if="event && sky.data">
      <ForecastCard
        v-if="!sky.fallbackExpired"
        :bands="sky.data.snapshot.vividness_bands"
        :event="event"
        :source="sky.source"
        :day-index="event.day === sky.today ? 0 : 1"
        :status="sky.data.status"
        :surface-at="sky.data.snapshot.stale_at?.surface ?? sky.data.snapshot.surface_at"
        :stale-sources="sky.data.snapshot.stale_sources"
      />
      <ForecastDashboard
        :expired="sky.fallbackExpired"
        :event="event"
        :data="sky.data"
        :source="sky.source"
        :active="sky.active"
      />
    </template>
  </main>
  <ForecastFooter :visible="!!sky.data || !!sky.error" :notice="sky.notice" />
</template>
