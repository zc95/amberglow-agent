<script setup lang="ts">
import type { Forecast, Summary, Model } from '../../api'
import AssistantPanel from '../assistant/AssistantPanel.vue'
import WeatherPanel from './WeatherPanel.vue'
import { eventKey } from '../../utils/time'

// 地图跟随快照复用，助手按场次和模式隔离。二者使用同一版预报。
defineProps<{ event: Forecast; data: Summary; source: Model; active: number }>()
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
        :examples="data.examples ?? []"
        :key="eventKey(event) + data.snapshot.id + source"
        :event="event"
        :id="data.snapshot.id"
        :fetched="data.snapshot.fetched_at"
      />
    </aside>
  </div>
</template>
