<script setup lang="ts">
import { onMounted, ref } from 'vue'
import {
  getChatExamples,
  type QuestionExample,
  type Forecast,
  type Summary,
  type Model,
} from '../../api'
import { provideComparisonMap } from '../../composables/useComparisonMap'
import AssistantPanel from '../assistant/AssistantPanel.vue'
import WeatherPanel from './WeatherPanel.vue'
import { eventKey } from '../../utils/time'

// 地图跟随快照复用，助手按场次和模式隔离。二者使用同一版预报。
const props = defineProps<{
  expired: boolean
  event: Forecast & { forecast_model: Model }
  data: Summary
  source: Model
  active: number
}>()

provideComparisonMap(() => ({
  event: props.event,
  snapshot: props.expired ? '' : props.data.snapshot.id,
  source: props.source,
}))

const examples = ref<QuestionExample[]>([])
// 示例加载失败时仍可手动提问，切换预报无需重新加载题库。
onMounted(async () => {
  examples.value = await getChatExamples().catch(() => [])
})
</script>

<template>
  <div class="dashboard">
    <p v-if="expired" class="warning" role="status">预报已过期，请刷新后查看。</p>
    <WeatherPanel
      v-else
      :key="data.snapshot.id || event.city"
      :event="event"
      :snapshot="data.snapshot"
      :source="source"
      :active="active"
    />
    <aside id="assistant">
      <!-- 切换场次、快照或模式时卸载旧会话，阻止迟到的回答串场。 -->
      <AssistantPanel
        :key="eventKey(event) + data.snapshot.id + source"
        :event="event"
        :examples="examples"
        :id="data.snapshot.id"
        :fetched="data.snapshot.fetched_at"
      />
    </aside>
  </div>
</template>
