<script setup lang="ts">
import { ref, watch } from 'vue'
import {
  getChatExamples,
  type QuestionExample,
  type Forecast,
  type Summary,
  type Model,
} from '../../api'
import AssistantPanel from '../assistant/AssistantPanel.vue'
import WeatherPanel from './WeatherPanel.vue'
import { eventKey } from '../../utils/time'

// 地图跟随快照复用，助手按场次和模式隔离。二者使用同一版预报。
const props = defineProps<{ event: Forecast; data: Summary; source: Model; active: number }>()

const examples = ref<QuestionExample[]>([])
// 示例只依赖地点和早晚。切换预报模式重建助手时复用本批，避免页面高度跳变。切换地点或卸载后忽略迟到的结果，失败时仍可手动提问。
watch(
  [() => props.event.city, () => props.event.period],
  async ([city, period], _, onCleanup) => {
    let active = true
    onCleanup(() => {
      active = false
    })
    examples.value = []
    const rows = await getChatExamples(city, period).catch(() => [])
    if (active) examples.value = rows
  },
  { immediate: true },
)
</script>

<template>
  <div class="dashboard">
    <WeatherPanel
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
